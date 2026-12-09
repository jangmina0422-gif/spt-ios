// Localization lookup and runtime AppKit localizer for the Mac game menu bar, Cheats panel, Amiibo picker and Controller Mapping panel.
// Dual-source resolution:
//   1. DM_MAC_MENU_TEXT (JSON object of shortKey -> string passed by the NX2Apple launcher)
//   2. mac_menu_l10n.json (DM_MAC_MENU_L10N override, else Contents/Resources/mac_menu_l10n.json in the .app,
//      else dm/mac/mac_menu_l10n.json in a source checkout), selected by DM_MAC_MENU_LANG or NSLocale.preferredLanguages
//   3. English catalog entry, then the compile-time English fallback literal (never nil, empty or a raw key).
#pragma once
#import <Foundation/Foundation.h>
#include <TargetConditionals.h>
#if TARGET_OS_OSX
#import <Cocoa/Cocoa.h>
#import <objc/runtime.h>
#endif
#include <mach-o/dyld.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static inline BOOL dm_mac_menu_tag_matches(NSString *tag, NSString *code) {
    if ([tag isEqualToString:code]) return YES;
    return [tag hasPrefix:[code stringByAppendingString:@"-"]];
}

static inline NSString *dm_mac_menu_match_single_tag(NSString *raw) {
    if (!raw) return nil;
    NSString *tag = [[raw stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet].lowercaseString
                     stringByReplacingOccurrencesOfString:@"_" withString:@"-"];
    if (!tag.length) return nil;
    if (dm_mac_menu_tag_matches(tag, @"zh") || dm_mac_menu_tag_matches(tag, @"yue") || [tag isEqualToString:@"chinese"]) return @"zh";
    if (dm_mac_menu_tag_matches(tag, @"pt") || [tag isEqualToString:@"portuguese"]) return @"pt-br";
    if (dm_mac_menu_tag_matches(tag, @"ja") || [tag isEqualToString:@"japanese"]) return @"ja";
    if (dm_mac_menu_tag_matches(tag, @"ko") || [tag isEqualToString:@"korean"]) return @"ko";
    if (dm_mac_menu_tag_matches(tag, @"de") || [tag isEqualToString:@"german"] || [tag isEqualToString:@"deutsch"]) return @"de";
    if (dm_mac_menu_tag_matches(tag, @"es") || [tag isEqualToString:@"spanish"]) return @"es";
    if (dm_mac_menu_tag_matches(tag, @"fr") || [tag isEqualToString:@"french"]) return @"fr";
    if (dm_mac_menu_tag_matches(tag, @"it") || [tag isEqualToString:@"italian"]) return @"it";
    if (dm_mac_menu_tag_matches(tag, @"sv") || [tag isEqualToString:@"swedish"]) return @"sv";
    if (dm_mac_menu_tag_matches(tag, @"en") || [tag isEqualToString:@"english"]) return @"en";
    return nil;
}

static inline NSString *dm_mac_menu_match_lang(NSArray<NSString *> *preferred, const char *env_lang) {
    if (env_lang && *env_lang) {
        NSString *matched = dm_mac_menu_match_single_tag(@(env_lang));
        if (matched) return matched;
    }
    NSArray<NSString *> *list = preferred ?: NSLocale.preferredLanguages;
    for (id item in list) {
        if (![item isKindOfClass:NSString.class]) continue;
        NSString *matched = dm_mac_menu_match_single_tag((NSString *)item);
        if (matched) return matched;
    }
    return @"en";
}

static inline NSDictionary<NSString *, NSString *> *dm_mac_menu_clean_map(id raw) {
    if (![raw isKindOfClass:NSDictionary.class]) return @{};
    NSMutableDictionary<NSString *, NSString *> *out = [NSMutableDictionary dictionary];
    [(NSDictionary *)raw enumerateKeysAndObjectsUsingBlock:^(id k, id v, BOOL *stop) {
        (void)stop;
        if (![k isKindOfClass:NSString.class] || ![v isKindOfClass:NSString.class]) return;
        NSString *trimmed = [(NSString *)v stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        if (trimmed.length > 0) out[(NSString *)k] = (NSString *)v;
    }];
    return out;
}

static inline NSString *dm_mac_menu_default_json_path(void) {
    const char *override_path = getenv("DM_MAC_MENU_L10N");
    if (override_path && *override_path) return @(override_path);
    NSString *bundled = [NSBundle.mainBundle pathForResource:@"mac_menu_l10n" ofType:@"json"];
    if (bundled.length && [NSFileManager.defaultManager isReadableFileAtPath:bundled]) return bundled;
    char exe_raw[PATH_MAX], exe_real[PATH_MAX];
    uint32_t sz = sizeof exe_raw;
    if (_NSGetExecutablePath(exe_raw, &sz) == 0 && realpath(exe_raw, exe_real)) {
        NSString *dir = [@(exe_real) stringByDeletingLastPathComponent];
        NSArray<NSString *> *relatives = @[
            @"../Resources/mac_menu_l10n.json",
            @"../mac/mac_menu_l10n.json",
            @"../../../mac/mac_menu_l10n.json",
        ];
        for (NSString *rel in relatives) {
            NSString *cand = [dir stringByAppendingPathComponent:rel].stringByStandardizingPath;
            if ([NSFileManager.defaultManager isReadableFileAtPath:cand]) return cand;
        }
    }
    return nil;
}

typedef struct {
    pthread_mutex_t lock;
    int initialized;
    uint64_t generation;
    NSString *lang;
    NSDictionary<NSString *, NSString *> *env_texts;
    NSDictionary<NSString *, NSDictionary<NSString *, NSString *> *> *catalog;
} dm_mac_menu_state_t;

static inline dm_mac_menu_state_t *dm_mac_menu_state(void) {
    static dm_mac_menu_state_t st = {.lock = PTHREAD_MUTEX_INITIALIZER};
    return &st;
}

static inline void dm_mac_menu_reset_cache(void) {
    dm_mac_menu_state_t *st = dm_mac_menu_state();
    pthread_mutex_lock(&st->lock);
    st->initialized = 0;
    st->generation++;
    st->lang = nil;
    st->env_texts = nil;
    st->catalog = nil;
    pthread_mutex_unlock(&st->lock);
}

static inline void dm_mac_menu_ensure_loaded_locked(dm_mac_menu_state_t *st) {
    if (st->initialized) return;
    st->initialized = 1;
    st->lang = dm_mac_menu_match_lang(nil, getenv("DM_MAC_MENU_LANG"));

    NSDictionary<NSString *, NSString *> *env_map = @{};
    const char *raw_text = getenv("DM_MAC_MENU_TEXT");
    if (raw_text && *raw_text) {
        NSData *data = [NSData dataWithBytes:raw_text length:strlen(raw_text)];
        id obj = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        env_map = dm_mac_menu_clean_map(obj);
    }
    st->env_texts = env_map;

    NSMutableDictionary<NSString *, NSDictionary<NSString *, NSString *> *> *cat = [NSMutableDictionary dictionary];
    NSString *path = dm_mac_menu_default_json_path();
    if (path.length) {
        NSData *data = [NSData dataWithContentsOfFile:path];
        id obj = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        if ([obj isKindOfClass:NSDictionary.class]) {
            [(NSDictionary *)obj enumerateKeysAndObjectsUsingBlock:^(id code, id entries, BOOL *stop) {
                (void)stop;
                if ([code isKindOfClass:NSString.class]) {
                    cat[(NSString *)code] = dm_mac_menu_clean_map(entries);
                }
            }];
        }
    }
    st->catalog = cat;
}

static inline NSString *dm_mac_menu_active_lang(void) {
    dm_mac_menu_state_t *st = dm_mac_menu_state();
    pthread_mutex_lock(&st->lock);
    dm_mac_menu_ensure_loaded_locked(st);
    NSString *lang = st->lang ?: @"en";
    pthread_mutex_unlock(&st->lock);
    return lang;
}

static inline uint64_t dm_mac_menu_generation(void) {
    dm_mac_menu_state_t *st = dm_mac_menu_state();
    pthread_mutex_lock(&st->lock);
    dm_mac_menu_ensure_loaded_locked(st);
    uint64_t gen = st->generation;
    pthread_mutex_unlock(&st->lock);
    return gen;
}

static inline NSString *dm_mac_menu_str(const char *key, NSString *fallback) {
    NSString *safe_fb = fallback ?: @"";
    if (!key || !*key) return safe_fb;
    NSString *ns_key = @(key);
    dm_mac_menu_state_t *st = dm_mac_menu_state();
    pthread_mutex_lock(&st->lock);
    dm_mac_menu_ensure_loaded_locked(st);
    NSString *val = st->env_texts[ns_key];
    if (!val.length && st->lang.length) val = st->catalog[st->lang][ns_key];
    if (!val.length) val = st->catalog[@"en"][ns_key];
    pthread_mutex_unlock(&st->lock);
    return val.length ? val : safe_fb;
}

// Validate that `tmpl` only uses Objective-C/printf specifiers matching `expected` (e.g. "@", "@@", "d@", "@dd", "@ddd")
// so a malformed environment override can never crash `[NSString stringWithFormat:]`.
static inline int dm_mac_menu_valid_fmt(NSString *tmpl, const char *expected) {
    if (!tmpl || !expected) return 0;
    const char *s = tmpl.UTF8String;
    if (!s) return 0;
    size_t want_n = strlen(expected);
    if (want_n > 9) return 0;
    char seen[10] = {0};
    size_t next_idx = 1;
    int saw_pos = 0, saw_seq = 0;
    for (const char *p = s; *p; p++) {
        if (*p != '%') continue;
        p++;
        if (*p == '%') continue;
        if (!*p) return 0;
        size_t pos = 0;
        if (*p >= '1' && *p <= '9' && p[1] == '$') {
            saw_pos = 1;
            pos = (size_t)(*p - '0');
            p += 2;
        } else {
            saw_seq = 1;
            pos = next_idx++;
        }
        if (saw_pos && saw_seq) return 0;
        if (pos < 1 || pos > want_n) return 0;
        char spec = *p;
        if (spec != '@' && spec != 'd') return 0;
        if (seen[pos] && seen[pos] != spec) return 0;
        seen[pos] = spec;
    }
    for (size_t i = 1; i <= want_n; i++) {
        if (seen[i] != expected[i - 1]) return 0;
    }
    return 1;
}

static inline NSString *dm_mac_menu_safe_tmpl(const char *key, NSString *fallback, const char *expected_specs) {
    NSString *cand = dm_mac_menu_str(key, fallback);
    if (dm_mac_menu_valid_fmt(cand, expected_specs)) return cand;
    return fallback ?: @"";
}

static inline NSString *dm_mac_menu_fmt1(const char *key, NSString *fallback, NSString *a1) {
    NSString *tmpl = dm_mac_menu_safe_tmpl(key, fallback, "@");
    return [NSString stringWithFormat:tmpl, a1 ?: @""];
}

static inline NSString *dm_mac_menu_fmt2(const char *key, NSString *fallback, NSString *a1, NSString *a2) {
    NSString *tmpl = dm_mac_menu_safe_tmpl(key, fallback, "@@");
    return [NSString stringWithFormat:tmpl, a1 ?: @"", a2 ?: @""];
}

static inline NSString *dm_mac_menu_fmt_d_obj(const char *key, NSString *fallback, int d1, NSString *a2) {
    NSString *tmpl = dm_mac_menu_safe_tmpl(key, fallback, "d@");
    return [NSString stringWithFormat:tmpl, d1, a2 ?: @""];
}

static inline NSString *dm_mac_menu_fmt_obj_dd(const char *key, NSString *fallback, NSString *a1, int d2, int d3) {
    NSString *tmpl = dm_mac_menu_safe_tmpl(key, fallback, "@dd");
    return [NSString stringWithFormat:tmpl, a1 ?: @"", d2, d3];
}

static inline NSString *dm_mac_menu_fmt_obj_ddd(const char *key, NSString *fallback, NSString *a1, int d2, int d3, int d4) {
    NSString *tmpl = dm_mac_menu_safe_tmpl(key, fallback, "@ddd");
    return [NSString stringWithFormat:tmpl, a1 ?: @"", d2, d3, d4];
}

// ---------- Runtime localization walker (Mac menus, panels, alerts and Home Quit overlay) ----------

enum {
    DM_MAC_L10N_CTX_MENU = 0,
    DM_MAC_L10N_CTX_HDR_MENU = 1,
    DM_MAC_L10N_CTX_VIEW = 2,
    DM_MAC_L10N_CTX_POPUP = 3,
    DM_MAC_L10N_CTX_WINDOW = 4,
    DM_MAC_L10N_CTX_ALERT = 5,
    DM_MAC_L10N_CTX_FOUND_ITEM = 6,
    DM_MAC_L10N_CTX_QUIT_ITEM = 7,
    DM_MAC_L10N_CTX_REMOVE_AMIIBO = 8,
    DM_MAC_L10N_CTX_CHEAT_ROW = 9,
    DM_MAC_L10N_CTX_CHEAT_SYS_ROW = 10,
};

static inline NSString *dm_mac_l10n_translate_build(NSString *raw) {
    if (!raw.length) return raw;
    if ([raw hasPrefix:@"build "] && raw.length > 6) {
        NSString *bid = [raw substringFromIndex:6];
        return dm_mac_menu_fmt1("cheats.buildOnly", @"build %@", bid);
    }
    NSRange r = [raw rangeOfString:@" (build "];
    if (r.location != NSNotFound && [raw hasSuffix:@")"]) {
        NSString *ver = [raw substringToIndex:r.location];
        NSUInteger bidStart = NSMaxRange(r);
        if (bidStart < raw.length - 1) {
            NSString *bid = [raw substringWithRange:NSMakeRange(bidStart, raw.length - 1 - bidStart)];
            return dm_mac_menu_fmt2("cheats.buildWithVersion", @"%@ (build %@)", ver, bid);
        }
    }
    return raw;
}

static inline NSString *dm_mac_l10n_translate_cheat_title(NSString *raw) {
    if (!raw.length) return raw;
    BOOL hasOnce = NO;
    NSString *base = raw;
    if ([base hasSuffix:@" (apply once)"]) {
        hasOnce = YES;
        base = [base substringToIndex:base.length - 13];
    }
    BOOL changed = hasOnce;
    if ([base hasSuffix:@" \u2014 master code (always on)"]) {
        NSString *prefix = [base substringToIndex:base.length - 26];
        base = [NSString stringWithFormat:@"%@ %@", prefix, dm_mac_menu_str("cheats.masterSuffix", @"(master code, always on)")];
        changed = YES;
    } else if ([base hasSuffix:@" (nxnative only)"]) {
        NSString *prefix = [base substringToIndex:base.length - 16];
        base = [NSString stringWithFormat:@"%@ %@", prefix, dm_mac_menu_str("cheats.hostSuffix", @"(nxnative only)")];
        changed = YES;
    }
    if (!changed) return raw;
    if (hasOnce) {
        return [NSString stringWithFormat:@"%@ %@", base, dm_mac_menu_str("cheats.onceSuffix", @"(apply once)")];
    }
    return base;
}

static inline const char *dm_mac_l10n_exact_key(NSString *text, int ctx) {
    if (!text.length) return NULL;
    // Context-sensitive keys first (for identical English labels that have distinct keys or translations)
    if ([text isEqualToString:@"Off"]) {
        return ctx == DM_MAC_L10N_CTX_HDR_MENU ? "window.hdrOff" : "controllers.padOff";
    }
    if ([text isEqualToString:@"Cheats"]) {
        return ctx == DM_MAC_L10N_CTX_WINDOW ? "cheats.panelTitle" : "cheats.menu";
    }
    if (ctx == DM_MAC_L10N_CTX_POPUP) {
        if ([text isEqualToString:@"Left stick press"]) return "controllers.dst.ls";
        if ([text isEqualToString:@"Right stick press"]) return "controllers.dst.rs";
        if ([text isEqualToString:@"D-pad left"]) return "controllers.dst.dleft";
        if ([text isEqualToString:@"D-pad up"]) return "controllers.dst.dup";
        if ([text isEqualToString:@"D-pad right"]) return "controllers.dst.dright";
        if ([text isEqualToString:@"D-pad down"]) return "controllers.dst.ddown";
    }
    static NSDictionary<NSString *, NSString *> *table;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        table = @{
            // Window & Controls menus
            @"Window": @"window.menu",
            @"Enter Full Screen": @"window.enterFullScreen",
            @"HDR": @"window.hdr",
            @"BT.2446": @"window.hdrBt2446",
            @"Game's HDR": @"window.hdrGame",
            @"Next HDR Mode": @"window.nextHdrMode",
            @"Take Screenshot": @"window.takeScreenshot",
            @"Show Screenshots": @"window.showScreenshots",
            @"Pause When Unfocused": @"window.pauseWhenUnfocused",
            @"Controls": @"controls.menu",
            @"Right Stick Motion": @"controls.rightStickMotion",
            @"Reassign Players": @"controls.reassignPlayers",
            // Amiibo menu
            @"Amiibo": @"amiibo.menu",
            @"Scan Amiibo\u2026": @"amiibo.scan",
            @"Load Amiibo (.bin)\u2026": @"amiibo.scan",
            @"No amiibo on the reader": @"amiibo.noneOnReader",
            @"OK": @"amiibo.ok",
            // Cheats menu & panel
            @"Show Cheats Window": @"cheats.showWindow",
            @"Cheats On": @"cheats.masterOn",
            @"Restore Saved Cheats (safe mode)": @"cheats.restoreSafeMenu",
            @"Reload cheats": @"cheats.reloadMenu",
            @"Reload Cheats": @"cheats.reloadMenu",
            @"Open cheats folder": @"cheats.openFolderMenu",
            @"Open Cheats Folder": @"cheats.openFolderMenu",
            @"Last run ended unexpectedly with cheats on: all are off.": @"cheats.safeBanner",
            @"Last run ended unexpectedly with cheats on, so all are off.": @"cheats.safeBanner",
            @"Restore": @"cheats.restoreButton",
            @"Select All": @"cheats.selectAll",
            @"Deselect All": @"cheats.deselectAll",
            @"Search": @"cheats.search",
            @"Open Folder": @"cheats.openFolderButton",
            @"Reload": @"cheats.reloadButton",
            @"Find Cheats\u2026": @"cheats.findCheats",
            @"Report": @"cheats.reportButton",
            @"Looking\u2026": @"cheats.looking",
            @"No cheat files of this game in Ryujinx, the yuzu family or an SD card": @"cheats.noneFound",
            @"Cancel": @"cheats.cancel",
            @"Use for This Build": @"cheats.useForBuild",
            @"Replace": @"cheats.replaceButton",
            @"Apply": @"cheats.applyButton",
            @"Details": @"cheats.detailsLabel",
            @"Show what it writes now, and its note": @"cheats.detailsTip",
            @"Show what it writes now and its note": @"cheats.detailsTip",
            @"Copy Command": @"cheats.copyCommand",
            @"Cheats are off: no cheats folder (DM_CHEATS or DM_ROOT is not set)": @"cheats.noFolderHeader",
            // Controllers menu & panel
            @"Controllers": @"controllers.menu",
            @"Button Mapping\u2026": @"controllers.buttonMapping",
            @"Controller Mapping": @"controllers.panelTitle",
            @"Import previous mapping for this model": @"controllers.importLegacy",
            @"D-pad": @"controllers.padDpad",
            @"Left stick": @"controllers.padLeftStick",
            @"Right stick": @"controllers.padRightStick",
            @"Switch touchscreen": @"controllers.padTouch",
            @"Left trackpad": @"controllers.leftTrackpad",
            @"Right trackpad": @"controllers.rightTrackpad",
            @"Motion controls": @"controllers.motionControls",
            @"Recenter gyro": @"controllers.recenterGyro",
            @"Unassigned": @"controllers.dst.unassigned",
            @"Shake": @"controllers.dst.shake",
            @"Nintendo Positions": @"controllers.presetNintendo",
            @"Xbox Labels": @"controllers.presetXbox",
            @"Connect a controller and press a button to configure it": @"controllers.connectPrompt",
            @"Standard buttons are fixed by the launch environment or env.txt for this run. Extra inputs remain configurable for this model.": @"controllers.noteFixed",
            @"Standard button choices apply to every controller for this game and are shared with launchers. Extra inputs, trackpads and motion are saved per model.": @"controllers.noteSaved",
            @"Saved choices are disabled. Changes apply only to this session. Standard buttons apply to every controller; extra inputs apply to this model.": @"controllers.noteSession",
            @"Saved choices are disabled. Changes apply only to this session. Standard buttons apply to every controller, and extra inputs apply to this model.": @"controllers.noteSession",
            @"Controller mapping could not be saved": @"controllers.saveFailedTitle",
            @"The mapping works for this session. Check the app log and available disk space.": @"controllers.saveFailedInfo",
            // Controller source labels
            @"East (right face)": @"controllers.src.east",
            @"South (bottom face)": @"controllers.src.south",
            @"North (top face)": @"controllers.src.north",
            @"West (left face)": @"controllers.src.west",
            @"Left stick press": @"controllers.src.ls",
            @"Right stick press": @"controllers.src.rs",
            @"Left shoulder": @"controllers.src.l",
            @"Right shoulder": @"controllers.src.r",
            @"Left trigger": @"controllers.src.zl",
            @"Right trigger": @"controllers.src.zr",
            @"Menu / Start": @"controllers.src.start",
            @"View / Select": @"controllers.src.select",
            @"D-pad left": @"controllers.src.dleft",
            @"D-pad up": @"controllers.src.dup",
            @"D-pad right": @"controllers.src.dright",
            @"D-pad down": @"controllers.src.ddown",
            @"L4 / Paddle 1": @"controllers.src.l4",
            @"R4 / Paddle 2": @"controllers.src.r4",
            @"L5 / Paddle 3": @"controllers.src.l5",
            @"R5 / Paddle 4": @"controllers.src.r5",
            @"Left pad click": @"controllers.src.lpad",
            @"Right pad click": @"controllers.src.rpad",
            @"Guide / Home": @"controllers.src.home",
            @"Quick Access / Share": @"controllers.src.share",
        };
    });
    NSString *key = table[text];
    return key ? key.UTF8String : NULL;
}

static inline NSString *dm_mac_l10n_translate_cheat_sys_row(NSString *text) {
    if (!text.length) return text;
    {
        NSString *pfx = @"Left out of this build: ";
        if ([text hasPrefix:pfx]) {
            NSString *rest = [text substringFromIndex:pfx.length];
            NSRange sep = [rest rangeOfString:@" \u2014 "];
            if (sep.location != NSNotFound) {
                return dm_mac_menu_fmt2("cheats.skippedRow", @"Left out of this build: %@ (%@)",
                                        [rest substringToIndex:sep.location], [rest substringFromIndex:NSMaxRange(sep)]);
            }
        }
    }
    {
        NSString *pfx = @"Cheats for ";
        NSString *sfxRow = @": another version of the game, its addresses do not fit this one";
        if ([text hasPrefix:pfx] && [text hasSuffix:sfxRow] && text.length > pfx.length + sfxRow.length) {
            NSString *rawBuild = [text substringWithRange:NSMakeRange(pfx.length, text.length - pfx.length - sfxRow.length)];
            return dm_mac_menu_fmt1("cheats.otherBuildRow", @"Cheats for %@: another version of the game, its addresses do not fit this one", dm_mac_l10n_translate_build(rawBuild));
        }
    }
    {
        NSString *sfx = @": anchored cheats, not compiled for this build yet";
        if ([text hasSuffix:sfx] && text.length > sfx.length) {
            NSString *src = [text substringToIndex:text.length - sfx.length];
            return dm_mac_menu_fmt1("cheats.anchoredRow", @"%@: anchored cheats, not compiled for this build yet", src);
        }
    }
    return text;
}

static inline NSString *dm_mac_l10n_translate_text(NSString *text, int ctx) {
    if (!text.length) return text;
    if (ctx == DM_MAC_L10N_CTX_CHEAT_ROW) {
        return dm_mac_l10n_translate_cheat_title(text);
    }
    if (ctx == DM_MAC_L10N_CTX_CHEAT_SYS_ROW) {
        return dm_mac_l10n_translate_cheat_sys_row(text);
    }
    if (ctx == DM_MAC_L10N_CTX_QUIT_ITEM && [text hasPrefix:@"Quit "] && text.length > 5) {
        return dm_mac_menu_fmt1("app.quit", @"Quit %@", [text substringFromIndex:5]);
    }
    if (ctx == DM_MAC_L10N_CTX_REMOVE_AMIIBO && [text hasPrefix:@"Remove "] && text.length > 7) {
        return dm_mac_menu_fmt1("amiibo.remove", @"Remove %@", [text substringFromIndex:7]);
    }
    if (ctx == DM_MAC_L10N_CTX_FOUND_ITEM) {
        NSRange sep = [text rangeOfString:@" \u2014 "];
        if (sep.location != NSNotFound) {
            NSString *file = [text substringToIndex:sep.location];
            NSString *parent = [text substringFromIndex:NSMaxRange(sep)];
            return dm_mac_menu_fmt2("cheats.foundItem", @"%@ (%@)", file, parent);
        }
    }
    const char *exact = dm_mac_l10n_exact_key(text, ctx);
    if (exact) return dm_mac_menu_str(exact, text);

    // Context-scoped dynamic patterns
    if (ctx == DM_MAC_L10N_CTX_POPUP && [text hasPrefix:@"Player "] && text.length > 9) {
        const char *u = text.UTF8String;
        int num = 0, used = 0;
        if (u && sscanf(u, "Player %d: %n", &num, &used) == 1 && used > 0) {
            return dm_mac_menu_fmt_d_obj("controllers.playerDevice", @"Player %d: %@", num, @(u + used));
        }
    }
    if ([text hasPrefix:@"\u2014 "] && [text hasSuffix:@" \u2014"] && text.length > 4) {
        NSString *sec = [text substringWithRange:NSMakeRange(2, text.length - 4)];
        return dm_mac_menu_fmt1("cheats.sectionFormat", @"[%@]", sec);
    }
    {
        NSString *pfx = @"Cheats for ";
        NSString *sfxMenu = @" (another version of the game)";
        if ([text hasPrefix:pfx] && [text hasSuffix:sfxMenu] && text.length > pfx.length + sfxMenu.length) {
            NSString *rawBuild = [text substringWithRange:NSMakeRange(pfx.length, text.length - pfx.length - sfxMenu.length)];
            return dm_mac_menu_fmt1("cheats.otherBuildMenu", @"Cheats for %@ (another version of the game)", dm_mac_l10n_translate_build(rawBuild));
        }
    }
    {
        NSString *sysRow = dm_mac_l10n_translate_cheat_sys_row(text);
        if (![sysRow isEqualToString:text]) return sysRow;
    }
    {
        NSString *pfx = @"No cheats for ";
        if ([text hasPrefix:pfx] && text.length > pfx.length) {
            NSString *rawBuild = [text substringFromIndex:pfx.length];
            return dm_mac_menu_fmt1("cheats.noneForBuild", @"No cheats for %@", dm_mac_l10n_translate_build(rawBuild));
        }
    }
    {
        NSString *pfx = @"Copied (run it in the nxnative folder): ";
        if ([text hasPrefix:pfx]) {
            return dm_mac_menu_fmt1("cheats.copiedCommand", @"Copied (run it in the nxnative folder): %@", [text substringFromIndex:pfx.length]);
        }
    }
    {
        NSString *pfx = @"Is \u201C", *sfx = @"\u201D for this version of the game?";
        if ([text hasPrefix:pfx] && [text hasSuffix:sfx] && text.length > pfx.length + sfx.length) {
            NSString *name = [text substringWithRange:NSMakeRange(pfx.length, text.length - pfx.length - sfx.length)];
            return dm_mac_menu_fmt1("cheats.askBuildTitle", @"Is \u201C%@\u201D for this version of the game?", name);
        }
    }
    {
        NSString *pfx = @"Its name does not say which build it is for. It will be used as the cheats of ";
        if ([text hasPrefix:pfx] && [text hasSuffix:@"."] && text.length > pfx.length + 1) {
            NSString *rawBuild = [text substringWithRange:NSMakeRange(pfx.length, text.length - pfx.length - 1)];
            return dm_mac_menu_fmt1("cheats.askBuildInfo", @"Its name does not say which build it is for. It will be used as the cheats of %@.",
                                    dm_mac_l10n_translate_build(rawBuild));
        }
    }
    {
        NSString *pfx = @"Replace ";
        if ([text hasPrefix:pfx] && [text hasSuffix:@"?"] && text.length > pfx.length + 1) {
            NSString *dest = [text substringWithRange:NSMakeRange(pfx.length, text.length - pfx.length - 1)];
            return dm_mac_menu_fmt1("cheats.replaceTitle", @"Replace %@?", dest);
        }
    }
    {
        NSString *pfx = @"The current one is kept as ", *midTok = @".bak (an older ", *sfx = @".bak is replaced).";
        if ([text hasPrefix:pfx] && [text hasSuffix:sfx]) {
            NSRange mid = [text rangeOfString:midTok];
            if (mid.location != NSNotFound && mid.location > pfx.length) {
                NSString *d1 = [text substringWithRange:NSMakeRange(pfx.length, mid.location - pfx.length)];
                NSUInteger d2Start = NSMaxRange(mid);
                NSUInteger d2End = text.length - sfx.length;
                if (d2End >= d2Start) {
                    NSString *d2 = [text substringWithRange:NSMakeRange(d2Start, d2End - d2Start)];
                    return dm_mac_menu_fmt2("cheats.replaceInfo", @"The current one is kept as %@.bak (an older %@.bak is replaced).", d1, d2);
                }
            }
        }
    }
    if ([text hasPrefix:@"Value ("] && [text hasSuffix:@")"]) {
        NSString *inner = [text substringWithRange:NSMakeRange(7, text.length - 8)];
        NSRange comma = [inner rangeOfString:@", "];
        if (comma.location != NSNotFound) {
            return dm_mac_menu_fmt2("cheats.valueTip", @"Value (%@, %@)",
                                    [inner substringToIndex:comma.location], [inner substringFromIndex:NSMaxRange(comma)]);
        }
    }
    NSRange cheatsMid = [text rangeOfString:@" cheats, "];
    if (cheatsMid.location != NSNotFound) {
        NSRange colon = [text rangeOfString:@": " options:NSBackwardsSearch range:NSMakeRange(0, cheatsMid.location)];
        if (colon.location != NSNotFound) {
            NSString *rawBuild = [text substringToIndex:colon.location];
            NSString *tail = [text substringFromIndex:NSMaxRange(colon)];
            const char *tu = tail.UTF8String;
            int n = 0, on = 0, masters = 0, used = 0;
            if (tu && sscanf(tu, "%d cheats, %d on, %d master%n", &n, &on, &masters, &used) == 3 && tu[used] == '\0') {
                return dm_mac_menu_fmt_obj_ddd("cheats.headerCountsMaster", @"%@: %d cheats, %d on, %d master",
                                               dm_mac_l10n_translate_build(rawBuild), n, on, masters);
            }
            if (tu && sscanf(tu, "%d cheats, %d on%n", &n, &on, &used) == 2 && tu[used] == '\0') {
                return dm_mac_menu_fmt_obj_dd("cheats.headerCounts", @"%@: %d cheats, %d on",
                                              dm_mac_l10n_translate_build(rawBuild), n, on);
            }
        }
    }
    return text;
}

static inline NSString *dm_mac_l10n_translate_cheat_tooltip(NSString *tip) {
    if (!tip.length) return tip;
    NSArray<NSString *> *lines = [tip componentsSeparatedByString:@"\n"];
    NSMutableArray<NSString *> *out = [NSMutableArray arrayWithCapacity:lines.count];
    for (NSUInteger i = 0; i < lines.count; i++) {
        NSString *ln = lines[i];
        if (i == 0) {
            [out addObject:dm_mac_l10n_translate_cheat_title(ln)];
        } else if ([ln isEqualToString:@"Run by nxnative itself: it keeps the highest value seen since it was turned on; other engines see an empty entry."] ||
                   [ln isEqualToString:@"Run by nxnative itself: keeps the highest value seen since it was turned on."]) {
            [out addObject:dm_mac_menu_str("cheats.tipHost", @"Run by nxnative itself: keeps the highest value seen since it was turned on.")];
        } else if ([ln isEqualToString:@"Applied once: it writes one pass, then turns itself off."]) {
            [out addObject:dm_mac_menu_str("cheats.tipOnce", @"Applied once: it writes one pass, then turns itself off.")];
        } else if ([ln isEqualToString:@"Switching it off puts the game's original code back."]) {
            [out addObject:dm_mac_menu_str("cheats.tipPair", @"Switching it off puts the game's original code back.")];
        } else if ([ln isEqualToString:@"Resolved weakly for this build: check its effect."]) {
            [out addObject:dm_mac_menu_str("cheats.tipWeak", @"Resolved weakly for this build: check its effect.")];
        } else {
            [out addObject:ln];
        }
    }
    return [out componentsJoinedByString:@"\n"];
}

static inline NSString *dm_mac_l10n_translate_control_tooltip(NSString *tip) {
    if (!tip.length) return tip;
    if ([tip isEqualToString:@"Show what it writes now, and its note"] ||
        [tip isEqualToString:@"Show what it writes now and its note"]) {
        return dm_mac_menu_str("cheats.detailsTip", @"Show what it writes now and its note");
    }
    if ([tip hasPrefix:@"Value ("] && [tip hasSuffix:@")"]) {
        NSString *inner = [tip substringWithRange:NSMakeRange(7, tip.length - 8)];
        NSRange comma = [inner rangeOfString:@", "];
        if (comma.location != NSNotFound) {
            return dm_mac_menu_fmt2("cheats.valueTip", @"Value (%@, %@)",
                                    [inner substringToIndex:comma.location], [inner substringFromIndex:NSMaxRange(comma)]);
        }
    }
    return tip;
}

static inline void dm_mac_l10n_apply_hq_texts(const char *env_text, char out[8][256], const char *game_name) {
    NSString *game = game_name ? @(game_name) : @"";
    NSString *defs[7] = {
        dm_mac_menu_str("homeQuit.hold", @"Keep holding to quit"),
        dm_mac_menu_fmt1("homeQuit.title", @"Quit %@?", game),
        dm_mac_menu_str("homeQuit.note", @"Unsaved progress will be lost."),
        dm_mac_menu_str("homeQuit.quit", @"Quit"),
        dm_mac_menu_str("homeQuit.cancel", @"Cancel"),
        dm_mac_menu_str("homeQuit.resume", @"Resume"),
        dm_mac_menu_str("homeQuit.backToConsole", @"Back to console mode"),
    };
    const char *p = env_text;
    for (int i = 0; i < 7; i++) {
        int has_env = 0;
        if (p) {
            const char *nl = strchr(p, '\n');
            size_t len = nl ? (size_t)(nl - p) : strlen(p);
            if (len > 0 && p[len - 1] == '\r') len--;
            has_env = len > 0;
            p = nl ? nl + 1 : NULL;
        }
        if (!has_env) {
            const char *u = defs[i].UTF8String;
            if (u) snprintf(out[i], 256, "%s", u);
        }
    }
}

#if TARGET_OS_OSX
// Process-wide unique associated-object slot keys shared across translation units (e.g. controllers_mac.m and front_mac.m).
static inline const void *dm_mac_l10n_slot_menu_title(void) { return (const void *)sel_registerName("_dmMacL10nMenuTitle"); }
static inline const void *dm_mac_l10n_slot_item_title(void) { return (const void *)sel_registerName("_dmMacL10nItemTitle"); }
static inline const void *dm_mac_l10n_slot_item_tip(void) { return (const void *)sel_registerName("_dmMacL10nItemTip"); }
static inline const void *dm_mac_l10n_slot_hdr_tag(void) { return (const void *)sel_registerName("_dmMacL10nHdrTag"); }
static inline const void *dm_mac_l10n_slot_view_val(void) { return (const void *)sel_registerName("_dmMacL10nViewVal"); }
static inline const void *dm_mac_l10n_slot_view_ph(void) { return (const void *)sel_registerName("_dmMacL10nViewPh"); }
static inline const void *dm_mac_l10n_slot_view_tip(void) { return (const void *)sel_registerName("_dmMacL10nViewTip"); }
static inline const void *dm_mac_l10n_slot_view_acc(void) { return (const void *)sel_registerName("_dmMacL10nViewAcc"); }
static inline const void *dm_mac_l10n_slot_win_title(void) { return (const void *)sel_registerName("_dmMacL10nWinTitle"); }

static inline BOOL dm_mac_l10n_already_applied(id obj, const void *slot, NSString *cur) {
    if (!obj || !cur) return NO;
    NSArray *stamp = objc_getAssociatedObject(obj, slot);
    if (![stamp isKindOfClass:NSArray.class] || stamp.count != 2) return NO;
    NSNumber *gen = stamp[0];
    NSString *prev = stamp[1];
    return gen.unsignedLongLongValue == dm_mac_menu_generation() && [prev isEqualToString:cur];
}

static inline void dm_mac_l10n_mark_applied(id obj, const void *slot, NSString *val) {
    if (!obj || !val) return;
    objc_setAssociatedObject(obj, slot, @[@(dm_mac_menu_generation()), [val copy]], OBJC_ASSOCIATION_RETAIN_NONATOMIC);
}

static inline void dm_mac_l10n_apply_menu_ctx(NSMenu *menu, int ctx) {
    if (!menu) return;
    const void *menuSlot = dm_mac_l10n_slot_menu_title();
    const void *itemSlot = dm_mac_l10n_slot_item_title();
    const void *tipSlot = dm_mac_l10n_slot_item_tip();
    const void *hdrSlot = dm_mac_l10n_slot_hdr_tag();
    BOOL isHdr = ctx == DM_MAC_L10N_CTX_HDR_MENU ||
                 [menu.title isEqualToString:@"HDR"] ||
                 objc_getAssociatedObject(menu, hdrSlot) != nil;
    if (isHdr) {
        objc_setAssociatedObject(menu, hdrSlot, @YES, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    }
    if (menu.title.length && !dm_mac_l10n_already_applied(menu, menuSlot, menu.title)) {
        NSString *t = dm_mac_l10n_translate_text(menu.title, DM_MAC_L10N_CTX_MENU);
        if (![t isEqualToString:menu.title]) menu.title = t;
        dm_mac_l10n_mark_applied(menu, menuSlot, menu.title);
    }
    SEL terminateSel = sel_registerName("terminate:");
    SEL importFoundSel = sel_registerName("importFound:");
    SEL removeAmiiboSel = sel_registerName("removeAmiibo:");
    SEL toggleCheatSel = sel_registerName("toggleCheat:");
    int itemCtx = isHdr ? DM_MAC_L10N_CTX_HDR_MENU : ctx;
    for (NSMenuItem *it in menu.itemArray) {
        if (it.isSeparatorItem) continue;
        BOOL isCheatRow = (it.action == toggleCheatSel || it.toolTip.length > 0);
        if (it.title.length && !dm_mac_l10n_already_applied(it, itemSlot, it.title)) {
            int rowCtx = itemCtx;
            if (it.action == terminateSel) rowCtx = DM_MAC_L10N_CTX_QUIT_ITEM;
            else if (it.action == removeAmiiboSel) rowCtx = DM_MAC_L10N_CTX_REMOVE_AMIIBO;
            else if (it.action == importFoundSel) rowCtx = DM_MAC_L10N_CTX_FOUND_ITEM;
            else if (isCheatRow) rowCtx = DM_MAC_L10N_CTX_CHEAT_ROW;
            NSString *t = dm_mac_l10n_translate_text(it.title, rowCtx);
            if (![t isEqualToString:it.title]) it.title = t;
            dm_mac_l10n_mark_applied(it, itemSlot, it.title);
        }
        if (it.toolTip.length && !dm_mac_l10n_already_applied(it, tipSlot, it.toolTip)) {
            NSString *tt = dm_mac_l10n_translate_cheat_tooltip(it.toolTip);
            if (![tt isEqualToString:it.toolTip]) it.toolTip = tt;
            dm_mac_l10n_mark_applied(it, tipSlot, it.toolTip);
        }
        if (it.hasSubmenu) {
            dm_mac_l10n_apply_menu_ctx(it.submenu, isHdr ? DM_MAC_L10N_CTX_HDR_MENU : DM_MAC_L10N_CTX_MENU);
        }
    }
}

static inline void dm_mac_l10n_apply(NSMenu *menu) {
    dm_mac_l10n_apply_menu_ctx(menu, DM_MAC_L10N_CTX_MENU);
}

static inline void dm_mac_l10n_apply_view_mode(NSView *view, BOOL cheats_rows_only) {
    if (!view) return;
    const void *valSlot = dm_mac_l10n_slot_view_val();
    const void *phSlot = dm_mac_l10n_slot_view_ph();
    const void *tipSlot = dm_mac_l10n_slot_view_tip();
    const void *accSlot = dm_mac_l10n_slot_view_acc();
    SEL cheatClickedSel = sel_registerName("cheatClicked:");
    SEL copyCompileSel = sel_registerName("copyCompile:");
    SEL infoClickedSel = sel_registerName("infoClicked:");
    BOOL viewTipIsCheat = NO;
    if ([view isKindOfClass:NSPopUpButton.class]) {
        NSPopUpButton *popup = (NSPopUpButton *)view;
        dm_mac_l10n_apply_menu_ctx(popup.menu, DM_MAC_L10N_CTX_POPUP);
        [popup synchronizeTitleAndSelectedItem];
    } else if ([view isKindOfClass:NSButton.class]) {
        NSButton *b = (NSButton *)view;
        BOOL isCheatAction = (b.action == cheatClickedSel && b.toolTip.length > 0);
        BOOL isCheatCheckbox = (isCheatAction && !b.bordered);
        if (isCheatAction) viewTipIsCheat = YES;
        if (b.title.length && !dm_mac_l10n_already_applied(b, valSlot, b.title)) {
            NSString *t = b.title;
            if (isCheatCheckbox) {
                t = dm_mac_l10n_translate_cheat_title(b.title);
            } else if (!cheats_rows_only ||
                       (b.action == cheatClickedSel && b.bordered && [b.title isEqualToString:@"Apply"]) ||
                       (b.action == copyCompileSel && [b.title isEqualToString:@"Copy Command"])) {
                t = dm_mac_l10n_translate_text(b.title, DM_MAC_L10N_CTX_VIEW);
            }
            if (![t isEqualToString:b.title]) b.title = t;
            dm_mac_l10n_mark_applied(b, valSlot, b.title);
        }
        if (b.image && b.image.accessibilityDescription.length &&
            (!cheats_rows_only || b.action == infoClickedSel) &&
            !dm_mac_l10n_already_applied(b, accSlot, b.image.accessibilityDescription)) {
            NSString *ad = dm_mac_l10n_translate_text(b.image.accessibilityDescription, DM_MAC_L10N_CTX_VIEW);
            if (![ad isEqualToString:b.image.accessibilityDescription]) b.image.accessibilityDescription = ad;
            dm_mac_l10n_mark_applied(b, accSlot, b.image.accessibilityDescription);
        }
    } else if ([view isKindOfClass:NSTextField.class]) {
        NSTextField *tf = (NSTextField *)view;
        BOOL isOnceCheatLabel = (!tf.editable && cheats_rows_only && tf.toolTip.length > 0);
        if (isOnceCheatLabel) viewTipIsCheat = YES;
        if (!tf.editable && tf.stringValue.length && !dm_mac_l10n_already_applied(tf, valSlot, tf.stringValue)) {
            NSString *t = isOnceCheatLabel
                ? dm_mac_l10n_translate_cheat_title(tf.stringValue)
                : dm_mac_l10n_translate_text(tf.stringValue, cheats_rows_only ? DM_MAC_L10N_CTX_CHEAT_SYS_ROW : DM_MAC_L10N_CTX_VIEW);
            if (![t isEqualToString:tf.stringValue]) tf.stringValue = t;
            if (tf.maximumNumberOfLines == 1) tf.lineBreakMode = NSLineBreakByTruncatingTail;
            dm_mac_l10n_mark_applied(tf, valSlot, tf.stringValue);
        }
        if (tf.placeholderString.length && !cheats_rows_only && !dm_mac_l10n_already_applied(tf, phSlot, tf.placeholderString)) {
            NSString *p = dm_mac_l10n_translate_text(tf.placeholderString, DM_MAC_L10N_CTX_VIEW);
            if (![p isEqualToString:tf.placeholderString]) tf.placeholderString = p;
            dm_mac_l10n_mark_applied(tf, phSlot, tf.placeholderString);
        }
    }
    if (view.toolTip.length && !dm_mac_l10n_already_applied(view, tipSlot, view.toolTip)) {
        NSString *tt = viewTipIsCheat
            ? dm_mac_l10n_translate_cheat_tooltip(view.toolTip)
            : dm_mac_l10n_translate_control_tooltip(view.toolTip);
        if (![tt isEqualToString:view.toolTip]) view.toolTip = tt;
        dm_mac_l10n_mark_applied(view, tipSlot, view.toolTip);
    }
    NSMutableSet<NSView *> *visited = [NSMutableSet set];
    for (NSView *sub in view.subviews) {
        [visited addObject:sub];
        dm_mac_l10n_apply_view_mode(sub, cheats_rows_only);
    }
    if ([view isKindOfClass:NSStackView.class]) {
        for (NSView *sub in ((NSStackView *)view).views) {
            if (![visited containsObject:sub]) {
                [visited addObject:sub];
                dm_mac_l10n_apply_view_mode(sub, cheats_rows_only);
            }
        }
    }
    if ([view isKindOfClass:NSScrollView.class]) {
        NSView *doc = ((NSScrollView *)view).documentView;
        if (doc && ![visited containsObject:doc]) {
            dm_mac_l10n_apply_view_mode(doc, cheats_rows_only);
        }
    }
}

static inline void dm_mac_l10n_apply_view(NSView *view) {
    dm_mac_l10n_apply_view_mode(view, NO);
}

static inline void dm_mac_l10n_apply_cheats_rows(NSView *stack) {
    dm_mac_l10n_apply_view_mode(stack, YES);
}

static inline void dm_mac_l10n_apply_window(NSWindow *window) {
    if (!window) return;
    const void *winSlot = dm_mac_l10n_slot_win_title();
    if (window.title.length && !dm_mac_l10n_already_applied(window, winSlot, window.title)) {
        NSString *t = dm_mac_l10n_translate_text(window.title, DM_MAC_L10N_CTX_WINDOW);
        if (![t isEqualToString:window.title]) window.title = t;
        dm_mac_l10n_mark_applied(window, winSlot, window.title);
    }
    dm_mac_l10n_apply_view(window.contentView);
}

static inline void dm_mac_l10n_apply_alert(NSAlert *alert) {
    if (!alert) return;
    if (alert.messageText.length) {
        alert.messageText = dm_mac_l10n_translate_text(alert.messageText, DM_MAC_L10N_CTX_ALERT);
    }
    if (alert.informativeText.length) {
        alert.informativeText = dm_mac_l10n_translate_text(alert.informativeText, DM_MAC_L10N_CTX_ALERT);
    }
    if (alert.buttons.count == 0) {
        [alert addButtonWithTitle:dm_mac_menu_str("amiibo.ok", @"OK")];
    } else {
        for (NSButton *b in alert.buttons) {
            if (b.title.length) {
                b.title = dm_mac_l10n_translate_text(b.title, DM_MAC_L10N_CTX_ALERT);
            }
        }
    }
}
#endif
