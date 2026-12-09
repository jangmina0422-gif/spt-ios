// Live in-game Settings menu, FPS overlay, per-layer Metal HUD toggle, launcher.json HDR persistence,
// and validated Amiibo picker for the Mac front end (included at end of front_mac.m).
// Filename ends with _mac.inc so gen_objc_namespace.py skips these Mac-only ObjC classes for iOS frameworks.

static void dm_mac_hdr_save_choice(int mode) {
    CFBundleRef b = CFBundleGetMainBundle();
    CFStringRef dom = b ? CFBundleGetIdentifier(b) : NULL;
    NSString *val_str = [NSString stringWithFormat:@"%d", mode];
    NSString *def_str = @"0";
    BOOL listed = NO;
    for (NSDictionary *row in dm_mac_launcher_json_rows(nil) ?: @[]) {
        if (![row[@"env"] isEqual:@"DM_HDR"]) continue;
        if ([row[@"default"] isKindOfClass:NSString.class]) def_str = row[@"default"];
        id opts = row[@"options"];
        if ([opts isKindOfClass:NSArray.class]) {
            for (id pair in (NSArray *)opts) {
                if ([pair isKindOfClass:NSArray.class] && [(NSArray *)pair count] >= 1 && [((NSArray *)pair)[0] isEqual:val_str]) {
                    listed = YES;
                    break;
                }
            }
        }
        break;
    }
    if (!listed) {
        CFTypeRef values = NULL;
        CFTypeRef rules = b ? CFBundleGetValueForInfoDictionaryKey(b, CFSTR("DMSettings")) : NULL;
        for (CFIndex i = 0; rules && CFGetTypeID(rules) == CFArrayGetTypeID() && i < CFArrayGetCount(rules) && !values; i++) {
            CFTypeRef r = CFArrayGetValueAtIndex(rules, i);
            CFTypeRef e = CFGetTypeID(r) == CFDictionaryGetTypeID() ? CFDictionaryGetValue(r, CFSTR("env")) : NULL;
            if (e && CFGetTypeID(e) == CFStringGetTypeID() && CFStringCompare(e, CFSTR("DM_HDR"), 0) == kCFCompareEqualTo)
                values = CFDictionaryGetValue(r, CFSTR("values"));
        }
        CFStringRef v = (__bridge CFStringRef)val_str;
        if (values && CFGetTypeID(values) == CFArrayGetTypeID() && CFArrayContainsValue(values, CFRangeMake(0, CFArrayGetCount(values)), v))
            listed = YES;
    }
    if (!dom || !listed) {
        LOG("front end: HDR %s for this run (the app's settings do not list it to keep)", k_hdr_titles[mode].UTF8String);
        return;
    }
    dm_mac_setting_persist_choice((__bridge NSString *)dom, "DM_HDR", val_str, def_str);
    if (hdr_listed(getenv("DM_ENV_FILE_KEYS")) || hdr_listed(getenv("DM_ENV_LAUNCH_KEYS")))
        LOG("front end: HDR %s kept as the saved choice, next start still takes DM_HDR from env.txt or launch environment", k_hdr_titles[mode].UTF8String);
    else
        LOG("front end: HDR %s kept as the saved choice for the next start", k_hdr_titles[mode].UTF8String);
}

static void dm_mac_hud_env_init(void) {
    const char *ext_mtl = getenv("MTL_HUD_ENABLED");
    front_hud_env();
    const char *win = getenv("DM_WINDOW");
    if (win && atoi(win) && !ext_mtl) {
        setenv("MTL_HUD_ENABLED", "1", 0);
        setenv("MTL_HUD_HIDE_METALFX_METRICS", "1", 0);
        setenv("DM_HUD_PER_LAYER", "1", 0);
    }
}

static int g_hud_on;
static int hud_live_available(void) {
    const char *per = getenv("DM_HUD_PER_LAYER"), *mtl = getenv("MTL_HUD_ENABLED");
    return (per && atoi(per) != 0) || (mtl && atoi(mtl) != 0);
}

static void dm_mac_hud_init(CAMetalLayer *layer) {
    const char *dm_hud = getenv("DM_METAL_HUD"), *per_layer = getenv("DM_HUD_PER_LAYER"), *mtl_hud = getenv("MTL_HUD_ENABLED");
    if (dm_hud && *dm_hud) g_hud_on = atoi(dm_hud) != 0;
    else if (per_layer && atoi(per_layer)) g_hud_on = 0;
    else g_hud_on = mtl_hud && atoi(mtl_hud) != 0;
    if (!g_hud_on && mtl_hud && atoi(mtl_hud)) layer.developerHUDProperties = @{@"mode": @"disabled"};
    if (dm_hud && atoi(dm_hud)) LOG("front end: Metal performance HUD on (DM_METAL_HUD)");
}

@interface DmFpsBadgeView : NSView
@property NSTextField *label;
@end
@implementation DmFpsBadgeView
- (NSView *)hitTest:(NSPoint)p { (void)p; return nil; }
@end

static DmFpsBadgeView *g_fps_badge;
static NSTimer *g_fps_timer;
static int g_fps_on;

static void fps_overlay_set(int on) {
    g_fps_on = on ? 1 : 0;
    [g_fps_timer invalidate];
    g_fps_timer = nil;
    if (!g_fps_on || !g_win) {
        [g_fps_badge removeFromSuperview];
        g_fps_badge = nil;
        return;
    }
    NSView *cv = g_win.contentView;
    if (!cv) return;
    if (!g_fps_badge) {
        NSSize bs = cv.bounds.size;
        DmFpsBadgeView *box = [[DmFpsBadgeView alloc] initWithFrame:NSMakeRect(12, bs.height - 36, 76, 24)];
        box.autoresizingMask = NSViewMaxXMargin | NSViewMinYMargin;
        box.wantsLayer = YES;
        box.layer.backgroundColor = [NSColor colorWithWhite:0 alpha:0.52].CGColor;
        box.layer.cornerRadius = 6;
        box.layer.masksToBounds = YES;
        NSTextField *lbl = [NSTextField labelWithString:@"-- fps"];
        lbl.font = [NSFont monospacedDigitSystemFontOfSize:13 weight:NSFontWeightSemibold];
        lbl.textColor = NSColor.whiteColor;
        lbl.alignment = NSTextAlignmentCenter;
        lbl.frame = NSMakeRect(0, 3, 76, 18);
        [box addSubview:lbl];
        box.label = lbl;
        g_fps_badge = box;
    }
    if (g_fps_badge.superview != cv) [cv addSubview:g_fps_badge];
    g_fps_badge.label.stringValue = @"-- fps";
    __block uint64_t n0 = mtl_present_count();
    __block double t0 = CACurrentMediaTime();
    NSTimer *timer = [NSTimer timerWithTimeInterval:1.0 repeats:YES block:^(NSTimer *t) {
        (void)t;
        uint64_t n = mtl_present_count();
        double now = CACurrentMediaTime();
        double dt = now - t0;
        if (dt > 0.05 && dt < 1.5 && n >= n0 && g_fps_badge.label) {
            g_fps_badge.label.stringValue = [NSString stringWithFormat:@"%.0f fps", (n - n0) / dt];
        }
        n0 = n;
        t0 = now;
    }];
    [NSRunLoop.mainRunLoop addTimer:timer forMode:NSRunLoopCommonModes];
    g_fps_timer = timer;
    LOG("front end: frame-rate counter on");
}

static void dm_mac_fps_init(void) {
    const char *sf = getenv("DM_SHOW_FPS");
    if (sf && atoi(sf)) fps_overlay_set(1);
}

// Live in-game Settings menu (aligned with the iOS gear menu in GameMenu.swift).
// Only switches that genuinely take effect immediately on Mac are exposed here.
@interface DmSettingsMenuDelegate : NSObject <NSMenuDelegate>
@end
@implementation DmSettingsMenuDelegate
- (void)addChoiceSubmenuTo:(NSMenu *)menu
                     title:(NSString *)title
                       env:(const char *)env
                   current:(int)current
                    values:(NSArray<NSNumber *> *)values
                    labels:(NSArray<NSString *> *)labels
                    action:(SEL)action {
    dm_mac_setting_lock_t lock = dm_mac_setting_lock(env);
    NSMenu *sub = [[NSMenu alloc] initWithTitle:title];
    sub.autoenablesItems = NO;
    NSString *curLabel = nil;
    for (NSUInteger i = 0; i < values.count && i < labels.count; i++) {
        int val = values[i].intValue;
        NSMenuItem *opt = [sub addItemWithTitle:labels[i] action:lock == DM_MAC_SETTING_EDITABLE ? action : nil keyEquivalent:@""];
        opt.target = self;
        opt.tag = val;
        opt.state = (val == current) ? NSControlStateValueOn : NSControlStateValueOff;
        opt.enabled = (lock == DM_MAC_SETTING_EDITABLE);
        if (val == current) curLabel = labels[i];
    }
    NSMenuItem *parent = [menu addItemWithTitle:title action:nil keyEquivalent:@""];
    [parent setSubmenu:sub];
    if (lock != DM_MAC_SETTING_EDITABLE) {
        dm_mac_menu_item_set_subtitle(parent, dm_mac_setting_lock_subtitle(lock, curLabel));
    }
}

- (void)addToggleTo:(NSMenu *)menu
              title:(NSString *)title
                env:(const char *)env
                 on:(BOOL)on
          available:(BOOL)available
             action:(SEL)action {
    dm_mac_setting_lock_t lock = env ? dm_mac_setting_lock(env) : DM_MAC_SETTING_EDITABLE;
    BOOL editable = available && (lock == DM_MAC_SETTING_EDITABLE);
    NSMenuItem *item = [menu addItemWithTitle:title action:editable ? action : nil keyEquivalent:@""];
    item.target = self;
    item.state = on ? NSControlStateValueOn : NSControlStateValueOff;
    item.enabled = editable;
    if (lock != DM_MAC_SETTING_EDITABLE) {
        dm_mac_menu_item_set_subtitle(item, dm_mac_setting_lock_subtitle(lock, nil));
    } else if (!available && !env) {
        dm_mac_menu_item_set_subtitle(item, dm_mac_setting_lock_subtitle(DM_MAC_SETTING_FIXED_LAUNCH, nil));
    }
}

- (void)menuNeedsUpdate:(NSMenu *)menu {
    [menu removeAllItems];
    [self addChoiceSubmenuTo:menu
                       title:dm_mac_menu_str("settings.consoleMode", @"Console Mode")
                         env:"DM_OPMODE"
                     current:dm_opmode() ? 1 : 0
                      values:@[@1, @0]
                      labels:@[
                          dm_mac_menu_str("settings.docked", @"Docked"),
                          dm_mac_menu_str("settings.handheld", @"Handheld"),
                      ]
                      action:@selector(pickConsoleMode:)];
    [menu addItem:NSMenuItem.separatorItem];
    [self addToggleTo:menu
                title:dm_mac_menu_str("settings.showFPS", @"Show Frame Rate")
                  env:"DM_SHOW_FPS"
                   on:g_fps_on != 0
            available:YES
               action:@selector(toggleShowFPS:)];
    [self addToggleTo:menu
                title:dm_mac_menu_str("settings.performanceHUD", @"Performance HUD")
                  env:"DM_METAL_HUD"
                   on:g_hud_on != 0
            available:hud_live_available() != 0
               action:@selector(togglePerformanceHUD:)];
    [menu addItem:NSMenuItem.separatorItem];
    [self addToggleTo:menu
                title:dm_mac_menu_str("settings.gameRumble", @"Game Rumble")
                  env:"DM_RUMBLE"
                   on:dm_haptics_enabled() != 0
            available:YES
               action:@selector(toggleRumble:)];
    const char *au_env = getenv("DM_AUDIO");
    BOOL audio_on = !(au_env && !strcmp(au_env, "0"));
    [self addToggleTo:menu
                title:dm_mac_menu_str("settings.muteAudio", @"Mute Game Audio")
                  env:NULL
                   on:dm_audio_muted() != 0
            available:audio_on
               action:@selector(toggleMuteAudio:)];
}

- (void)pickConsoleMode:(NSMenuItem *)item {
    if (dm_mac_setting_lock("DM_OPMODE") != DM_MAC_SETTING_EDITABLE) return;
    int mode = item.tag ? 1 : 0;
    dm_set_opmode(mode);
    NSString *def = dm_mac_setting_default_in("DM_OPMODE", dm_profile()->opmode ? @"1" : @"0", nil);
    dm_mac_setting_persist_choice(nil, "DM_OPMODE", mode ? @"1" : @"0", def);
    LOG("front end: console mode %s (in-game menu)", mode ? "docked" : "handheld");
}

- (void)toggleShowFPS:(NSMenuItem *)item {
    (void)item;
    if (dm_mac_setting_lock("DM_SHOW_FPS") != DM_MAC_SETTING_EDITABLE) return;
    int next = !g_fps_on;
    fps_overlay_set(next);
    dm_mac_setting_persist_choice(nil, "DM_SHOW_FPS", next ? @"1" : @"0", @"0");
    if (!next) LOG("front end: frame-rate counter off");
}

- (void)togglePerformanceHUD:(NSMenuItem *)item {
    (void)item;
    if (!hud_live_available() || dm_mac_setting_lock("DM_METAL_HUD") != DM_MAC_SETTING_EDITABLE) return;
    int next = !g_hud_on;
    g_hud_on = next;
    if (g_layer) g_layer.developerHUDProperties = @{@"mode": next ? @"default" : @"disabled"};
    NSString *def = dm_mac_setting_default_in("DM_METAL_HUD", @"0", nil);
    dm_mac_setting_persist_choice(nil, "DM_METAL_HUD", next ? @"1" : @"0", def);
    LOG("front end: Metal performance HUD %s (in-game menu)", next ? "on" : "off");
}

- (void)toggleRumble:(NSMenuItem *)item {
    (void)item;
    if (dm_mac_setting_lock("DM_RUMBLE") != DM_MAC_SETTING_EDITABLE) return;
    int next = !dm_haptics_enabled();
    dm_haptics_set_enabled(next);
    NSString *def = dm_mac_setting_default_in("DM_RUMBLE", @"1", nil);
    dm_mac_setting_persist_choice(nil, "DM_RUMBLE", next ? @"1" : @"0", def);
    LOG("front end: game rumble %s (in-game menu)", next ? "on" : "off");
}

- (void)toggleMuteAudio:(NSMenuItem *)item {
    (void)item;
    int next = !dm_audio_muted();
    dm_audio_set_muted(next);
    LOG("front end: game audio %s (in-game menu)", next ? "muted" : "unmuted");
}
@end
static DmSettingsMenuDelegate *g_settings_menu;

static NSString *dm_mac_amiibo_dir(void) {
    const char *saveEnv = getenv("DM_SAVE");
    if (!saveEnv || !*saveEnv) return nil;
    NSString *parent = [@(saveEnv) stringByDeletingLastPathComponent];
    if (parent.length == 0 || [parent isEqualToString:@"/"]) return nil;
    NSString *dir = [parent stringByAppendingPathComponent:@"amiibo"];
    BOOL isDir = NO;
    if ([NSFileManager.defaultManager fileExistsAtPath:dir isDirectory:&isDir] && isDir) {
        return dir;
    }
    return nil;
}

static void dm_mac_amiibo_scan_path(NSString *path) {
    if (path.length == 0) return;
    const char *fs_path = path.fileSystemRepresentation;
    struct stat st;
    if (!fs_path || !*fs_path || lstat(fs_path, &st) != 0) {
        NSAlert *a = [NSAlert new];
        a.messageText = dm_mac_menu_str("amiibo.unreadableTitle", @"Could not open file");
        a.informativeText = dm_mac_menu_str("amiibo.unreadableMessage", @"The selected file could not be read.");
        [a addButtonWithTitle:dm_mac_menu_str("amiibo.ok", @"OK")];
        [a runModal];
        if (g_win) [g_win makeKeyWindow];
        return;
    }
    if (!S_ISREG(st.st_mode) || st.st_size < 520 || st.st_size > 4096) {
        NSAlert *a = [NSAlert new];
        a.messageText = dm_mac_menu_str("amiibo.invalidFileTitle", @"Not an amiibo dump");
        a.informativeText = dm_mac_menu_str("amiibo.invalidFileMessage", @"The file is not a raw amiibo image (a .bin of 520 to 572 bytes).");
        [a addButtonWithTitle:dm_mac_menu_str("amiibo.ok", @"OK")];
        [a runModal];
        if (g_win) [g_win makeKeyWindow];
        return;
    }
    if (access(fs_path, R_OK) != 0) {
        NSAlert *a = [NSAlert new];
        a.messageText = dm_mac_menu_str("amiibo.unreadableTitle", @"Could not open file");
        a.informativeText = dm_mac_menu_str("amiibo.unreadableMessage", @"The selected file could not be read.");
        [a addButtonWithTitle:dm_mac_menu_str("amiibo.ok", @"OK")];
        [a runModal];
        if (g_win) [g_win makeKeyWindow];
        return;
    }
    int rc = dm_amiibo_scan(fs_path);
    if (rc <= 0) {
        NSAlert *a = [NSAlert new];
        a.messageText = rc < 0
            ? dm_mac_menu_str("amiibo.alreadyActiveTitle", @"Amiibo already on the reader")
            : dm_mac_menu_str("amiibo.invalidFileTitle", @"Not an amiibo dump");
        a.informativeText = rc < 0
            ? dm_mac_menu_str("amiibo.alreadyActiveMessage", @"Remove the current amiibo or wait for the game to finish reading it before scanning another.")
            : dm_mac_menu_str("amiibo.invalidFileMessage", @"The file is not a raw amiibo image (a .bin of 520 to 572 bytes).");
        [a addButtonWithTitle:dm_mac_menu_str("amiibo.ok", @"OK")];
        [a runModal];
        if (g_win) [g_win makeKeyWindow];
    }
}

static void dm_mac_amiibo_open_panel(void) {
    NSOpenPanel *panel = [NSOpenPanel openPanel];
    panel.message = dm_mac_menu_str("amiibo.panelMessage", @"Choose an amiibo dump (.bin)");
    panel.prompt = dm_mac_menu_str("amiibo.panelPrompt", @"Load");
    panel.allowsMultipleSelection = NO;
    panel.canChooseDirectories = NO;
    NSString *amiiboDir = dm_mac_amiibo_dir();
    if (amiiboDir.length > 0) {
        panel.directoryURL = [NSURL fileURLWithPath:amiiboDir isDirectory:YES];
    }
    UTType *binType = [UTType typeWithFilenameExtension:@"bin"];
    panel.allowedContentTypes = binType ? @[binType, UTTypeData] : @[UTTypeData];
    [panel beginWithCompletionHandler:^(NSModalResponse r) {
        if (g_win) [g_win makeKeyWindow];
        if (r != NSModalResponseOK || !panel.URL || !panel.URL.isFileURL) return;
        dm_mac_amiibo_scan_path(panel.URL.path);
    }];
}

static void dm_mac_menu_finalize(NSMenu *bar) {
    if (!bar) return;
    g_settings_menu = [DmSettingsMenuDelegate new];
    NSString *settingsTitle = dm_mac_menu_str("settings.menu", @"Settings");
    NSMenu *sm = [[NSMenu alloc] initWithTitle:settingsTitle];
    sm.delegate = g_settings_menu;
    sm.autoenablesItems = NO;
    [g_settings_menu menuNeedsUpdate:sm];
    NSMenuItem *settingsItem = [[NSMenuItem alloc] initWithTitle:settingsTitle action:nil keyEquivalent:@""];
    [settingsItem setSubmenu:sm];
    [bar insertItem:settingsItem atIndex:bar.numberOfItems > 0 ? 1 : 0];
    // Move Window menu to the end so order matches: App, Settings, Cheats, [Amiibo], Controls, Controllers, Window
    NSMenuItem *winItem = [bar itemWithTitle:@"Window"];
    if (winItem) {
        [bar removeItem:winItem];
        [bar addItem:winItem];
    }
    dm_mac_l10n_apply(bar);
}
