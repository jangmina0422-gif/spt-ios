// Live setting provenance, defaults and CFPreferences persistence for the Mac in-game Settings and HDR menus.
// Aligns with dm/mac/launcher.c, dm/ios/Sources/GameMenu.swift and frontend/Sources/NX2Apple/SavedChoices.swift:
//   - DM_ENV_FILE_KEYS marks switches fixed by env.txt (shown disabled with "Set in env.txt")
//   - DM_ENV_LAUNCH_KEYS marks switches fixed at launch (shown disabled with "Set at launch")
//   - Choices equal to the game's default remove launcher.<VAR> from CFPreferences so future tested defaults apply.
#pragma once
#import <Cocoa/Cocoa.h>
#include "input_preferences_mac.h"
#import "mac_menu_l10n.h"

typedef enum {
    DM_MAC_SETTING_EDITABLE = 0,
    DM_MAC_SETTING_FIXED_ENV_FILE = 1,
    DM_MAC_SETTING_FIXED_LAUNCH = 2,
} dm_mac_setting_lock_t;

static inline dm_mac_setting_lock_t dm_mac_setting_lock(const char *env) {
    if (!env || !*env) return DM_MAC_SETTING_EDITABLE;
    if (input_env_contains(getenv("DM_ENV_FILE_KEYS"), env)) return DM_MAC_SETTING_FIXED_ENV_FILE;
    if (input_env_contains(getenv("DM_ENV_LAUNCH_KEYS"), env)) return DM_MAC_SETTING_FIXED_LAUNCH;
    return DM_MAC_SETTING_EDITABLE;
}

static inline NSString *dm_mac_setting_lock_subtitle(dm_mac_setting_lock_t lock, NSString *current_label) {
    if (lock == DM_MAC_SETTING_FIXED_ENV_FILE) {
        return current_label.length
            ? dm_mac_menu_fmt1("settings.currentSetInEnvFile", @"%@, set in env.txt", current_label)
            : dm_mac_menu_str("settings.setInEnvFile", @"Set in env.txt");
    }
    if (lock == DM_MAC_SETTING_FIXED_LAUNCH) {
        return current_label.length
            ? dm_mac_menu_fmt1("settings.currentSetAtLaunch", @"%@, set at launch", current_label)
            : dm_mac_menu_str("settings.setAtLaunch", @"Set at launch");
    }
    return nil;
}

static inline void dm_mac_menu_item_set_subtitle(NSMenuItem *item, NSString *subtitle) {
    if (!item) return;
    if ([item respondsToSelector:@selector(setSubtitle:)]) {
        item.subtitle = subtitle;
    } else if (subtitle.length) {
        item.toolTip = subtitle;
    }
}

static inline NSArray<NSDictionary *> *dm_mac_launcher_json_rows(NSString *override_file) {
    NSString *path = override_file;
    if (!path.length) {
        NSURL *res = NSBundle.mainBundle.resourceURL;
        if (res) path = [res URLByAppendingPathComponent:@"dm/launcher.json"].path;
    }
    if (!path.length || ![NSFileManager.defaultManager isReadableFileAtPath:path]) return nil;
    NSData *data = [NSData dataWithContentsOfFile:path];
    if (!data) return nil;
    id obj = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
    if (![obj isKindOfClass:NSDictionary.class]) return nil;
    id settings = ((NSDictionary *)obj)[@"settings"];
    return [settings isKindOfClass:NSArray.class] ? (NSArray<NSDictionary *> *)settings : nil;
}

static inline NSString *dm_mac_setting_default_in(const char *env, NSString *fallback_def, NSString *launcher_json_path) {
    if (env && *env) {
        NSString *target = @(env);
        for (id row in dm_mac_launcher_json_rows(launcher_json_path) ?: @[]) {
            if (![row isKindOfClass:NSDictionary.class]) continue;
            id row_env = ((NSDictionary *)row)[@"env"];
            id row_def = ((NSDictionary *)row)[@"default"];
            if ([row_env isKindOfClass:NSString.class] && [(NSString *)row_env isEqualToString:target] &&
                [row_def isKindOfClass:NSString.class]) {
                return (NSString *)row_def;
            }
        }
    }
    return fallback_def ?: @"";
}

static inline BOOL dm_mac_setting_persist_choice(NSString *domain, const char *env, NSString *value, NSString *default_value) {
    if (!env || !*env || !value) return NO;
    if (!input_preferences_enabled()) return YES;
    NSString *dom = domain.length ? domain : input_preferences_domain();
    if (!dom.length) return NO;
    NSString *key = [@"launcher." stringByAppendingString:@(env)];
    id stored = (default_value && [value isEqualToString:default_value]) ? nil : value;
    return input_preference_write(dom, key, stored);
}
