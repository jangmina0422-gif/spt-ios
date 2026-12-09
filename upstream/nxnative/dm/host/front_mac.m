// Mac front end: with DM_WINDOW=1 open a window (CAMetalLayer, for the graphics backend to present frames) + keyboard and controllers → dm_input; the guest runs on a large-stack thread instead and the main thread belongs to AppKit.
// Without DM_WINDOW: run the guest on the current thread with the default application task role (front_role.h).
// The window is fullscreen-capable (the green button and ⌃⌘F); DM_FULLSCREEN=1 starts it that way. ⌘Q quits, and so does a controller's Home button held for 2 s and
// confirmed with A (home_quit.h); a short press opens the Home menu (Resume, Back to console mode, Quit); the left mouse button is the touchscreen.
// Cheats (hle_cheats.c): the Cheats menu's rows toggle, reload (⌘R) and open the cheats folder; its first item "Show Cheats
// Window" (⌘⇧C, or DM_CHEATS_WINDOW=1 at launch) opens a Cheats panel beside the game: sections, search, the master switch,
// safe mode, values, details and the import of cheat files (see the code below).
// Key map (Nintendo layout): WASD left stick, arrow keys D-pad (with Shift held: the right stick, for the camera), J=A K=B U=X I=Y, Q=L E=R, Z=ZL C=ZR, F=press left stick G=press right stick, Return=+ Tab=−, [ ]=SL SR, Space=shake the controller;
// DM_KEYMAP moves a function to another key (the right stick too), DM_PAD_MAP changes what a controller's buttons send (input_map.h).
// Controllers: Nintendo positions by default, or labels on Nintendo pads (pad_apple.h). Shared mappings and per-model extras live in controllers_mac.m.
// Each controller is a player of its own (local co-op): the first one connected is player 1, together with the keyboard, the next player 2, and so on up to 8 (pad_slots.h);
// DM_PAD_MERGE=1 merges every controller into player 1 instead, DM_KBD_PLAYER=own makes the keyboard player 1 on its own, with the controllers from player 2 on,
// DM_KBD_PLAYER=separate lets all keyboards share one player slot claimed on first mapped key press, and DM_KBD_PLAYER=each gives each physical keyboard a player of its own (kbd_hid_mac.h).
#import <Cocoa/Cocoa.h>
#import <ImageIO/ImageIO.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <QuartzCore/CAMetalLayer.h>
#import <Metal/Metal.h>
#import <GameController/GameController.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#include "dm.h"
#include "front_role.h"
#include "front_mac_present.h"
#include "front_mac_input.h"
#import "front_hdr_apple.h"
#import "mac_menu_l10n.h"
#import "front_mac_settings.h"
uint64_t mtl_present_count(void);
static void dm_mac_hdr_save_choice(int mode); static void dm_mac_hud_env_init(void); static void dm_mac_hud_init(CAMetalLayer *layer); static void dm_mac_fps_init(void); static NSString *dm_mac_amiibo_dir(void); static void dm_mac_amiibo_scan_path(NSString *path); static void dm_mac_amiibo_open_panel(void); static void dm_mac_menu_finalize(NSMenu *bar);
#include "dm_input.h"
#include "front.h"
#include "hle.h"
#include "controllers_mac.h"
#include "input_preferences_mac.h"
#include "haptics_apple.h"
#include "kbd_hid_mac.h"
#include "dm_lan_peers.h"
#include "home_quit.h"
#include "home_quit_mac.h"
#include "ctrl_prompt.h"
#include "user_select_mac.h"
#include "err_dialog_mac.h"
#include <errno.h>
#include <signal.h>
#include <stdatomic.h>
#include <math.h>
#include <sys/stat.h>
#include <unistd.h>

static CAMetalLayer *g_layer;
static key_map g_keys;         // keyboard bindings (DM_KEYMAP, input_map.h)
static key_state g_key_state;  // per-physical-key held state (input_map.h)
static front_mac_input g_in = {.key = 1, .kbd_on = 1, .pad_on = 1};   // main thread: keyboard/mouse vs. controller routing across focus, minimize and modals (front_mac_input.h)
static int g_focus_keep;   // keep Horizon FocusState InFocus when the window resigns key

void *front_metal_layer(void) { return (__bridge void *)g_layer; }
static _Atomic int g_screen_fps;   // the window's screen's maximumFramesPerSecond, kept up to date when the window moves to another screen
static _Atomic int g_screen_native_fps;   // the screen's own rate before front_screen_match temporarily switched it in fullscreen
int front_screen_max_fps(void) { return g_screen_fps; }
int front_screen_capable_fps(void) { int hz = g_screen_native_fps; return hz > 0 ? hz : g_screen_fps; }
static _Atomic CGDirectDisplayID g_screen_id;   // the window's screen (screen_refresh); 0 until the window is up, then the main display stands in
int front_display_pixels(int *w, int *h) {
    CGDirectDisplayID id = g_screen_id; CGDisplayModeRef m = CGDisplayCopyDisplayMode(id ? id : CGMainDisplayID()); if (!m) return 0;
    int a = (int)CGDisplayModeGetPixelWidth(m), b = (int)CGDisplayModeGetPixelHeight(m); CGDisplayModeRelease(m);
    if (a <= 0 || b <= 0) return 0;
    *w = a; *h = b; return 1;
}
static _Atomic int g_screen_variable_refresh;
int front_screen_variable_refresh(void) { return g_screen_variable_refresh; }
static CGDirectDisplayID g_match_id; static CGDisplayModeRef g_match_orig; static int g_match_orig_vrr;   // main thread: the screen this host switched, its own mode (NULL = none switched) and whether that mode is variable-refresh
static int32_t g_match_pick; static int g_match_pick_vrr;   // main thread: the IO mode ID this host last switched to (valid while g_match_orig != NULL) and whether it is variable-refresh
static void hdr_screen(NSScreen *screen);
static void hdr_menu_screen(void); static void hdr_menu_log(const char *why);
static void screen_refresh(NSScreen *screen) {   // main thread: refresh capabilities of the current screen and mode, including a mode change without moving the window
    if (!screen) return;
    g_screen_fps = (int)screen.maximumFramesPerSecond;
    g_screen_id = [screen.deviceDescription[@"NSScreenNumber"] unsignedIntValue];
    g_screen_variable_refresh = screen.minimumRefreshInterval > 0 && screen.maximumRefreshInterval > screen.minimumRefreshInterval;
    // A screen this host switched (screen_match_apply): NSScreen can lag and keep the old variable-refresh range or rate after the switch, which pushed the display link to
    // frame latency 2 on a fixed-rate mode (DELL S2725QC, Ocarina of Time). While the screen is in the mode this host picked, keep that mode's rate and VRR flag
    if (g_match_orig && g_screen_id == g_match_id) {
        CGDisplayModeRef cur = CGDisplayCopyDisplayMode(g_match_id);
        if (cur && CGDisplayModeGetIODisplayModeID(cur) == g_match_pick) {
            g_screen_variable_refresh = g_match_pick_vrr;
            double hz = CGDisplayModeGetRefreshRate(cur); if (hz > 0) g_screen_fps = (int)round(hz);
        }
        if (cur) CGDisplayModeRelease(cur);
    } else {
        g_screen_native_fps = g_screen_fps;
    }
    hdr_screen(screen);   // its EDR headroom (AppKit posts the screen parameters notification when the live headroom changes)
    hdr_menu_screen();    // the HDR menu's greyed-out items follow the screen
}
static _Atomic int g_fullscreen;   // the window is in fullscreen (set when it has entered and when it has left)
// Workaround for a macOS Direct-to-Display scanout artifact (GitHub issue #1821: a flickering purple/pink horizontal
// band across the top of the picture in native fullscreen on mirrored HDMI displays on M4 Pro / M5 Pro). Setting
// g_layer.opaque = NO opts the layer into WindowServer compositing while keeping native fullscreen. Scoped to
// fullscreen on a mirrored display by default; DM_MAC_COMPOSITED=1 / 0 overrides both. Main thread only
static void layer_opaque_sync(NSScreen *screen, int fullscreen) {
    if (!g_layer) return;
    static int mode = -2, applied = -1;
    if (mode == -2) {
        const char *e = getenv("DM_MAC_COMPOSITED");
        mode = front_mac_composited_mode(e);
        if (e && *e && mode == FRONT_MAC_COMP_AUTO && strcmp(e, "auto"))
            LOG("[RED] DM_MAC_COMPOSITED=%s: 1, 0 or auto; using auto", e);
    }
    CGDirectDisplayID id = screen ? [screen.deviceDescription[@"NSScreenNumber"] unsignedIntValue] : (g_screen_id ? g_screen_id : CGMainDisplayID());
    int mirrored = id != kCGNullDirectDisplay && CGDisplayIsInMirrorSet(id) != 0;
    int op = front_mac_layer_opaque(mode, fullscreen, mirrored);
    int first = applied < 0;
    if (op == applied) return;
    applied = op;
    g_layer.opaque = op ? YES : NO;
    const char *why = front_mac_layer_opaque_why(mode, fullscreen, mirrored);
    if (!op) LOG("front end: Metal layer non-opaque (%s%s)", why, mode == FRONT_MAC_COMP_AUTO ? "; DM_MAC_COMPOSITED=0 keeps opaque" : "");
    else if (!first || mode == FRONT_MAC_COMP_OFF) LOG("front end: Metal layer opaque (%s)", why);
}
static int win_fullscreen(NSWindow *win) { return g_fullscreen || ((win.styleMask & NSWindowStyleMaskFullScreen) != 0); }
// An in-app modal dialog (front_text_input, front_user_select, or front_message) is up. The game window is not key then, which is not a focus change the game should see: on hardware
// the inline keyboard is drawn inside the game, which keeps its focus, and ShowKeyboard's, account's, and the error applet's stand-ins send their own out-of-focus / in-focus pair (DM_APPLET).
// Monster Hunter Rise dropped the hunter's name after the round trip and asked again. Main thread only
static int g_text_box;
int front_fullscreen(void) { return g_fullscreen; }   // nvn_mtl.m link_latency: frame latency 2 in variable-refresh fullscreen
static _Atomic int g_window_covered;   // no part of the window is on screen (other windows over it, another Space): from its occlusion state, on the main thread
int front_window_covered(void) { return g_window_covered; }   // nvn_mtl.m link_sync: presents follow the host's clock while it is
// Whether the screen is still settling at start, so the display link waits before starting (nvn_mtl.m link_sync): fullscreen was asked for at launch (DM_FULLSCREEN) and has not been
// entered yet (at most 5 s), a fullscreen match request is still queued on the main thread, or this host switched a screen's mode under 1 s ago. Started before, the link ran into
// the mode switch fullscreen brings (silences up to 500 ms, a rescue, and a minute at 20-30 fps on a ROG XG27AQNGV). The present thread shows frames meanwhile
static _Atomic int g_fs_starting, g_match_pending; static _Atomic double g_fs_asked, g_mode_switched;
int front_screen_settling(void) {
    double now = CACurrentMediaTime();
    if (g_fs_starting && !g_fullscreen && now - g_fs_asked < 5.0) return 1;
    if (g_match_pending > 0 && g_fullscreen) return 1;
    return g_mode_switched > 0 && now - g_mode_switched < 1.0;
}
// The screen's refresh rate matched to the game's frame rate in fullscreen (front_screen_match, from PR #79; DM_SCREEN_MATCH=0 turns it off). 60 fps on a 144 Hz screen cannot be paced
// evenly: the display link counts a tick on the refresh nearest each 1/60 s slot (nvn_mtl.m link_range), so frames stay up 2 and 3 refreshes in turn (13.9 / 20.8 ms) and Apple's HUD shows
// the frame interval jumping between them. In fullscreen, a screen whose rate is not a multiple of the game's switches to the mode of the same size with the highest rate that is (144 → 120 Hz
// for 60 and 30 fps), for this app only: macOS switches it back when the host quits, crashes included, and leaving fullscreen or that screen switches it back at once. A window keeps the
// screen's rate, because the switch changes the whole screen for every app and most external screens go black for a second or more. A screen with no such mode keeps the virtual ticks.
// A variable-refresh screen (ProMotion) in fullscreen: the 60 Hz display link misses its targets there (every present a 120 Hz refresh late and every other tick skipped,
// 40 fps on an M5 Pro at frame latency 2; 1 → 2 → 3 vsync steps at latency 1, issue #347). A screen the 120 Hz link paces automatically (nvn_mtl.m link_vrr_120) whose best
// fixed-rate candidate is below 120 Hz (e.g. 120 Hz ProMotion → fixed 60 Hz) keeps its variable mode at 60 and 30 fps (front_mac_keep_vrr), avoiding both the fixed-60 Hz
// link's extra refresh of latency and mid-gameplay mode switches; DM_SCREEN_MATCH=1 switches to fixed 60 Hz for comparison runs. A variable-refresh screen with a fixed-rate
// mode at 120 Hz or higher (e.g. 240 → 120 Hz), one at another rate (e.g. 144 Hz), or one with DM_PRESENT_LINK=1 still switches to a fixed-rate mode (docs/reference/frame-rate.md)
static NSWindow *g_win; static _Atomic int g_match_want;   // the game's window; the frame rate to match (0 = not known yet), written by the present thread only
// A switch reconfigures every screen, and with several screens (a DisplayLink one among them) that moved the fullscreen window off the switched screen and back: each move
// switched the screen back and then again, 18 times in a minute, until two of three screens lost their signal and the Dock and Finder stopped answering (LNPANDY/NX2Apple#1085).
// A switch is undone when the screens take it back, not the player or the game: the fullscreen window left the switched screen, or the screen is at its own mode again
// MATCH_SETTLE_S after the switch with no switch back from this host. A switch due less than MATCH_SETTLE_S after an undone one is a bounce, and at MATCH_BOUNCES bounces in
// a row the screen keeps its rate. Leaving fullscreen and a new frame rate start over: a switch back made for them is not an undone one. A switch that has not shown on the
// screen yet is not made again until MATCH_SETTLE_S elapses. Main thread
#define MATCH_SETTLE_S 5.0
#define MATCH_BOUNCES 2
static double g_match_switched, g_match_undone;   // when this host last switched a screen, when the screens last undid a switch (CACurrentMediaTime, 0 = never)
static int g_match_bounces, g_match_bounced;   // switches in a row due soon after an undone one; the rate is left alone until fullscreen is left or the frame rate changes
static int g_match_recheck;   // a delayed settle check is already scheduled on the main queue
// HDR output (front.h front_layer_hdr, front_edr_poll; nvn_mtl.m, HDR output). The layer the present asks for, applied on the main thread. Both layers are labelled with the
// colours their values are in, set here rather than left to Core Animation's default for the format (which gives BGRA8Unorm kCGColorSpaceSRGB on macOS 27.2.1, but none for a
// new layer): SDR is BGRA8Unorm in kCGColorSpaceSRGB, the game's 8-bit sRGB bytes, colour-matched to the screen; HDR is RGBA16Float with extended range content and no EDR
// metadata in kCGColorSpaceExtendedLinearSRGB, for both HDR routes: the present writes linear BT.709 values, which show as the SDR layer's bytes do, a PQ window's colours
// outside BT.709 as the negative values the extended space carries (on screen, Display P3 red written so shows as Display P3 red). Neither is ever NULL: a layer without a
// colour space is not colour-matched at all (CAMetalLayer.h), and its values would show in the panel's primaries, more saturated on a P3 screen. The
// screen's headroom goes to the present: maximumPotentialExtendedDynamicRangeColorComponentValue, what the screen can show, and maximumExtendedDynamicRangeColorComponentValue, what
// it shows now (above 1.0 only once a layer wants extended range content)
void mtl_present_edr(float potential, float live);   // nvn_mtl.h
static _Atomic int g_hdr_want;   // the mode the present asked for (front.h): 0 SDR, 1 HDR
static int g_hdr_mode;   // main thread: the mode the layer has
static void hdr_screen(NSScreen *screen) {   // main thread: the screen's headroom to the present
    if (!screen) return;
    mtl_present_edr((float)screen.maximumPotentialExtendedDynamicRangeColorComponentValue, (float)screen.maximumExtendedDynamicRangeColorComponentValue);
}
static void hdr_apply(void) {   // main thread
    int m = g_hdr_want;
    if (m == g_hdr_mode || !g_layer) return;
    g_hdr_mode = m;
    front_hdr_layer_apply(g_layer, m);
    char b[96];
    LOG("front end: %s, in %s", m ? "HDR layer (RGBA16Float, extended range, linear)" : "SDR layer (BGRA8Unorm)", front_hdr_space_name(g_layer.colorspace, b, sizeof b));
    hdr_screen(g_win.screen);   // the live headroom, which changes once the layer wants extended range content
    hdr_menu_log("layer");
}
void front_layer_hdr(int mode) { if (atomic_exchange(&g_hdr_want, mode) != mode) dispatch_async(dispatch_get_main_queue(), ^{ hdr_apply(); }); }
// The Window menu's HDR submenu: Off, BT.2446, Game's HDR (DM_HDR 0, 1, 2), the running mode ticked, and Next HDR Mode (⌃⌘H) cycling through those that can be chosen.
// A choice calls mtl_hdr_set_requested (atomic, no runtime setenv): the present and vi read it at use, so it takes effect on the next frame. Game's HDR is greyed out for a game
// that cannot render HDR (mtl_hdr_game_native: its modules do not import nn::vi::QueryDisplayHdrStatus), and Game's HDR asked for runs and shows as BT.2446 there. BT.2446 and
// Game's HDR are greyed out while the window's screen has no EDR headroom: the mode stays as chosen, the present shows SDR, and moving to an EDR screen resumes it. The state
// is worked out again when the menu opens, for a key equivalent and on every screen change (AppKit asks validateMenuItem: then). The choice is kept as the launcher's saved
// choice launcher.DM_HDR in the app's preferences domain (docs/frontends.md, Saved choices; Off, the tested default, removes it), so the next start begins in it
int mtl_hdr_requested(void); void mtl_hdr_set_requested(int mode); int mtl_hdr_game_native(void);   // nvn_mtl.h
int mtl_hdr_mode_shown(int requested, int game_native); int mtl_hdr_mode_allowed(int mode, int game_native, int screen_edr); int mtl_hdr_mode_next(int shown, int game_native, int screen_edr);
static NSString *const k_hdr_titles[3] = {@"Off", @"BT.2446", @"Game's HDR"};
static NSMenu *g_hdr_menu;
static int hdr_screen_edr(void) { NSScreen *s = g_win.screen; return s && s.maximumPotentialExtendedDynamicRangeColorComponentValue > 1.0; }   // main thread
static int hdr_listed(const char *list) {   // DM_HDR in a space-separated list of names (the launcher's DM_ENV_FILE_KEYS, DM_ENV_LAUNCH_KEYS)
    const char *k = "DM_HDR"; size_t n = strlen(k);
    for (const char *p = list; p && (p = strstr(p, k)); p += n) if ((p == list || p[-1] == ' ') && (p[n] == ' ' || !p[n])) return 1;
    return 0;
}
// the launcher's saved choice (dm/mac/launcher.c saved_choices), when the app's settings (Info.plist DMSettings) list this value of DM_HDR: the launcher ignores any other
static void hdr_save_choice(int mode) { dm_mac_hdr_save_choice(mode); }
static void hdr_menu_log(const char *why) {   // the menu's state, logged when it changes while an HDR mode is chosen (DM_HDR=0 logs nothing new)
    if (!mtl_hdr_requested()) return;
    static int last = -1; int nat = mtl_hdr_game_native(), edr = hdr_screen_edr(), shown = mtl_hdr_mode_shown(mtl_hdr_requested(), nat);
    int key = shown | nat << 2 | edr << 3;
    if (key == last) return;
    last = key;
    LOG("front end: HDR menu (%s): %s ticked; Game's HDR %s, the HDR modes %s", why, k_hdr_titles[shown].UTF8String, nat ? "offered" : "greyed out (the game does not import nn::vi::QueryDisplayHdrStatus)",
        edr ? "offered (the screen has EDR headroom)" : "greyed out (the screen has no EDR headroom; the mode is kept)");
}
static void hdr_choose(int mode, const char *how) {
    mtl_hdr_set_requested(mode);
    LOG("front end: HDR %s (%s): DM_HDR=%d", k_hdr_titles[mode].UTF8String, how, mode);
    hdr_save_choice(mode); hdr_menu_log(how); [g_hdr_menu update];
}
@interface DmHdrMenu : NSObject <NSMenuDelegate, NSMenuItemValidation>
@end
@implementation DmHdrMenu
- (void)pick:(NSMenuItem *)item { int m = (int)item.tag; if (m != mtl_hdr_mode_shown(mtl_hdr_requested(), mtl_hdr_game_native()) || m != mtl_hdr_requested()) hdr_choose(m, "menu"); }
- (void)cycle:(id)sender {
    (void)sender; int nat = mtl_hdr_game_native(), edr = hdr_screen_edr(), shown = mtl_hdr_mode_shown(mtl_hdr_requested(), nat), next = mtl_hdr_mode_next(shown, nat, edr);
    if (edr && next != shown) hdr_choose(next, "⌃⌘H");   // not on a screen without EDR: the chosen mode is kept for the next EDR screen
}
- (BOOL)validateMenuItem:(NSMenuItem *)item {
    int nat = mtl_hdr_game_native(), edr = hdr_screen_edr(), shown = mtl_hdr_mode_shown(mtl_hdr_requested(), nat);
    if (item.action == @selector(cycle:)) return edr && mtl_hdr_mode_next(shown, nat, edr) != shown;
    item.state = item.tag == shown ? NSControlStateValueOn : NSControlStateValueOff;
    return mtl_hdr_mode_allowed((int)item.tag, nat, edr);
}
- (void)menuNeedsUpdate:(NSMenu *)menu { (void)menu; hdr_menu_log("opened"); }
@end
static void hdr_menu_screen(void) { if (!g_hdr_menu) return; [g_hdr_menu update]; hdr_menu_log("screen"); }   // main thread: a screen change
void front_edr_poll(void) {
    static _Atomic int pending; if (atomic_exchange(&pending, 1)) return;
    dispatch_async(dispatch_get_main_queue(), ^{ atomic_store(&pending, 0); hdr_screen(g_win.screen); });
}
static double mode_hz(CGDisplayModeRef m) { double hz = CGDisplayModeGetRefreshRate(m); return hz > 0 ? hz : 0; }   // 0 = not known (older built-in screens report none)
static int hz_multiple(double hz, int fps) { double k = round(hz / fps); return k >= 1 && fabs(hz / fps - k) < 0.01; }   // 59.94 Hz counts as 60
static CGError screen_set_mode(CGDirectDisplayID id, CGDisplayModeRef m) {   // for this app only (kCGConfigureForAppOnly)
    CGDisplayConfigRef cfg; CGError r = CGBeginDisplayConfiguration(&cfg);
    if (r != kCGErrorSuccess) return r;
    r = CGConfigureDisplayWithDisplayMode(cfg, id, m, NULL);
    if (r != kCGErrorSuccess) { CGCancelDisplayConfiguration(cfg); return r; }
    r = CGCompleteDisplayConfiguration(cfg, kCGConfigureForAppOnly);
    if (r == kCGErrorSuccess) g_mode_switched = CACurrentMediaTime();   // front_screen_settling
    return r;
}
static void screen_match_restore(int on_it, int undone) {   // main thread: the screen this host switched gets its own mode again; on_it: the window is on that screen; undone: the
    // fullscreen window left that screen (the screens took the switch back), not the player leaving fullscreen
    double hz = mode_hz(g_match_orig); CGError r = screen_set_mode(g_match_id, g_match_orig);
    LOG("front end: screen %s %.0f Hz", r == kCGErrorSuccess ? "back at" : "could not be switched back to", hz);
    if (r == kCGErrorSuccess && on_it) { if (hz > 0) g_screen_fps = g_screen_native_fps = (int)round(hz); g_screen_variable_refresh = g_match_orig_vrr; }   // the screen observer may not show the mode yet
    CGDisplayModeRelease(g_match_orig); g_match_orig = NULL; g_match_pick = 0; g_match_pick_vrr = 0;
    if (undone) g_match_undone = CACurrentMediaTime();
}
static void screen_match_apply(void);
static void screen_match_once(void) {   // screen_match_apply's work, never entered twice at once
    static int match = -1;
    if (match < 0) {
        match = front_mac_screen_match_mode(getenv("DM_SCREEN_MATCH"));
        if (match == FRONT_MAC_MATCH_OFF) LOG("front end: the screen keeps its refresh rate in fullscreen too (DM_SCREEN_MATCH=0)");
        if (match == FRONT_MAC_MATCH_FIXED) LOG("front end: a variable-refresh screen goes to a fixed-rate mode in fullscreen too (DM_SCREEN_MATCH=1)");
    }
    int off = match == FRONT_MAC_MATCH_OFF;
    NSScreen *scr = g_win.screen; int want = g_match_want, full = (g_win.styleMask & NSWindowStyleMaskFullScreen) != 0;
    CGDirectDisplayID id = scr ? [scr.deviceDescription[@"NSScreenNumber"] unsignedIntValue] : kCGNullDirectDisplay;
    if (g_match_orig && (!full || id != g_match_id)) screen_match_restore(id == g_match_id, full);
    static int last_want;
    static CGDirectDisplayID kept_id; static int kept_hz;
    if (!full) { kept_id = kCGNullDirectDisplay; kept_hz = 0; }
    if (!full || want != last_want) {   // left fullscreen, or a new frame rate: the switches before do not count
        if (g_match_bounced && full) LOG("front end: the screen's rate is matched again for %d fps", want);
        last_want = want; g_match_undone = 0; g_match_bounces = 0; g_match_bounced = 0;
    }
    if (off || g_match_bounced || !full || want <= 0 || !scr) return;
    CGDisplayModeRef cur = CGDisplayCopyDisplayMode(id);
    if (!cur) return;
    // Whether the screen is variable-refresh, read now when this host has not switched it: a player's own fixed mode (chosen in System Settings after leaving fullscreen)
    // must not be misread from a leftover variable-refresh flag
    if (!g_match_orig) screen_refresh(scr);
    int32_t cur_id = CGDisplayModeGetIODisplayModeID(cur);
    if (g_match_orig && cur_id == CGDisplayModeGetIODisplayModeID(g_match_orig) && cur_id != g_match_pick) {
        double since = CACurrentMediaTime() - g_match_switched;
        if (since < MATCH_SETTLE_S) {   // this host's switch has not shown yet: look again once it should have, in case no notification comes
            CGDisplayModeRelease(cur);
            if (!g_match_recheck) {
                g_match_recheck = 1;
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)((MATCH_SETTLE_S - since) * NSEC_PER_SEC) + 10000000LL), dispatch_get_main_queue(), ^{ g_match_recheck = 0; screen_match_apply(); });
            }
            return;
        }
        // the screen is at its own mode again with no switch back from this host (macOS or the screen took the switch back): its rate as that mode has it, and the switch is undone
        double own = mode_hz(cur);
        LOG("front end: screen at its own %.0f Hz again %.1f s after this host switched it", own, since);
        if (own > 0) g_screen_fps = g_screen_native_fps = (int)round(own);
        g_screen_variable_refresh = g_match_orig_vrr;
        CGDisplayModeRelease(g_match_orig); g_match_orig = NULL; g_match_pick = 0; g_match_pick_vrr = 0;
        g_match_undone = CACurrentMediaTime();
    }
    double hz = mode_hz(cur);
    // the current mode is variable-refresh: the screen's own mode as screen_refresh saw it; one this host switched to as it chose it (the screen observer may lag), so a
    // fixed mode is never left for the variable one at a rate it already matches
    int vrr = !g_match_orig ? g_screen_variable_refresh : cur_id == g_match_pick ? g_match_pick_vrr : cur_id == CGDisplayModeGetIODisplayModeID(g_match_orig) ? g_match_orig_vrr : 0;
    if (!vrr && (hz <= 0 || hz_multiple(hz, want))) {   // already a multiple, or not known
        if (g_match_orig) { if (hz > 0) g_screen_fps = (int)round(hz); g_screen_variable_refresh = 0; }   // the screen this host switched: keep its fixed-mode state even if the screen observer lags
        CGDisplayModeRelease(cur); return;
    }
    size_t w = CGDisplayModeGetWidth(cur), h = CGDisplayModeGetHeight(cur), pw = CGDisplayModeGetPixelWidth(cur), ph = CGDisplayModeGetPixelHeight(cur);
    CFArrayRef modes = CGDisplayCopyAllDisplayModes(id, (__bridge CFDictionaryRef)@{(__bridge NSString *)kCGDisplayShowDuplicateLowResolutionModes: @YES});
    CGDisplayModeRef pick = NULL; double pick_hz = 0;
    for (CFIndex i = 0; modes && i < CFArrayGetCount(modes); i++) {
        CGDisplayModeRef m = (CGDisplayModeRef)CFArrayGetValueAtIndex(modes, i); double r = mode_hz(m);
        if (CGDisplayModeGetWidth(m) != w || CGDisplayModeGetHeight(m) != h || CGDisplayModeGetPixelWidth(m) != pw || CGDisplayModeGetPixelHeight(m) != ph || !CGDisplayModeIsUsableForDesktopGUI(m)) continue;
        // on a variable-refresh screen only a fixed-rate mode: not the current one, nor one at its rate (the variable mode at the screen's top rate)
        if (vrr && (CGDisplayModeGetIODisplayModeID(m) == cur_id || (hz > 0 && fabs(r - hz) < 0.5))) continue;
        if (hz_multiple(r, want) && r > pick_hz) { pick = m; pick_hz = r; }
    }
    if (front_mac_keep_vrr(match, vrr, want, (int)round(pick_hz), mtl_link_vrr_120_hz(g_screen_fps))) {
        if (kept_id != id || kept_hz != g_screen_fps) {
            kept_id = id; kept_hz = g_screen_fps;
            LOG("front end: variable-refresh screen at %d Hz keeps its mode in fullscreen: the 120 Hz display link paces it (DM_SCREEN_MATCH=1 switches it to a fixed-rate mode)", (int)g_screen_fps);
        }
    } else if (!pick && vrr && (hz <= 0 || hz_multiple(hz, want))) LOG("front end: variable-refresh screen at %.0f Hz has no fixed-rate mode of this size at a multiple of %d Hz: it keeps its rate", hz, want);
    else if (!pick) LOG("front end: screen at %.0f Hz has no mode of this size at a multiple of %d Hz: frames are paced on the nearest refreshes", hz, want);
    else if ((g_match_bounces = g_match_undone > 0 && CACurrentMediaTime() - g_match_undone < MATCH_SETTLE_S ? g_match_bounces + 1 : 0) >= MATCH_BOUNCES) {
        g_match_bounced = 1;
        LOG("front end: screen at %.0f Hz keeps its rate until fullscreen is left or the frame rate changes: the screens took the switch back %d times in a row, and switching it again moves the screens about (DM_SCREEN_MATCH=0 keeps it from the start)", hz, g_match_bounces);
    } else {
        CGError r = screen_set_mode(id, pick);
        LOG("front end: %sscreen at %.0f Hz %s %s%.0f Hz for %d fps in fullscreen (DM_SCREEN_MATCH=0 keeps it)", vrr ? "variable-refresh " : "", hz, r == kCGErrorSuccess ? "switched to" : "could not be switched to", vrr ? "fixed " : "", pick_hz, want);
        if (r == kCGErrorSuccess) {
            g_match_switched = CACurrentMediaTime();
            if (!g_match_orig) { g_match_orig = CGDisplayModeRetain(cur); g_match_id = id; g_match_orig_vrr = vrr; }
            g_match_pick = CGDisplayModeGetIODisplayModeID(pick);
            g_match_pick_vrr = g_match_pick == CGDisplayModeGetIODisplayModeID(g_match_orig) ? g_match_orig_vrr : 0;
            g_screen_fps = (int)round(pick_hz);   // the screen observer may not show the new mode yet: its rate, and whether it is variable (back to the screen's own mode: as that was)
            g_screen_variable_refresh = g_match_pick_vrr;
        }
    }
    if (modes) CFRelease(modes);
    CGDisplayModeRelease(cur);
}
// main thread: on a new frame rate, on entering and leaving fullscreen and on a move to another screen. CGCompleteDisplayConfiguration runs the main run loop until the screens
// are configured, and the window's screen notification can come inside it (before g_match_orig is saved or released): a switch or switch back made inside another ran twice
// (LNPANDY/NX2Apple#1085) or oscillated between modes (PR #3157). A call inside one runs once more after it, from the main queue
static void screen_match_apply(void) {
    static int busy, again;
    if (busy) { again = 1; return; }
    busy = 1; screen_match_once(); busy = 0;
    if (again) {
        again = 0; g_match_pending++;
        dispatch_async(dispatch_get_main_queue(), ^{ screen_match_apply(); g_match_pending--; });
    }
}
void front_screen_match(int fps) {
    if (!g_layer || g_match_want == fps) return;   // no window (a windowless run's main thread runs the guest), or the rate as before
    g_match_want = fps; g_match_pending++;
    dispatch_async(dispatch_get_main_queue(), ^{ screen_match_apply(); g_match_pending--; });
}
// The pointer hides on game input while it is over the picture of the active game window (issue #675): AppKit shows it again when the mouse moves, and when
// the window loses focus. The title bar, other windows and other apps keep theirs; the mouse is the touch screen (DmGameView), and moving it shows the pointer
void front_game_input(void) {
    if (!g_win.isKeyWindow || !NSApp.isActive) return;
    NSView *v = g_win.contentView;
    if (NSPointInRect([v convertPoint:g_win.mouseLocationOutsideOfEventStream fromView:nil], v.bounds)) [NSCursor setHiddenUntilMouseMoves:YES];
}
static int g_merge, g_kbd_own, g_kbd_sep, g_kbd_slot = -1;
static const char g_kbd_owner;
static int kbd_slot_join(const void *owner, const char *name);
static void push(void) {
    int32_t lx, ly, rx, ry;
    key_state_sticks(g_key_state.held, &lx, &ly, &rx, &ry);
    uint64_t btn = key_state_buttons(g_key_state.held);
    if (g_kbd_sep) {
        if (g_kbd_slot >= 0) dm_pad_set_player(g_kbd_slot, btn, lx, ly, rx, ry);
    } else {
        dm_input_set(btn, lx, ly, rx, ry);
    }
}
// fn held with a letter: the arrow and function keys carry the same modifier flag, so the key must be a letter for this to be a Globe shortcut
static int fn_shortcut(NSEvent *e) {
    NSString *s = e.charactersIgnoringModifiers;
    return (e.modifierFlags & NSEventModifierFlagFunction) && s.length == 1 && [[NSCharacterSet letterCharacterSet] characterIsMember:[s characterAtIndex:0]];
}
static ctrl_prompt g_cp; static int g_cp_confirm, g_cp_cancel;   // the controller applet's prompt (front_ctrl_support) and a key pressed in it since its last step
int front_cp_poll(void);
static int dc_handle_key(unsigned short keyCode, int down);
static void on_key(NSEvent *e, int down) {
    if (!g_in.kbd_on) return;
    if (dc_handle_key(e.keyCode, down)) return;
    if (kbd_hid_active()) return;
    unsigned short c = e.keyCode;
    if (cp_blocks_input(g_cp.phase)) {   // the prompt has the keyboard: Return or J (A) is done, Escape or K (B) closes it, no key reaches the game
        if (down && g_cp.phase == CP_OPEN) {
            if (c == 53) g_cp_cancel = 1;
            else if (c == 36) g_cp_confirm = 1;
            else if (g_kbd_sep && g_kbd_slot < 0 && key_map_fn(&g_keys, c) >= 0) g_kbd_slot = kbd_slot_join(&g_kbd_owner, "keyboard");
            else if (c == 40) g_cp_cancel = 1;
            else if (c == 38) g_cp_confirm = 1;
            front_cp_poll();
        }
        return;
    }
    if (!key_state_event(&g_key_state, &g_keys, c, down, (e.modifierFlags & NSEventModifierFlagShift) != 0)) return;
    if (g_kbd_sep && g_kbd_slot < 0 && (!kbd_hid_should_join(down, g_key_state.held) || (g_kbd_slot = kbd_slot_join(&g_kbd_owner, "keyboard")) < 0)) return;
    if (down) front_game_input();
    push();
}

// Display sleep: macOS counts keyboard and mouse input as user activity, not a controller's, so in controller-only play the display dims and locks; the latency
// activity in front_run keeps the system awake, not the display. While the game window is key the display stays awake (NSActivityIdleDisplaySleepDisabled);
// losing focus or being minimized lets it sleep again. An explicit lock or sleep is not held off, and no input is synthesized
static id g_display_activity;
static void display_awake(int on) {
    if (on && !g_display_activity)
        g_display_activity = [NSProcessInfo.processInfo beginActivityWithOptions:NSActivityIdleDisplaySleepDisabled reason:@"NxNative active game window"];
    else if (!on && g_display_activity) { [NSProcessInfo.processInfo endActivity:g_display_activity]; g_display_activity = nil; }
}
// Release only front-end input when the game window loses focus. Controller
// and mouse ownership lives in controllers_mac.m, keyboard state stays here.
static uint32_t g_mac_mouse_btn;   // virtual Switch 2 Nmouse buttons currently held by Mac mouse events
static void hq_close(void);
static void kbd_release(void) {
    key_state_clear(&g_key_state); push();
    kbd_hid_release();
    if (g_mac_mouse_btn || dm_joy_mouse_wanted()) {
        g_mac_mouse_btn = 0;
        dm_host_mouse(0.f, 0.f, 0.f, 0.f, 0, 0, 0, DM_HOST_MOUSE_FLAG_RESET);
    }
    front_controllers_mouse(NULL);
}
static void input_sync(int key, int miniaturized, int modal) {
    int was_kbd = g_in.kbd_on;
    front_mac_input_diff d = front_mac_input_sync(&g_in, key, miniaturized, modal);
    if (d.kbd_release) kbd_release();
    else if (!was_kbd && g_in.kbd_on) kbd_hid_reread();
    front_controllers_window(key);
    front_controllers_miniaturized(miniaturized);
    front_controllers_modal(modal);
}
static void (^g_sync_hold)(void);   // main thread: syncs minimize/focus-pause hold state across window and modal changes
static void input_modal_begin(void) {
    hq_close();
    [NSCursor setHiddenUntilMouseMoves:NO];
    display_awake(0);
    g_text_box = 1;
    input_sync(g_win ? g_win.isKeyWindow : 0, g_win ? g_win.miniaturized : 0, 1);
    if (g_mac_mouse_btn || dm_joy_mouse_wanted()) {
        g_mac_mouse_btn = 0;
        dm_host_mouse(0.f, 0.f, 0.f, 0.f, 0, 0, 0, DM_HOST_MOUSE_FLAG_RESET);
    }
    front_controllers_mouse(NULL);
    if (g_sync_hold) g_sync_hold();
}
static void input_modal_end(void) {
    g_text_box = 0;
    int key = g_win && g_win.isKeyWindow;
    int minimized = g_win && g_win.miniaturized;
    display_awake(key);
    input_sync(key, minimized, 0);
    if (!key && !minimized && !g_focus_keep) dm_focus_set(2);
    if (g_sync_hold) g_sync_hold();
}
// Quit with the Home button (home_quit.h, LNPANDY/NX2Apple#336): held for 2 s it opens the prompt (home_quit_mac.h) over the game's view, A quits through the same path as ⌘Q
// (NSApp terminate, so the save writer and the other exit handlers run as there), B or Home closes it. While the prompt is open the game is told it lost the focus, as the
// Switch's HOME menu does, and gets no controller input or touch; the keyboard and ⌘Q work as always. DM_HOME_QUIT=0 turns it off.
// A short press opens the Home menu (LNPANDY/NX2Apple#952) the same way: Resume, Back to console mode (DM_HOME_MENU_LAUNCHER=1) and Quit, which opens the prompt.
// Back to console mode pauses the game as a minimized window is paused and hides it (bg_enter below). DM_HOME_MENU=0 turns the menu off
static home_quit g_hq;
static int g_hq_on;
static hq_disconnect g_dc;
static int g_dc_suspended;
static NSTimer *g_hq_timer;   // while anything is shown or Home is held: the time runs on, and pads that report only some buttons on their own are read
static NSView *g_hq_hold, *g_hq_prompt, *g_hq_menu; static CAShapeLayer *g_hq_ring;
static int g_hq_menu_sel = -1;   // the selection g_hq_menu was built with
static char g_hq_text[HQ_TEXTS][256];
static void bg_enter(void);
static void dc_suspend_set(int on);
static void dc_resume_now(const char *why);
static void hq_changed(hq_phase was, hq_phase now, GCController *holder);
static void hq_tick(void);
static void hq_start(void) {
    g_hq.no_hold = !hq_enabled(getenv("DM_HOME_QUIT"));
    g_hq.menu = hq_enabled(getenv("DM_HOME_MENU"));
    g_hq.launcher = hq_launcher(getenv("DM_HOME_MENU_LAUNCHER"));
    g_hq_on = !g_hq.no_hold || g_hq.menu;
    hq_disconnect_init(&g_dc, getenv("DM_DISCONNECT_PAUSE"));
    char title[256]; snprintf(title, sizeof title, "Quit %s?", dm_profile()->name);
    const char *def[HQ_TEXTS] = {"Keep holding to quit", title, "Unsaved progress will be lost.", "Quit", "Cancel", "Resume", "Back to console mode", dm_profile()->name};
    const char *text = getenv("DM_HOME_QUIT_TEXT");   // a front end's, in the player's language: one line per text, in home_quit.h's order
    for (int i = 0; i < HQ_TEXTS; i++) hq_text_line(text, i, def[i], g_hq_text[i], sizeof g_hq_text[i]);
    dm_mac_l10n_apply_hq_texts(text, g_hq_text, dm_profile()->name);
    LOG("front end: hold the Home button to quit %s", !g_hq.no_hold ? "is on" : "is off (DM_HOME_QUIT=0)");
    LOG("front end: a short press of Home opens the Home menu %s%s", g_hq.menu ? "(on)" : "is off (DM_HOME_MENU=0)",
        g_hq.menu ? (g_hq.launcher ? ", with Back to console mode (DM_HOME_MENU_LAUNCHER=1)" : ", without Back to console mode") : "");
    LOG("front end: auto-pause on controller disconnect %s", g_dc.enabled ? "is on (3 s)" : "is off (DM_DISCONNECT_PAUSE=0)");
}
// The Home button setting for apps (macOS 27), once, when the first controller is there (GameController reads it only while one is connected): "system" in the log
// explains a hold that does nothing, since the system keeps Home whatever the host asks. A front end reads the setting itself (GCControllerHomeButtonSettingsManager)
static void hq_log_setting(void) {
#if defined(__MAC_27_0)
    if (@available(macOS 27.0, *)) {
        static int done; if (done) return;
        int any = 0; for (GCController *c in GCController.controllers) if (c.extendedGamepad) any = 1;
        if (!any) return;
        done = 1;
        GCControllerHomeButtonSettingCustomizationStatus by = GCControllerHomeButtonSettingCustomizationDefault; NSError *err = nil;
        GCControllerHomeButtonSettingInAppAction v = [[GCControllerHomeButtonSettingsManager new] readControllerHomeButtonInAppAction:&by withError:&err];
        LOG("front end: Home button in apps: %s (%s)%s%s", hq_in_app_name((long)v), by == GCControllerHomeButtonSettingCustomizationUser ? "set by the player" : "the system's default",
            err ? ", " : "", err ? err.localizedDescription.UTF8String : "");
    }
#endif
}
static void hq_fade(NSView *v, int in) {
    if (!v) return;
    if (in) v.alphaValue = 0;
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *ctx) { ctx.duration = 0.18; v.animator.alphaValue = in ? 1 : 0; }
                        completionHandler:^{ if (!in) [v removeFromSuperview]; }];
}
static void hq_tick(void) {   // the timer runs while a phase needs it
    hq_phase p = g_hq.phase;
    int want = (g_hq_on || g_dc.paused || p == HQ_SETTLE) && (p == HQ_HOLDING || p == HQ_PROMPT || p == HQ_MENU || p == HQ_SETTLE);
    if (want && !g_hq_timer) g_hq_timer = [NSTimer scheduledTimerWithTimeInterval:1.0 / 60 repeats:YES block:^(NSTimer *t) { (void)t; front_home_poll(); }];
    else if (!want && g_hq_timer) { [g_hq_timer invalidate]; g_hq_timer = nil; }
}
static void hq_hide_hold(void) { [g_hq_hold removeFromSuperview]; g_hq_hold = nil; g_hq_ring = nil; }
static void hq_hide_prompt(void) { hq_fade(g_hq_prompt, 0); g_hq_prompt = nil; }
static void hq_hide_menu(void) { hq_fade(g_hq_menu, 0); g_hq_menu = nil; g_hq_menu_sel = -1; }
static NSString *hq_a_symbol(GCController *holder) {
    GCExtendedGamepad *g = holder.extendedGamepad;
    if (!g) for (GCController *c in GCController.controllers) if ((g = c.extendedGamepad)) break;
    return g.buttonA.sfSymbolsName;
}
static void hq_menu_choose_row(NSInteger idx) {
    if (g_hq.phase != HQ_MENU) return;
    int rows[HQ_ROWS], n = hq_menu_rows(&g_hq, rows);
    if (idx < 0 || idx >= n) return;
    int row = rows[idx];
    if (row == HQ_ROW_RESUME) {
        if (g_dc.paused) { dc_resume_now("Resume clicked"); return; }
        hq_phase was = g_hq.phase;
        g_hq.phase = HQ_SETTLE;
        hq_changed(was, HQ_SETTLE, nil);
        hq_tick();
        front_home_poll();
    } else if (row == HQ_ROW_CONSOLE) {
        hq_phase was = g_hq.phase;
        g_hq.phase = HQ_PAUSED;
        hq_changed(was, HQ_PAUSED, nil);
        hq_tick();
    } else if (row == HQ_ROW_QUIT) {
        hq_phase was = g_hq.phase;
        g_hq.phase = HQ_PROMPT; g_hq.a_up = 1; g_hq.b_up = 1;
        hq_changed(was, HQ_PROMPT, nil);
        hq_tick();
    }
}
// The menu, built again when the selection moves (no fade then)
static void hq_show_menu(GCController *holder) {
    if (g_hq_menu && g_hq_menu_sel == g_hq.sel) return;
    int rows[HQ_ROWS], n = hq_menu_rows(&g_hq, rows);
    NSMutableArray<NSString *> *labels = [NSMutableArray new];
    for (int i = 0; i < n; i++) [labels addObject:@(g_hq_text[rows[i] == HQ_ROW_RESUME ? HQ_TEXT_RESUME : rows[i] == HQ_ROW_CONSOLE ? HQ_TEXT_CONSOLE : HQ_TEXT_QUIT])];
    NSView *cv = g_win.contentView, *v = hq_menu_view_click(cv.bounds, @(g_hq_text[HQ_TEXT_MENU_TITLE]), labels, g_hq.sel, hq_a_symbol(holder), ^(NSInteger idx) {
        hq_menu_choose_row(idx);
    });
    [cv addSubview:v];
    if (g_hq_menu) [g_hq_menu removeFromSuperview]; else hq_fade(v, 1);
    g_hq_menu = v; g_hq_menu_sel = g_hq.sel;
}
static void hq_changed(hq_phase was, hq_phase now, GCController *holder) {
    if (was == HQ_HOLDING) hq_hide_hold();
    NSView *cv = g_win.contentView;
    switch (now) {
    case HQ_HOLDING:
        break;
    case HQ_PROMPT: {
        if (was == HQ_MENU) hq_hide_menu();
        front_controllers_quit_prompt(1);
        dm_focus_set(2);
        GCExtendedGamepad *g = holder.extendedGamepad;
        g_hq_prompt = hq_prompt_view(cv.bounds, @(g_hq_text[HQ_TEXT_TITLE]), @(g_hq_text[HQ_TEXT_NOTE]), @(g_hq_text[HQ_TEXT_QUIT]), @(g_hq_text[HQ_TEXT_CANCEL]),
                                     g ? g.buttonA.sfSymbolsName : hq_a_symbol(nil), g.buttonB.sfSymbolsName);
        [cv addSubview:g_hq_prompt]; hq_fade(g_hq_prompt, 1);
        LOG("front end: %s, quit prompt open", was == HQ_MENU ? "Quit chosen in the Home menu" : "Home held");
        break;
    }
    case HQ_MENU:
        front_controllers_quit_prompt(1);
        dm_focus_set(2);
        hq_show_menu(holder);
        LOG("front end: Home pressed, Home menu open");
        break;
    case HQ_SETTLE:
        if (g_dc.paused || g_dc_suspended) { hq_disconnect_resume(&g_dc); dc_suspend_set(0); }
        hq_hide_prompt(); hq_hide_menu();
        if ((g_win.isKeyWindow && NSApp.active) || g_focus_keep) dm_focus_set(1); else dm_focus_set(2);
        LOG("front end: %s closed, the game goes on", was == HQ_MENU ? "Home menu" : "quit prompt");
        break;
    case HQ_IDLE:
        if (was == HQ_SETTLE) front_controllers_quit_prompt(0);   // the game reads the controllers again, as they are now
        break;
    case HQ_QUIT:
        if (g_dc.paused || g_dc_suspended) { hq_disconnect_resume(&g_dc); dc_suspend_set(0); }
        LOG("front end: quit from the Home button prompt");
        [NSApp terminate:nil];   // as ⌘Q
        break;
    case HQ_PAUSED:
        hq_hide_menu();
        bg_enter();
        break;
    }
}
void front_home_poll(void) {
    static int busy; if ((!g_hq_on && !g_dc.paused && g_hq.phase != HQ_SETTLE) || !g_win || !g_in.pad_on || busy) return;
    busy = 1;
    int home, a, b, up, down; GCController *holder = front_controllers_quit_buttons(&home, &a, &b);
    front_controllers_menu_dirs(&up, &down);
    double now = CACurrentMediaTime();
    hq_phase was = g_hq.phase, ph = hq_step_nav(&g_hq, now, home, a, b, up, down);
    if (ph != was) hq_changed(was, ph, holder);
    else if (ph == HQ_MENU) hq_show_menu(holder);   // the selection may have moved
    double fill = hq_ring(&g_hq, now);
    if (fill >= 0) {
        if (!g_hq_hold) { NSView *cv = g_win.contentView; CAShapeLayer *ring = nil; g_hq_hold = hq_hold_view(cv.bounds, @(g_hq_text[HQ_TEXT_HOLD]), &ring); g_hq_ring = ring; [cv addSubview:g_hq_hold]; hq_fade(g_hq_hold, 1); }
        hq_hold_set(g_hq_ring, fill);
    }
    hq_tick();
    busy = 0;
}
static void hq_close(void) {
    if (g_hq.phase == HQ_IDLE || g_hq.phase == HQ_QUIT || g_hq.phase == HQ_PAUSED || g_dc.paused) return;   // a paused game stays paused while the player pairs a controller
    if (g_hq.phase == HQ_PROMPT) LOG("front end: quit prompt closed, the window lost the focus");
    if (g_hq.phase == HQ_MENU) LOG("front end: Home menu closed, the window lost the focus");
    hq_cancel(&g_hq); hq_hide_hold(); hq_hide_prompt(); hq_hide_menu(); hq_tick();
    front_controllers_quit_prompt(0);
}

// Back to console mode (LNPANDY/NX2Apple#952): the game is paused as a minimized window is (input released, focus 3, audio and graphics suspended), leaves full screen
// so its Space goes away, hands the activation to the launcher (DM_LAUNCHER_BUNDLE_ID) and hides. It resumes as a restored window does when it is active again (the
// launcher activates it, the Dock, ⌘Tab) or when the launcher posts org.nxnative.resume.<pid>; org.nxnative.quit.<pid> quits as ⌘Q. The state goes out as log lines
// ("front end: paused in the background", "front end: resumed") and as the distributed notifications org.nxnative.paused.<pid> and org.nxnative.resumed.<pid>
static int g_bg;               // 0 playing, 1 going to the background (leaving full screen), 2 paused and hidden
static int g_bg_full;          // the window was in full screen: it goes back to it on resume
static int g_bg_exiting_fs;    // 1 while leaving full screen for bg_enter before DidExitFullScreen arrives
static int g_bg_want_fs;       // 1 while a resumed full-screen window still owes its return to full screen
static uint64_t g_bg_gen;      // bumped on every bg_enter and bg_resume so stale timers and observers do nothing
static id g_bg_exit_obs;       // NSWindowDidExitFullScreenNotification observer while leaving full screen
static void bg_post(const char *what) {
    NSString *name = [NSString stringWithFormat:@"org.nxnative.%s.%d", what, (int)getpid()];
    [NSDistributedNotificationCenter.defaultCenter postNotificationName:name object:nil userInfo:nil deliverImmediately:YES];
}
static void bg_clear_exit_obs(void) {
    if (g_bg_exit_obs) { [NSNotificationCenter.defaultCenter removeObserver:g_bg_exit_obs]; g_bg_exit_obs = nil; }
}
static void bg_schedule_fullscreen(NSWindow *win, uint64_t gen) {
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC / 4), dispatch_get_main_queue(), ^{
        if (g_bg || g_bg_gen != gen || g_bg_exiting_fs) return;
        g_bg_want_fs = 0;
        if (win.styleMask & NSWindowStyleMaskFullScreen) return;
        LOG("front end: background: back to full screen");
        [win toggleFullScreen:nil];
    });
}
static void bg_hide(uint64_t gen) {
    if (g_bg != 1 || g_bg_gen != gen) return;   // resumed or superseded meanwhile
    const char *bid = getenv("DM_LAUNCHER_BUNDLE_ID");
    if (bid && *bid) {
        NSRunningApplication *l = [NSRunningApplication runningApplicationsWithBundleIdentifier:@(bid)].firstObject;
        if (l) {
            [NSApp yieldActivationToApplication:l];
            BOOL ok = [l activateFromApplication:NSRunningApplication.currentApplication options:NSApplicationActivateAllWindows];
            LOG("front end: background: launcher %s %s", bid, ok ? "activated" : "did not take the activation");
        } else {
            NSURL *u = [NSWorkspace.sharedWorkspace URLForApplicationWithBundleIdentifier:@(bid)];
            LOG("front end: background: launcher %s is not running, %s", bid, u ? "opening it" : "and not installed");
            if (u) [NSWorkspace.sharedWorkspace openApplicationAtURL:u configuration:[NSWorkspaceOpenConfiguration configuration] completionHandler:nil];
        }
    } else LOG("front end: background: no DM_LAUNCHER_BUNDLE_ID, macOS shows the app behind the game");
    [NSApp hide:nil];
    g_bg = 2;
    LOG("front end: background: game hidden");
    LOG("front end: paused in the background");
    bg_post("paused");
}
static void bg_enter(void) {
    if (g_bg) return;
    NSWindow *win = g_win;
    uint64_t gen = ++g_bg_gen;
    int in_fs = (win.styleMask & NSWindowStyleMaskFullScreen) != 0;
    g_bg = 1; g_bg_full = in_fs || g_bg_want_fs; g_bg_want_fs = 0;
    LOG("front end: Home menu: back to console mode, pausing the game");
    int already_suspended = g_dc_suspended;
    g_dc_suspended = 0;
    hq_disconnect_resume(&g_dc);
    hq_close();   // leaves HQ_PAUSED alone
    [NSCursor setHiddenUntilMouseMoves:NO];
    display_awake(0);
    input_sync(0, 1, g_text_box);
    dm_focus_set(3);
    if (!already_suspended) { dm_audio_suspend(1); dm_gfx_suspend(1); }
    LOG("front end: background: input released, focus 3, audio and graphics suspended");
    if (!in_fs && !g_bg_exiting_fs) { bg_clear_exit_obs(); bg_hide(gen); return; }
    LOG("front end: background: leaving full screen first");
    int already_exiting = g_bg_exiting_fs;
    g_bg_exiting_fs = 1;
    bg_clear_exit_obs();
    g_bg_exit_obs = [NSNotificationCenter.defaultCenter addObserverForName:NSWindowDidExitFullScreenNotification object:win queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *n) {
        (void)n;
        bg_clear_exit_obs();
        g_bg_exiting_fs = 0;
        if (g_bg == 1) { bg_hide(g_bg_gen); return; }
        if (!g_bg && g_bg_want_fs) bg_schedule_fullscreen(win, g_bg_gen);
    }];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 3 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        if (g_bg != 1 || g_bg_gen != gen) return;
        bg_clear_exit_obs();
        g_bg_exiting_fs = 0;
        bg_hide(gen);
    });   // a refused exit does not keep the game on screen
    if (!already_exiting) [win toggleFullScreen:nil];
}
static void bg_resume(const char *why) {
    if (!g_bg) return;
    NSWindow *win = g_win;
    uint64_t gen = ++g_bg_gen;
    int full = g_bg_full; g_bg = 0; g_bg_want_fs = full;
    LOG("front end: background: resuming (%s)", why);
    if (NSApp.hidden) [NSApp unhide:nil];
    dm_gfx_suspend(0); dm_audio_suspend(0); dm_focus_set(2);   // as a restored window, focus 1 follows when the window is key
    hq_resumed(&g_hq); hq_tick();   // the game gets the controllers once Home, A and B are up
    [win makeKeyAndOrderFront:nil];
    if (!NSApp.active) [NSApp activate];
    if (win.isKeyWindow && NSApp.active) { if (!g_text_box) display_awake(1); input_sync(1, win.miniaturized, g_text_box); dm_focus_set(1); front_home_poll(); }
    else input_sync(win.isKeyWindow, win.miniaturized, g_text_box);
    if (full) {
        if (g_bg_exiting_fs) {
            // Leaving full screen takes ~0.6 s and keeps NSWindowStyleMaskFullScreen set until DidExitFullScreen arrives.
            // Keep g_bg_exit_obs armed so it re-enters full screen once the exit animation settles, with a 3 s guard if refused.
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 3 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
                if (g_bg || g_bg_gen != gen || !g_bg_exiting_fs) return;
                bg_clear_exit_obs();
                g_bg_exiting_fs = 0;
                if (g_bg_want_fs && !(win.styleMask & NSWindowStyleMaskFullScreen)) bg_schedule_fullscreen(win, gen);
                else g_bg_want_fs = 0;
            });
        } else if (!(win.styleMask & NSWindowStyleMaskFullScreen)) {
            bg_schedule_fullscreen(win, gen);
        } else {
            g_bg_want_fs = 0;
        }
    }
    LOG("front end: resumed");
    bg_post("resumed");
}
static void bg_start(void) {
    NSNotificationCenter *nc = NSNotificationCenter.defaultCenter;
    [nc addObserverForName:NSApplicationDidBecomeActiveNotification object:NSApp queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *n) { (void)n; if (g_bg == 2) bg_resume("the game is active again"); }];
    [nc addObserverForName:NSApplicationDidUnhideNotification object:NSApp queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *n) { (void)n; if (g_bg == 2) bg_resume("the game is shown again"); }];
    NSDistributedNotificationCenter *dc = NSDistributedNotificationCenter.defaultCenter;
    int pid = (int)getpid();
    [dc addObserverForName:[NSString stringWithFormat:@"org.nxnative.resume.%d", pid] object:nil queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *n) {
        (void)n;
        if (g_bg) { bg_resume("the launcher asked"); return; }
        LOG("front end: the launcher asked to resume, the game is not paused: bringing it to the front");
        if (NSApp.hidden) [NSApp unhide:nil];
        [g_win makeKeyAndOrderFront:nil]; [NSApp activate];
    }];
    [dc addObserverForName:[NSString stringWithFormat:@"org.nxnative.quit.%d", pid] object:nil queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *n) {
        (void)n;
        LOG("front end: quit asked by the launcher%s", (g_bg || g_dc_suspended) ? " (paused: audio and graphics resumed for the exit)" : "");
        if (g_bg || g_dc_suspended) { g_dc_suspended = 0; hq_disconnect_resume(&g_dc); dm_gfx_suspend(0); dm_audio_suspend(0); }   // the exit handlers run as after ⌘Q, with nothing held suspended
        [NSApp terminate:nil];
    }];
    LOG("front end: launcher requests: org.nxnative.resume.%d and org.nxnative.quit.%d", pid, pid);
}
static void dc_suspend_set(int on) {
    if (on == g_dc_suspended) return;
    g_dc_suspended = on;
    if (g_bg || g_win.miniaturized) return;
    if (on) { dm_audio_suspend(1); dm_gfx_suspend(1); }
    else { dm_gfx_suspend(0); dm_audio_suspend(0); }
}
static void dc_resume_now(const char *why) {
    if (!g_dc.paused && !g_dc_suspended) return;
    hq_disconnect_resume(&g_dc);
    dc_suspend_set(0);
    LOG("front end: controller disconnect pause ended (%s)", why);
    if (g_hq.phase == HQ_MENU) {
        if (g_win.isKeyWindow && NSApp.active) {
            hq_phase was = g_hq.phase;
            g_hq.phase = HQ_SETTLE;
            hq_changed(was, HQ_SETTLE, nil);
            hq_tick();
            front_home_poll();
        } else {
            g_hq.phase = HQ_IDLE;
            hq_hide_menu();
            hq_tick();
            front_controllers_quit_prompt(0);
            if (!g_bg && !g_win.miniaturized) dm_focus_set(2);
        }
    } else if (g_hq.phase == HQ_PROMPT) {
        if (!g_bg && !g_win.miniaturized) dm_focus_set(2);
    } else if (!g_bg && !g_win.miniaturized && g_win.isKeyWindow && NSApp.active) {
        dm_focus_set(1);
    }
}
static int dc_handle_key(unsigned short keyCode, int down) {
    if (g_hq.phase == HQ_PROMPT) {
        if (!down) return 1;
        if (keyCode == 53) {   // Escape cancels the quit prompt (and ends disconnect pause if active)
            hq_phase was = g_hq.phase;
            g_hq.phase = HQ_SETTLE;
            hq_changed(was, HQ_SETTLE, nil);
            hq_tick();
            front_home_poll();
        } else if (keyCode == 36) {   // Return confirms Quit
            hq_phase was = g_hq.phase;
            g_hq.phase = HQ_QUIT;
            hq_changed(was, HQ_QUIT, nil);
        }
        return 1;
    }
    if (!g_dc.paused) return 0;
    if (down && (keyCode == 53 || keyCode == 36 || keyCode == 49)) dc_resume_now("keyboard resume");
    return 1;
}
static void dc_count_changed(int count) {
    hq_disconnect_action act = hq_disconnect_update(&g_dc, count, CACurrentMediaTime());
    if (act == HQ_DC_ARM) {
        uint64_t gen = g_dc.gen;
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(HQ_DISCONNECT_S * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
            if (!g_win || g_bg || g_win.miniaturized || g_hq.phase == HQ_QUIT || g_hq.phase == HQ_PAUSED) {
                if (g_dc.pending && g_dc.gen == gen) { g_dc.pending = 0; g_dc.gen++; }
                return;
            }
            if (hq_disconnect_due(&g_dc, gen, front_controllers_connected_count()) != HQ_DC_PAUSE) return;
            LOG("front end: all controllers disconnected for %.0f s, pausing the game", HQ_DISCONNECT_S);
            if (g_hq.phase != HQ_MENU && g_hq.phase != HQ_PROMPT) {
                hq_phase was = g_hq.phase;
                g_hq.phase = HQ_MENU; g_hq.sel = 0; g_hq.a_up = 1; g_hq.b_up = 1;
                hq_changed(was, HQ_MENU, nil);
                hq_tick();
            }
            dm_focus_set(3);
            dc_suspend_set(1);
        });
    } else if (act == HQ_DC_RESUME) {
        dc_resume_now("controller reconnected");
    }
}
// The controller applet's prompt (front.h front_ctrl_support, ctrl_prompt.h; GitHub issue #1640): the game asked for more players than it sees, and the game's thread waits while
// the prompt is up over the game, as the Switch's player screen. A controller that joins meanwhile is a player at once (its first button with DM_PAD_PRESS_TO_JOIN, its
// connection without), and the count on the card follows. A and B are GameController's buttonA and buttonB on any controller, as the Home prompt's (a raw HID pad's A and B,
// pad_hid_mac.h); the press that makes a controller join does not count. Return or J is done, Escape or K closes it. The game gets no controller, keyboard or mouse input
// while it is up, nor until the A or B that closed it is let go. A front end passes the texts in the player's language as DM_CTRL_PROMPT_TEXT (cp_text)
static NSView *g_cp_view; static dispatch_semaphore_t g_cp_done; static int g_cp_ok, g_cp_shown_joined = -1, g_cp_shown_on = -1;
static void cp_buttons_all(int *a, int *b) {
    front_controllers_applet_buttons(a, b);
    kbd_hid_ab(a, b);
}
static int cp_waiting_all(void) {
    if (g_merge) return 0;
    int n = front_controllers_waiting() + kbd_hid_waiting();
    if (g_kbd_sep && g_kbd_slot < 0) n++;
    return n;
}
static void cp_show(void) {   // the card, built again when its count or its done action changes
    int on = cp_can_confirm(&g_cp);
    if (g_cp_view && g_cp_shown_joined == g_cp.joined && g_cp_shown_on == on) return;
    const char *env = getenv("DM_CTRL_PROMPT_TEXT"); char t[CP_TEXTS][256];
    for (int i = 0; i < CP_TEXTS; i++) cp_text(env, i, &g_cp, t[i], sizeof t[i]);
    GCExtendedGamepad *g = nil; for (GCController *c in GCController.controllers) if ((g = c.extendedGamepad)) break;
    NSView *cv = g_win.contentView, *v = hq_card_view(cv.bounds, @(t[CP_TEXT_TITLE]), [NSString stringWithFormat:@"%s\n%s", t[CP_TEXT_HINT], t[CP_TEXT_COUNT]], @(t[CP_TEXT_DONE]),
                                                   @(t[CP_TEXT_CANCEL]), g.buttonA.sfSymbolsName, g.buttonB.sfSymbolsName, on);
    if (g_cp_view) [g_cp_view removeFromSuperview];
    [cv addSubview:v]; if (!g_cp_view) hq_fade(v, 1);
    g_cp_view = v; g_cp_shown_joined = g_cp.joined; g_cp_shown_on = on;
}
// One step of the prompt (a button, a key, a controller joining, coming or going), called by controllers_mac.m on each input and on each connection change; returns whether it keeps
// the game's input
int front_cp_poll(void) {
    if (g_cp.phase == CP_IDLE) return 0;
    int a, b, joined = dm_players_reported(); cp_buttons_all(&a, &b);
    int confirm = g_cp_confirm, cancel = g_cp_cancel; g_cp_confirm = g_cp_cancel = 0;
    cp_phase was = g_cp.phase, ph = cp_step(&g_cp, joined, cp_waiting_all(), a, b, confirm, cancel);
    if (was == CP_OPEN && ph == CP_OPEN) cp_show();
    if (was == CP_OPEN && ph != CP_OPEN) {
        hq_fade(g_cp_view, 0); g_cp_view = nil;
        LOG("front end: controller prompt closed: %d players (%s)", joined, g_cp.ok ? "done" : "canceled");
        g_cp_ok = g_cp.ok; dispatch_semaphore_signal(g_cp_done);
        ph = cp_step(&g_cp, joined, 0, a, b, 0, 0);   // nothing held: the game has its input at once
    }
    if (ph == CP_IDLE) { front_controllers_applet(0); return 0; }   // each controller read as it is now
    return 1;
}
int front_ctrl_support(int min, int max) {
    if (!g_layer) return -1;
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    dispatch_async(dispatch_get_main_queue(), ^{
        key_state_clear(&g_key_state); push();   // nothing the game held stays pressed while the prompt has the input
        kbd_hid_release();
        front_controllers_mouse(NULL);
        front_controllers_applet(1);
        int a, b; cp_buttons_all(&a, &b);
        g_cp_done = done; cp_open(&g_cp, min, max, dm_players_reported(), a, b);
        LOG("front end: controller prompt open: %d to %d players wanted, %d in, %d controllers waiting to join", min, max, g_cp.joined, cp_waiting_all());
        cp_show(); front_cp_poll();
    });
    dispatch_semaphore_wait(done, DISPATCH_TIME_FOREVER);
    return g_cp_ok;
}
static int kbd_slot_of(const void *owner) { return front_controllers_kbd_slot_of(owner); }
static int kbd_slot_join(const void *owner, const char *name) { return front_controllers_kbd_slot_join(owner, name); }
static void kbd_slot_leave(const void *owner, int p) { front_controllers_kbd_slot_leave(owner, p); }
static int kbd_can_input(void) { return g_in.kbd_on; }
static cp_phase kbd_prompt_phase(void) { return g_cp.phase; }
static void kbd_prompt_key(int confirm, int cancel) { if (cancel) g_cp_cancel = 1; else if (confirm) g_cp_confirm = 1; front_cp_poll(); }
static void kbd_publish(int p, uint64_t btn, int32_t lx, int32_t ly, int32_t rx, int32_t ry) { dm_pad_set_player(p, btn, lx, ly, rx, ry); }
static void pads_reassign(void) {
    if (g_merge) return;
    key_state_clear(&g_key_state); push();
    kbd_hid_release_keys(0);   // keep live Command/Shift state so ⌘⇧P (or a follow-up shortcut) cannot leak or rejoin
    g_kbd_slot = -1;
    front_controllers_reassign();
}
static void kbd_player_start(void) {
    const char *e = getenv("DM_PAD_MERGE"); g_merge = e && atoi(e);
    e = getenv("DM_KBD_PLAYER");
    g_kbd_own = !g_merge && e && !strcmp(e, "own");
    int kbd_sep = !g_merge && e && !strcmp(e, "separate");
    int kbd_each = !g_merge && e && !strcmp(e, "each");
    int indep_kbd = 0;
    if (kbd_each) {
        static const kbd_hid_front kf = {kbd_slot_of, kbd_slot_join, kbd_slot_leave, kbd_can_input, kbd_prompt_phase, front_cp_poll, kbd_prompt_key, front_game_input, kbd_publish, &g_keys};
        indep_kbd = kbd_hid_start(&kf);
    }
    g_kbd_sep = kbd_sep || (kbd_each && !indep_kbd);
    LOG("front end: %s", g_merge ? "every controller is player 1 (DM_PAD_MERGE)" : indep_kbd ? "each keyboard and each controller a player of its own (DM_KBD_PLAYER=each)"
                                                                           : g_kbd_sep ? "all keyboards share one separate player, joining on first mapped key press (DM_KBD_PLAYER=separate)"
                                                                           : g_kbd_own ? "the keyboard is player 1, each controller a player of its own from player 2 on (DM_KBD_PLAYER=own)"
                                                                           : "each controller is a player of its own, the keyboard plays with player 1");
}

// Mouse as a single-point touchscreen (front.h dm_touch_set): left button down / drag = finger 0, release = lifted. The content view takes the clicks,
// not a window-wide event monitor, so clicks on the title bar, the window buttons and the resize edges still reach AppKit.
// The picture's width / height (front.h front_picture_shape; 16:9 until the first present), which the present fits into the view
static _Atomic double g_picture_aspect = 16.0 / 9.0;
void front_picture_shape(int w, int h) { if (w > 0 && h > 0) g_picture_aspect = (double)w / h; }
@interface DmGameView : NSView
@property(nonatomic) BOOL pauseOnFocusLoss;
@property(nonatomic, copy) void (^syncWindowHold)(BOOL, BOOL, BOOL);
@end
@implementation DmGameView
- (void)togglePauseOnFocusLoss:(NSMenuItem *)sender {
    self.pauseOnFocusLoss = !self.pauseOnFocusLoss;
    sender.state = self.pauseOnFocusLoss ? NSControlStateValueOn : NSControlStateValueOff;
    if (self.syncWindowHold) self.syncWindowHold(self.pauseOnFocusLoss, self.window.isKeyWindow, self.window.miniaturized);
}
- (void)toggleStickMotion:(NSMenuItem *)sender {
    int enabled = !dm_stick_motion_enabled();
    dm_stick_motion_set(enabled);
    sender.state = enabled ? NSControlStateValueOn : NSControlStateValueOff;
}
- (void)reassignPlayers:(NSMenuItem *)sender {
    (void)sender;
    pads_reassign();
}
- (BOOL)validateMenuItem:(NSMenuItem *)item {
    if (item.action == @selector(toggleStickMotion:)) item.state = dm_stick_motion_enabled() ? NSControlStateValueOn : NSControlStateValueOff;
    if (item.action == @selector(reassignPlayers:)) return !g_merge;
    return YES;
}
- (BOOL)picturePoint:(NSEvent *)e nx:(float *)nx ny:(float *)ny {
    NSPoint p = [self convertPoint:e.locationInWindow fromView:nil]; NSSize b = self.bounds.size;
    double w = b.width, h = b.height;
    if (w <= 0 || h <= 0) return NO;
    double a = g_picture_aspect;   // the centered picture the present fits into the view (16:9, or a taller one under DM_SCREEN_ASPECT)
    if (w / h > a) w = h * a; else h = w / a;
    double x0 = (b.width - w) / 2, y0 = (b.height - h) / 2;
    *nx = (float)fmin(fmax((p.x - x0) / w, 0), 0.999);
    *ny = (float)fmin(fmax(1 - (p.y - y0) / h, 0), 0.999);   // AppKit view origin is bottom left, touchscreen / Nmouse origin is top left
    return YES;
}
- (void)sendNmouse:(NSEvent *)e wheelX:(int)wx wheelY:(int)wy {
    if (!g_in.kbd_on || !dm_joy_mouse_wanted()) return;
    float nx, ny;
    if (![self picturePoint:e nx:&nx ny:&ny]) return;
    dm_host_mouse(nx, ny, (float)e.deltaX, (float)e.deltaY, wx, wy, g_mac_mouse_btn,
                  DM_HOST_MOUSE_FLAG_ABS | DM_HOST_MOUSE_FLAG_REL | DM_HOST_MOUSE_FLAG_SURFACE);
}
- (void)mouseMoved:(NSEvent *)e { [self sendNmouse:e wheelX:0 wheelY:0]; }
- (void)mouseDown:(NSEvent *)e {
    if (!g_in.kbd_on) return;
    g_mac_mouse_btn |= DM_HOST_MOUSE_LEFT;
    [self mouseDragged:e];
}
- (void)mouseDragged:(NSEvent *)e {
    if (!g_in.kbd_on) return;
    float nx, ny;
    if (![self picturePoint:e nx:&nx ny:&ny]) return;
    if (dm_joy_mouse_wanted()) {
        dm_host_mouse(nx, ny, (float)e.deltaX, (float)e.deltaY, 0, 0, g_mac_mouse_btn,
                      DM_HOST_MOUSE_FLAG_ABS | DM_HOST_MOUSE_FLAG_REL | DM_HOST_MOUSE_FLAG_SURFACE);
    }
    dm_touch t = {0, nx, ny};
    front_controllers_mouse(&t);
}
- (void)mouseUp:(NSEvent *)e {
    g_mac_mouse_btn &= ~DM_HOST_MOUSE_LEFT;
    [self sendNmouse:e wheelX:0 wheelY:0];
    front_controllers_mouse(NULL);
}
- (void)rightMouseDown:(NSEvent *)e { if (!g_in.kbd_on) return; g_mac_mouse_btn |= DM_HOST_MOUSE_RIGHT; [self sendNmouse:e wheelX:0 wheelY:0]; }
- (void)rightMouseDragged:(NSEvent *)e { [self sendNmouse:e wheelX:0 wheelY:0]; }
- (void)rightMouseUp:(NSEvent *)e { g_mac_mouse_btn &= ~DM_HOST_MOUSE_RIGHT; [self sendNmouse:e wheelX:0 wheelY:0]; }
- (void)otherMouseDown:(NSEvent *)e { if (!g_in.kbd_on) return; if (e.buttonNumber == 2) { g_mac_mouse_btn |= DM_HOST_MOUSE_MIDDLE; [self sendNmouse:e wheelX:0 wheelY:0]; } }
- (void)otherMouseDragged:(NSEvent *)e { if (e.buttonNumber == 2) [self sendNmouse:e wheelX:0 wheelY:0]; }
- (void)otherMouseUp:(NSEvent *)e { if (e.buttonNumber == 2) { g_mac_mouse_btn &= ~DM_HOST_MOUSE_MIDDLE; [self sendNmouse:e wheelX:0 wheelY:0]; } }
- (void)scrollWheel:(NSEvent *)e { [self sendNmouse:e wheelX:(int)lrint(e.scrollingDeltaX) wheelY:(int)lrint(e.scrollingDeltaY)]; }
// The drawable follows the view in pixels: a layer assigned to a layer-backed view kept the drawable at the first window's 1280x720 in fullscreen too, so the game picture was
// scaled down to it and up again by the compositor
- (void)fitDrawable {
    CAMetalLayer *l = (CAMetalLayer *)self.layer; if (![l isKindOfClass:CAMetalLayer.class] || !self.window) return;
    l.contentsScale = self.window.backingScaleFactor;
    NSSize px = [self convertSizeToBacking:self.bounds.size]; if (px.width < 1 || px.height < 1 || CGSizeEqualToSize(l.drawableSize, px)) return;
    l.drawableSize = px; dm_fstep_settle(); LOG("front end: drawable %.0fx%.0f", px.width, px.height);
}
- (void)setFrameSize:(NSSize)s { [super setFrameSize:s]; [self fitDrawable]; }
- (void)viewDidChangeBackingProperties { [super viewDidChangeBackingProperties]; [self fitDrawable]; }
@end

// AppKit reports a refused fullscreen request only to the window delegate (there is no notification for it)
static void (^g_fs_failed)(void);
@interface DmWinDelegate : NSObject <NSWindowDelegate> @end
@implementation DmWinDelegate
- (void)windowDidFailToEnterFullScreen:(NSWindow *)w { (void)w; if (g_fs_failed) g_fs_failed(); }
@end

typedef struct { void (*fn)(void); } guest_arg;
static void *guest_tramp(void *p) {
    static char alt[65536];                       // The signal alternate stack is per thread; crash printing must also work on the guest thread
    stack_t ss = {.ss_sp = alt, .ss_size = sizeof alt}; sigaltstack(&ss, 0);
    ((guest_arg *)p)->fn(); LOG("guest thread finished"); exit(0);
}

// Metal reads MTL_HUD_ENABLED when the process makes its first device, which can be before the window: set from DM_METAL_HUD before main (set in front_run, the HUD did not show)
__attribute__((constructor)) static void hud_env(void) { dm_mac_hud_env_init(); }

// ---------- Cheats: the menu and the panel (hle_cheats.c holds every state; these only show it and call it) ----------

// A string of the engine as an NSString that is never nil: cheat names, sections and notes come from the player's files,
// which may be Shift-JIS or Latin-1, and a UTF-8 name cut at the engine's buffer size may end in half a character. UTF-8
// first, then UTF-8 without up to three trailing bytes, then Shift-JIS, then Windows-1252 (which decodes any byte)
static NSString *engine_str(const char *s) {
    if (!s) return @"";
    size_t n = strlen(s);
    for (size_t cut = 0; cut <= 3 && cut <= n; cut++) {
        NSString *u = [[NSString alloc] initWithBytes:s length:n - cut encoding:NSUTF8StringEncoding];
        if (u) return u;
    }
    return [[NSString alloc] initWithBytes:s length:n encoding:NSShiftJISStringEncoding]
        ?: [[NSString alloc] initWithBytes:s length:n encoding:NSWindowsCP1252StringEncoding] ?: @"";
}

// A path quoted for the shell (single quotes; a quote inside becomes '\'')
static NSString *shell_quote(NSString *p) { return [NSString stringWithFormat:@"'%@'", [p stringByReplacingOccurrencesOfString:@"'" withString:@"'\\''"]]; }

// The name a row shows: the on half of an on / off pair loses its " - on" (the pair is one switch, its off half has no row)
static NSString *cheat_display_name(int i) {
    NSString *n = engine_str(dm_cheat_name_at(i));
    if (!(dm_cheat_flags_at(i) & DM_CHEAT_PAIR_ON)) return n;
    static NSRegularExpression *re;
    if (!re) re = [NSRegularExpression regularExpressionWithPattern:@"(\\s*[-:_]\\s*|\\s+|\\s*[(\\[]\\s*)on\\s*[)\\]]?\\s*$" options:NSRegularExpressionCaseInsensitive error:nil];
    NSString *base = [re stringByReplacingMatchesInString:n options:0 range:NSMakeRange(0, n.length) withTemplate:@""];
    return base.length ? base : n;
}

// Does entry i get a row of its own? Not the off half of a pair (its on half is the switch) and not a section marker
// (the section shows as a header above its entries)
static BOOL cheat_has_row(int i) {
    int f = dm_cheat_flags_at(i);
    return !(f & (DM_CHEAT_PAIR_OFF | DM_CHEAT_SECTION_START | DM_CHEAT_SECTION_END));
}

// The row's whole title, the same string the menu's row carries: the name, plus the run-time reason when there is one,
// "— master code (always on)" for a master code, "(nxnative only)" for a cheat this host runs itself (never-decrease)
static NSString *cheat_row_title(int i) {
    const char *why = dm_cheat_why_at(i);
    int kind = dm_cheat_kind_at(i), f = dm_cheat_flags_at(i);
    NSString *n = cheat_display_name(i);
    if (kind == 1) return [n stringByAppendingString:@" — master code (always on)"];
    if (why && *why) return [n stringByAppendingString:engine_str(why)];
    if (f & DM_CHEAT_HOST) return [n stringByAppendingString:@" (nxnative only)"];
    return n;
}

// The row's tooltip: the title, the meta file's note (how scripts/cheat_anchor.py compiled it), what a host-only or a
// one-pass cheat does
static NSString *cheat_row_tip(int i) {
    NSMutableString *t = [cheat_row_title(i) mutableCopy];
    int f = dm_cheat_flags_at(i);
    const char *note = dm_cheat_note_at(i);
    if (note && *note) [t appendFormat:@"\n%@", engine_str(note)];
    if (f & DM_CHEAT_HOST) [t appendString:@"\nRun by nxnative itself: it keeps the highest value seen since it was turned on; other engines see an empty entry."];
    if (f & DM_CHEAT_ONCE) [t appendString:@"\nApplied once: it writes one pass, then turns itself off."];
    if (f & DM_CHEAT_PAIR_ON) [t appendString:@"\nSwitching it off puts the game's original code back."];
    if (f & DM_CHEAT_WEAK) [t appendString:@"\nResolved weakly for this build: check its effect."];
    return t;
}

// The row's state as hle_cheats.c has it: a plain cheat carries its own on state, a master code is always on, and a
// disabled row (unsupported opcode, malformed, or killed at run time) or a label is off, its checkbox not clickable
static NSControlStateValue cheat_row_state(int i) {
    int kind = dm_cheat_kind_at(i);
    return kind == 1 || (kind == 0 && dm_cheat_on_at(i)) ? NSControlStateValueOn : NSControlStateValueOff;
}

// A build's name for a player: "1.0.3 (build E1D8B399B787AE41)", or the build ID alone when its version is unknown
static NSString *build_label(const char *bid, const char *ver) {
    return ver && *ver ? [NSString stringWithFormat:@"%@ (build %@)", engine_str(ver), engine_str(bid)] : [NSString stringWithFormat:@"build %@", engine_str(bid)];
}

// "Open cheats folder": the menu's and the panel's action, one helper — create the folder when missing, then reveal it in Finder
static void cheats_open_folder(void) {
    const char *dir = dm_cheats_dir_path();
    if (dir && *dir) { mkdir(dir, 0755); [[NSWorkspace sharedWorkspace] openURL:[NSURL fileURLWithPath:@(dir)]]; }
}

// Copy the running game's 16-hex build ID to the clipboard (for naming <build ID>.txt cheat files); NO when unavailable
static BOOL cheats_copy_build_id(void) {
    const char *bid = dm_cheats_build();
    if (!bid || !*bid) return NO;
    [NSPasteboard.generalPasteboard clearContents];
    [NSPasteboard.generalPasteboard setString:engine_str(bid) forType:NSPasteboardTypeString];
    return YES;
}

// The Cheats panel (the menu's "Show Cheats Window", ⌘⇧C, or DM_CHEATS_WINDOW=1 at launch): a utility NSPanel that stays
// open beside the game window, toggles applied live, scrollable. It never takes the key window from the game for a click
// (becomesKeyOnlyIfNeeded, shown with orderFront), so the game keeps the keyboard and the controllers; it becomes key only
// while the player types in its search field or a value field, and Return or Escape there hands the keyboard back.
// Created once lazily and kept for the process's lifetime, closed only to hide (its place and size survive in the frame
// autosave "DmCheatsPanel"). Every row comes from the C API (dm_cheat* in dm.h); the class holds no cheats state of its own
// beyond the controls. Top to bottom:
//   - the header (game build and version, counts) and, when it applies, a line about safe mode with Restore;
//   - Cheats On (the master switch), Select All / Deselect All and the search field;
//   - the rows: section headers, labels, one row per cheat (an on / off pair is one row; a "set" cheat has an Apply button
//     instead of a checkbox; an "ask" cheat a value field; ⓘ shows its details), then the cheats the compiler left out,
//     the other builds' files, and the anchored sources not compiled for this build;
//   - a details line (a cheat's dry run and note, or the load report);
//   - Reload, Open folder, Find Cheats… (in Ryujinx, the yuzu family and SD cards) and Report.
// A .txt or a .cheats.toml dropped on the panel is copied into the cheats folder (import below; the drop works from a
// background Finder window, see DmCheatsDropView). The rows are rebuilt
// when what they were built from changes (a reload, the search text), updated in place otherwise; a ~1 s timer runs only
// while the panel is visible
@interface DmCheatsPanel : NSObject <NSWindowDelegate, NSTextFieldDelegate, NSSearchFieldDelegate>
- (void)show;      // create the panel if needed, order it front (not key) and refresh
- (void)refresh;   // the one refresh for every trigger: shown, a click, Reload, a Cheats-menu toggle, the 1 s timer
- (BOOL)importFiles:(NSArray<NSURL *> *)urls;   // copy dropped / found cheat files into the cheats folder, reload
@end
static DmCheatsPanel *g_cheats_panel;   // created on the first Show Cheats Window, kept for the process's lifetime

// The panel class: a panel may become key (its search and value fields need the keyboard); becomesKeyOnlyIfNeeded keeps a
// checkbox click from making it key
@interface DmCheatsNSPanel : NSPanel @end
@implementation DmCheatsNSPanel
- (BOOL)canBecomeKeyWindow { return YES; }
@end

// The panel's content view: it takes dropped files (a .txt or .cheats.toml) for the import. The utility panel hides while
// another app is in front, so a drop works from a Finder window dragged without activating Finder first (a background
// window), not after clicking into Finder; Find Cheats… covers the usual places without a drag
@interface DmCheatsDropView : NSView @end
@implementation DmCheatsDropView
// A drag enters: accept it as a copy when it carries a cheat file
- (NSDragOperation)draggingEntered:(id<NSDraggingInfo>)info {
    NSArray *urls = [info.draggingPasteboard readObjectsForClasses:@[NSURL.class] options:@{NSPasteboardURLReadingFileURLsOnlyKey: @YES}];
    for (NSURL *u in urls) {
        NSString *e = u.lastPathComponent.lowercaseString;
        if ([e hasSuffix:@".txt"] || [e hasSuffix:@".cheats.toml"]) return NSDragOperationCopy;
    }
    return NSDragOperationNone;
}
// The drop: the import runs a main-queue turn later, so its questions (modal alerts) do not hold Finder's drag session open
- (BOOL)performDragOperation:(id<NSDraggingInfo>)info {
    NSArray *urls = [info.draggingPasteboard readObjectsForClasses:@[NSURL.class] options:@{NSPasteboardURLReadingFileURLsOnlyKey: @YES}];
    if (!urls.count || !g_cheats_panel) return NO;
    dispatch_async(dispatch_get_main_queue(), ^{ [g_cheats_panel importFiles:urls]; });
    return YES;
}
@end

// The scroll view's document view: flipped, so the stack view's rows start at the top and the scroll position counts
// downward like the rows (unflipped, everything would sit at the bottom of the document view)
@interface DmCheatsDocView : NSView @end
@implementation DmCheatsDocView
- (BOOL)isFlipped { return YES; }
@end

// The Cheats menu of the game window (hle_cheats.c's rows, only meaningful with a window): rebuilt on every open, so the
// loaded file's state, the menu's toggles and the cheats the VM disabled at run time are what the player sees. Rows: this
// game's build ID with Copy Build ID, Show Cheats Window (⌘⇧C), Cheats On (the master switch) and, in safe mode, Restore
// Saved Cheats; then the panel's rows in short (section headers, labels, one row per cheat, a pair as one row, "set" cheats
// applied on click), the other builds' files when none of this build is loaded, and Reload cheats (⌘R) / Open cheats folder.
// A click here also refreshes the panel when one exists, so the two never disagree
@interface DmCheatsMenuDelegate : NSObject <NSMenuDelegate>
@end
@implementation DmCheatsMenuDelegate
// Rebuild the menu's rows from the engine (every open, and once at launch so its key equivalents exist)
- (void)menuNeedsUpdate:(NSMenu *)menu {
    [menu removeAllItems];
    const char *bid = dm_cheats_build();
    if (bid && *bid) {
        [menu addItemWithTitle:[NSString stringWithFormat:@"This game: %@", build_label(bid, dm_cheats_version())] action:nil keyEquivalent:@""].enabled = NO;
        NSMenuItem *cp = [menu addItemWithTitle:@"Copy Build ID" action:@selector(copyBuildID:) keyEquivalent:@""];
        cp.target = self;
        [menu addItem:NSMenuItem.separatorItem];
    }
    NSMenuItem *sh = [menu addItemWithTitle:@"Show Cheats Window" action:@selector(showPanel:) keyEquivalent:@"c"];
    sh.target = self;
    sh.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;   // ⌘⇧C (the plain "c" already maps ZR)
    NSMenuItem *ms = [menu addItemWithTitle:@"Cheats On" action:@selector(toggleMaster:) keyEquivalent:@""];
    ms.target = self; ms.state = dm_cheats_master() ? NSControlStateValueOn : NSControlStateValueOff;
    if (dm_cheats_safe()) [menu addItemWithTitle:@"Restore Saved Cheats (safe mode)" action:@selector(restoreSafe:) keyEquivalent:@""].target = self;
    [menu addItem:NSMenuItem.separatorItem];
    const char *sec = "";
    for (int i = 0, n = dm_cheats_ncheats(); i < n; i++) {
        if (!cheat_has_row(i)) continue;
        const char *s = dm_cheat_section_at(i);
        if (strcmp(s, sec)) {   // a section header before its first entry
            sec = s;
            if (*s) [menu addItemWithTitle:[NSString stringWithFormat:@"— %@ —", engine_str(s)] action:nil keyEquivalent:@""].enabled = NO;
        }
        int kind = dm_cheat_kind_at(i), f = dm_cheat_flags_at(i);
        NSString *title = cheat_row_title(i);
        if (f & DM_CHEAT_ONCE) title = [title stringByAppendingString:@" (apply once)"];
        NSMenuItem *it = [menu addItemWithTitle:title action:nil keyEquivalent:@""];
        if (kind == 0) { it.target = self; it.action = @selector(toggleCheat:); it.tag = i; }
        it.enabled = kind == 0;
        it.state = cheat_row_state(i);
        it.toolTip = cheat_row_tip(i);
    }
    for (int i = 0, n = dm_cheats_nothers(); i < n; i++)   // .txt files of other builds, lightly disabled (the brief's wording)
        [menu addItemWithTitle:[NSString stringWithFormat:@"Cheats for %@ (another version of the game)", build_label(dm_cheats_other(i), dm_cheats_other_version(i))] action:nil keyEquivalent:@""].enabled = NO;
    if (!dm_cheats_found())
        [menu addItemWithTitle:[NSString stringWithFormat:@"No cheats for %@", build_label(dm_cheats_build(), dm_cheats_version())] action:nil keyEquivalent:@""].enabled = NO;
    [menu addItem:[NSMenuItem separatorItem]];
    NSMenuItem *re = [menu addItemWithTitle:@"Reload cheats" action:@selector(reloadCheats:) keyEquivalent:@"r"];
    re.target = self;
    const char *dir = dm_cheats_dir_path();
    NSMenuItem *op = [menu addItemWithTitle:@"Open cheats folder" action:dir && *dir ? @selector(openCheatsFolder:) : nil keyEquivalent:@""];
    op.target = self;
    op.enabled = dir && *dir != 0;
    dm_mac_l10n_apply(menu);
}
// A cheat row: toggle it (a "set" cheat runs one pass)
- (void)toggleCheat:(NSMenuItem *)it {
    dm_cheat_toggle((int)it.tag);
    it.state = dm_cheat_on_at((int)it.tag) ? NSControlStateValueOn : NSControlStateValueOff;   // The new state right now; a run-time [RED] kill shows its reason when the menu next opens
    if (g_cheats_panel) [g_cheats_panel refresh];   // the panel (if created) follows the menu so the two never disagree; its visibility is checked there
}
// Cheats On: the master switch
- (void)toggleMaster:(NSMenuItem *)it { (void)it; dm_cheats_master_set(!dm_cheats_master()); if (g_cheats_panel) [g_cheats_panel refresh]; }
// Restore Saved Cheats: leave safe mode
- (void)restoreSafe:(NSMenuItem *)it { (void)it; dm_cheats_safe_restore(); if (g_cheats_panel) [g_cheats_panel refresh]; }
// Reload cheats (⌘R): re-read the file in place
- (void)reloadCheats:(NSMenuItem *)it { (void)it; dm_cheats_reload(); if (g_cheats_panel) [g_cheats_panel refresh]; }
// Copy Build ID: the running game's 16-hex build ID, for naming <build ID>.txt cheat files
- (void)copyBuildID:(NSMenuItem *)it { (void)it; cheats_copy_build_id(); }
// Open cheats folder: create it when missing, reveal it in Finder
- (void)openCheatsFolder:(NSMenuItem *)it { (void)it; cheats_open_folder(); }
// Lazily create the panel on the first Show Cheats Window (it is kept for the process's lifetime) and order it front:
// orderFront keeps the game the key window
- (void)showPanel:(NSMenuItem *)it {
    (void)it;
    if (!g_cheats_panel) g_cheats_panel = [DmCheatsPanel new];   // created here, on the first Show Cheats Window
    [g_cheats_panel show];
}
@end
// The Amiibo menu (hle_sdk16.c), rebuilt on every open
@interface DmAmiiboMenuDelegate : NSObject <NSMenuDelegate>
@end
@implementation DmAmiiboMenuDelegate
- (void)menuNeedsUpdate:(NSMenu *)menu {
    [menu removeAllItems];
    NSMenuItem *scan = [menu addItemWithTitle:@"Scan Amiibo…" action:@selector(scanAmiibo:) keyEquivalent:@"a"];
    scan.target = self; scan.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
    char name[128]; int have = dm_amiibo_name(name, sizeof name);
    NSMenuItem *rm = [menu addItemWithTitle:have ? [NSString stringWithFormat:@"Remove %@", @(name)] : @"No amiibo on the reader" action:have ? @selector(removeAmiibo:) : nil keyEquivalent:@""];
    rm.target = self; rm.enabled = have != 0;
    NSString *amiiboDir = dm_mac_amiibo_dir();
    if (amiiboDir.length > 0) {
        NSArray<NSURL *> *entries = [NSFileManager.defaultManager contentsOfDirectoryAtURL:[NSURL fileURLWithPath:amiiboDir isDirectory:YES]
                                                                includingPropertiesForKeys:@[NSURLIsRegularFileKey]
                                                                                   options:NSDirectoryEnumerationSkipsHiddenFiles
                                                                                     error:nil];
        NSMutableArray<NSURL *> *bins = [NSMutableArray array];
        for (NSURL *u in entries) {
            if (![u.pathExtension.lowercaseString isEqualToString:@"bin"]) continue;
            NSNumber *isReg = nil;
            [u getResourceValue:&isReg forKey:NSURLIsRegularFileKey error:nil];
            if (isReg && !isReg.boolValue) continue;
            [bins addObject:u];
        }
        [bins sortUsingComparator:^NSComparisonResult(NSURL *a, NSURL *b) {
            return [a.lastPathComponent localizedCaseInsensitiveCompare:b.lastPathComponent];
        }];
        if (bins.count > 0) {
            [menu addItem:[NSMenuItem separatorItem]];
            if (bins.count <= 25) {
                for (NSURL *u in bins) {
                    NSMenuItem *it = [menu addItemWithTitle:u.URLByDeletingPathExtension.lastPathComponent action:@selector(quickScanAmiibo:) keyEquivalent:@""];
                    it.target = self;
                    it.representedObject = u.path;
                }
            } else {
                NSArray<NSString *> *buckets = @[@"A-F", @"G-M", @"N-S", @"T-Z", @"#"];
                NSMutableDictionary<NSString *, NSMutableArray<NSURL *> *> *grouped = [NSMutableDictionary dictionary];
                for (NSURL *u in bins) {
                    NSString *base = [u.URLByDeletingPathExtension.lastPathComponent stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet].uppercaseString;
                    unichar c = base.length > 0 ? [base characterAtIndex:0] : 0;
                    NSString *b = (c >= 'A' && c <= 'F') ? @"A-F" : (c >= 'G' && c <= 'M') ? @"G-M" : (c >= 'N' && c <= 'S') ? @"N-S" : (c >= 'T' && c <= 'Z') ? @"T-Z" : @"#";
                    NSMutableArray<NSURL *> *arr = grouped[b];
                    if (!arr) { arr = [NSMutableArray array]; grouped[b] = arr; }
                    [arr addObject:u];
                }
                for (NSString *b in buckets) {
                    NSArray<NSURL *> *arr = grouped[b];
                    if (arr.count == 0) continue;
                    NSMenuItem *subItem = [menu addItemWithTitle:[NSString stringWithFormat:@"%@ (%lu)", b, (unsigned long)arr.count] action:nil keyEquivalent:@""];
                    NSMenu *sub = [[NSMenu alloc] initWithTitle:subItem.title];
                    sub.autoenablesItems = NO;
                    for (NSURL *u in arr) {
                        NSMenuItem *it = [sub addItemWithTitle:u.URLByDeletingPathExtension.lastPathComponent action:@selector(quickScanAmiibo:) keyEquivalent:@""];
                        it.target = self;
                        it.representedObject = u.path;
                    }
                    subItem.submenu = sub;
                }
            }
        }
    }
    dm_mac_l10n_apply(menu);
}
- (void)scanAmiibo:(NSMenuItem *)it { (void)it; dm_mac_amiibo_open_panel(); }
- (void)quickScanAmiibo:(NSMenuItem *)it {
    NSString *path = [it.representedObject isKindOfClass:NSString.class] ? it.representedObject : nil;
    if (path.length > 0) dm_mac_amiibo_scan_path(path);
}
- (void)removeAmiibo:(NSMenuItem *)it { (void)it; dm_amiibo_remove(); }
@end
static DmAmiiboMenuDelegate *g_amiibo_menu;
static DmCheatsMenuDelegate *g_cheats_menu;   // NSMenu keeps its delegate unretained
// Screenshots: Window → Take Screenshot (⌘⇧S) or a controller's Capture / Share button saves the next presented frame asynchronously at the game's cropped presented
// resolution (before window scaling; SDR skips the inverse tone map, PQ HDR decodes to SDR) as a PNG in DM_ALBUM_DIR (default ~/Pictures/nxnative/<title ID>/).
@interface DmShotOverlay : NSView @end
@implementation DmShotOverlay
- (NSView *)hitTest:(NSPoint)p { (void)p; return nil; }   // flash and toast never intercept mouse/pointer clicks
@end
static NSView *g_shot_toast;
static uint64_t g_shot_seq;
static NSString *shot_dir(void) {
    const char *env = getenv("DM_ALBUM_DIR");
    if (env && *env) return @(env);
    return [NSHomeDirectory() stringByAppendingFormat:@"/Pictures/nxnative/%016llX", (unsigned long long)DM_GAME_PROGRAM_ID];
}
static void shot_toast(NSString *text, int flash) {
    NSView *cv = g_win.contentView; if (!cv) return;
    if (flash) {
        NSView *f = [[DmShotOverlay alloc] initWithFrame:cv.bounds]; f.wantsLayer = YES; f.layer.backgroundColor = NSColor.whiteColor.CGColor; f.alphaValue = 0.55;
        f.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable; [cv addSubview:f];
        [NSAnimationContext runAnimationGroup:^(NSAnimationContext *c) { c.duration = 0.35; f.animator.alphaValue = 0; } completionHandler:^{ [f removeFromSuperview]; }];
    }
    [g_shot_toast removeFromSuperview];
    CGFloat k = hq_scale(cv.bounds.size);
    NSTextField *t = hq_label(text, 15 * k, NSFontWeightSemibold, NSColor.whiteColor, 0);
    NSImageView *icon = hq_glyph(@"camera.fill", @"camera", 15 * k, NSColor.whiteColor);
    NSStackView *row = [NSStackView stackViewWithViews:@[icon, t]]; row.spacing = 8 * k; row.translatesAutoresizingMaskIntoConstraints = NO;
    NSView *pill = [DmShotOverlay new]; pill.wantsLayer = YES; pill.layer.cornerRadius = 20 * k; pill.layer.backgroundColor = [NSColor colorWithWhite:0 alpha:0.7].CGColor;
    pill.translatesAutoresizingMaskIntoConstraints = NO; [pill addSubview:row]; [cv addSubview:pill];
    [NSLayoutConstraint activateConstraints:@[[row.leadingAnchor constraintEqualToAnchor:pill.leadingAnchor constant:16 * k], [row.trailingAnchor constraintEqualToAnchor:pill.trailingAnchor constant:-16 * k],
        [row.centerYAnchor constraintEqualToAnchor:pill.centerYAnchor], [pill.heightAnchor constraintEqualToConstant:40 * k],
        [pill.leadingAnchor constraintEqualToAnchor:cv.leadingAnchor constant:16 * k], [pill.bottomAnchor constraintEqualToAnchor:cv.bottomAnchor constant:-16 * k]]];
    g_shot_toast = pill; hq_fade(pill, 1);
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(2.2 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{ if (g_shot_toast == pill) { hq_fade(pill, 0); g_shot_toast = nil; } });
}
static void shot_toast_main(NSString *text, int flash) {
    if ([NSThread isMainThread]) { shot_toast(text, flash); return; }
    dispatch_async(dispatch_get_main_queue(), ^{ shot_toast(text, flash); });
}
static void shot_save_image(CGImageRef img) {
    size_t w = CGImageGetWidth(img), h = CGImageGetHeight(img);
    NSString *dir = shot_dir();
    NSFileManager *fm = [NSFileManager new];
    if (!dir.length || ![fm createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:nil error:nil]) {
        LOG("[RED] front end: screenshot failed: cannot create folder %s", dir.fileSystemRepresentation ?: "(empty)");
        shot_toast_main(@"Screenshot not saved", 0);
        return;
    }
    NSString *tmp = [dir stringByAppendingPathComponent:[NSString stringWithFormat:@".dm-shot-%@.tmp.png", NSUUID.UUID.UUIDString]];
    CFURLRef url = CFURLCreateFromFileSystemRepresentation(NULL, (const UInt8 *)tmp.fileSystemRepresentation, (CFIndex)strlen(tmp.fileSystemRepresentation), false);
    CGImageDestinationRef dst = url ? CGImageDestinationCreateWithURL(url, (__bridge CFStringRef)UTTypePNG.identifier, 1, NULL) : NULL;
    if (dst) CGImageDestinationAddImage(dst, img, NULL);
    BOOL wrote = dst && CGImageDestinationFinalize(dst);
    if (dst) CFRelease(dst); if (url) CFRelease(url);
    if (!wrote) {
        unlink(tmp.fileSystemRepresentation);
        LOG("[RED] front end: screenshot PNG encode failed (%zux%zu)", w, h);
        shot_toast_main(@"Screenshot not saved", 0);
        return;
    }
    NSDateFormatter *df = [NSDateFormatter new];
    df.dateFormat = @"yyyy-MM-dd 'at' HH.mm.ss";
    df.locale = [NSLocale localeWithLocaleIdentifier:@"en_US_POSIX"];
    NSString *stamp = [df stringFromDate:NSDate.date];
    const char *src = tmp.fileSystemRepresentation;
    NSString *saved = nil;
    for (int n = 1; n <= 999; n++) {
        NSString *name = n == 1 ? [NSString stringWithFormat:@"%@.png", stamp] : [NSString stringWithFormat:@"%@-%d.png", stamp, n];
        NSString *path = [dir stringByAppendingPathComponent:name];
        if (link(src, path.fileSystemRepresentation) == 0) { saved = path; break; }
        if (errno == EEXIST) continue;
        break;
    }
    unlink(src);
    if (saved) LOG("front end: screenshot (%zux%zu) → %s", w, h, saved.fileSystemRepresentation);
    else LOG("[RED] front end: screenshot failed to publish in %s", dir.fileSystemRepresentation);
    shot_toast_main(saved ? @"Screenshot saved" : @"Screenshot not saved", 0);
}
static void shot_capture_cb(void *cgimage, void *ctx) {
    uint64_t seq = (uint64_t)(uintptr_t)ctx;
    if (!cgimage) {
        dispatch_async(dispatch_get_main_queue(), ^{
            if (seq == g_shot_seq) shot_toast(@"Screenshot not saved", 0);
        });
        return;
    }
    CGImageRef img = CGImageRetain((CGImageRef)cgimage);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        shot_save_image(img);
        CGImageRelease(img);
    });
}
static void shot_take(void);
void front_mac_screenshot_take(void) { shot_take(); }
static void shot_take(void) {
    if (![NSThread isMainThread]) { dispatch_async(dispatch_get_main_queue(), ^{ shot_take(); }); return; }
    if (!g_win) return;
    uint64_t seq = ++g_shot_seq;
    shot_toast(@"Saving screenshot…", 1);
    uint64_t cap = dm_gfx_capture_next(shot_capture_cb, (void *)(uintptr_t)seq);
    if (cap) dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(3.0 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
        dm_gfx_capture_cancel(cap);
    });
}
@interface DmShotTarget : NSObject @end
@implementation DmShotTarget
- (void)takeScreenshot:(NSMenuItem *)it { (void)it; shot_take(); }
- (void)showScreenshots:(NSMenuItem *)it {
    (void)it; NSString *dir = shot_dir(); [NSFileManager.defaultManager createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:nil error:nil];
    [NSWorkspace.sharedWorkspace openURL:[NSURL fileURLWithPath:dir]];
}
@end
static DmShotTarget *g_shot_target;

@implementation DmCheatsPanel {
    NSPanel *_panel;              // created once in show, kept for the process's lifetime
    NSTextField *_header;         // the one-line status line above the rows
    NSButton *_copyBuild;         // copies dm_cheats_build() to the clipboard without making _header selectable
    NSStackView *_safeRow;        // safe mode's line and Restore, hidden otherwise
    NSButton *_master;            // Cheats On: the master switch
    NSButton *_selectAll;         // enabled while some plain cheat is off
    NSButton *_deselectAll;       // enabled while some plain cheat is on
    NSSearchField *_search;       // filters the rows by name and section
    NSScrollView *_scroll;        // scrolls the rows
    NSStackView *_stack;          // the rows (vertical, leading alignment), inside _doc
    NSView *_doc;                 // the flipped document view the stack is pinned to
    NSTextField *_details;        // a cheat's dry run and note, or the load report
    NSButton *_openFolder;        // disabled while dm_cheats_dir_path() is empty
    NSMutableDictionary<NSNumber *, NSButton *> *_checks;   // cheat index -> its checkbox (or Apply button), to update in place
    NSMutableDictionary<NSNumber *, NSTextField *> *_values; // cheat index -> its value field
    NSMutableDictionary<NSNumber *, NSTextField *> *_labels; // cheat index -> the name label of a "set" cheat's row
    BOOL _rebuilding;             // the rows are being replaced: a field's end of editing then applies nothing
    NSString *_rows_sig;          // what the rows on screen were built from: a change rebuilds
    int _detailsFor;              // the cheat whose details are shown (-1: the report, -2: nothing)
    NSTimer *_refreshTimer;       // ~1 s, scheduled only while the panel is on screen; invalidated when it hides
    BOOL _upOnDeactivate;         // the panel was on screen when the app was deactivated: AppKit brings it back on activation
    BOOL _finding;                // a Find Cheats… scan is running on a background queue: another click does not start a second one
}

// A button of the panel's toolbar rows
static NSButton *panel_button(NSString *title, id target, SEL action) { return [NSButton buttonWithTitle:title target:target action:action]; }

// A horizontal row of views, leading-aligned
static NSStackView *panel_hrow(NSArray<NSView *> *views) {
    NSStackView *s = [NSStackView stackViewWithViews:views];
    s.orientation = NSUserInterfaceLayoutOrientationHorizontal; s.spacing = 8; s.translatesAutoresizingMaskIntoConstraints = NO;
    return s;
}

// A secondary-colour label that truncates instead of widening the panel, its whole text in the tooltip
static NSTextField *panel_note(NSString *text) {
    NSTextField *l = [NSTextField labelWithString:text];
    l.textColor = NSColor.secondaryLabelColor; l.lineBreakMode = NSLineBreakByTruncatingTail; l.toolTip = text;
    [l setContentCompressionResistancePriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    return l;
}

// Create the panel, the content view and the fixed layout once (header, safe-mode line, toolbar, scrolled rows, details,
// bottom buttons); refresh fills the rows afterwards
- (void)makePanel {
    _panel = [[DmCheatsNSPanel alloc] initWithContentRect:NSMakeRect(0, 0, 480, 560)
                                                styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskResizable
                                                        | NSWindowStyleMaskUtilityWindow
                                                  backing:NSBackingStoreBuffered defer:NO];
    _panel.title = @"Cheats";
    _panel.releasedWhenClosed = NO;         // the close button only hides (windowShouldClose)
    _panel.floatingPanel = YES;             // above the game window
    _panel.becomesKeyOnlyIfNeeded = YES;    // a checkbox click never takes the key window: the game keeps keyboard and controllers
    _panel.collectionBehavior = NSWindowCollectionBehaviorFullScreenAuxiliary;   // shows over the fullscreen game too
    _panel.frameAutosaveName = @"DmCheatsPanel";   // place and size remembered (set after the frame is read back: makePanel's end)
    _panel.minSize = NSMakeSize(360, 260);
    _panel.delegate = self;
    NSNotificationCenter *nc = NSNotificationCenter.defaultCenter;
    [nc addObserver:self selector:@selector(appResignedActive:) name:NSApplicationDidResignActiveNotification object:NSApp];
    [nc addObserver:self selector:@selector(appBecameActive:) name:NSApplicationDidBecomeActiveNotification object:NSApp];
    DmCheatsDropView *content = [[DmCheatsDropView alloc] initWithFrame:NSMakeRect(0, 0, 480, 560)];
    [content registerForDraggedTypes:@[NSPasteboardTypeFileURL]];
    _panel.contentView = content;

    _header = [NSTextField labelWithString:@""];
    _header.translatesAutoresizingMaskIntoConstraints = NO;
    _header.lineBreakMode = NSLineBreakByTruncatingTail;
    [_header setContentCompressionResistancePriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    [_header setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    _copyBuild = panel_button(@"Copy Build ID", self, @selector(copyBuildID:));
    _copyBuild.controlSize = NSControlSizeSmall;
    [_copyBuild setContentHuggingPriority:NSLayoutPriorityRequired forOrientation:NSLayoutConstraintOrientationHorizontal];
    NSStackView *headerRow = panel_hrow(@[_header, _copyBuild]);
    NSTextField *safeText = panel_note(@"Last run ended unexpectedly with cheats on: all are off.");
    safeText.textColor = NSColor.systemOrangeColor;
    _safeRow = panel_hrow(@[safeText, panel_button(@"Restore", self, @selector(restoreSafe:))]);
    _master = [NSButton checkboxWithTitle:@"Cheats On" target:self action:@selector(toggleMaster:)];
    _selectAll = panel_button(@"Select All", self, @selector(selectAllCheats:));
    _deselectAll = panel_button(@"Deselect All", self, @selector(deselectAllCheats:));
    _search = [NSSearchField new];
    _search.placeholderString = @"Search";
    _search.delegate = self;
    _search.sendsSearchStringImmediately = YES;
    [_search setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    NSStackView *tools = panel_hrow(@[_master, _selectAll, _deselectAll, _search]);

    _scroll = [[NSScrollView alloc] initWithFrame:NSZeroRect];
    _scroll.hasVerticalScroller = YES; _scroll.autohidesScrollers = YES;
    _scroll.translatesAutoresizingMaskIntoConstraints = NO;
    _doc = [[DmCheatsDocView alloc] initWithFrame:NSZeroRect];
    _doc.translatesAutoresizingMaskIntoConstraints = NO;
    _scroll.documentView = _doc;
    _stack = [[NSStackView alloc] initWithFrame:NSZeroRect];
    _stack.orientation = NSUserInterfaceLayoutOrientationVertical;
    _stack.alignment = NSLayoutAttributeLeading;
    _stack.spacing = 4;
    _stack.edgeInsets = NSEdgeInsetsMake(8, 8, 8, 8);
    _stack.translatesAutoresizingMaskIntoConstraints = NO;
    [_doc addSubview:_stack];
    [NSLayoutConstraint activateConstraints:@[
        [_stack.topAnchor constraintEqualToAnchor:_doc.topAnchor],
        [_stack.leadingAnchor constraintEqualToAnchor:_doc.leadingAnchor],
        [_stack.trailingAnchor constraintEqualToAnchor:_doc.trailingAnchor],
        [_doc.leadingAnchor constraintEqualToAnchor:_scroll.contentView.leadingAnchor],
        [_doc.widthAnchor constraintEqualToAnchor:_scroll.contentView.widthAnchor],     // no horizontal scrolling
        [_doc.topAnchor constraintEqualToAnchor:_scroll.contentView.topAnchor],
        [_doc.bottomAnchor constraintEqualToAnchor:_stack.bottomAnchor],
    ]];

    _details = [NSTextField wrappingLabelWithString:@""];
    _details.translatesAutoresizingMaskIntoConstraints = NO;
    _details.selectable = NO;   // a selectable label would make the panel key on a click and keep the keyboard from the game
    _details.font = [NSFont monospacedSystemFontOfSize:NSFont.smallSystemFontSize weight:NSFontWeightRegular];
    _details.maximumNumberOfLines = 8;
    [_details setContentCompressionResistancePriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    _detailsFor = -2;

    _openFolder = panel_button(@"Open Folder", self, @selector(openFolder:));
    NSStackView *bottom = panel_hrow(@[panel_button(@"Reload", self, @selector(reload:)), _openFolder,
                                       panel_button(@"Find Cheats…", self, @selector(findCheats:)), panel_button(@"Report", self, @selector(showReport:))]);
    // the header, the safe-mode line and the toolbar in one column: a stack view detaches a hidden view, so the safe-mode
    // line takes no room while it is hidden
    NSStackView *top = [NSStackView stackViewWithViews:@[headerRow, _safeRow, tools]];
    top.orientation = NSUserInterfaceLayoutOrientationVertical; top.alignment = NSLayoutAttributeLeading; top.spacing = 6;
    top.translatesAutoresizingMaskIntoConstraints = NO;
    for (NSView *v in @[top, _scroll, _details, bottom]) [content addSubview:v];
    [NSLayoutConstraint activateConstraints:@[
        [top.topAnchor constraintEqualToAnchor:content.topAnchor constant:10],
        [top.leadingAnchor constraintEqualToAnchor:content.leadingAnchor constant:8],
        [top.trailingAnchor constraintEqualToAnchor:content.trailingAnchor constant:-8],
        [headerRow.trailingAnchor constraintEqualToAnchor:top.trailingAnchor],
        [tools.trailingAnchor constraintEqualToAnchor:top.trailingAnchor],
        [_scroll.topAnchor constraintEqualToAnchor:top.bottomAnchor constant:8],
        [_scroll.leadingAnchor constraintEqualToAnchor:content.leadingAnchor],
        [_scroll.trailingAnchor constraintEqualToAnchor:content.trailingAnchor],
        [_scroll.bottomAnchor constraintEqualToAnchor:_details.topAnchor constant:-6],
        [_details.leadingAnchor constraintEqualToAnchor:content.leadingAnchor constant:8],
        [_details.trailingAnchor constraintEqualToAnchor:content.trailingAnchor constant:-8],
        [_details.bottomAnchor constraintEqualToAnchor:bottom.topAnchor constant:-6],
        [bottom.leadingAnchor constraintEqualToAnchor:content.leadingAnchor constant:8],
        [bottom.trailingAnchor constraintLessThanOrEqualToAnchor:content.trailingAnchor constant:-8],
        [bottom.bottomAnchor constraintEqualToAnchor:content.bottomAnchor constant:-8],
    ]];
    _checks = [NSMutableDictionary dictionary];
    _values = [NSMutableDictionary dictionary];
    _labels = [NSMutableDictionary dictionary];
    _rows_sig = @"";
    if (![_panel setFrameUsingName:@"DmCheatsPanel"] && g_win) {   // first use: beside the game window, not the screen's corner
        NSRect g = g_win.frame, f = _panel.frame;
        [_panel setFrameOrigin:NSMakePoint(NSMaxX(g) + 8, NSMaxY(g) - f.size.height)];
    }
    dm_mac_l10n_apply_window(_panel);
}

// The panel became key: keep it only while one of its fields is being edited (a click elsewhere, Full Keyboard Access
// on a button, the search field's clear button); otherwise the keyboard goes back to the game a main-queue turn later,
// once the click has settled the first responder
- (void)windowDidBecomeKey:(NSNotification *)n {
    (void)n;
    dispatch_async(dispatch_get_main_queue(), ^{ if (![self editing]) [self giveKeyBack]; });
}

// Is the search field or a value field being edited (its field editor is the panel's first responder)?
- (BOOL)editing {
    if (_search.currentEditor) return YES;
    for (NSTextField *v in _values.allValues) if (v.currentEditor) return YES;
    return NO;
}

// Give the keyboard back to the game: after typing in the search or a value field (Return, Escape, the end of editing)
- (void)giveKeyBack {
    if (g_win && _panel.isKeyWindow) [g_win makeKeyWindow];
}

// ---- the actions ----

// Copy Build ID: put the running game's 16-hex build ID on the clipboard and confirm in the details line
- (void)copyBuildID:(NSButton *)b {
    (void)b;
    if (!cheats_copy_build_id()) return;
    _detailsFor = -2;   // the timer leaves this text alone
    _details.stringValue = [NSString stringWithFormat:@"Copied build ID: %@", engine_str(dm_cheats_build())];
}
// Open Folder: create the cheats folder when missing, reveal it in Finder
- (void)openFolder:(NSButton *)b { (void)b; cheats_open_folder(); }
// Reload: re-read the file in place (edits during play need no re-launch)
- (void)reload:(NSButton *)b { (void)b; dm_cheats_reload(); [self refresh]; }
// Cheats On: the master switch (off stops every cheat without touching the toggles)
- (void)toggleMaster:(NSButton *)b { (void)b; dm_cheats_master_set(!dm_cheats_master()); [self refresh]; }
// Restore (safe mode): the saved toggles and the masters come back
- (void)restoreSafe:(NSButton *)b { (void)b; dm_cheats_safe_restore(); [self refresh]; }
// Report: the load report in the details line
- (void)showReport:(NSButton *)b { (void)b; _detailsFor = -1; [self fillDetails]; }

// Select All / Deselect All: flip every plain cheat (kind 0) that is not already in the wanted state, then one refresh.
// The loop over dm_cheat_toggle instead of a bulk call keeps the C API small; each toggle rewrites <build ID>.enabled once
// (a few tiny writes), and a pass between two toggles sees a mix for one frame, which is harmless. Masters, disabled
// cheats, labels and "set" cheats (Select All must not fire them) are never touched, nor the off half of a pair
// (hle_cheats.c switches it with its on half)
- (void)setPlainCheatsOn:(BOOL)on {
    for (int i = 0, n = dm_cheats_ncheats(); i < n; i++) {
        if (dm_cheat_kind_at(i) != 0 || (dm_cheat_flags_at(i) & (DM_CHEAT_PAIR_OFF | DM_CHEAT_ONCE))) continue;
        if (!!dm_cheat_on_at(i) == on) continue;
        dm_cheat_toggle(i);
    }
    [self refresh];
}
// The two buttons behind setPlainCheatsOn:
- (void)selectAllCheats:(NSButton *)b   { (void)b; [self setPlainCheatsOn:YES]; }
- (void)deselectAllCheats:(NSButton *)b { (void)b; [self setPlainCheatsOn:NO]; }

// A checkbox click (or an Apply button: a "set" cheat runs one pass and turns itself off): flip the cheat (hle_cheats.c
// also rewrites <build ID>.enabled), then refresh — the state comes back from the model
- (void)cheatClicked:(NSButton *)b {
    int i = (int)b.tag;
    BOOL apply = i >= 0 && i < dm_cheats_ncheats() && (dm_cheat_flags_at(i) & DM_CHEAT_ONCE);
    if (apply && dm_cheat_on_at(i)) return;   // Apply only applies: one already waiting for its pass is not cancelled
    if (i >= 0 && i < dm_cheats_ncheats()) dm_cheat_toggle(i);
    if (_detailsFor == i) [self fillDetails];
    [self refresh];
}

// ⓘ: show the cheat's details below the rows (its dry run now, its note)
- (void)infoClicked:(NSButton *)b { _detailsFor = (int)b.tag; [self fillDetails]; }

// A field's edit ended. A value field (still the row's own: a rebuild ends edits without applying them) sets its value;
// a refused one beeps and shows the current value again. The keyboard goes back to the game only for Return (or the
// search field's Escape), not when the player moved on to another field of the panel (Tab, a click)
- (void)controlTextDidEndEditing:(NSNotification *)n {
    NSTextField *f = n.object;
    NSInteger how = [n.userInfo[@"NSTextMovement"] integerValue];
    BOOL done = how == NSTextMovementReturn || how == NSTextMovementCancel;
    if (f != (id)_search && !_rebuilding && _values[@(f.tag)] == f) {
        int i = (int)f.tag;
        if (dm_cheat_value_set(i, f.stringValue.UTF8String)) {
            NSBeep();
            char v[64]; if (dm_cheat_value_get(i, v, sizeof v)) f.stringValue = @(v);
        }
        if (_detailsFor == i) [self fillDetails];
    }
    if (done) [self giveKeyBack];
}

// The search text changed: the rows are filtered again (the signature includes it, so refresh rebuilds)
- (void)controlTextDidChange:(NSNotification *)n { if (n.object == _search) [self refresh]; }

// Escape: in a value field it abandons the typed text (the current value comes back, nothing is applied); in the search
// field it clears the search as usual. Either way the keyboard goes back to the game (Return ends editing,
// controlTextDidEndEditing)
- (BOOL)control:(NSControl *)c textView:(NSTextView *)tv doCommandBySelector:(SEL)sel {
    (void)tv;
    if (sel != @selector(cancelOperation:)) return NO;
    if (c == (id)_search) { dispatch_async(dispatch_get_main_queue(), ^{ [self giveKeyBack]; }); return NO; }
    NSTextField *f = (NSTextField *)c;
    [f abortEditing];
    char v[64]; if (dm_cheat_value_get((int)f.tag, v, sizeof v)) f.stringValue = @(v);
    [self giveKeyBack];
    return YES;
}

// ---- Find Cheats… and the import ----

// The cheat files of this game the usual places hold, this build's own first:
//   - Ryujinx: mods/contents/<title ID>/cheats/ and its mods' own cheats folders (mods/contents/<title ID>/<mod>/cheats/);
//   - the yuzu family: load/<title ID>/<mod>/cheats/;
//   - the Atmosphère tree of a mounted local volume (an SD card); network volumes are not listed (a stall even off the main thread).
// Only the .txt files named after a build ID count (not Ryujinx's enabled.txt); each folder is read once whatever case
// the path came in. build: this build's ID (read from the engine on the main thread by the caller). Runs on a background
// queue (findCheats:): it touches only the file system and Foundation, never AppKit or the cheats engine
static NSArray<NSURL *> *found_cheat_files(NSString *build) {
    NSString *tid = [NSString stringWithFormat:@"%016llX", (unsigned long long)dm_profile()->program_id];
    NSString *as = [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Application Support"];
    NSMutableArray<NSString *> *dirs = [NSMutableArray array];
    NSFileManager *fm = NSFileManager.defaultManager;
    for (NSString *t in @[tid.lowercaseString, tid]) {
        NSString *mods = [as stringByAppendingFormat:@"/Ryujinx/mods/contents/%@", t];
        [dirs addObject:[mods stringByAppendingString:@"/cheats"]];
        for (NSString *m in [fm contentsOfDirectoryAtPath:mods error:nil] ?: @[]) [dirs addObject:[mods stringByAppendingFormat:@"/%@/cheats", m]];
    }
    for (NSString *emu in @[@"yuzu", @"citron", @"eden", @"sudachi", @"suyu"]) {
        NSString *load = [as stringByAppendingFormat:@"/%@/load/%@", emu, tid];
        for (NSString *m in [fm contentsOfDirectoryAtPath:load error:nil] ?: @[]) [dirs addObject:[load stringByAppendingFormat:@"/%@/cheats", m]];
    }
    for (NSURL *vol in [fm mountedVolumeURLsIncludingResourceValuesForKeys:@[NSURLVolumeIsLocalKey] options:NSVolumeEnumerationSkipHiddenVolumes] ?: @[]) {
        NSNumber *local = nil; [vol getResourceValue:&local forKey:NSURLVolumeIsLocalKey error:nil];
        NSString *root = vol.path;   // nil for a volume without a file-system path: nothing to look in
        if (local.boolValue && root) [dirs addObject:[root stringByAppendingFormat:@"/atmosphere/contents/%@/cheats", tid]];
    }
    NSMutableArray<NSURL *> *mine = [NSMutableArray array], *rest = [NSMutableArray array];
    NSMutableSet<NSString *> *seen = [NSMutableSet set];
    NSCharacterSet *nothex = [NSCharacterSet characterSetWithCharactersInString:@"0123456789abcdefABCDEF"].invertedSet;
    for (NSString *d in dirs) {
        NSString *real = [d stringByResolvingSymlinksInPath].lowercaseString;   // one folder however its path was spelled
        if ([seen containsObject:real]) continue;
        [seen addObject:real];
        for (NSString *f in [fm contentsOfDirectoryAtPath:d error:nil] ?: @[]) {
            if (f.length != 20 || ![f.lowercaseString hasSuffix:@".txt"] || [[f substringToIndex:16] rangeOfCharacterFromSet:nothex].location != NSNotFound) continue;
            NSURL *u = [NSURL fileURLWithPath:[d stringByAppendingPathComponent:f]];
            [([f.uppercaseString hasPrefix:build] ? mine : rest) addObject:u];
        }
    }
    [mine addObjectsFromArray:rest];
    return mine;
}

// Find Cheats…: a menu of the files found, under the button; picking one imports it. The folders are read on a background
// queue, since a sleeping external disk can take seconds to answer and the main thread would beachball the game window
// meanwhile; the button reads "Looking…" and is disabled until the scan ends, and _finding keeps a second click (or an
// action sent while disabled) from starting another scan. The menu is built and shown on the main queue, and only while
// the panel is still on screen (it hides when the app is deactivated): a menu popping up out of nowhere would be worse
- (void)findCheats:(NSButton *)b {
    if (_finding) return;
    _finding = YES;
    NSString *title = b.title;
    b.title = @"Looking…"; b.enabled = NO;
    dm_mac_l10n_apply_view(b);
    NSString *build = engine_str(dm_cheats_build());   // the engine's state is read here, on the main thread, not by the scan
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSArray<NSURL *> *found = found_cheat_files(build);
        dispatch_async(dispatch_get_main_queue(), ^{
            self->_finding = NO;
            b.title = title; b.enabled = YES;
            if (b.window.visible) [self showFound:found under:b];
        });
    });
}
// The files a Find Cheats… scan found, as a menu under its button (main thread)
- (void)showFound:(NSArray<NSURL *> *)found under:(NSButton *)b {
    NSMenu *m = [NSMenu new];
    if (!found.count) [m addItemWithTitle:@"No cheat files of this game in Ryujinx, the yuzu family or an SD card" action:nil keyEquivalent:@""].enabled = NO;
    for (NSURL *u in found) {
        NSString *parent = u.URLByDeletingLastPathComponent.path.stringByAbbreviatingWithTildeInPath;
        NSMenuItem *it = [m addItemWithTitle:[NSString stringWithFormat:@"%@ — %@", u.lastPathComponent, parent] action:@selector(importFound:) keyEquivalent:@""];
        it.target = self; it.representedObject = u;
    }
    dm_mac_l10n_apply(m);
    [m popUpMenuPositioningItem:nil atLocation:NSMakePoint(0, b.bounds.size.height) inView:b];
}
// A file picked in Find Cheats…: import it
- (void)importFound:(NSMenuItem *)it { if (it.representedObject) [self importFiles:@[it.representedObject]]; }

// A yes / no question as a modal alert, answered before returning (the import is the player's own action, so a modal
// question is fine; the keyboard goes back to the game after it): YES for the first button
- (BOOL)ask:(NSString *)text info:(NSString *)info yes:(NSString *)yes {
    NSAlert *a = [NSAlert new];
    a.messageText = text; a.informativeText = info ?: @"";
    [a addButtonWithTitle:yes]; [a addButtonWithTitle:@"Cancel"];
    dm_mac_l10n_apply_alert(a);
    BOOL r = [a runModal] == NSAlertFirstButtonReturn;
    [self giveKeyBack];
    return r;
}

// Copy cheat files into the cheats folder, then reload: a .cheats.toml (an anchored source) keeps its name; a .txt keeps a
// build ID name, and a file named otherwise (a Ryujinx list such as "all cheats.txt") becomes this build's after the
// player confirms it is for this build. A file already there is kept as <name>.bak (asked first). Returns whether
// something was imported
- (BOOL)importFiles:(NSArray<NSURL *> *)urls {
    const char *dirc = dm_cheats_dir_path();
    if (!dirc || !*dirc || strlen(dm_cheats_build()) != 16) { NSBeep(); return NO; }   // no folder, or no build ID to name a file by
    NSString *dir = engine_str(dirc), *build = engine_str(dm_cheats_build());
    NSString *tid = [NSString stringWithFormat:@"%016llX", (unsigned long long)dm_profile()->program_id];
    NSFileManager *fm = NSFileManager.defaultManager;
    [fm createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:nil error:nil];
    BOOL any = NO;
    for (NSURL *u in urls) {
        NSString *name = u.lastPathComponent, *dest;
        if ([name.lowercaseString hasSuffix:@".cheats.toml"]) dest = name;
        else if (![name.lowercaseString hasSuffix:@".txt"]) continue;
        else {
            NSString *stem = name.length >= 16 ? [name substringToIndex:16].uppercaseString : @"";
            BOOL hex = stem.length == 16 && [stem rangeOfCharacterFromSet:[NSCharacterSet characterSetWithCharactersInString:@"0123456789ABCDEF"].invertedSet].location == NSNotFound;
            if (hex && ![stem isEqualToString:tid]) dest = [stem stringByAppendingString:@".txt"];   // a title ID name says no build
            else {
                if (![self ask:[NSString stringWithFormat:@"Is “%@” for this version of the game?", name]
                          info:[NSString stringWithFormat:@"Its name does not say which build it is for. It will be used as the cheats of %@.", build_label(dm_cheats_build(), dm_cheats_version())]
                           yes:@"Use for This Build"]) continue;
                dest = [build stringByAppendingString:@".txt"];
            }
        }
        NSString *path = [dir stringByAppendingPathComponent:dest];
        if ([u.path.stringByStandardizingPath.lowercaseString isEqualToString:path.stringByStandardizingPath.lowercaseString]) continue;   // already the folder's own file
        if ([fm fileExistsAtPath:path]) {
            if (![self ask:[NSString stringWithFormat:@"Replace %@?", dest] info:[NSString stringWithFormat:@"The current one is kept as %@.bak (an older %@.bak is replaced).", dest, dest] yes:@"Replace"]) continue;
            NSString *bak = [path stringByAppendingString:@".bak"];
            [fm removeItemAtPath:bak error:nil];
            [fm moveItemAtPath:path toPath:bak error:nil];
        }
        NSError *e = nil;
        if ([fm copyItemAtURL:u toURL:[NSURL fileURLWithPath:path] error:&e]) any = YES;
        else LOG("[RED] cheats: cannot copy %s into the cheats folder: %s", u.path.UTF8String, e.localizedDescription.UTF8String);
    }
    if (any) { dm_cheats_reload(); _detailsFor = -1; [self refresh]; [self fillDetails]; }
    return any;
}

// ---- the rows ----

// A row of one cheat: its checkbox (or, for a "set" cheat, its name and an Apply button), its value field for an "ask"
// cheat, and ⓘ. The title truncates and is whole in the tooltip, so a long one never widens the panel
- (NSView *)cheatRow:(int)i {
    int kind = dm_cheat_kind_at(i), f = dm_cheat_flags_at(i);
    NSString *title = cheat_row_title(i), *tip = cheat_row_tip(i);
    NSMutableArray<NSView *> *views = [NSMutableArray array];
    NSButton *b;
    if (f & DM_CHEAT_ONCE) {
        NSTextField *l = [NSTextField labelWithString:title];
        l.lineBreakMode = NSLineBreakByTruncatingTail; l.toolTip = tip;
        _labels[@(i)] = l;
        [l setContentCompressionResistancePriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
        [views addObject:l];
        b = panel_button(@"Apply", self, @selector(cheatClicked:));
        b.controlSize = NSControlSizeSmall;
    } else {
        b = [NSButton checkboxWithTitle:title target:self action:@selector(cheatClicked:)];
        ((NSButtonCell *)b.cell).lineBreakMode = NSLineBreakByTruncatingTail;
        [b setContentCompressionResistancePriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
        b.state = cheat_row_state(i);
    }
    b.tag = i; b.enabled = kind == 0; b.toolTip = tip;
    _checks[@(i)] = b;
    if (!(f & DM_CHEAT_ONCE)) [views addObject:b];
    if (f & DM_CHEAT_ASK) {
        NSTextField *v = [NSTextField textFieldWithString:@""];
        char cur[64]; if (dm_cheat_value_get(i, cur, sizeof cur)) v.stringValue = @(cur);
        v.placeholderString = @(dm_cheat_value_bounds(i));
        v.toolTip = [NSString stringWithFormat:@"Value (%s, %s)", dm_cheat_type_at(i), dm_cheat_value_bounds(i)];
        v.tag = i; v.delegate = self; v.controlSize = NSControlSizeSmall;
        [v.widthAnchor constraintEqualToConstant:90].active = YES;
        _values[@(i)] = v;
        [views addObject:v];
    }
    if (f & DM_CHEAT_ONCE) [views addObject:b];
    NSImage *icon = [NSImage imageWithSystemSymbolName:@"info.circle" accessibilityDescription:@"Details"];   // nil only if the symbol is gone
    NSButton *info = icon ? [NSButton buttonWithImage:icon target:self action:@selector(infoClicked:)] : [NSButton buttonWithTitle:@"i" target:self action:@selector(infoClicked:)];
    info.bordered = NO; info.tag = i; info.toolTip = @"Show what it writes now, and its note";
    [views addObject:info];
    return panel_hrow(views);
}

// A section header: the section's name in bold
- (NSView *)sectionRow:(const char *)name {
    NSTextField *l = [NSTextField labelWithString:engine_str(name)];
    l.font = [NSFont boldSystemFontOfSize:NSFont.systemFontSize];
    return l;
}

// Does entry i pass the search text (its name or its section contains it, any case)?
- (BOOL)matches:(int)i {
    NSString *q = _search.stringValue;
    if (!q.length) return YES;
    return [cheat_display_name(i) rangeOfString:q options:NSCaseInsensitiveSearch].location != NSNotFound
        || [engine_str(dm_cheat_section_at(i)) rangeOfString:q options:NSCaseInsensitiveSearch].location != NSNotFound;
}

// What the rows on screen were built from: the signature rebuilt on every refresh, the rows rebuilt when it differs (the
// list, the flags that choose a row's controls, the search text). States and titles are not in it: they change per cheat
// and the update path carries them in place
- (NSString *)rowsSig {
    NSMutableString *s = [NSMutableString stringWithFormat:@"%d/%d/%@/", dm_cheats_ncheats(), dm_cheats_found(), _search.stringValue];
    for (int i = 0, n = dm_cheats_ncheats(); i < n; i++) [s appendFormat:@"%@:%d|", engine_str(dm_cheat_name_at(i)), dm_cheat_flags_at(i)];
    for (int i = 0, n = dm_cheats_nothers(); i < n; i++) [s appendFormat:@"%@:%@|", engine_str(dm_cheats_other(i)), engine_str(dm_cheats_other_version(i))];
    for (int i = 0, n = dm_cheats_nskipped(); i < n; i++) [s appendFormat:@"%@|", engine_str(dm_cheats_skipped_name(i))];
    for (int i = 0, n = dm_cheats_nsources(); i < n; i++) [s appendFormat:@"%@|", engine_str(dm_cheats_source(i))];
    return s;
}

// Rebuild all rows (a reload, a first fill, a new search), keeping the scroll position as far as possible
- (void)rebuildRows {
    NSClipView *clip = _scroll.contentView;
    CGFloat keepY = clip.bounds.origin.y;
    _rebuilding = YES;   // an edit in progress ends now without being applied (its row may be another cheat after a reload)
    for (NSTextField *v in _values.allValues) if (v.currentEditor) [v abortEditing];
    for (NSView *v in [_stack.arrangedSubviews copy]) [v removeFromSuperview];
    _rebuilding = NO;
    [_checks removeAllObjects]; [_values removeAllObjects]; [_labels removeAllObjects];
    const char *sec = "";
    for (int i = 0, n = dm_cheats_ncheats(); i < n; i++) {
        if (!cheat_has_row(i) || ![self matches:i]) continue;
        const char *s = dm_cheat_section_at(i);
        if (strcmp(s, sec)) { sec = s; if (*s) [_stack addArrangedSubview:[self sectionRow:s]]; }
        if (dm_cheat_kind_at(i) == 3) [_stack addArrangedSubview:panel_note(cheat_display_name(i))];   // a label: credits and the like
        else [_stack addArrangedSubview:[self cheatRow:i]];
    }
    for (int i = 0, n = dm_cheats_nskipped(); i < n; i++)
        [_stack addArrangedSubview:panel_note([NSString stringWithFormat:@"Left out of this build: %@ — %@", engine_str(dm_cheats_skipped_name(i)), engine_str(dm_cheats_skipped_why(i))])];
    for (int i = 0, n = dm_cheats_nothers(); i < n; i++)
        [_stack addArrangedSubview:panel_note([NSString stringWithFormat:@"Cheats for %@: another version of the game, its addresses do not fit this one",
                                                build_label(dm_cheats_other(i), dm_cheats_other_version(i))])];
    if (!dm_cheats_found())
        for (int i = 0, n = dm_cheats_nsources(); i < n; i++) {
            NSButton *copy = panel_button(@"Copy Command", self, @selector(copyCompile:)); copy.tag = i; copy.controlSize = NSControlSizeSmall;
            [_stack addArrangedSubview:panel_hrow(@[panel_note([NSString stringWithFormat:@"%@: anchored cheats, not compiled for this build yet", engine_str(dm_cheats_source(i))]), copy])];
        }
    dm_mac_l10n_apply_cheats_rows(_stack);
    _rows_sig = [self rowsSig];
    if (keepY <= 0) return;   // at the top already: the new rows start at the top too
    __weak DmCheatsPanel *wself = self;   // one main-queue tick later: the panel may be hidden by then
    dispatch_async(dispatch_get_main_queue(), ^{
        DmCheatsPanel *s = wself;
        if (!s || !s->_panel || !s->_panel.isVisible) return;
        NSClipView *c = s->_scroll.contentView;
        CGFloat max = fmax(0, s->_doc.frame.size.height - c.bounds.size.height);
        [c setBoundsOrigin:NSMakePoint(0, fmin(keepY, max))];
    });
}

// Copy Command: the command that compiles an anchored source for this build (scripts/cheat_anchor.py, run from the
// nxnative repository's folder; the build's ExeFS/main is the one the NSP script extracted), paths quoted for the shell
- (void)copyCompile:(NSButton *)b {
    NSString *dir = engine_str(dm_cheats_dir_path());
    NSString *cmd = [NSString stringWithFormat:@"python3 scripts/cheat_anchor.py compile %@ --nso '<the ExeFS/main of build %@>' -o %@",
                     shell_quote([dir stringByAppendingPathComponent:engine_str(dm_cheats_source((int)b.tag))]), engine_str(dm_cheats_build()), shell_quote(dir)];
    [NSPasteboard.generalPasteboard clearContents];
    [NSPasteboard.generalPasteboard setString:cmd forType:NSPasteboardTypeString];
    _detailsFor = -2;   // the timer leaves this text alone
    _details.stringValue = [@"Copied (run it in the nxnative folder): " stringByAppendingString:cmd];
    dm_mac_l10n_apply_view(_details);
}

// Update the rows in place (a click, a timer tick, a menu toggle): each control's state, enabled flag and title; a value
// field the player is editing is left alone
- (void)updateRows {
    [_checks enumerateKeysAndObjectsUsingBlock:^(NSNumber *k, NSButton *b, BOOL *stop) {
        (void)stop; int i = k.intValue;
        BOOL once = (dm_cheat_flags_at(i) & DM_CHEAT_ONCE) != 0;
        b.enabled = dm_cheat_kind_at(i) == 0 && (!once || (dm_cheats_master() && !dm_cheat_on_at(i)));   // Apply: not while one waits
        if (once) {
            NSTextField *l = self->_labels[k];
            NSString *full = dm_mac_l10n_translate_cheat_title(cheat_row_title(i));
            if (l && ![l.stringValue isEqualToString:full]) { l.stringValue = full; l.toolTip = dm_mac_l10n_translate_cheat_tooltip(cheat_row_tip(i)); }
        } else {
            b.state = cheat_row_state(i);
            NSString *full = dm_mac_l10n_translate_cheat_title(cheat_row_title(i));
            if (![b.title isEqualToString:full]) { b.title = full; b.toolTip = dm_mac_l10n_translate_cheat_tooltip(cheat_row_tip(i)); }
        }
    }];
    [_values enumerateKeysAndObjectsUsingBlock:^(NSNumber *k, NSTextField *v, BOOL *stop) {
        (void)stop;
        if (v.currentEditor) return;
        char cur[64]; if (dm_cheat_value_get(k.intValue, cur, sizeof cur) && ![v.stringValue isEqualToString:@(cur)]) v.stringValue = @(cur);
    }];
}

// The details line: the shown cheat's dry run and note, or the load report
- (void)fillDetails {
    if (_detailsFor == -1) { _details.stringValue = engine_str(dm_cheats_report()); return; }
    if (_detailsFor < 0 || _detailsFor >= dm_cheats_ncheats()) { _details.stringValue = @""; return; }
    char pv[1024]; dm_cheat_preview(_detailsFor, pv, sizeof pv);
    NSMutableString *t = [NSMutableString stringWithFormat:@"%@\n%@", cheat_display_name(_detailsFor), engine_str(pv)];
    const char *note = dm_cheat_note_at(_detailsFor);
    if (note && *note) [t appendString:engine_str(note)];
    _details.stringValue = [t stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
}

// The Select All / Deselect All buttons' enable state: Select All while some switchable plain cheat is off, Deselect All
// while one is on (the same cheats setPlainCheatsOn: flips); both off while Cheats On is off
- (void)updateSelectButtons {
    BOOL someOff = NO, someOn = NO;
    for (int i = 0, n = dm_cheats_ncheats(); i < n; i++) {
        if (dm_cheat_kind_at(i) != 0 || (dm_cheat_flags_at(i) & (DM_CHEAT_PAIR_OFF | DM_CHEAT_ONCE))) continue;
        if (dm_cheat_on_at(i)) someOn = YES; else someOff = YES;
        if (someOn && someOff) break;
    }
    _selectAll.enabled = someOff && dm_cheats_master();
    _deselectAll.enabled = someOn && dm_cheats_master();
}

// The header's one line (the folder missing, the counts and the build's version, or no file of this build) and the
// master switch and safe-mode controls
- (void)fillHeader {
    const char *dir = dm_cheats_dir_path();
    int n = 0, on = 0, masters = 0;   // switchable cheats and those on; master codes are counted apart (always on)
    for (int i = 0, c = dm_cheats_ncheats(); i < c; i++) {
        int kind = dm_cheat_kind_at(i);
        if (!cheat_has_row(i) || kind == 3) continue;
        if (kind == 1) { masters++; continue; }
        n++; on += kind == 0 && dm_cheat_on_at(i);
    }
    const char *bid = dm_cheats_build();
    NSString *build = build_label(bid, dm_cheats_version());
    if (!dir || !*dir) _header.stringValue = bid && *bid
        ? [NSString stringWithFormat:@"%@ — cheats off (DM_CHEATS or DM_ROOT is not set)", build]
        : @"Cheats are off: no cheats folder (DM_CHEATS or DM_ROOT is not set)";
    else if (dm_cheats_found()) _header.stringValue = [NSString stringWithFormat:@"%@: %d cheats, %d on%@", build, n, on,
                                                        masters ? [NSString stringWithFormat:@", %d master", masters] : @""];
    else _header.stringValue = [NSString stringWithFormat:@"No cheats for %@", build];
    _header.toolTip = engine_str(dm_cheats_report());
    _copyBuild.hidden = !(bid && *bid);
    if (bid && *bid) _copyBuild.toolTip = [NSString stringWithFormat:@"Copy %@", engine_str(bid)];
    dm_mac_l10n_apply_view(_header);
    _master.state = dm_cheats_master() ? NSControlStateValueOn : NSControlStateValueOff;
    _safeRow.hidden = !dm_cheats_safe();
}

// The one refresh: the header and the buttons always, the rows rebuilt when what they show changed, only updated when it
// did not. Nothing happens while the panel is not on screen — it fills itself in show
- (void)refresh {
    if (!_panel || !_panel.isVisible) return;
    [self fillHeader];
    [self updateSelectButtons];
    _openFolder.enabled = ({ const char *d = dm_cheats_dir_path(); d && *d; });
    if (![_rows_sig isEqualToString:[self rowsSig]]) [self rebuildRows];
    else [self updateRows];
}

// Arm the ~1 s refresh unless it is already running: called by show and by the app's return to the foreground
- (void)startTimer {
    if (_refreshTimer.isValid) return;
    _refreshTimer = [NSTimer scheduledTimerWithTimeInterval:1.0 target:self selector:@selector(tick) userInfo:nil repeats:YES];
}

// One timer tick: refresh the rows (and the details of a shown cheat, whose dry run changes with the game), and stop for a
// panel that is no longer on screen
- (void)tick {
    if (!_panel.isVisible) { [_refreshTimer invalidate]; _refreshTimer = nil; return; }
    [self refresh];
    if (_detailsFor >= 0) [self fillDetails];
}

// The app was deactivated: the utility panel goes off screen with it, so the refresh timer stops until the app comes back
- (void)appResignedActive:(NSNotification *)n {
    (void)n;
    _upOnDeactivate = _panel.isVisible;
    [_refreshTimer invalidate];
    _refreshTimer = nil;
}

// The app is active again: AppKit brings back a panel that was up, so the timer is armed a main-queue turn later
- (void)appBecameActive:(NSNotification *)n {
    (void)n;
    dispatch_async(dispatch_get_main_queue(), ^{ if (_upOnDeactivate) [self startTimer]; });
}

// Shown: order the panel front (created first if needed) — orderFront, not makeKeyAndOrderFront, so the game window stays
// key. While the panel is on screen a ~1 s timer refreshes it
- (void)show {
    if (!_panel) [self makePanel];
    [_panel orderFront:self];
    [self refresh];
    [self startTimer];
}

// The close button: hide instead of close (the panel object and its autosaved frame stay), and stop the refresh timer
- (BOOL)windowShouldClose:(NSWindow *)w {
    if (w != _panel) return YES;
    [_refreshTimer invalidate];
    _refreshTimer = nil;
    for (NSTextField *v in _values.allValues) if (v.currentEditor) [v abortEditing];   // an unfinished value is abandoned
    [self giveKeyBack];   // while the panel is still key
    [_panel orderOut:nil];
    return NO;
}
@end

void front_run(void (*guest)(void)) {
    const char *net = getenv("DM_NETWORK");
    if (net && !strcmp(net, "lan")) {
        dm_lan_apply_saved_peers();
        dm_lan_discovery_start();   // the launcher already asked for local network access
    }
    // Keep the latency-critical activity token alive for the host process, including windowless play.
    static id<NSObject> game_activity;
    if (!game_activity)
        game_activity = [NSProcessInfo.processInfo beginActivityWithOptions:NSActivityUserInitiated | NSActivityLatencyCritical reason:@"game"];
    if (!getenv("DM_WINDOW")) {
        kern_return_t kr;
        int role_status = front_windowless_role(getenv("DM_WINDOWLESS_ROLE"), &kr);
        if (role_status > 0) LOG("front end: applied the default application task role for windowless play");
        else if (role_status < 0) LOG("front end: could not apply the default application task role (Mach error %d)", kr);
        else LOG("front end: kept the existing task role (DM_WINDOWLESS_ROLE=0)");
        guest();
        return;
    }
    @autoreleasepool {
        [NSApplication sharedApplication];
        // DM_CURSOR_HIDDEN=1 (see the pointer below) hides it here, before the app takes the front: a hide after the window left the pointer up until it ran. The
        // launcher's console also yields the front to the game rather than let LaunchServices activate it when it registers, which shows the pointer whatever the app
        // hid (issue #380)
        const char *ch = getenv("DM_CURSOR_HIDE"), *hs = getenv("DM_CURSOR_HIDDEN"); double idle = ch && *ch ? atof(ch) : 3.0;
        int start_hidden = idle > 0 && hs && !strcmp(hs, "1");
        if (start_hidden) [NSCursor hide];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        NSRect r = NSMakeRect(0, 0, 1280, 720);
        NSWindow *win = [[NSWindow alloc] initWithContentRect:r
                                                    styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskResizable
                                                      backing:NSBackingStoreBuffered defer:NO];
        win.title = @(dm_profile()->name);   // the game profile's name (game name label)
        win.backgroundColor = NSColor.blackColor;   // black backing behind the Metal layer (matches iOS; prevents window-background bleed when non-opaque)
        // DM_WINDOW_TOP=1 (scripts/regress.py): a host another process starts is not activated (its focus state stays 2), so its window opened behind other apps' windows where
        // macOS throttles the display link (Breath of the Wild stepped up to 3 vsyncs at boot and stayed at 20 fps). A floating window still pinned to one Space is throttled
        // the same way when the user switches Spaces; joining every Space needs FullScreenAuxiliary instead of FullScreenPrimary (AppKit forbids combining CanJoinAllSpaces and
        // FullScreenPrimary), so startup DM_FULLSCREEN is ignored while DM_WINDOW_TOP is set.
        int want_top = front_mac_window_top(getenv("DM_WINDOW_TOP"));
        const char *fs = getenv("DM_FULLSCREEN");   // 1 (or any value but 0): start in fullscreen; 0, the settings window's Window, or unset: a window
        int asked_fs = front_mac_want_fullscreen(fs, 0);
        int want_fs = front_mac_want_fullscreen(fs, want_top);
        if (want_top) {
            win.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary;
            win.level = NSFloatingWindowLevel;
        } else {
            // Fullscreen: without FullScreenPrimary the green button only zooms the window. The present path already scales
            // the game picture to fit the drawable with black bars around it, so fullscreen keeps the game's aspect ratio.
            win.collectionBehavior = NSWindowCollectionBehaviorFullScreenPrimary;
        }
        // Scripted controller input and DM_PAD_BACKGROUND=1 reach the game independently of the Mac key window. Keep the guest in focus by default so a desktop
        // focus change cannot pause or freeze its world while a script or background controller plays it. DM_FOCUS_KEEP=0 opts back into desktop focus changes.
        int strict_focus_keep = front_mac_keep_focus(getenv("DM_FOCUS_KEEP"), getenv("DM_KEYS"), getenv("DM_CTL"),
                                                     front_mac_pad_background(getenv("DM_PAD_BACKGROUND")));
        DmGameView *v = [[DmGameView alloc] initWithFrame:r];
        win.contentView = v;
        v.pauseOnFocusLoss = front_mac_pause_on_focus_loss(getenv("DM_PAUSE_ON_FOCUS_LOSS"), strict_focus_keep) != 0;
        // DM_FOCUS_KEEP (on by default when Pause When Unfocused is off; =0 turns it off): keep guest focus so games like
        // Tears of the Kingdom and Ocarina of Time do not freeze when clicking another app.
        g_focus_keep = strict_focus_keep || (!v.pauseOnFocusLoss && (!getenv("DM_FOCUS_KEEP") || atoi(getenv("DM_FOCUS_KEEP"))));
        if (g_focus_keep) LOG("front end: keeping guest focus while the game window is up");
        __block int hold = FRONT_MAC_WINDOW_RUNNING;
        void (^sync_hold)(BOOL, BOOL, BOOL) = ^(BOOL pause_on_focus_loss, BOOL key, BOOL minimized) {
            if (g_bg || g_dc.paused) return;
            int next = front_mac_window_hold(pause_on_focus_loss, key, minimized, g_text_box);
            if (next == hold) return;
            int old = hold;
            hold = next;
            // A minimized window stays suspended when the focus pause is toggled off.
            if (next == FRONT_MAC_WINDOW_MINIMIZED) dm_audio_suspend(1);
            if (old == FRONT_MAC_WINDOW_RUNNING) dm_gfx_suspend(1);
            if (next == FRONT_MAC_WINDOW_PAUSED) {
                dm_audren_pause(1);
                dm_audio_pause(1);
                guest_clock_freeze_for(DM_CLOCK_MAC_FOCUS, 1);
                if (game_activity) { [NSProcessInfo.processInfo endActivity:game_activity]; game_activity = nil; }
                LOG("front end: Mac focus pause: paused");
            } else if (old == FRONT_MAC_WINDOW_PAUSED) {
                if (!game_activity)
                    game_activity = [NSProcessInfo.processInfo beginActivityWithOptions:NSActivityUserInitiated | NSActivityLatencyCritical reason:@"game"];
                if (next == FRONT_MAC_WINDOW_RUNNING) dm_gfx_suspend(0);
                guest_clock_freeze_for(DM_CLOCK_MAC_FOCUS, 0);
                dm_audio_pause(0);
                dm_audren_pause(0);
                LOG("front end: Mac focus pause: resumed");
            } else if (next == FRONT_MAC_WINDOW_RUNNING) {
                dm_gfx_suspend(0);
            }
            if (old == FRONT_MAC_WINDOW_MINIMIZED) dm_audio_suspend(0);
        };
        v.syncWindowHold = sync_hold;
        g_sync_hold = ^{ sync_hold(v.pauseOnFocusLoss, win.isKeyWindow, win.miniaturized); };
        v.wantsLayer = YES;
        g_layer = [CAMetalLayer layer];
        g_layer.device = MTLCreateSystemDefaultDevice();
        front_hdr_layer_apply(g_layer, 0);   // the game's sRGB bytes, labelled as such rather than by the format's default
        g_layer.contentsScale = win.backingScaleFactor;
        layer_opaque_sync(win.screen ?: NSScreen.mainScreen, want_fs);
        // Apple's HUD over the game (frame rate, frame and GPU time, memory): front_hud_env turns it on before the first device. The layer's developerHUDProperties
        // stay unset: mode=default forces this layer's HUD on, so the Metal HUD menu's Hide HUD left it on screen
        dm_mac_hud_init(g_layer);
        v.layer = g_layer; [(DmGameView *)v fitDrawable];
        [win center];
        // DM_SCREEN: the screen the window opens on (and goes fullscreen on), by CGDirectDisplayID (NSScreenNumber), #<n> for its 0-based index in
        // NSScreen.screens, or a case-insensitive part of its localizedName (front_mac_present.h). Unset, macOS places it, which for a process another one
        // starts (scripts/bench.py, regress.py) is the screen the user is working on, not the one asked for. After the move, fitDrawable syncs the layer's
        // backing scale and drawable size in pixels so a window moved between Retina and non-Retina screens does not keep the first screen's scale until resize.
        const char *screen_env = getenv("DM_SCREEN");
        if (screen_env && *screen_env) {
            NSArray<NSScreen *> *all = NSScreen.screens;
            int n = (int)all.count;
            front_mac_screen_info *info = n > 0 ? calloc((size_t)n, sizeof *info) : NULL;
            for (int i = 0; info && i < n; i++) {
                info[i].display_id = [all[i].deviceDescription[@"NSScreenNumber"] unsignedIntValue];
                info[i].name = all[i].localizedName.UTF8String;
            }
            int idx = info ? front_mac_pick_screen(screen_env, info, n) : -1;
            if (info && idx >= 0) {
                NSScreen *pick = all[idx];
                NSRect vf = pick.visibleFrame, wf = win.frame;
                [win setFrameOrigin:NSMakePoint(floor(NSMidX(vf) - wf.size.width / 2), floor(NSMidY(vf) - wf.size.height / 2))];
                [(DmGameView *)v fitDrawable];
                LOG("front end: window on screen '%s' (id %u, #%d) at scale %.2g (DM_SCREEN)",
                    info[idx].name ?: "", info[idx].display_id, idx, win.backingScaleFactor);
            } else {
                NSMutableString *avail = [NSMutableString new];
                for (int i = 0; info && i < n; i++)
                    [avail appendFormat:@"%s#%d '%s' (id %u)", i ? ", " : "", i, info[i].name ?: "", info[i].display_id];
                LOG("front end: DM_SCREEN=%s names no screen (available: %s); macOS places the window",
                    screen_env, avail.length ? avail.UTF8String : "none");
            }
            free(info);
        }
        [win makeKeyAndOrderFront:nil];
        screen_refresh(win.screen ?: NSScreen.mainScreen);
        layer_opaque_sync(win.screen ?: NSScreen.mainScreen, want_fs);
        g_win = win;
        dm_mac_fps_init();
        // Activated once the run loop below runs, not here: an app that takes the front while its main thread is still busy with the setup below can show
        // the pointer for a frame although it hid it (DM_CURSOR_HIDDEN, issue #380)
        dispatch_async(dispatch_get_main_queue(), ^{ [NSApp activateIgnoringOtherApps:YES]; });
        // DM_WINDOW_TOP=1 orders the floating window in front without activation; the log still records every visibility change either way
        if (want_top) {
            [win orderFrontRegardless];
            LOG("front end: window kept in front, on every Space (DM_WINDOW_TOP)");
            if (asked_fs) LOG("front end: ignoring DM_FULLSCREEN while DM_WINDOW_TOP is set");
        }
        // Covered, the display link would pace the game at that rate (Star Fox: 333 ms frames while the player typed in another app), so the present thread paces presents by the
        // host's clock until the window is visible again (nvn_mtl.m link_sync). The state is read once more a second after opening: a window that opens behind another and stays
        // there may send no change (a second, not at once, to leave the window server time to place it)
        void (^occl)(void) = ^{ static int vis = -1; int v = (win.occlusionState & NSWindowOcclusionStateVisible) != 0; if (v == vis) return; vis = v; g_window_covered = !v;
            if (v) { dm_fstep_settle(); LOG("front end: window visible"); } else LOG("front end: window covered (its display link fires about once a second: presents follow the host's clock until it is visible)"); };
        [[NSNotificationCenter defaultCenter] addObserverForName:NSWindowDidChangeOcclusionStateNotification object:win queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *n) { (void)n; occl(); }];
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), occl);
        // Main menu: AppKit runs ⌘ shortcuts only through menu items, so ⌘Q quits and ⌃⌘F toggles fullscreen from here (AppKit shows the item as Globe-F and keeps ⌃⌘F as a hidden twin)
        NSMenu *bar = [NSMenu new], *app = [NSMenu new], *wm = [[NSMenu alloc] initWithTitle:@"Window"];
        [[bar addItemWithTitle:@"" action:nil keyEquivalent:@""] setSubmenu:app];
        [app addItemWithTitle:[@"Quit " stringByAppendingString:@(dm_profile()->name)] action:@selector(terminate:) keyEquivalent:@"q"];
        // Cheats (hle_cheats.c): the rows rebuild on every open through the delegate, the same rows the file reload changes
        g_cheats_menu = [DmCheatsMenuDelegate new];
        NSMenu *cm = [[NSMenu alloc] initWithTitle:@"Cheats"];
        cm.delegate = g_cheats_menu;
        cm.autoenablesItems = NO;   // the delegate sets enabled on every row itself
        // Fill the rows now: AppKit matches a key equivalent (⌘R, ⌘⇧C) only against items that exist, and it calls the
        // delegate's menuNeedsUpdate: when the menu is opened, not at launch, so without this neither works until the
        // Cheats menu has been opened once. Every open rebuilds them through the delegate as before
        [g_cheats_menu menuNeedsUpdate:cm];
        [[bar addItemWithTitle:@"Cheats" action:nil keyEquivalent:@""] setSubmenu:cm];
        if (dm_game_imports("_ZN2nn3nfp")) {
            g_amiibo_menu = [DmAmiiboMenuDelegate new];
            NSMenu *am = [[NSMenu alloc] initWithTitle:@"Amiibo"];
            am.delegate = g_amiibo_menu; am.autoenablesItems = NO;
            [g_amiibo_menu menuNeedsUpdate:am];   // so that the key equivalent exists before the menu is first opened
            [[bar addItemWithTitle:@"Amiibo" action:nil keyEquivalent:@""] setSubmenu:am];
        }
        if (getenv("DM_CHEATS_WINDOW") && atoi(getenv("DM_CHEATS_WINDOW")))   // the Cheats panel open from the start (beside the game, not key)
            dispatch_async(dispatch_get_main_queue(), ^{ [g_cheats_menu showPanel:nil]; });
        [[bar addItemWithTitle:@"Window" action:nil keyEquivalent:@""] setSubmenu:wm];
        [wm addItemWithTitle:@"Enter Full Screen" action:@selector(toggleFullScreen:) keyEquivalent:@"f"].keyEquivalentModifierMask = NSEventModifierFlagControl | NSEventModifierFlagCommand;
        NSMenuItem *pause_item = [wm addItemWithTitle:@"Pause When Unfocused"
                                               action:strict_focus_keep ? nil : @selector(togglePauseOnFocusLoss:) keyEquivalent:@""];
        pause_item.target = v;
        pause_item.state = v.pauseOnFocusLoss ? NSControlStateValueOn : NSControlStateValueOff;
        {   // HDR (DmHdrMenu above): ⌃⌘H is free (⌘H hides the app, ⌥⌘H the others, ⌃⌘F is full screen)
            static DmHdrMenu *hdrm; hdrm = [DmHdrMenu new];
            NSMenu *hm = [[NSMenu alloc] initWithTitle:@"HDR"]; hm.delegate = hdrm;
            for (int i = 0; i < 3; i++) { NSMenuItem *it = [hm addItemWithTitle:k_hdr_titles[i] action:@selector(pick:) keyEquivalent:@""]; it.tag = i; it.target = hdrm; }
            [hm addItem:[NSMenuItem separatorItem]];
            NSMenuItem *cy = [hm addItemWithTitle:@"Next HDR Mode" action:@selector(cycle:) keyEquivalent:@"h"];
            cy.keyEquivalentModifierMask = NSEventModifierFlagControl | NSEventModifierFlagCommand; cy.target = hdrm;
            [wm addItem:[NSMenuItem separatorItem]];
            [[wm addItemWithTitle:@"HDR" action:nil keyEquivalent:@""] setSubmenu:hm];
            g_hdr_menu = hm;
        }
        NSMenu *controls = [[NSMenu alloc] initWithTitle:@"Controls"];
        NSMenuItem *stickMotion = [controls addItemWithTitle:@"Right Stick Motion" action:@selector(toggleStickMotion:) keyEquivalent:@"g"];
        stickMotion.target = v;
        stickMotion.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
        stickMotion.state = dm_stick_motion_enabled() ? NSControlStateValueOn : NSControlStateValueOff;
        NSMenuItem *reassign = [controls addItemWithTitle:@"Reassign Players" action:@selector(reassignPlayers:) keyEquivalent:@"p"];
        reassign.target = v;
        reassign.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
        [[bar insertItemWithTitle:@"Controls" action:nil keyEquivalent:@"" atIndex:bar.numberOfItems - 1] setSubmenu:controls];
        g_shot_target = [DmShotTarget new];
        [wm addItem:NSMenuItem.separatorItem];
        NSMenuItem *ts = [wm addItemWithTitle:@"Take Screenshot" action:@selector(takeScreenshot:) keyEquivalent:@"s"];
        ts.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift; ts.target = g_shot_target;
        [wm addItemWithTitle:@"Show Screenshots" action:@selector(showScreenshots:) keyEquivalent:@""].target = g_shot_target;
        [[bar addItemWithTitle:@"Controllers" action:nil keyEquivalent:@""] setSubmenu:front_controllers_menu()];
        dm_mac_menu_finalize(bar);
        NSApp.mainMenu = bar;
        if (want_fs) {
            g_fs_asked = CACurrentMediaTime(); g_fs_starting = 1;   // front_screen_settling: the display link waits for fullscreen
            // A game opened from a fullscreen app starts while macOS leaves that Space. Wait for activation and for the window to reach the active Space before asking for fullscreen
            // (whichever happens last), and repeat a refused startup request once. Only a request made here owns a retry; a later player request must never restart startup handling
            static DmWinDelegate *wd; wd = [DmWinDelegate new]; win.delegate = wd;
            __block int want = 1, retried = 0, entering = 0;
            void (^enter)(void) = ^{
                if (!want || (win.styleMask & NSWindowStyleMaskFullScreen) || !NSApp.isActive || !win.isOnActiveSpace) return;
                want = 0; entering = 1; [win toggleFullScreen:nil]; };
            g_fs_failed = ^{
                if (!entering) return;
                entering = 0;
                LOG("front end: fullscreen was refused (app active %d, window on the active Space %d)%s", NSApp.isActive, win.isOnActiveSpace, retried ? "" : ", asking once more");
                if (retried) { g_fs_starting = 0; layer_opaque_sync(win.screen, 0); return; }
                retried = 1; want = 1; dispatch_async(dispatch_get_main_queue(), enter); };
            [NSNotificationCenter.defaultCenter addObserverForName:NSApplicationDidBecomeActiveNotification object:nil queue:nil usingBlock:^(NSNotification *n) { (void)n; enter(); }];
            [NSWorkspace.sharedWorkspace.notificationCenter addObserverForName:NSWorkspaceActiveSpaceDidChangeNotification object:nil queue:nil usingBlock:^(NSNotification *n) { (void)n; enter(); }];
            for (NSNotificationName nm in @[NSWindowWillEnterFullScreenNotification, NSWindowWillExitFullScreenNotification])
                [NSNotificationCenter.defaultCenter addObserverForName:nm object:win queue:nil usingBlock:^(NSNotification *n) {
                    (void)n; want = 0;
                    if (!entering) g_fs_failed = nil; }];   // the player took over while startup was waiting; our own transition has entering set
            [NSNotificationCenter.defaultCenter addObserverForName:NSWindowDidEnterFullScreenNotification object:win queue:nil usingBlock:^(NSNotification *n) {
                (void)n; want = 0; entering = 0; g_fs_failed = nil; }];   // startup succeeded: later manual refusals have no startup request to retry
            dispatch_async(dispatch_get_main_queue(), enter);
        }
        // The pointer hides after DM_CURSOR_HIDE seconds (3 by default, 0 keeps it) without movement over the game, and comes back with the next movement, click or scroll. macOS
        // hides it only for a game that asks (a game window does not, and a pointer left over a fullscreen game stays on the picture); it is also shown whenever the window is
        // not key or the pointer is outside the game view, so the title bar and other windows keep theirs
        win.acceptsMouseMovedEvents = YES;
        if (idle > 0) {
            // DM_CURSOR_HIDDEN=1: the launcher's console had the pointer hidden when it started this game, so it starts hidden too (start_hidden, hidden at the top) and does
            // not flash up until the first idle poll. The not-over rule below waits (armed) until the game window has been under the pointer once, as a new window is not key
            // yet when the timer first runs
            __block double last = CACurrentMediaTime(); __block int hidden = start_hidden, armed = start_hidden;
            void (^show)(void) = ^{ if (hidden) { hidden = 0; [NSCursor unhide]; } };
            [NSEvent addLocalMonitorForEventsMatchingMask:NSEventMaskMouseMoved | NSEventMaskLeftMouseDragged | NSEventMaskRightMouseDragged | NSEventMaskOtherMouseDragged |
                NSEventMaskLeftMouseDown | NSEventMaskRightMouseDown | NSEventMaskOtherMouseDown | NSEventMaskScrollWheel handler:^NSEvent *(NSEvent *e) { last = CACurrentMediaTime(); show(); return e; }];
            [NSTimer scheduledTimerWithTimeInterval:0.25 repeats:YES block:^(NSTimer *t) {
                (void)t; NSView *cv = win.contentView;
                int over = win.isKeyWindow && NSApp.isActive && NSPointInRect([cv convertPoint:win.mouseLocationOutsideOfEventStream fromView:nil], cv.bounds);
                if (over) armed = 0;
                if (hidden && !over && !armed) show();
                else if (!hidden && over && CACurrentMediaTime() - last >= idle) { hidden = 1; [NSCursor hide]; } }];
        }
        dm_haptics_apple_init();
        key_map_default(&g_keys); key_state_clear(&g_key_state);
        NSString *keys = input_preference_map(input_preferences_domain(), "DM_KEYMAP", 0);
        if (keys) key_map_parse(&g_keys, keys.UTF8String);
        hq_start();
        bg_start();
        front_controllers_start();
        kbd_player_start();
        front_controllers_set_count_cb(dc_count_changed);
        hq_log_setting();
        [NSNotificationCenter.defaultCenter addObserverForName:GCControllerDidConnectNotification object:nil queue:NSOperationQueue.mainQueue
                                                   usingBlock:^(NSNotification *n) { (void)n; hq_log_setting(); }];
        front_mac_input_init(&g_in, front_mac_pad_background(getenv("DM_PAD_BACKGROUND")), win.isKeyWindow, win.miniaturized);
        [NSEvent addLocalMonitorForEventsMatchingMask:NSEventMaskKeyDown | NSEventMaskKeyUp handler:^NSEvent *(NSEvent *e) {
            if (e.window != win) return e;   // Only swallow keys for the game window; other windows such as the software keyboard input box receive typing as usual
            if (e.type == NSEventTypeKeyDown && (e.modifierFlags & NSEventModifierFlagCommand)) return e;   // ⌘ shortcuts go to the menu; a key released while ⌘ is held still reaches the game, or it would stay pressed
            if (e.type == NSEventTypeKeyDown && fn_shortcut(e)) return e;   // fn (Globe) + a letter is the system's (fn+F full screen, GitHub issue #873), not the game's F
            if (!e.isARepeat) on_key(e, e.type == NSEventTypeKeyDown);
            return nil;   // Swallow it to avoid the system beep
        }];
        [[NSNotificationCenter defaultCenter] addObserverForName:NSWindowWillCloseNotification object:win queue:nil
                                                      usingBlock:^(NSNotification *n) { (void)n; exit(0); }];
        // Lifecycle (hle.h / dm.h): focus lost → 2, focus regained → 1; minimized → 3 + audio paused + GPU suspended, restored → resume (followed by focus regained → 1).
        // Input is released when the window stops being key (and when it is minimized) and taken up again when it is key again
        NSNotificationCenter *nc = NSNotificationCenter.defaultCenter;
        [nc addObserverForName:NSWindowDidChangeScreenNotification object:win queue:nil usingBlock:^(NSNotification *n) { (void)n; screen_refresh(win.screen); if (win.screen) g_layer.contentsScale = win.backingScaleFactor; layer_opaque_sync(win.screen, win_fullscreen(win) || g_fs_starting); screen_match_apply(); dm_fstep_settle(); }];
        [nc addObserverForName:NSApplicationDidChangeScreenParametersNotification object:nil queue:nil usingBlock:^(NSNotification *n) { (void)n; screen_refresh(win.screen); layer_opaque_sync(win.screen, win_fullscreen(win) || g_fs_starting); }];
        // Entering and leaving fullscreen: the layer is layer-backed, so its frame (and with it the drawable) follows the
        // content view by itself; only the scale factor has to be carried over to the screen the window ended up on. The screen's rate is matched in fullscreen only (screen_match_apply)
        [nc addObserverForName:NSWindowWillEnterFullScreenNotification object:win queue:nil usingBlock:^(NSNotification *n) { (void)n; layer_opaque_sync(win.screen, 1); dm_fstep_settle(); }];
        [nc addObserverForName:NSWindowWillExitFullScreenNotification object:win queue:nil usingBlock:^(NSNotification *n) { (void)n; dm_fstep_settle(); }];
        [nc addObserverForName:NSWindowDidEnterFullScreenNotification object:win queue:nil usingBlock:^(NSNotification *n) { (void)n; screen_refresh(win.screen); g_layer.contentsScale = win.backingScaleFactor; layer_opaque_sync(win.screen, 1); screen_match_apply(); g_fullscreen = 1; g_fs_starting = 0; dm_fstep_settle(); }];   // the switch first: front_screen_settling holds the link until it settles
        [nc addObserverForName:NSWindowDidExitFullScreenNotification object:win queue:nil usingBlock:^(NSNotification *n) { (void)n; g_fullscreen = 0; screen_refresh(win.screen); g_layer.contentsScale = win.backingScaleFactor; layer_opaque_sync(win.screen, 0); screen_match_apply(); dm_fstep_settle(); }];
        [nc addObserverForName:NSWindowDidResignKeyNotification object:win queue:nil usingBlock:^(NSNotification *n) {
            (void)n;
            hq_close(); [NSCursor setHiddenUntilMouseMoves:NO]; display_awake(0);
            input_sync(0, win.miniaturized || g_bg != 0, g_text_box);
            if (!win.miniaturized && !g_text_box && !g_focus_keep && !g_bg && !g_dc.paused) dm_focus_set(2);
            sync_hold(v.pauseOnFocusLoss, NO, win.miniaturized);
        }];
        [nc addObserverForName:NSWindowDidBecomeKeyNotification object:win queue:nil usingBlock:^(NSNotification *n) {
            (void)n;
            if (g_bg) return;   // paused in the background (bg_enter): bg_resume takes it back
            if (!g_text_box) display_awake(1);
            input_sync(1, win.miniaturized, g_text_box);
            sync_hold(v.pauseOnFocusLoss, YES, win.miniaturized);
            if (!win.miniaturized && !g_dc.paused) dm_focus_set(1);
        }];
        [nc addObserverForName:NSWindowDidMiniaturizeNotification object:win queue:nil usingBlock:^(NSNotification *n) {
            (void)n;
            hq_close(); [NSCursor setHiddenUntilMouseMoves:NO]; display_awake(0);
            input_sync(win.isKeyWindow, 1, g_text_box);
            dm_focus_set(3);
            sync_hold(v.pauseOnFocusLoss, win.isKeyWindow, YES);
        }];
        [nc addObserverForName:NSWindowDidDeminiaturizeNotification object:win queue:nil usingBlock:^(NSNotification *n) {
            (void)n;
            if (g_dc.paused || g_bg) return;
            sync_hold(v.pauseOnFocusLoss, win.isKeyWindow, NO);
            dm_focus_set(g_focus_keep || win.isKeyWindow ? 1 : 2);
            input_sync(win.isKeyWindow, 0, g_text_box);
        }];
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{
            if (g_bg || g_dc.paused) return;
            if (v.pauseOnFocusLoss && !win.isKeyWindow && !g_text_box && !g_focus_keep) dm_focus_set(win.miniaturized ? 3 : 2);
            sync_hold(v.pauseOnFocusLoss, win.isKeyWindow, win.miniaturized);
        });
        display_awake(win.isKeyWindow);   // the window may have become key (makeKeyAndOrderFront above) before these observers were installed
        input_sync(win.isKeyWindow, win.miniaturized, g_text_box);
        // Guest thread: 64 MiB stack (the Switch main thread stack is specified by npdm; the host gives plenty)
        static guest_arg ga; ga.fn = guest;
        pthread_attr_t a; pthread_attr_init(&a); pthread_attr_setstacksize(&a, 64u << 20);
        pthread_t th; if (pthread_create(&th, &a, guest_tramp, &ga)) die("pthread_create guest");
        [NSApp run];
    }
}

// Progress screen of the prepare step (front.h front_progress): a dark view over the game's, the title, a bar and a count, centered; AppKit views, so it draws while the game's thread waits
static NSView *g_prog; static NSTextField *g_prog_title, *g_prog_count; static NSProgressIndicator *g_prog_bar;
static NSTextField *prog_label(NSRect r, CGFloat size, NSFontWeight w, NSColor *c) {
    NSTextField *t = [NSTextField labelWithString:@""]; t.frame = r; t.alignment = NSTextAlignmentCenter; t.textColor = c;
    t.font = [NSFont monospacedDigitSystemFontOfSize:size weight:w]; return t;
}
void (*front_progress_hook)(const char *title, long done, long total);
void front_progress(const char *title, long done, long total) {
    if (!g_layer) return;
    NSString *tt = title ? @(title) : nil;
    void (*hook)(const char *, long, long) = front_progress_hook;
    if (hook) { dispatch_async(dispatch_get_main_queue(), ^{ hook(tt.UTF8String, done, total); }); return; }   // the host app draws it (front.h)
    dispatch_async(dispatch_get_main_queue(), ^{
        if (!tt) { [g_prog removeFromSuperview]; g_prog = nil; return; }
        if (!g_prog) {
            NSView *cv = g_win.contentView;
            g_prog = [[NSView alloc] initWithFrame:cv.bounds]; g_prog.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
            g_prog.wantsLayer = YES; g_prog.layer.backgroundColor = [NSColor colorWithWhite:0.06 alpha:0.94].CGColor;
            NSView *box = [[NSView alloc] initWithFrame:NSMakeRect(floor((cv.bounds.size.width - 400) / 2), floor((cv.bounds.size.height - 96) / 2), 400, 96)];
            box.autoresizingMask = NSViewMinXMargin | NSViewMaxXMargin | NSViewMinYMargin | NSViewMaxYMargin;
            g_prog_title = prog_label(NSMakeRect(0, 62, 400, 30), 20, NSFontWeightSemibold, NSColor.whiteColor);
            g_prog_bar = [[NSProgressIndicator alloc] initWithFrame:NSMakeRect(20, 36, 360, 20)];
            g_prog_bar.style = NSProgressIndicatorStyleBar; g_prog_bar.indeterminate = NO; g_prog_bar.minValue = 0;
            g_prog_count = prog_label(NSMakeRect(0, 4, 400, 22), 13, NSFontWeightRegular, [NSColor colorWithWhite:0.72 alpha:1]);
            [box addSubview:g_prog_title]; [box addSubview:g_prog_bar]; [box addSubview:g_prog_count]; [g_prog addSubview:box];
            [cv addSubview:g_prog];
        }
        g_prog_title.stringValue = tt; g_prog_bar.maxValue = total > 0 ? (double)total : 1; g_prog_bar.doubleValue = (double)done;
        g_prog_count.stringValue = [NSString stringWithFormat:@"%@ of %@", [NSNumberFormatter localizedStringFromNumber:@(done) numberStyle:NSNumberFormatterDecimalStyle],
                                    [NSNumberFormatter localizedStringFromNumber:@(total) numberStyle:NSNumberFormatterDecimalStyle]];
    });
}

// Offline HTML pages (web_apple.m): the page's view covers the game view and resizes with it; it is the first responder while shown (front_web_show), and the game view again after
void front_web_attach(NSView *box) { NSView *v = g_win.contentView; box.frame = v.bounds; [v addSubview:box]; }
void front_web_detach(NSView *box) { if (box.window && box.window.firstResponder != box.window.contentView) [box.window makeFirstResponder:box.window.contentView]; }

// Software keyboard input box (front.h): the main thread shows an NSAlert + text field and the guest thread waits synchronously for the result. Not shown in windowless mode (returns -1, the caller treats it as cancel)
extern int g_swkbd_min_chars;   // hle_swkbd.c: this input's minimum length from ShowKeyboardArg; the applet keeps OK disabled until the text is long enough
int front_user_select(const front_user *users, int count, int allow_create, int allow_skip) {
    if (!g_layer) return FRONT_USER_CANCEL;
    __block int result = FRONT_USER_CANCEL;
    dispatch_sync(dispatch_get_main_queue(), ^{
        input_modal_begin();
        result = user_select_mac(users, count, allow_create, allow_skip);
        input_modal_end();
    });
    return result;
}
int front_text_input(const char *title, const char *sub, const char *guide, const char *initial, int max_chars, char *out, int out_cap) {
    if (!g_layer) return -1;
    __block int r = 0;
    __block NSString *text = nil;
    dispatch_sync(dispatch_get_main_queue(), ^{
        // The box takes the keyboard and the mouse, so the game window never sees the key-up of the button or the touch-up of the click that opened it: nothing may stay pressed
        // while it is up, or the game reads the stuck button / touch the moment the box closes (Stardew Valley's character creation re-opened the keyboard endlessly)
        input_modal_begin();
        int min_chars = g_swkbd_min_chars > 0 ? g_swkbd_min_chars : 0;
        NSString *info = [NSString stringWithFormat:@"%s%s%s", sub ? sub : "", sub && *sub && guide && *guide ? "\n" : "", guide ? guide : ""];
        for (;;) {
            NSAlert *a = [NSAlert new];
            a.messageText = title && *title ? @(title) : @"Input";
            a.informativeText = info;
            [a addButtonWithTitle:@"OK"]; [a addButtonWithTitle:@"Cancel"];
            NSTextField *f = [[NSTextField alloc] initWithFrame:NSMakeRect(0, 0, 300, 24)];
            f.stringValue = text ?: (initial ? @(initial) : @"");
            if (guide && *guide) f.placeholderString = @(guide);
            a.accessoryView = f; a.window.initialFirstResponder = f;
            r = [a runModal] == NSAlertFirstButtonReturn;
            text = f.stringValue;
            if (!r || (int)text.length >= min_chars) break;
            // On hardware the applet would not have accepted the shorter text (OK stayed disabled); a game that rejects it re-opens the keyboard for ever, so the box comes back with the rule instead
            info = [info stringByAppendingFormat:@"\nAt least %d characters are needed here.", min_chars];
        }
        input_modal_end();
    });
    if (!r) return 0;
    (void)max_chars;                              // Truncation is done uniformly in hle_swkbd.c in UTF-16 units
    snprintf(out, out_cap, "%s", text.UTF8String);
    return 1;
}

// Error applet dialog (front.h): the main thread shows the alert (err_dialog_mac.h) while input_modal_begin/end releases keyboard, mouse, touch, and controllers and suppresses focus churn.
// Not shown in windowless mode (returns -1). Quit ends the game as ⌘Q does.
int front_message(const char *title, const char *text) {
    if (!g_layer) return -1;
    dispatch_sync(dispatch_get_main_queue(), ^{
        input_modal_begin();
        dm_touch_set(NULL, 0);
        NSAlert *a = err_dialog_alert(title, text, @(DM_GAME_NAME));
        NSModalResponse r = err_dialog_run(a, g_win);
        input_modal_end();
        if (r == ERR_DIALOG_QUIT) { LOG("front end: quit from the error dialog"); [NSApp terminate:nil]; }
    });
    return 1;
}

// GPU lost (front.h): macOS runs none of the game's GPU work any more and nothing is drawn again. In full screen the frozen game held the whole screen (#1326: WindowServer froze for 40 s
// and its watchdog killed it), so the window leaves full screen first and the alert comes once it has, or after 3 s if it has not. Then the app quits with exit status 70
// (EX_SOFTWARE), so a launcher or script that runs it sees a failed run: exit() runs the same atexit handlers as ⌘Q's terminate (the one will-terminate
// observer, haptics_apple.m's, is an atexit handler too), whose exit status is 0
void front_gpu_lost(void) {
    if (!g_layer) die("GPU access revoked: macOS runs none of this process's GPU work any more");
    LOG("front end: the GPU no longer runs the game's work; telling the player and quitting");
    dispatch_async(dispatch_get_main_queue(), ^{
        __block int told = 0;
        void (^tell)(void) = ^{
            if (told++) return;
            NSAlert *a = [NSAlert new];
            a.alertStyle = NSAlertStyleCritical;
            a.messageText = [@"The GPU stopped running " stringByAppendingString:@(dm_profile()->name)];   // @(): the name is UTF-8, which %s would not read as such
            a.informativeText = [NSString stringWithFormat:@"After a GPU error, macOS stopped running the game's GPU work, so nothing more can be drawn and the game quits. The log has the details. "
                                                           "Please report it on GitHub with python3 scripts/bug_report.py %@, which collects the log.", @(dm_profile()->id)];
            [a addButtonWithTitle:@"Quit"];
            // An app opened in the background would leave the alert behind other apps' windows, and DM_WINDOW_TOP's floating game window would cover it
            [NSApp activateIgnoringOtherApps:YES];
            [a layout]; NSWindow *game = g_win; if (game && a.window.level <= game.level) a.window.level = game.level + 1;
            [a runModal];
            exit(70);
        };
        NSWindow *win = g_win;
        if (!(win.styleMask & NSWindowStyleMaskFullScreen)) { tell(); return; }
        [NSNotificationCenter.defaultCenter addObserverForName:NSWindowDidExitFullScreenNotification object:win queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *n) { (void)n; tell(); }];
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 3 * NSEC_PER_SEC), dispatch_get_main_queue(), tell);
        [win toggleFullScreen:nil];
    });
}

#include "front_mac_live_settings_mac.inc"
