// Mac app launcher (CFBundleExecutable of the .app that dm/mac/pack_app.py packs): sets the host's environment from the bundle, then runs the Mac host (Contents/MacOS/dmhost) as a child.
// The host is not exec'ed: macOS privacy checks (TCC) attribute a child's file access to the app that launched it, while a launcher that hands its process over (a shell script exec'ing
// dmhost) gets EPERM on every open on a removable volume, with no prompt, signed or not. The launcher forwards SIGTERM / SIGINT / SIGHUP to the host and returns its exit code.
// Bundle layout: the signed data bundles in Contents/PlugIns hold RomFS (GameData), shader libraries (ShaderLibraries), DLC (AddOnContent), the pipeline archive (PipelineArchive) and
// other programs' RomFS (GameDataPrograms) (pack_app.py). Older apps hold them in Contents/Resources. Resources/dm holds the rewritten modules, the shader tables and pairs, font/ and env.txt;
// Resources/control.nacp and Resources/html stay in Resources (passed as DM_CONTROL_NACP and DM_HTML). Saves, the pipeline list and temporary files go to ~/Library/Application Support/nxnative/<title ID>/, the host's output to ~/Library/Logs/nxnative/<title ID>.log
// (the previous run's kept as <title ID>.prev.log). Environment switches: one KEY=VALUE per line in <Application Support folder>/env.txt, then Resources/dm/env.txt (the first one wins; neither
// replaces a variable already set), as the iOS app reads Documents/env.txt and dm/env.txt. Then dm/mac/Launcher.swift (sharing dm/ios/Sources/LauncherSettings.swift's LauncherModel)
// resolves the app's settings from Resources/dm/launcher.json: saved choices (launcher.<VAR> strings in the app's preferences domain, checked against launcher.json; DM_SAVED_CHOICES=0
// ignores them) and, for any unset setting, launcher.json's tested default.
// DM_KEYMAP and DM_PAD_MAP are saved choices too (launcher.DM_KEYMAP, launcher.DM_PAD_MAP) but have no launcher.json rows: saved_controls() checks them with the host's own
// parser (dm/host/input_map.h input_map_valid) on every launch (with or without the window), ignores any value the host would not take whole, and follows DM_SAVED_CHOICES=0.
// So the order is: the launch environment, the player's env.txt, the bundle's, saved choices, launcher.json's tested defaults, then the host's fallbacks (docs/frontends.md, Saved choices).
// Before the host starts, dm_mac_launcher runs in this process and puts the resolved settings into the environment while keeping what the launch environment and env files set
// (DM_ENV_LAUNCH_KEYS, DM_ENV_FILE_KEYS). DM_LAUNCHER=0 or --no-launcher (open <app> --args --no-launcher) starts the game without the window, applying the same resolved saved choices and
// defaults without writing preferences; so does "Show this window at launch" turned off.
#include <CoreFoundation/CoreFoundation.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/attr.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <dirent.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "account_users.h"
#include "dm_lan_peers.h"
#include "input_map.h"
#include "romfs_image.h"
#include "save_sync.h"
#include "session_events.h"

extern char **environ;
void dm_mac_record_launch_keys(void);   // Launcher.swift: records settings from dm/launcher.json already set in the launch environment into DM_ENV_LAUNCH_KEYS
int dm_mac_launcher(int show_window);   // Launcher.swift: 1 = start the game (resolved settings in the environment), 0 = the player quit
void dm_prewarm_upload_schedule(void);
int dm_prewarm_manifest_update_cli(void);   // Launcher.swift: --update-prewarm, one JSON line on stdout, the exit status
int dm_mac_microphone_consent(void);
static pid_t g_child;
static char *g_file_keys;   // the variables the env files set (DM_ENV_FILE_KEYS)

static void add_key(char **list, const char *k) {   // a space-separated list of names
    char *s;
    if (asprintf(&s, "%s%s%s", *list ? *list : "", *list ? " " : "", k) < 0) { fputs("[RED] launcher: out of memory\n", stderr); exit(1); }
    free(*list); *list = s;
}

static void forward(int sig) { if (g_child > 0) kill(g_child, sig); }

static int info_string(const char *key, char *out, size_t n) {   // a string key of the bundle's Info.plist
    CFBundleRef b = CFBundleGetMainBundle(); if (!b) return 0;
    CFStringRef k = CFStringCreateWithCString(NULL, key, kCFStringEncodingUTF8);
    CFTypeRef v = CFBundleGetValueForInfoDictionaryKey(b, k); CFRelease(k);
    return v && CFGetTypeID(v) == CFStringGetTypeID() && CFStringGetCString(v, out, (CFIndex)n, kCFStringEncodingUTF8) && *out;
}

static void boot_failed(const char *id) {
    dm_session_events_init(NULL, id && *id ? id : NULL, 0);
    dm_session_events_end_boot_failed();
}

static void alert(const char *title, const char *msg) {   // a dialog (the app has no window of its own), and the same line on stderr
    fprintf(stderr, "[RED] %s\n", msg);
    char *script = "on run argv\ndisplay alert (item 1 of argv) message (item 2 of argv) as critical\nend run";
    char *argv[] = {"osascript", "-e", script, (char *)title, (char *)msg, NULL}; pid_t pid; int st;
    if (!posix_spawnp(&pid, "osascript", NULL, NULL, argv, environ)) while (waitpid(pid, &st, 0) < 0 && errno == EINTR) {}
}

static int modules_present(const char *dm) {   // the packer's inventory detects even a missing binary/table pair
    CFBundleRef b = CFBundleGetMainBundle(); if (!b) return 0;
    CFTypeRef files = CFBundleGetValueForInfoDictionaryKey(b, CFSTR("DMModuleFiles"));
    if (!files || CFGetTypeID(files) != CFArrayGetTypeID() || !CFArrayGetCount(files)) return 0;
    for (CFIndex i = 0; i < CFArrayGetCount(files); i++) {
        CFTypeRef v = CFArrayGetValueAtIndex(files, i); char name[PATH_MAX], path[PATH_MAX]; struct stat st;
        if (CFGetTypeID(v) != CFStringGetTypeID() || !CFStringGetCString(v, name, sizeof name, kCFStringEncodingUTF8) || !*name || strchr(name, '/')) return 0;
        int n = snprintf(path, sizeof path, "%s/%s", dm, name);
        if (n < 0 || (size_t)n >= sizeof path || stat(path, &st) || !S_ISREG(st.st_mode) || access(path, R_OK)) return 0;
    }
    return 1;
}

static void nested_asset(char *out, size_t size, const char *contents, const char *bundle, const char *name) {
    snprintf(out, size, "%s/PlugIns/%s.bundle/Contents/Resources/%s", contents, bundle, name);
}

static int bundle_directory(char *out, size_t size, const char *contents, const char *res, const char *bundle, const char *name) {
    struct stat st;
    nested_asset(out, size, contents, bundle, name);
    if (!stat(out, &st) && S_ISDIR(st.st_mode)) return 1;
    snprintf(out, size, "%s/%s", res, name);
    return !stat(out, &st) && S_ISDIR(st.st_mode);
}

static void mkdirs(const char *path) {   // mkdir -p
    char p[PATH_MAX]; snprintf(p, sizeof p, "%s", path);
    for (char *s = p + 1; *s; s++) if (*s == '/') { *s = 0; mkdir(p, 0755); *s = '/'; }
    mkdir(p, 0755);
}

/// Whether the volume holding `path` can hold a save: the host's save transaction clones the save
/// folder (clonefile) and publishes a commit by swapping two folders (renamex_np RENAME_SWAP), which
/// only APFS does (hle_fs.c). 1 yes, 0 no (exFAT, HFS+, FAT, network volumes), -1 when the volume
/// cannot be asked at all, which the caller takes as yes.
///
/// A volume answers in one of two ways. exFAT marks the clone and swap bits valid and clear. HFS+
/// leaves them out of its valid mask (0x287fff on a journaled HFS+ image), so it does not say: the
/// filesystem's name decides then, and only APFS can do both.
static int volume_holds_saves(const char *path) {
    struct attrlist al = {.bitmapcount = ATTR_BIT_MAP_COUNT, .volattr = ATTR_VOL_INFO | ATTR_VOL_CAPABILITIES};
    struct { uint32_t length; vol_capabilities_attr_t caps; } __attribute__((aligned(4), packed)) buf;
    uint32_t need = VOL_CAP_INT_CLONE | VOL_CAP_INT_RENAME_SWAP;
    if (!getattrlist(path, &al, &buf, sizeof buf, 0) && (buf.caps.valid[VOL_CAPABILITIES_INTERFACES] & need) == need)
        return (buf.caps.capabilities[VOL_CAPABILITIES_INTERFACES] & need) == need;
    struct statfs fs;
    if (statfs(path, &fs)) return -1;
    return !strcmp(fs.f_fstypename, "apfs");
}

/// Files macOS writes into any folder that are not part of a save: AppleDouble files (._name, the
/// metadata beside each file on exFAT and FAT) and the Finder's .DS_Store. Copied, they would be files
/// of their own in the guest's save, and a library save folder holding only them holds no save.
static int not_save(const char *name) { return !strncmp(name, "._", 2) || !strcmp(name, ".DS_Store"); }

static int dir_has_entries(const char *path, int saves_only) {   // anything inside at all, or with saves_only anything that is part of a save
    DIR *d = opendir(path); if (!d) return 0;
    struct dirent *e; int any = 0;
    while ((e = readdir(d))) if (strcmp(e->d_name, ".") && strcmp(e->d_name, "..") && !(saves_only && not_save(e->d_name))) { any = 1; break; }
    closedir(d); return any;
}

/// Whether a save folder holds a save: the folder itself or its device save beside it (<save>_device,
/// which the host gives a game that mounts a device save, hle_fs.c).
static int save_set_has(const char *save) {
    char dev[PATH_MAX]; snprintf(dev, sizeof dev, "%s_device", save);
    return dir_has_entries(save, 1) || dir_has_entries(dev, 1);
}

static int copy_file(const char *from, const char *to) {
    FILE *in = fopen(from, "rb"); if (!in) return 0;
    FILE *out = fopen(to, "wb"); if (!out) { fclose(in); return 0; }
    char buf[1 << 16]; size_t n; int ok = 1;
    while ((n = fread(buf, 1, sizeof buf, in)) > 0) if (fwrite(buf, 1, n, out) != n) { ok = 0; break; }
    if (ferror(in)) ok = 0;
    if (fflush(out) || fsync(fileno(out))) ok = 0;
    fclose(in); if (fclose(out)) ok = 0;
    if (!ok) unlink(to);
    return ok;
}

/// Recursive copy of a save folder into a new folder. Symlinks are followed (a save is plain
/// files), and what not_save names is left behind. 1 when every file arrived, 0 at the first one
/// that did not, with errno set and the path in `failed`: a save with a file missing is not the
/// save, so the caller drops the copy.
static int copy_tree(const char *from, const char *to, char *failed, size_t n) {
    if (mkdir(to, 0755) && errno != EEXIST) { snprintf(failed, n, "%s", to); return 0; }
    DIR *d = opendir(from); if (!d) { snprintf(failed, n, "%s", from); return 0; }
    struct dirent *e; int ok = 1;
    while (ok && (errno = 0, e = readdir(d))) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..") || not_save(e->d_name)) continue;
        char a[PATH_MAX], b[PATH_MAX]; struct stat st;
        if (snprintf(a, sizeof a, "%s/%s", from, e->d_name) >= (int)sizeof a || snprintf(b, sizeof b, "%s/%s", to, e->d_name) >= (int)sizeof b) { errno = ENAMETOOLONG; snprintf(failed, n, "%s", a); ok = 0; }
        else if (stat(a, &st)) { snprintf(failed, n, "%s", a); ok = 0; }
        else if (S_ISDIR(st.st_mode)) ok = copy_tree(a, b, failed, n);
        else if (S_ISREG(st.st_mode) && !copy_file(a, b)) { if (!errno) errno = EIO; snprintf(failed, n, "%s", b); ok = 0; }
    }
    if (ok && errno) { snprintf(failed, n, "%s", from); ok = 0; }   // readdir stopped on an error, not at the end
    int saved = errno; closedir(d); errno = saved;
    return ok;
}

static int rm_tree(const char *path) {   // rm -rf; 0 when it is gone
    struct stat st; if (lstat(path, &st)) return errno == ENOENT ? 0 : -1;
    if (!S_ISDIR(st.st_mode)) return unlink(path);
    DIR *d = opendir(path); if (!d) return -1;
    struct dirent *e; int r = 0;
    while ((e = readdir(d))) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        char p[PATH_MAX]; snprintf(p, sizeof p, "%s/%s", path, e->d_name);
        if (rm_tree(p)) r = -1;
    }
    closedir(d);
    return r ? r : rmdir(path);
}

/// Which save folder is the game's current save, when it can be in two places: beside the app in a
/// game library folder, or in ~/Library (the library is not on APFS, or the bundle is not in a
/// library). The launcher writes the folder it started the game on to <sup>/save-location, so the
/// save the player last played is the one that follows them across a switch, not whichever folder
/// happens to be empty. Without that file (a build before it, or the folder it names is gone because
/// the library moved), the library's save is current when it has one: every build since patch 0010
/// played from it.
static void current_save(const char *sup, const char *lib, char *cur, size_t n) {
    char rec[PATH_MAX]; snprintf(rec, sizeof rec, "%s/save-location", sup);
    *cur = 0; FILE *f = fopen(rec, "r");
    if (f) { if (!fgets(cur, (int)n, f)) *cur = 0; fclose(f); cur[strcspn(cur, "\n")] = 0; }
    struct stat st;
    if (*cur && !stat(cur, &st) && S_ISDIR(st.st_mode)) return;
    if (*lib && save_set_has(lib)) snprintf(cur, n, "%s", lib);
    else snprintf(cur, n, "%s/save", sup);
}

static void record_save(const char *sup, const char *save) {   // <sup>/save-location, replaced in one rename
    char rec[PATH_MAX], tmp[PATH_MAX]; snprintf(rec, sizeof rec, "%s/save-location", sup); snprintf(tmp, sizeof tmp, "%s.new", rec);
    mkdirs(sup); FILE *f = fopen(tmp, "w");
    int ok = f && fprintf(f, "%s\n", save) > 0;
    if (f && (fflush(f) || fsync(fileno(f)))) ok = 0;
    if (f && fclose(f)) ok = 0;
    if (!ok || rename(tmp, rec)) { unlink(tmp); fprintf(stderr, "[RED] launcher: could not record the save folder in %s (errno=%d): the next start falls back to the library's save\n", rec, errno); }
}

/// Bring the whole save in `from` to `to`, all or nothing: the save and its device save
/// (<save>_device) are copied into <to>.migrating and <to>_device.migrating first, and only when
/// both copies are complete are they renamed into place. A save already in `to` (an older
/// checkpoint) is kept beside it as <to>.replaced-<time>, never merged file by file with the other
/// one. The source stays as it is: an older build of the same app may still read it. 1 done, 0
/// failed (`why` says what), with `to` unchanged.
static int move_save(const char *from, const char *to, char *kept, size_t kn, char *why, size_t wn) {
    const char *sfx[] = {"", "_device"};
    char src[2][PATH_MAX], dst[2][PATH_MAX], stage[2][PATH_MAX], aside[2][PATH_MAX], failed[PATH_MAX] = "", parent[PATH_MAX];
    int has[2];
    time_t t = time(NULL); struct tm tm; localtime_r(&t, &tm); char stamp[32]; strftime(stamp, sizeof stamp, "%Y%m%d-%H%M%S", &tm);
    snprintf(parent, sizeof parent, "%s", to); char *slash = strrchr(parent, '/'); if (slash) *slash = 0;
    mkdirs(parent); *kept = 0;
    for (int i = 0; i < 2; i++) {
        snprintf(src[i], PATH_MAX, "%s%s", from, sfx[i]); snprintf(dst[i], PATH_MAX, "%s%s", to, sfx[i]);
        snprintf(stage[i], PATH_MAX, "%s.migrating", dst[i]); snprintf(aside[i], PATH_MAX, "%s.replaced-%s", dst[i], stamp);
        has[i] = dir_has_entries(src[i], 1);
        if (rm_tree(stage[i])) { snprintf(why, wn, "cannot clear %s left from an earlier try (%s)", stage[i], strerror(errno)); return 0; }
    }
    for (int i = 0; i < 2; i++) if (has[i] && !copy_tree(src[i], stage[i], failed, sizeof failed)) {
        snprintf(why, wn, "copying %s failed (%s)", failed, strerror(errno));
        rm_tree(stage[0]); rm_tree(stage[1]); return 0;
    }
    // Both copies are complete. Whatever sits in the destination now (the older save, or a device
    // save that does not belong to the save coming in) is set aside, then the copies take its place.
    int set_aside[2] = {0, 0};
    for (int i = 0; i < 2; i++) {
        if (dir_has_entries(dst[i], 0)) {   // anything at all: rmdir below needs it empty
            if (rename(dst[i], aside[i])) { snprintf(why, wn, "cannot move the save in %s aside (%s)", dst[i], strerror(errno)); goto undo; }
            set_aside[i] = 1;
        } else if (rmdir(dst[i]) && errno != ENOENT) { snprintf(why, wn, "cannot replace %s (%s)", dst[i], strerror(errno)); goto undo; }
    }
    for (int i = 0; i < 2; i++) if (has[i] && rename(stage[i], dst[i])) {
        snprintf(why, wn, "cannot rename %s to %s (%s)", stage[i], dst[i], strerror(errno));
        if (i) rename(dst[0], stage[0]);   // the first one is already in place: undo it too
        goto undo;
    }
    snprintf(kept, kn, "%s", set_aside[0] ? aside[0] : set_aside[1] ? aside[1] : "");
    return 1;
undo:
    for (int i = 0; i < 2; i++) { if (set_aside[i]) rename(aside[i], dst[i]); rm_tree(stage[i]); }
    return 0;
}

static void env_file(const char *path) {   // KEY=VALUE lines, # starts a comment; a variable already set stays
    FILE *f = fopen(path, "r"); if (!f) return;
    char ln[4096];
    while (fgets(ln, sizeof ln, f)) {
        char *s = ln; while (*s == ' ' || *s == '\t') s++;
        char *e = s + strlen(s); while (e > s && (e[-1] == '\n' || e[-1] == '\r' || e[-1] == ' ' || e[-1] == '\t')) *--e = 0;
        char *eq = strchr(s, '=');
        if (*s == '#' || !eq || eq == s) continue;
        *eq = 0; char *k = s; for (char *t = eq - 1; t > k && (*t == ' ' || *t == '\t'); t--) *t = 0;
        if (!getenv(k)) { setenv(k, eq + 1, 0); add_key(&g_file_keys, k); fprintf(stderr, "launcher: env %s=%s (%s)\n", k, eq + 1, path); }
    }
    fclose(f);
}

// Saved control remaps (launcher.DM_KEYMAP, launcher.DM_PAD_MAP): validated whole by the host's parser (input_map.h), applied after launch env and env.txt on both windowed and no-window launches.
static void saved_control(CFStringRef domain, const char *env, int pad) {
    CFStringRef key = CFStringCreateWithFormat(NULL, NULL, CFSTR("launcher.%s"), env);
    if (!key) return;
    CFPropertyListRef v = CFPreferencesCopyAppValue(key, domain); CFRelease(key);
    if (!v) return;
    char s[1024];
    if (CFGetTypeID(v) != CFStringGetTypeID() || !CFStringGetCString(v, s, sizeof s, kCFStringEncodingUTF8))
        fprintf(stderr, "launcher: saved choice for %s ignored: not a string of at most %zu bytes\n", env, sizeof s - 1);
    else if (!input_map_valid(s, pad))
        fprintf(stderr, "launcher: saved choice %s=%s ignored: the host does not take it\n", env, s);
    else if (getenv(env))
        fprintf(stderr, "launcher: saved choice %s=%s not used: %s=%s is set (environment or env.txt)\n", env, s, env, getenv(env));
    else {
        setenv(env, s, 0);
        fprintf(stderr, "launcher: env %s=%s (saved choice)\n", env, s);
    }
    CFRelease(v);
}

static void saved_controls(void) {
    CFBundleRef bundle = CFBundleGetMainBundle();
    CFStringRef domain = bundle ? CFBundleGetIdentifier(bundle) : NULL;
    if (!domain) return;
    const char *off = getenv("DM_SAVED_CHOICES");
    if (off && !strcmp(off, "0")) { fprintf(stderr, "launcher: saved controls ignored (DM_SAVED_CHOICES=0)\n"); return; }
    CFPreferencesAppSynchronize(domain);
    saved_control(domain, "DM_KEYMAP", 0);
    saved_control(domain, "DM_PAD_MAP", 1);
    CFPropertyListRef fps = CFPreferencesCopyAppValue(CFSTR("launcher.DM_SHOW_FPS"), domain);
    if (fps) {
        char buf[16];
        if (CFGetTypeID(fps) == CFStringGetTypeID() && CFStringGetCString(fps, buf, sizeof buf, kCFStringEncodingUTF8) &&
            (!strcmp(buf, "0") || !strcmp(buf, "1")) && !getenv("DM_SHOW_FPS")) {
            setenv("DM_SHOW_FPS", buf, 0);
            fprintf(stderr, "launcher: env DM_SHOW_FPS=%s (saved choice)\n", buf);
        }
        CFRelease(fps);
    }
}

// Local account (LauncherUsers.swift AccountUserRow, account.user in the app's preferences): selects DM_USER (1..8) for
// OpenPreselectedUser / TryOpenPreselectedUser and per-user cloud sync, with or without the window. A DM_USER set in the launch
// environment or an env file wins; invalid or unregistered slots fall back to user 1 (0). Returns the active 0-based slot.
static int account_user(void) {
    unsigned mask = dm_account_users_reload();
    const char *env = getenv("DM_USER");
    if (env && *env) {
        int slot = dm_account_parse_user_env(env);
        if (slot >= 0 && (mask & (1u << slot))) {
            char nick[64]; dm_account_nickname(slot, nick, sizeof nick);
            fprintf(stderr, "launcher: user %d (%s, from environment/env.txt)\n", slot + 1, nick);
            return slot;
        }
        fprintf(stderr, "launcher: DM_USER=%s ignored (%s); using user 1\n", env, slot < 0 ? "expected 1..8" : "not registered");
        return 0;
    }
    CFStringRef domain = CFBundleGetIdentifier(CFBundleGetMainBundle());
    if (!domain || !mask) return 0;
    CFPropertyListRef v = CFPreferencesCopyAppValue(CFSTR("account.user"), domain); char s[32];
    int slot = 0;
    if (v && CFGetTypeID(v) == CFStringGetTypeID() && CFStringGetCString(v, s, sizeof s, kCFStringEncodingUTF8) && *s) {
        int parsed = dm_account_parse_user_env(s);
        if (parsed >= 0 && (mask & (1u << parsed))) {
            slot = parsed;
            if (slot > 0) {
                char num[4], nick[64]; snprintf(num, sizeof num, "%d", slot + 1);
                setenv("DM_USER", num, 1);
                dm_account_nickname(slot, nick, sizeof nick);
                fprintf(stderr, "launcher: user %d (%s)\n", slot + 1, nick);
            }
        } else {
            fprintf(stderr, "launcher: saved account.user=%s ignored (%s); using user 1\n", s, parsed < 0 ? "expected 1..8" : "not registered");
        }
    }
    if (v) CFRelease(v);
    return slot;
}

// Cloud saves: the folder chosen in the settings window (Launcher.swift CloudSavesRow, cloudSaves.folder in the app's preferences) becomes DM_SAVE_SYNC
// (dm/host/save_sync.h), with or without the window; a DM_SAVE_SYNC the launch environment or an env file set wins. A front end may write the key too (docs/frontends.md, The cloud saves folder)
static void cloud_saves_folder(void) {
    CFStringRef domain = CFBundleGetIdentifier(CFBundleGetMainBundle());
    if (getenv("DM_SAVE_SYNC") || !domain) return;
    CFPropertyListRef v = CFPreferencesCopyAppValue(CFSTR("cloudSaves.folder"), domain); char s[PATH_MAX];
    if (v && CFGetTypeID(v) == CFStringGetTypeID() && CFStringGetCString(v, s, sizeof s, kCFStringEncodingUTF8) && *s) {
        setenv("DM_SAVE_SYNC", s, 1); fprintf(stderr, "launcher: cloud saves through %s\n", s);
    }
    if (v) CFRelease(v);
}

// Run after either launch path has applied its choices, before spawning dmhost. The bundle
// owns the OS permission request. Denial disables capture for this run, without changing the saved choice.
static void microphone_at_launch(void) {
    const char *enabled = getenv("DM_MIC");
    if (!enabled || strcmp(enabled, "1")) return;
    if (!CFBundleGetValueForInfoDictionaryKey(CFBundleGetMainBundle(), CFSTR("NSMicrophoneUsageDescription")) ||
        !dm_mac_microphone_consent()) {
        setenv("DM_MIC", "0", 1);
        return;
    }
    const char *ignore = getenv("DM_SAVED_CHOICES");
    CFStringRef domain = CFBundleGetIdentifier(CFBundleGetMainBundle());
    if (getenv("DM_MIC_DEVICE") || (ignore && !strcmp(ignore, "0")) || !domain) return;
    CFPropertyListRef value = CFPreferencesCopyAppValue(CFSTR("launcher.DM_MIC_DEVICE"), domain);
    char uid[256];
    if (value && CFGetTypeID(value) == CFStringGetTypeID() && CFStringGetCString(value, uid, sizeof uid, kCFStringEncodingUTF8) && *uid)
        setenv("DM_MIC_DEVICE", uid, 0);
    if (value) CFRelease(value);
}

// Permission only. The game process advertises; this process stays alive beside it and must not register a second console.
// A prompt that has not been answered yet does not hold the launch. The player's choice stays lan.
static void lan_at_launch(void) {
    const char *enabled = getenv("DM_NETWORK");
    if (!enabled || strcmp(enabled, "lan")) return;
    dm_lan_apply_saved_peers();
    dm_lan_request_access();
}

// A game of several programs (Super Mario 3D All-Stars): pack_app.py's table of them, with this app's paths filled in (it may move), for oe::ExecuteProgram (DM_PROGRAMS, hle_oe.c)
static void programs_table(const char *contents, const char *res, const char *sup) {
    char in[PATH_MAX], out[PATH_MAX]; snprintf(in, sizeof in, "%s/dm/programs.tsv", res); snprintf(out, sizeof out, "%s/programs.tsv", sup);
    FILE *f = fopen(in, "r"); if (!f) return;
    FILE *o = fopen(out, "w"); if (!o) { fprintf(stderr, "[RED] launcher: cannot write %s\n", out); fclose(f); return; }
    int c;
    while ((c = fgetc(f)) != EOF) {
        if (c != '@') { fputc(c, o); continue; }
        int k = fgetc(f), e = fgetc(f); const char *v = k == 'R' ? res : k == 'C' ? contents : k == 'S' ? sup : NULL;
        if (v && e == '@') fputs(v, o); else { fputc(c, o); if (k != EOF) fputc(k, o); if (e != EOF) fputc(e, o); }
    }
    fclose(f); fclose(o); setenv("DM_PROGRAMS", out, 0);
}

int main(int argc, char **argv) {
    char self[PATH_MAX], exe[PATH_MAX]; uint32_t n = sizeof self;
    if (_NSGetExecutablePath(self, &n) || !realpath(self, exe)) return 1;
    if (getenv("DM_PREFLIGHT")) return 0;   // the front end opens the app once after a build so that macOS verifies it now, not at the player's first start
    char contents[PATH_MAX], res[PATH_MAX], host[PATH_MAX], dm[PATH_MAX], romfs[PATH_MAX], p[PATH_MAX];
    snprintf(contents, sizeof contents, "%s", exe); *strrchr(contents, '/') = 0; *strrchr(contents, '/') = 0;   // .../Contents/MacOS/<launcher> → .../Contents
    snprintf(res, sizeof res, "%s/Resources", contents); snprintf(host, sizeof host, "%s/MacOS/dmhost", contents);
    snprintf(dm, sizeof dm, "%s/dm", res);
    char name[256] = "nxnative", id[64] = "", marker[512] = "", lang[32] = "";
    if (!info_string("CFBundleName", name, sizeof name)) snprintf(name, sizeof name, "nxnative");
    char fork_patches[8192] = ""; info_string("DMForkPatches", fork_patches, sizeof fork_patches);
    info_string("DMRomfsMarker", marker, sizeof marker); info_string("DMLanguage", lang, sizeof lang);
    if (!info_string("DMTitleID", id, sizeof id) || strchr(id, '/')) { boot_failed(NULL); alert(name, "This app has no title ID in its Info.plist (DMTitleID): pack it again with build_ipa_from_nsp.py --platform mac-app."); return 1; }
    for (int i = 1; i < argc; i++) if (!strcmp(argv[i], "--update-prewarm")) {
        // A front end's request (docs/frontends.md, DMLauncherCommands): the update the window's "Update prewarm list" button runs, without the window or the game. Before the
        // game-data checks, which alert, and before the log is rotated: the game's last log stays. The list goes beside the save (PrewarmManifestUpdate.destinationFile)
        const char *h = getenv("HOME");
        if (h && *h) { snprintf(p, sizeof p, "%s/Library/Application Support/nxnative/%s/env.txt", h, id); env_file(p); }
        snprintf(p, sizeof p, "%s/env.txt", dm); env_file(p);
        free(g_file_keys); g_file_keys = NULL;
        if (!getenv("DM_SAVE")) {
            if (!h || !*h) return 1;
            snprintf(p, sizeof p, "%s/Library/Application Support/nxnative/%s/save", h, id); setenv("DM_SAVE", p, 0);
        }
        return dm_prewarm_manifest_update_cli();
    }
    struct stat st;
    nested_asset(romfs, sizeof romfs, contents, "GameData", "romfs.img");
    romfs_img *image = romfs_image_open(romfs);
    if (!image) {
        snprintf(romfs, sizeof romfs, "%s/romfs.img", res);
        image = romfs_image_open(romfs);
    }
    int valid_romfs = image != NULL;
    romfs_image_close(image);
    if (!valid_romfs) {
        valid_romfs = bundle_directory(romfs, sizeof romfs, contents, res, "GameData", "romfs");
        if (valid_romfs && *marker) {
            snprintf(p, sizeof p, "%s/%s", romfs, marker);
            valid_romfs = !stat(p, &st);
        }
    }
    if (access(host, X_OK) || !valid_romfs || !modules_present(dm)) {
        boot_failed(id);
        alert(name, "The game data inside this app is missing or incomplete (RomFS, Contents/Resources/dm or Contents/MacOS/dmhost): pack it again with build_ipa_from_nsp.py --platform mac-app.");
        return 1;
    }
    const char *home = getenv("HOME"); if (!home || !*home) { boot_failed(id); return 1; }
    char library_not_apfs[PATH_MAX] = "", libsave[PATH_MAX] = "";   // a game library folder on a volume that cannot hold saves (volume_holds_saves)
    char sup[PATH_MAX], save[PATH_MAX], temp[PATH_MAX], logs[PATH_MAX], log[PATH_MAX], prev[PATH_MAX];
    snprintf(sup, sizeof sup, "%s/Library/Application Support/nxnative/%s", home, id);
    snprintf(save, sizeof save, "%s/save", sup); snprintf(temp, sizeof temp, "%s/temp", sup);
    snprintf(logs, sizeof logs, "%s/Library/Logs/nxnative", home);
    // Saves and logs beside the game, not under ~/Library: a library folder the user can move or
    // keep on an external drive has to carry its saves with it, or they are effectively lost the
    // moment the folder moves (the files are still in ~/Library, where nobody looks for them).
    //
    // The library root is the folder the app sits in, when that folder also holds games/ — the
    // layout the Mac front end writes (<out>/<id>.app, <out>/games/<id>/romfs.img). A bundle
    // copied somewhere else keeps the old ~/Library paths, so nothing breaks for a user who never
    // used the launcher's folder.
    {
        char appdir[PATH_MAX]; snprintf(appdir, sizeof appdir, "%s", exe);
        // Four cuts: <…>/<id>.app/Contents/MacOS/<launcher> → MacOS → Contents → <id>.app → the folder
        // holding it. Three landed on the .app itself, so the probe looked for <id>.app/games — which
        // never exists — and the migration never ran (the report: saves stayed in ~/Library).
        *strrchr(appdir, '/') = 0; *strrchr(appdir, '/') = 0;
        *strrchr(appdir, '/') = 0; *strrchr(appdir, '/') = 0;
        // The marker file the Mac front end writes beside the .app (a dot file, so the Finder hides
        // it): this folder is a game library, and the game's saves and log live in it. DM_ROOT (the
        // learned shader state, env.txt), temp/ and everything else stay under ~/Library — only
        // what is needed and reused comes along, so the library folder stays lean.
        char probe[PATH_MAX]; snprintf(probe, sizeof probe, "%s/.nx2apple-library", appdir);
        if (!stat(probe, &st)) {
            snprintf(logs, sizeof logs, "%s/log", appdir);
            snprintf(libsave, sizeof libsave, "%s/save/%s", appdir, id);
            if (volume_holds_saves(appdir) == 0) {
                // A library on exFAT, HFS+ or FAT (an external drive): the host would mount its save
                // read-only and drop every write while the game says it saved, and cloud saves would
                // have nothing to send. The save stays in ~/Library on the Mac's own APFS disk; the
                // log still goes with the game. current_save below brings the library's save across.
                snprintf(library_not_apfs, sizeof library_not_apfs, "%s", appdir);
                char noted[PATH_MAX]; snprintf(noted, sizeof noted, "%s/.library-not-apfs-noted", sup);
                if (stat(noted, &st)) {
                    char msg[3 * PATH_MAX];
                    snprintf(msg, sizeof msg, "The game library folder %s is on a drive that is not formatted as APFS, and games cannot save there.\n\nThis game saves in %s instead. Cloud saves work from there.\n\nTo keep saves with the game library, put it on an APFS drive.", appdir, save);
                    mkdirs(sup); alert(name, msg);
                    int fd = open(noted, O_WRONLY | O_CREAT, 0644); if (fd >= 0) close(fd);
                }
            } else {
                snprintf(save, sizeof save, "%s", libsave);
                // The previous session's log becomes the .prev.log, as the rotation below would have
                // it: the .log itself is opened fresh right after, and copying into it would be
                // truncated away by that open.
                char oldlog[PATH_MAX]; snprintf(oldlog, sizeof oldlog, "%s/Library/Logs/nxnative/%s.log", home, id);
                mkdirs(logs);
                char newprev[PATH_MAX]; snprintf(newprev, sizeof newprev, "%s/%s.prev.log", logs, id);
                // Explicit compares, not !stat(): stat() returns -1 when the file is missing, which is
                // truthy — reading "!" as "does not exist" here inverted the condition and skipped the
                // copy (found by the end-to-end test below).
                if (stat(oldlog, &st) == 0 && stat(newprev, &st) != 0) {
                    if (copy_file(oldlog, newprev)) fprintf(stderr, "launcher: the previous log was copied from %s\n", oldlog);
                }
            }
        }
    }
    // The save the player last played comes along when the game starts from another save folder
    // than last time: the library moved to or from a drive that is not APFS, or the bundle moved in
    // or out of a library. All or nothing (move_save): a game started on part of a save, or on an
    // older checkpoint while the newer one sits in the other folder, loses progress without a word.
    char moved[4 * PATH_MAX] = "";
    // A save folder the launch environment sets (a front end's own choice of folder, DM_SAVE) is the
    // one the host uses (setenv below keeps it): nothing is moved for it, but it is recorded, so the
    // next start without it brings that save along.
    const char *chosen = getenv("DM_SAVE");
    if (chosen && *chosen) { snprintf(save, sizeof save, "%s", chosen); record_save(sup, save); }
    else {
        char cur[PATH_MAX]; current_save(sup, libsave, cur, sizeof cur);
        if (strcmp(cur, save) && save_set_has(cur)) {
            char kept[PATH_MAX], why[2 * PATH_MAX];
            if (!move_save(cur, save, kept, sizeof kept, why, sizeof why)) {
                char msg[4 * PATH_MAX];
                snprintf(msg, sizeof msg, "This game's save could not be brought from %s to %s: %s.\n\nThe game was not started, so that it does not start on an incomplete or older save. Both folders are unchanged. Make room on the drive or fix what the message names, then open the game again.", cur, save, why);
                boot_failed(id); alert(name, msg); return 1;
            }
            snprintf(moved, sizeof moved, "launcher: the save was copied from %s to %s (the folder it was last played from; it stays there too)%s%s", cur, save, *kept ? ", the save that was in its place is kept in " : "", kept);
            fprintf(stderr, "%s\n", moved);
        }
        record_save(sup, save);
    }
    snprintf(log, sizeof log, "%s/%s.log", logs, id); snprintf(prev, sizeof prev, "%s/%s.prev.log", logs, id);
    mkdirs(save); mkdirs(temp); mkdirs(logs);
    // Say where this game reads and writes, on every start: a player checking whether their saves
    // moved with the game should not have to know the migration rules.
    fprintf(stderr, "launcher: saves %s\nlauncher: log %s\n", save, log);
    rename(log, prev);
    int fd = open(log, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) { dup2(fd, 1); dup2(fd, 2); close(fd); setvbuf(stdout, NULL, _IOLBF, 0); }
    fprintf(stderr, "fork patches: %s\n", *fork_patches ? fork_patches : "none");   // first line of the log (Info.plist DMForkPatches)
    fprintf(stderr, "launcher: %s (%s), host %s\n", name, id, host);
    if (*moved) fprintf(stderr, "%s\n", moved);
    if (*library_not_apfs) fprintf(stderr, "[RED] launcher: the game library %s is not on an APFS volume, which saves need: saves stay in %s\n", library_not_apfs, save);
    dm_mac_record_launch_keys();   // the settings the launch environment already set: fixed across env files and launcher defaults
    const char *prev_launch = getenv("DM_ENV_LAUNCH_KEYS");
    char *launch_keys = prev_launch && *prev_launch ? strdup(prev_launch) : NULL;
    for (const char **key = (const char *[]){"DM_KEYMAP", "DM_PAD_MAP", "DM_SHOW_FPS", NULL}; *key; key++) if (getenv(*key)) add_key(&launch_keys, *key);
    if (launch_keys) { setenv("DM_ENV_LAUNCH_KEYS", launch_keys, 1); free(launch_keys); }
    snprintf(p, sizeof p, "%s/env.txt", sup); env_file(p);
    snprintf(p, sizeof p, "%s/env.txt", dm); env_file(p);
    setenv("DM_ENV_FILE_KEYS", g_file_keys ? g_file_keys : "", 1);
    free(g_file_keys);
    setenv("DM_SAVE", save, 0);   // before the window: its cloud-save check compares this save with the cloud's (Launcher.swift SaveCheck)
    int window = !(getenv("DM_LAUNCHER") && !strcmp(getenv("DM_LAUNCHER"), "0"));
    for (int i = 1; i < argc; i++) if (!strcmp(argv[i], "--no-launcher")) window = 0;
    if (!window) fprintf(stderr, "launcher: no settings window (DM_LAUNCHER=0 or --no-launcher)\n");
    if (!dm_mac_launcher(window)) return 0;   // Quit: no game
    saved_controls();
    int active_user = account_user();
    dm_prewarm_upload_schedule();
    cloud_saves_folder();
    microphone_at_launch();
    lan_at_launch();
    setenv("DM_ROOT", sup, 0); setenv("DM_ROMFS", romfs, 0); setenv("DM_TEMP", temp, 0);
    snprintf(p, sizeof p, "%s/Pictures/nxnative/%s", home, id); setenv("DM_ALBUM_DIR", p, 0);   // local album screenshots (hle_album.c); created lazily on first save
    snprintf(p, sizeof p, "%s/Library/Application Support/nxnative/system", home); setenv("DM_SYSTEM_DIR", p, 0);   // the player's own console files, for every game
    bundle_directory(p, sizeof p, contents, res, "ShaderLibraries", "msl"); setenv("DM_MSL_DIR", p, 0);
    snprintf(p, sizeof p, "%s/font", dm); setenv("DM_FONT_DIR", p, 0);
    snprintf(p, sizeof p, "%s/shader_map.tsv", dm); if (!stat(p, &st)) setenv("DM_NVN_SHMAP", p, 0);
    snprintf(p, sizeof p, "%s/shader_missing.txt", sup); setenv("DM_NVN_MISSING_KEYS", p, 0);   // the shaders this app's library lacked, for the next --seen-shaders build: a log is gone after two more starts (nvn_mtl.m shader_missing_note)
    snprintf(p, sizeof p, "%s/nvn-compiler/python/bin/python3", res);
    if (!access(p, X_OK)) {
        setenv("DM_NVN_RUNTIME_PYTHON", p, 0);
        snprintf(p, sizeof p, "%s/nvn-compiler/dm/gfx/tools/dmsh_live.py", res);
        setenv("DM_NVN_RUNTIME_COMPILER", p, 0);
        setenv("DM_NVN_RUNTIME_SOURCE", "1", 0);
    }
    if (bundle_directory(p, sizeof p, contents, res, "AddOnContent", "aoc")) setenv("DM_AOC_DIR", p, 0);
    if (bundle_directory(p, sizeof p, contents, res, "PipelineArchive", "pso")) setenv("DM_PSO_BUNDLE", p, 0);   // the bases of every shader pair: the first start builds none
    if (bundle_directory(p, sizeof p, contents, res, "GameDataPrograms", "romfs_programs")) setenv("DM_ROMFS_PROGRAMS", p, 0);
    snprintf(p, sizeof p, "%s/control.nacp", res); if (!stat(p, &st) && S_ISREG(st.st_mode)) setenv("DM_CONTROL_NACP", p, 0);
    snprintf(p, sizeof p, "%s/html", res); if (!stat(p, &st) && S_ISDIR(st.st_mode)) setenv("DM_HTML", p, 0);
    if (*lang) setenv("DM_LANG", lang, 0);
    setenv("DM_WINDOW", "1", 0); setenv("DM_AUDIO", "1", 0);
    programs_table(contents, res, sup);
    if (chdir(sup)) { fprintf(stderr, "[RED] launcher: cannot enter %s\n", sup); boot_failed(id); return 1; }
    struct sigaction sa = {.sa_handler = forward};   // no SA_RESTART: waitpid below sees EINTR and waits again
    sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM, &sa, NULL); sigaction(SIGINT, &sa, NULL); sigaction(SIGHUP, &sa, NULL);
    char *host_argv[] = {host, dm, NULL};
    int err = posix_spawn(&g_child, host, NULL, NULL, host_argv, environ);
    if (err) { fprintf(stderr, "[RED] launcher: cannot start %s: %s\n", host, strerror(err)); boot_failed(id); return 1; }
    int status;
    while (waitpid(g_child, &status, 0) < 0) if (errno != EINTR) return 1;
    // Cloud saves (DM_SAVE_SYNC, dm/host/save_sync.h): what the host committed and had not sent yet goes now, after a crash too (the committed save is whole whatever the host was doing)
    // DM_SAVE as the host had it: an env file or the launch environment may have set another folder than this app's own.
    // Always check active_user; also check any other registered user that already has a <save>.sync baseline (e.g., edited via ShowUserSelector or MountDeviceSaveData during the session),
    // without silently uploading an untouched, never-synced user's save.
    const char *base_save = getenv("DM_SAVE");
    if (base_save && *base_save) {
        unsigned mask = dm_account_users_reload();
        if (!mask) mask = 1u << active_user;
        mask |= 1u << active_user;
        int synced = 1;
        int sync_on = getenv("DM_SAVE_SYNC") != NULL;
        for (int u = 0; u < DM_USERS; u++) {
            if (!(mask & (1u << u))) continue;
            char user_save[PATH_MAX], sync_base[PATH_MAX];
            if (dm_account_save_dir(user_save, sizeof user_save, base_save, u)) continue;
            if (u != active_user) {
                if (!sync_on || snprintf(sync_base, sizeof sync_base, "%s.sync", user_save) >= (int)sizeof sync_base || access(sync_base, F_OK)) continue;
            }
            if (!save_sync_after_exit_user(user_save, id, u)) synced = 0;
        }
        if (!synced) fprintf(stderr, "launcher: the save did not reach the cloud; it goes at the next start\n");
    }
    if (WIFSIGNALED(status)) { fprintf(stderr, "launcher: the host stopped on signal %d\n", WTERMSIG(status)); return 128 + WTERMSIG(status); }
    fprintf(stderr, "launcher: the host exited with %d\n", WEXITSTATUS(status));
    return WEXITSTATUS(status);
}
