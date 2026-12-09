// iOS App entry: set the environment (game files, saves, shader libraries), write the host log to Documents/log.txt, create the window (front_ios.m), then run the host's dm_main on a big-stack thread.
// The game files (RomFS) ship inside the App at <App>/romfs; Documents/romfs.img (one image, scripts/push_romfs.sh; its name in any letter case) or a Documents/romfs folder is also accepted (lets you swap them without reinstalling). The DLC folder aoc/ likewise: Documents/aoc, else <App>/aoc.
#import <UIKit/UIKit.h>
#import <Metal/Metal.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "hle_profile.h"   // the runtime game profile (DM_PROFILE): the RomFS marker path comes from it
#include "front.h"
#include "romfs_image.h"
#include "DataBookmark.h"
#include "romfs_identity.h"
#include "player_env.h"
#include "session_events.h"
#ifndef DM_PLAYER_BUILD
#define DM_PLAYER_BUILD 0
#endif
// Route C (docs/launcher-c-plan.md M1): DM_FRAMEWORK_BUILD is set by project-framework.yml, whose app carries the game's
// modules in Frameworks/DmGame.framework instead of Gen/embed.S. The default project never defines it.
#ifndef DM_FRAMEWORK_BUILD
#define DM_FRAMEWORK_BUILD 0
#endif
#if DM_FRAMEWORK_BUILD
#include "FrameworkBootstrap.h"
#endif

extern char **environ;

int dm_main(int argc, char **argv);   // dm/host/main.c compiled in with -Dmain=dm_main
UIViewController *front_ios_root(void);
UIInterfaceOrientationMask front_ios_app_orientations(void);   // front_ios.m: the orientations Rotation allows (DM_ROTATION)
void front_ios_focus_event(int ev);

static char *g_argv[4]; static int g_argc;

// Documents/romfs.img, one RomFS image file (dm/tools/romfs_image.py, scripts/push_romfs.sh): only a complete one counts. Its index is written last and ends the file, so a copy cut off partway is skipped
static int romfs_image_complete(NSString *path) {
    romfs_img *m = romfs_image_open(path.fileSystemRepresentation);
    if (!m) {
        if (errno != ENOENT) fprintf(stderr, "[RED] boot: invalid RomFS image %s (errno=%d); trying the folders\n", path.fileSystemRepresentation, errno);
        return 0;
    }
    romfs_image_close(m); return 1;
}
// A build made with DM_COPY_ROMFS=NO carries <App>/romfs.id (dm/host/romfs_identity.h): only a Documents/romfs.img with that identity is used. No romfs.id (the default build): any complete image
static int romfs_identity_accepts(NSString *img) {
    romfs_id want, got;
    int rc = romfs_id_check([NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"romfs.id"].fileSystemRepresentation, img.fileSystemRepresentation, &want, &got);
    if (rc != ROMFS_ID_OK && rc != ROMFS_ID_NONE) fprintf(stderr, "[RED] boot: Documents/%s is not the image this build needs (verdict %d); not used\n", img.lastPathComponent.UTF8String, rc);
    return rc == ROMFS_ID_OK || rc == ROMFS_ID_NONE;
}
// Set when a folder holds an old shard archive (romfs.idx): the launcher's Game data section shows it.
static char g_old_archive[200];
const char *dm_old_archive_message(void) { return g_old_archive[0] ? g_old_archive : NULL; }
// A folder holds this game's files if it has the profile's marker path.
// Shared by romfs_locate and the per-game layout below, so both answer the same question.
static BOOL romfs_dir_ok(NSString *d) {
    NSFileManager *fm = NSFileManager.defaultManager;
    // A plain directory tree: only one containing the game profile's romfs_marker path counts
    // (Mario: System/Resource, the resource size table). Runtime profile: the marker is a profile
    // value now; the compiled macro is only what dm_profile() falls back to without DM_PROFILE.
    if ([fm fileExistsAtPath:[d stringByAppendingPathComponent:@(dm_profile()->romfs_marker)]]) return YES;
    // ROMFSARC shard archives (<dir>/romfs.idx next to romfs.NN) are no longer read: the folder is
    // reported as holding no game data, and the log and the launcher's Game data section name the action.
    if ([fm fileExistsAtPath:[d stringByAppendingPathComponent:@"romfs.idx"]]) {
        snprintf(g_old_archive, sizeof g_old_archive, "The game data here is an old shard archive (romfs.idx), which this version no longer reads. Re-send the game data as romfs.img from the launcher.");
        fprintf(stderr, "boot: %s holds an old RomFS shard archive (romfs.idx), which is no longer read. Re-send the game data as romfs.img from the launcher\n", d.fileSystemRepresentation);
    }
    return NO;
}

// Where one game's data lives under the per-game layout: Documents/games/<title ID>/, holding
//   romfs.img   the whole RomFS as one image file (what scripts/push_romfs.sh sends), or
//   romfs/      a plain tree, for copies made before images
//   msl/        this game's Metal shader libraries (optional; the app's own dm/ is used otherwise)
//   save/ temp/ this game's saves and scratch space
// The layout exists so several games can share one installed app and so the game data can sit on
// an external drive the Files app exposes (a folder copied there keeps this shape).
static NSString *game_dir_for(const char *title_id) {
    NSString *doc = NSSearchPathForDirectoriesInDomains(NSDocumentDirectory, NSUserDomainMask, YES)[0];
    return [[doc stringByAppendingPathComponent:@"games"] stringByAppendingPathComponent:@(title_id)];
}

// The images in Documents: romfs.img in any letter case, romfs.img itself first. The NSP script writes the image as RomFS.img (extract/<version>/RomFS.img) and the Mac's
// file system ignores letter case, but iOS's does not: a copy made through Finder or the Files app keeps the source's name, which an exact lookup of romfs.img never finds
static NSArray<NSString *> *romfs_document_images(NSString *doc) {
    NSMutableArray<NSString *> *imgs = [NSMutableArray array];
    for (NSString *n in [NSFileManager.defaultManager contentsOfDirectoryAtPath:doc error:nil])
        if ([n caseInsensitiveCompare:@"romfs.img"] == NSOrderedSame) [imgs addObject:[doc stringByAppendingPathComponent:n]];
    [imgs sortUsingComparator:^NSComparisonResult(NSString *a, NSString *b) {
        BOOL ea = [a.lastPathComponent isEqualToString:@"romfs.img"], eb = [b.lastPathComponent isEqualToString:@"romfs.img"];
        return ea != eb ? (ea ? NSOrderedAscending : NSOrderedDescending) : [a compare:b];
    }];
    return imgs;
}
static NSString *g_prog;   // a game of several programs: the running program's folder in the app (p<N>, program_env); nil otherwise
static NSString *romfs_locate(NSString *prog) {   // prog: a game of several programs, the running program's folder in the app (p<N>); nil otherwise
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *doc = NSSearchPathForDirectoriesInDomains(NSDocumentDirectory, NSUserDomainMask, YES)[0];
    if (prog) {   // the program's files are in the app (Documents holds one image, one program's)
        NSString *p = [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:prog], *img = [p stringByAppendingPathComponent:@"romfs.img"], *d = [p stringByAppendingPathComponent:@"romfs"];
        if (romfs_image_complete(img)) return img;
        return [fm fileExistsAtPath:[d stringByAppendingPathComponent:@(dm_profile()->romfs_marker)]] ? d : nil;
    }
    // What the player picked in the Files app wins over everything: it is the one path they chose
    // on purpose, possibly on an external drive, and it costs nothing when they never picked one
    // (the bookmark is absent and this falls straight through). An image or a folder both work,
    // and a pick that no longer holds this game's data falls through rather than failing the boot.
    {
        BOOL stale = NO;
        NSString *picked = dm_picked_data_path(&stale);
        if (stale) fprintf(stderr, "boot: the picked game-data location needs to be chosen again (the app is signed differently now)\n");
        if (picked.length) {
            if (romfs_image_complete(picked)) { fprintf(stderr, "boot: game data from the picked image %s\n", picked.UTF8String); return picked; }
            NSString *pimg = [picked stringByAppendingPathComponent:@"romfs.img"];
            if (romfs_image_complete(pimg)) { fprintf(stderr, "boot: game data from the picked folder %s\n", pimg.UTF8String); return pimg; }
            if (romfs_dir_ok(picked)) { fprintf(stderr, "boot: game data from the picked folder %s\n", picked.UTF8String); return picked; }
            fprintf(stderr, "boot: the picked location %s holds no game data for this title; using the app's own\n", picked.UTF8String);
        }
    }
    // Per-game first: Documents/games/<id>/romfs.img (one file, what push_romfs.sh sends) or
    // Documents/games/<id>/romfs/ — the launcher-style layout, and what lets a user keep several
    // games' data side by side or on an external drive. The marker check inside romfs_dir_ok is
    // what keeps a stray folder from being taken for this game.
    NSString *gdir = game_dir_for(dm_profile()->id);
    NSString *gimg = [gdir stringByAppendingPathComponent:@"romfs.img"];
    if (romfs_image_complete(gimg)) return gimg;
    NSString *gfolder = [gdir stringByAppendingPathComponent:@"romfs"];
    if ([fm fileExistsAtPath:gfolder] && romfs_dir_ok(gfolder)) return gfolder;
    for (NSString *img in romfs_document_images(doc)) {
        if (!romfs_image_complete(img) || !romfs_identity_accepts(img)) continue;
        // A folder copy from before images is now dead weight of up to many GB (often cut off partway). Deleting its 300,000 files here took longer than iOS allows an app to start
        // (Tears of the Kingdom: killed on a black screen), so it is moved aside at once and deleted in the background, leftovers of an interrupted delete included
        NSString *old = [doc stringByAppendingPathComponent:@"romfs"], *tmp = NSTemporaryDirectory();
        if ([fm fileExistsAtPath:old] && [fm moveItemAtPath:old toPath:[tmp stringByAppendingPathComponent:[@"romfs-old-" stringByAppendingString:NSUUID.UUID.UUIDString]] error:nil])
            fprintf(stderr, "boot: Documents/romfs moved aside for deletion (Documents/%s replaces it)\n", img.lastPathComponent.UTF8String);
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_BACKGROUND, 0), ^{
            NSFileManager *bfm = [NSFileManager new];
            for (NSString *n in [bfm contentsOfDirectoryAtPath:tmp error:nil]) if ([n hasPrefix:@"romfs-old-"]) [bfm removeItemAtPath:[tmp stringByAppendingPathComponent:n] error:nil];
        });
        return img;
    }
    NSString *bundledImage = [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"romfs.img"];
    NSString *documentFolder = [doc stringByAppendingPathComponent:@"romfs"];
    if ([fm fileExistsAtPath:[documentFolder stringByAppendingPathComponent:@(dm_profile()->romfs_marker)]]) return documentFolder;
    if (romfs_image_complete(bundledImage)) return bundledImage;
    for (NSString *d in @[[doc stringByAppendingPathComponent:@"romfs"], [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"romfs"]])
        if (romfs_dir_ok(d)) return d;
    return nil;
}

// DM_ROMFS plus the save/temp folders that follow its location (the per-game layout only when the
// files came from Documents/games/<id>/). Returns NO when there is no game data yet — not fatal:
// the launcher comes up all the same and its Game data section is where a location gets picked
// (a transfer skipped on the Mac, or data on an external drive), and dm_locate_game_data() asks
// again when the player presses Play. `force` lets the Play-time re-location override what boot
// set: a location picked in the launcher this session must win, while an env file's DM_ROMFS /
// DM_SAVE / DM_TEMP (set before this runs, kept only when absent) keeps winning at boot.
static int set_data_env(NSString *romfs, BOOL force) {
    if (!romfs) return 0;
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *doc = NSSearchPathForDirectoriesInDomains(NSDocumentDirectory, NSUserDomainMask, YES)[0];
    fprintf(stderr, "boot: game files %s\n", romfs.fileSystemRepresentation);
    setenv("DM_ROMFS", romfs.fileSystemRepresentation, force);
    // The RomFS of the application's other programs (scripts/pack_nup.py, a Switch 2 Edition's Switch 1 program), which the game mounts by program index (hle_fs.c): in the app beside its
    // RomFS, also when that RomFS is Documents/romfs.img
    NSString *sib = [(g_prog ? [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:g_prog] : NSBundle.mainBundle.resourcePath) stringByAppendingPathComponent:@"romfs_programs"];
    if ([fm fileExistsAtPath:sib]) setenv("DM_ROMFS_PROGRAMS", sib.fileSystemRepresentation, force ? 1 : 0);
    // Saves and scratch space: Documents/games/<id>/{save,temp} when the per-game layout is in use
    // (so two games in one app never share a save folder), else the old Documents/{save,temp}. An
    // env file still wins at boot — DM_SAVE/DM_TEMP set there are already in the environment and
    // setenv(..., 0) leaves them alone.
    NSString *gdir = game_dir_for(dm_profile()->id);
    // Tie the data folder to where the game files actually came from: if romfs_locate fell back to
    // Documents/romfs, the saves must stay beside it (a game folder without romfs is not in use).
    BOOL per_game = [romfs hasPrefix:gdir];
    NSString *save_dir = per_game ? [gdir stringByAppendingPathComponent:@"save"] : [doc stringByAppendingPathComponent:@"save"];
    NSString *temp_dir = per_game ? [gdir stringByAppendingPathComponent:@"temp"] : [doc stringByAppendingPathComponent:@"temp"];
    for (NSString *d in @[save_dir, temp_dir]) [fm createDirectoryAtPath:d withIntermediateDirectories:YES attributes:nil error:nil];
    setenv("DM_SAVE", save_dir.fileSystemRepresentation, force);
    setenv("DM_TEMP", temp_dir.fileSystemRepresentation, force);
    if (per_game) fprintf(stderr, "boot: per-game data folder %s\n", gdir.fileSystemRepresentation);
    return 1;
}

// front_ios.m calls this from the launcher's Play: (re)decide where the game data is — a location
// picked in the launcher this session takes effect at once — and NO when there still is none, so
// the launcher comes back instead of the game failing inside the host.
int dm_locate_game_data(void) { return set_data_env(romfs_locate(g_prog), YES); }

// Add-on content (DLC): each DLC's RomFS image at <dir>/<index>.img (or a legacy <index>/ folder). Like the game files, Documents/aoc comes before <App>/aoc.
// A DM_AOC_DIR that is already set (env.txt, the launch environment) wins. The host mounts and counts the DLC from DM_AOC_DIR (hle_fs.c, hle_misc.c)
static void aoc_locate(void) {
    if (getenv("DM_AOC_DIR")) return;
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *doc = NSSearchPathForDirectoriesInDomains(NSDocumentDirectory, NSUserDomainMask, YES)[0];
    for (NSString *d in @[[doc stringByAppendingPathComponent:@"aoc"], [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"aoc"]]) {
        BOOL dir = NO;
        if (![fm fileExistsAtPath:d isDirectory:&dir] || !dir) continue;
        setenv("DM_AOC_DIR", d.fileSystemRepresentation, 0);
        fprintf(stderr, "boot: DLC from %s\n", d.fileSystemRepresentation);
        return;
    }
}

// Boot prerequisites (done before UIApplicationMain): directories / environment variables / log -- the host's early load reads these
// Why a slim build found no usable game files: the verdict on Documents/romfs.img (the first of romfs_document_images), in the log and for the screen (front_ios_boot_message). NULL when the build has no romfs.id
static char g_boot_message[640];
const char *front_ios_boot_message(void) { return g_boot_message[0] ? g_boot_message : NULL; }

static bool g_hud_enabled_from_saved_choice;
bool front_ios_hud_enabled_from_saved_choice(void) { return g_hud_enabled_from_saved_choice; }

// Both NVN and Vulkan support GPUs without hardware BC texture compression via runtime ASTC 4x4 transcoding / decompression.
// Keep the Play-time interface without creating a Metal device before launcher settings apply.
const char *front_ios_device_check(void) { return NULL; }
static void romfs_identity_report(NSString *doc) {
    romfs_id want, got;
    int rc = romfs_id_check([NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"romfs.id"].fileSystemRepresentation,
                            (romfs_document_images(doc).firstObject ?: [doc stringByAppendingPathComponent:@"romfs.img"]).fileSystemRepresentation, &want, &got);
    if (rc == ROMFS_ID_OK || rc == ROMFS_ID_NONE) return;
    romfs_id_message(rc, &want, &got, NSBundle.mainBundle.bundleIdentifier.UTF8String ?: "<bundle ID>", g_boot_message, sizeof g_boot_message);
    fprintf(stderr, "[RED] boot: %s\n", g_boot_message);
}

static bool boot_switches(NSString *doc, NSString *res) {
    NSFileManager *fm = NSFileManager.defaultManager;
    // A code variant's settings and RomFS overlay travel with its embedded executable. Load them together before the launcher or the host starts.
    NSString *variant = [res stringByAppendingPathComponent:@"dm/variant"];
    NSString *variantEnv = [variant stringByAppendingPathComponent:@"env.txt"];
    NSString *variantRom = [variant stringByAppendingPathComponent:@"romfs"];
    NSString *variantText = nil;
    if ([fm fileExistsAtPath:variant]) {
        variantText = [NSString stringWithContentsOfFile:variantEnv encoding:NSUTF8StringEncoding error:nil];
        BOOL directory = NO;
        if (!variantText.length || ![fm fileExistsAtPath:variantRom isDirectory:&directory] || !directory) {
            snprintf(g_boot_message, sizeof g_boot_message, "This app's game variant is missing its settings or game data. Rebuild the app.");
            fprintf(stderr, "[RED] boot: %s\n", g_boot_message);
            return false;
        }
    }
    // Environment switch files (for on-device diagnostics: a sideloaded app cannot be given environment variables from outside): one KEY=VALUE per line, # starts a comment; Documents/env.txt takes precedence over dm/env.txt in the bundle (put there by build_ipa.sh's DM_ENV_FILE)
    NSMutableArray<NSString *> *from_file = [NSMutableArray array], *from_launch = [NSMutableArray array];
    for (char **e = environ; *e; e++) {   // set at launch (Xcode, devicectl): before the env files, and the launcher keeps them
        const char *eq = strchr(*e, '='); NSString *k = eq && !strncmp(*e, "DM_", 3) ? [[NSString alloc] initWithBytes:*e length:(NSUInteger)(eq - *e) encoding:NSUTF8StringEncoding] : nil;
        if (k) [from_launch addObject:k];
    }
#if DM_PLAYER_BUILD
    // Player-facing choices belong to the launcher, including saved choices.
    // Neither old diagnostic files nor bundled defaults may lock those rows.
    NSMutableSet<NSString *> *launcher_keys = [NSMutableSet set];
    NSData *settings_data = [NSData dataWithContentsOfFile:[res stringByAppendingPathComponent:@"dm/launcher.json"]];
    NSDictionary *settings_file = settings_data ? [NSJSONSerialization JSONObjectWithData:settings_data options:0 error:nil] : nil;
    for (NSDictionary *row in settings_file[@"settings"]) if ([row[@"env"] isKindOfClass:NSString.class]) [launcher_keys addObject:row[@"env"]];
#endif
    for (NSString *ef in @[variantEnv, [doc stringByAppendingPathComponent:@"env.txt"], [res stringByAppendingPathComponent:@"dm/env.txt"]]) {
        BOOL required = [ef isEqualToString:variantEnv];
        NSString *txt = required ? variantText : [NSString stringWithContentsOfFile:ef encoding:NSUTF8StringEncoding error:nil];
        for (NSString *raw in [txt componentsSeparatedByCharactersInSet:NSCharacterSet.newlineCharacterSet]) {
            NSString *ln = [raw stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet]; NSRange eq = [ln rangeOfString:@"="];
            if (!ln.length || [ln hasPrefix:@"#"] || eq.location == NSNotFound || !eq.location) continue;
            NSString *k = [ln substringToIndex:eq.location], *v = [ln substringFromIndex:eq.location + 1];
#if DM_PLAYER_BUILD
            if (!required && (dm_player_diagnostic_key(k.UTF8String) || [launcher_keys containsObject:k] ||
                ([launcher_keys containsObject:@"DM_METAL_HUD"] && [k isEqualToString:@"MTL_HUD_ENABLED"]))) continue;
#endif
            if (required || !getenv(k.UTF8String)) {
                setenv(k.UTF8String, v.UTF8String, required);
                [from_file addObject:k];
                fprintf(stderr, "boot: env %s=%s (%s)\n", k.UTF8String, v.UTF8String, required ? "variant/env.txt" : ef.lastPathComponent.UTF8String);
            }
        }
    }
    if (variantText) {
        const char *extra = getenv("DM_ROMFS_OVERLAY");
        if (extra && *extra) variantRom = [variantRom stringByAppendingFormat:@":%s", extra];
        setenv("DM_ROMFS_OVERLAY", variantRom.fileSystemRepresentation, 1);
        fprintf(stderr, "boot: embedded code variant's RomFS overlay is active\n");
    }
    // nx2apple-a14: DM_NVN_NOACCESS_FILL on unless an env file says otherwise (DM_NVN_NOACCESS_FILL=0 turns it off). 01007D60128A4000, 010041A00FB14000 and
    // 01009B801E770000 draw their logos, title and button pictures from COMPRESSIBLE textures in CPU_NO_ACCESS pools; each app needed it in its own Documents/env.txt
    if (!getenv("DM_NVN_NOACCESS_FILL")) { setenv("DM_NVN_NOACCESS_FILL", "1", 1); fprintf(stderr, "boot: env DM_NVN_NOACCESS_FILL=1 (apply_a14 default)\n"); }
    setenv("DM_ENV_FILE_KEYS", [from_file componentsJoinedByString:@" "].UTF8String, 1);   // the launcher keeps what an env file set (LauncherSettings.swift)
    setenv("DM_ENV_LAUNCH_KEYS", [from_launch componentsJoinedByString:@" "].UTF8String, 1);   // and what the launch environment set (docs/frontends.md, Saved choices)
    return true;
}

static NSString *program_env(NSString **msl_out);
static int boot_env(void) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *doc = NSSearchPathForDirectoriesInDomains(NSDocumentDirectory, NSUserDomainMask, YES)[0];
    NSString *res = NSBundle.mainBundle.resourcePath;
    for (NSString *d in @[@"save", @"temp"]) [fm createDirectoryAtPath:[doc stringByAppendingPathComponent:d] withIntermediateDirectories:YES attributes:nil error:nil];
    // Keep game files, scratch data and local save-backups out of device backups (Documents is backed up by default; a RomFS is many GB and APFS clones inside save-backups upload un-deduplicated). Live saves, logs and the pipeline list stay in the backup
    for (NSString *d in [@[@"romfs", @"aoc", @"temp", @"save-backups"] arrayByAddingObjectsFromArray:[romfs_document_images(doc) valueForKey:@"lastPathComponent"]]) {
        NSURL *u = [NSURL fileURLWithPath:[doc stringByAppendingPathComponent:d]]; NSError *e = nil;
        if ([fm fileExistsAtPath:u.path] && ![u setResourceValue:@YES forKey:NSURLIsExcludedFromBackupKey error:&e]) fprintf(stderr, "boot: %s could not be excluded from backup: %s\n", d.UTF8String, e.localizedDescription.UTF8String);
    }
    // Log: the host only writes to stderr; redirect it to Documents/log.txt (the previous one is kept as log.prev.txt), retrieve it from the Files app when something goes wrong
    NSString *log = [doc stringByAppendingPathComponent:@"log.txt"], *prev = [doc stringByAppendingPathComponent:@"log.prev.txt"];
    [fm removeItemAtPath:prev error:nil]; [fm moveItemAtPath:log toPath:prev error:nil];
    if (freopen(log.fileSystemRepresentation, "w", stderr)) setvbuf(stderr, NULL, _IOLBF, 0);
    // First line of the log: the fork's patches this build carries (Info.plist DMForkPatches), so a report says whether it comes from a build beyond upstream's support
    NSString *fork_patches = [NSBundle.mainBundle objectForInfoDictionaryKey:@"DMForkPatches"];
    fprintf(stderr, "fork patches: %s\n", [fork_patches isKindOfClass:NSString.class] && fork_patches.length ? fork_patches.UTF8String : "none");
#if DM_FRAMEWORK_BUILD
    // Route C: the runtime profile ships inside the game framework, and dm_profile() (hle_profile.c) reads DM_PROFILE on its
    // first call below (front_hud_env, romfs_locate, the per-game data folders). Before the env files, and forced: the game
    // this app carries is the framework's, not whatever a diagnostic file names.
    NSString *fwd = [NSBundle.mainBundle.privateFrameworksURL URLByAppendingPathComponent:@DM_FRAMEWORK_DIRECTORY].path;
    setenv("DM_PROFILE", [fwd stringByAppendingPathComponent:@"profile.tsv"].fileSystemRepresentation, 1);
    fprintf(stderr, "boot: game framework %s\n", fwd.fileSystemRepresentation);
#endif
    bool switches_ok = boot_switches(doc, res);
    dm_session_events_init(doc.fileSystemRepresentation, NULL, 1);   // before program_env so a missing variant or RomFS writes boot_failed
    if (!switches_ok) { dm_session_events_end_boot_failed(); return 0; }
    front_hud_env();   // DM_METAL_HUD from the launch environment or an env file
    // On the M4 iPad Air, setting MTL_HUD_ENABLED at Play was too late. Apply the saved choice before UIApplicationMain (GitHub issue #840).
    const char *ignore_saved = getenv("DM_SAVED_CHOICES");
    if (!getenv("DM_METAL_HUD") && !getenv("MTL_HUD_ENABLED") && (!ignore_saved || strcmp(ignore_saved, "0"))) {
        id saved = [NSUserDefaults.standardUserDefaults objectForKey:@"launcher.DM_METAL_HUD"];
        if ([saved isKindOfClass:NSString.class] && [saved isEqualToString:@"1"]) {
            setenv("DM_METAL_HUD", "1", 0);
            front_hud_env();
            unsetenv("DM_METAL_HUD");   // Play still sets the app's HUD choice
            g_hud_enabled_from_saved_choice = getenv("MTL_HUD_ENABLED") != NULL;
        }
    }
    // Game language (nn::oe::GetDesiredLanguage, hle_oe.c): the one the IPA was packed with (the NSP script's LANGUAGE / --language → DMLanguage in Info.plist), unless an env file sets DM_LANG
    // (or the launcher, which replaces this default before the game starts)
    NSString *lang = [NSBundle.mainBundle objectForInfoDictionaryKey:@"DMLanguage"];
    if (!getenv("DM_LANG") && [lang isKindOfClass:NSString.class] && lang.length) setenv("DM_LANG", lang.UTF8String, 0);
    fprintf(stderr, "boot: game language %s\n", getenv("DM_LANG") ?: "en-US");
    // No game data yet is not fatal: the launcher comes up all the same, and its Game data section
    // is where a location gets picked; dm_locate_game_data() looks again when Play is pressed.
    // A game of several programs (program_env) takes the running program's files from the app.
    NSString *msl = nil;
    NSString *dm = program_env(&msl);
    NSString *gdir = game_dir_for(dm_profile()->id);
    NSString *romfs = romfs_locate(g_prog);
    BOOL per_game = [romfs hasPrefix:gdir];   // messaging nil is NO here: no data means the shared layout
    if (!set_data_env(romfs, NO)) { if (!romfs) romfs_identity_report(doc);   // a slim build says why its romfs.img was not used
        fprintf(stderr, "boot: no game data yet (Documents/romfs.img, Documents/romfs or <App>/romfs); the launcher asks for it\n"); }
    setenv("DM_ALBUM_DIR", [doc stringByAppendingPathComponent:@"album"].fileSystemRepresentation, 0);   // local album screenshots (hle_album.c), visible in Files; created lazily on first save
    setenv("DM_SDCARD", [doc stringByAppendingPathComponent:@"sdmc"].fileSystemRepresentation, 0);   // SD card (hle_fs.c MountSdCard), visible in Files; created lazily on first mount
    setenv("DM_SYSTEM_DIR", [doc stringByAppendingPathComponent:@"system"].fileSystemRepresentation, 0);
    setenv("DM_GUEST_FILE_DIR", NSTemporaryDirectory().fileSystemRepresentation, 0);   // DM_GUEST_FILE (hle_svc.c) keeps the guest's memory in files there
#if DM_FRAMEWORK_BUILD
    // Route C: the modules, their rewriter tables and the shader map are the framework's. dlopen + dlsym + dladdr hand its
    // mach header to the loader here, after the data went to DM_ROMFS and before loading starts (the design's order).
    if (!dm_open_game_framework(fwd.fileSystemRepresentation)) return 0;
    dm = [fwd stringByAppendingPathComponent:@"dm"];
#endif
    setenv("DM_NVN_SHMAP", [dm stringByAppendingPathComponent:@"shader_map.tsv"].fileSystemRepresentation, 0);
    // Shader libraries: a game's own <gdir>/msl first (a per-game layout may carry its own), else
    // the app's shared <App>/msl (the program's <App>/msl/p<N> in a game of several programs).
    NSString *per_game_msl = [gdir stringByAppendingPathComponent:@"msl"];
    if (per_game && [fm fileExistsAtPath:per_game_msl]) msl = per_game_msl;
    setenv("DM_MSL_DIR", msl.fileSystemRepresentation, 0);
    setenv("DM_FONT_DIR", [[res stringByAppendingPathComponent:@"dm"] stringByAppendingPathComponent:@"font"].fileSystemRepresentation, 0);   // Shared-font stand-ins (standard.ttf / nintendo_ext.ttf): iOS lacks the macOS font path
    // Add-on content beside the game data: the launcher's games/<id>/aoc/ holds <index>.img (the layout hle_fs.c aoc_dir reads), because a slim IPA does not carry it. Taken before
    // Documents/aoc and <App>/aoc (aoc_locate, seedds/nxnative#486) and never over an explicit DM_AOC_DIR: aoc_locate only fills DM_AOC_DIR when this did not.
    NSString *per_game_aoc = [gdir stringByAppendingPathComponent:@"aoc"];
    BOOL aoc_isdir = NO;
    if (per_game && [fm fileExistsAtPath:per_game_aoc isDirectory:&aoc_isdir] && aoc_isdir) setenv("DM_AOC_DIR", per_game_aoc.fileSystemRepresentation, 0);
    // Cheats (dm/host/hle_cheats.c, docs/frontends.md "Cheats"): a front end copies the game's cheat files to Documents/games/<id>/cheats, next to its saves. The host never creates the folder and an explicit DM_CHEATS (an env file) wins.
    setenv("DM_CHEATS", [gdir stringByAppendingPathComponent:@"cheats"].fileSystemRepresentation, 0);
    aoc_locate();   // add-on content: Documents/aoc, else <App>/aoc; an empty Documents/aoc explicitly selects no DLC
    NSString *pso = [res stringByAppendingPathComponent:@"pso"];   // the pipeline archive made offline (build_ipa.sh, dm/gfx/tools/pso_offline.py): the shader pairs' bases, which the device then does not build
    if ([fm fileExistsAtPath:pso]) setenv("DM_PSO_BUNDLE", pso.fileSystemRepresentation, 0);
    chdir(doc.fileSystemRepresentation);
    g_argv[0] = strdup("dmhost"); g_argv[1] = strdup(dm.fileSystemRepresentation); g_argc = 2;
    dm_host_preload_start(g_argc, g_argv);   // Module tables / relocation / takeover run early in the background, in parallel with UIKit startup (and the launcher: the settings it sets are read when the game starts)
    return 1;
}

// The running program's files (an app holding the programs of one game, build_ipa.sh PROGRAMS_TSV: Super Mario 3D All-Stars' launcher and the games it starts): dm/programs.txt lists them, and each has
// its own: <App>/p<N>/romfs.img (html and jit beside it), <App>/msl/p<N>, <App>/dm/p<N> (rewriter tables, shader tables, launcher settings) and its modules in sections tagged p<N> (DM_EMBED_TAG, loader.c).
// The host's profile is the program's (DM_PROGRAM, main.c dm_game_cur). oe::ExecuteProgram records the program and its parameters in Documents/program.bin (DM_EXEC_OUT, hle_oe.c), names it on screen, schedules a
// notification that opens the app (front_ios.m front_program_handoff) and ends; this start reads the record and takes it away, so a later start, after the player quit the game, is at the launcher as on the Switch.
// Started from the record, the settings screen stays away (DM_LAUNCHER=0): the player is on the way into a game. Returns the program's dm folder (the host's modules folder), nil when its game files are missing
static NSString *program_env(NSString **msl_out) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *doc = NSSearchPathForDirectoriesInDomains(NSDocumentDirectory, NSUserDomainMask, YES)[0], *res = NSBundle.mainBundle.resourcePath;
    NSString *dmdir = [res stringByAppendingPathComponent:@"dm"], *msl = [res stringByAppendingPathComponent:@"msl"], *prog = nil;
    NSString *plist = [NSString stringWithContentsOfFile:[dmdir stringByAppendingPathComponent:@"programs.txt"] encoding:NSUTF8StringEncoding error:nil];
    if (plist) {
        NSArray *have = [plist componentsSeparatedByCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        NSString *rec = [doc stringByAppendingPathComponent:@"program.bin"]; NSData *d = [NSData dataWithContentsOfFile:rec]; int32_t n = 0;
        if (d.length >= 4) { memcpy(&n, d.bytes, 4); [fm removeItemAtPath:rec error:nil]; setenv("DM_LAUNCHER", "0", 1); }
        if (![have containsObject:[NSString stringWithFormat:@"%d", n]]) { fprintf(stderr, "[RED] boot: program %d is not in this app; program 0\n", n); n = 0; d = nil; }
        prog = [NSString stringWithFormat:@"p%d", n];
        NSString *lp = [doc stringByAppendingPathComponent:@"launch_param.bin"];
        if (d.length > 4) { [[d subdataWithRange:NSMakeRange(4, d.length - 4)] writeToFile:lp atomically:YES]; setenv("DM_LAUNCH_PARAM", lp.fileSystemRepresentation, 1); }
        else { [fm removeItemAtPath:lp error:nil]; unsetenv("DM_LAUNCH_PARAM"); }
        setenv("DM_PROGRAM", [NSString stringWithFormat:@"%d", n].UTF8String, 1);
        setenv("DM_EMBED_TAG", prog.UTF8String, 1);
        setenv("DM_EXEC_OUT", rec.fileSystemRepresentation, 0);
        dmdir = [dmdir stringByAppendingPathComponent:prog]; msl = [msl stringByAppendingPathComponent:prog];
        setenv("DM_APP_DM", dmdir.fileSystemRepresentation, 1);   // the launcher's settings (Launcher.swift)
        // Expose every bundled program's RomFS and NVN shader library in the same DM_PROGRAMS table the Mac uses (hle_fs.c cross-program MountRom, nvn_mtl.m sibling shaders)
        NSMutableString *rows = [NSMutableString stringWithString:@"# The programs of this iOS app (main.m; hle_fs.c, nvn_mtl.m)\n"];
        for (NSString *tok in have) {
            if (!tok.length) continue;
            char *end = NULL; long idx = strtol(tok.UTF8String, &end, 10);
            if (!end || *end || idx < 0 || idx > 0xfff) continue;
            NSString *pk = [NSString stringWithFormat:@"p%ld", idx];
            NSString *pdir = [res stringByAppendingPathComponent:pk];
            NSString *pimg = [pdir stringByAppendingPathComponent:@"romfs.img"];
            NSString *pfold = [pdir stringByAppendingPathComponent:@"romfs"];
            BOOL isDir = NO;
            NSString *prom = [fm fileExistsAtPath:pimg] ? pimg : ([fm fileExistsAtPath:pfold isDirectory:&isDir] && isDir ? pfold : nil);
            NSString *pmsl = [[res stringByAppendingPathComponent:@"msl"] stringByAppendingPathComponent:pk];
            NSString *pshmap = [[[res stringByAppendingPathComponent:@"dm"] stringByAppendingPathComponent:pk] stringByAppendingPathComponent:@"shader_map.tsv"];
            [rows appendFormat:@"%ld", idx];
            if (prom) [rows appendFormat:@"\tDM_ROMFS=%@", prom];
            if ([fm fileExistsAtPath:pmsl]) [rows appendFormat:@"\tDM_MSL_DIR=%@", pmsl];
            if ([fm fileExistsAtPath:pshmap]) [rows appendFormat:@"\tDM_NVN_SHMAP=%@", pshmap];
            [rows appendString:@"\n"];
        }
        NSString *ptsv = [doc stringByAppendingPathComponent:@"programs.tsv"];
        if ([rows writeToFile:ptsv atomically:YES encoding:NSUTF8StringEncoding error:nil]) setenv("DM_PROGRAMS", ptsv.fileSystemRepresentation, 0);
        fprintf(stderr, "boot: program %d of %s (%zu bytes of launch parameter)\n", n, [[plist stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet] stringByReplacingOccurrencesOfString:@"\n" withString:@" "].UTF8String, d.length > 4 ? (size_t)d.length - 4 : 0);
    }
    NSString *control = [dmdir stringByAppendingPathComponent:@"control.nacp"];   // the game's control data (build_ipa.sh program_tables; hle_fs.c control_read)
    if ([fm fileExistsAtPath:control]) setenv("DM_CONTROL_NACP", control.fileSystemRepresentation, 0);
    g_prog = prog; *msl_out = msl;   // boot_env locates the game data (romfs_locate(g_prog)), so a game with none yet still reaches the launcher (per-game data folders)
    return dmdir;
}
static int g_boot_ok;

static void *boot_thread(void *p) {
    (void)p;
    static char alt[65536]; stack_t ss = {.ss_sp = alt, .ss_size = sizeof alt}; sigaltstack(&ss, 0);   // crash printing must work on the host thread too
    int rc = dm_main(g_argc, g_argv);
    fprintf(stderr, "boot: dm_main returned %d\n", rc);
    return NULL;
}
void front_ios_boot(void) {   // Called by front_ios.m once the window and Metal view exist
    static int once; if (once++ || !g_boot_ok) return;
    void front_ios_audio_session(void); front_ios_audio_session();   // set a short I/O buffer before the game opens audio output (front_ios.m)
    pthread_attr_t a; pthread_attr_init(&a); pthread_attr_setstacksize(&a, 64u << 20);   // the Switch main thread stack is set by npdm; the host gives plenty
    pthread_t t; pthread_create(&t, &a, boot_thread, NULL); pthread_detach(t);
}
int front_ios_boot_ok(void) { return g_boot_ok; }

@interface App : UIResponder <UIApplicationDelegate>
@end
@implementation App
- (UISceneConfiguration *)application:(UIApplication *)a configurationForConnectingSceneSession:(UISceneSession *)s options:(UISceneConnectionOptions *)o {
    return [[UISceneConfiguration alloc] initWithName:[s.role isEqualToString:UIWindowSceneSessionRoleExternalDisplayNonInteractive] ? @"TV" : @"Default" sessionRole:s.role];   // a TV (front_ios.m DmTVSceneDelegate)
}
// Replaces the Info.plist orientation list: Rotation (DM_ROTATION) can turn a phone upright, auto keeps the list (front_ios.m front_ios_app_orientations)
- (UIInterfaceOrientationMask)application:(UIApplication *)a supportedInterfaceOrientationsForWindow:(UIWindow *)w { return front_ios_app_orientations(); }
- (void)applicationWillTerminate:(UIApplication *)a { (void)a; dm_session_events_end_quit(); }
@end

// Scene lifecycle: create the window + hand focus events to front_ios.m
@interface SceneDelegate : UIResponder <UIWindowSceneDelegate>
@property (strong, nonatomic) UIWindow *window;
@end
@implementation SceneDelegate
// iPadOS 27 asks the window scene's delegate for the orientations and no longer the app delegate (application:supportedInterfaceOrientationsForWindow:): without this an
// iPad Air 4 on 27.2.1 kept the launcher and the game in landscape under Rotation auto although the Info.plist lists all four for the iPad. The same list as the app delegate's
- (UIInterfaceOrientationMask)supportedInterfaceOrientationsForWindowScene:(UIWindowScene *)windowScene { (void)windowScene; return front_ios_app_orientations(); }
- (void)scene:(UIScene *)scene willConnectToSession:(UISceneSession *)session options:(UISceneConnectionOptions *)o {
    self.window = [[UIWindow alloc] initWithWindowScene:(UIWindowScene *)scene];
    self.window.rootViewController = front_ios_root();
    [self.window makeKeyAndVisible];
}
- (void)sceneWillResignActive:(UIScene *)s { front_ios_focus_event(0); }
- (void)sceneDidEnterBackground:(UIScene *)s { front_ios_focus_event(1); }
- (void)sceneWillEnterForeground:(UIScene *)s { front_ios_focus_event(2); }
- (void)sceneDidBecomeActive:(UIScene *)s { front_ios_focus_event(3); }
@end

int main(int argc, char **argv) {
    @autoreleasepool { g_boot_ok = boot_env(); }
    @autoreleasepool { return UIApplicationMain(argc, argv, nil, NSStringFromClass(App.class)); }
}
