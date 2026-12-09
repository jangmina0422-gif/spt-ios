// The in-game menu: GameMenu.swift builds it, and the gamepad's menu button opens it (DmGamepad.m). It holds the controller layout and the launcher
// settings the running game takes at once (front_ios.m dm_setting_live); the other settings stay on the settings screen before the game starts.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
void *dm_game_menu(void);   // GameMenu.swift: a retained UIMenu, rebuilt each time it opens
void front_screenshot_take(void);   // front_ios.m: clean async screenshot of the next presented frame → Photos (fallback: DM_ALBUM_DIR / Documents/album)
bool dm_pad_tap(void);   // DmGamepad.m: Tap mode (no controls, every touch to the game)
bool dm_pad_tap_offered(void);   // Tap only in handheld mode
void dm_pad_tap_set(bool on);   // releases every touch first, and is saved for the next start
bool dm_pad_custom_offered(void);   // touch controls are active (not in Tap, no controller or keyboard connected)
bool dm_pad_swap_face(void);   // A/B and X/Y swapped on the touch diamond
void dm_pad_swap_face_set(bool on);
bool dm_pad_control_shown(int control);   // 0 = left stick, 1 = D-pad, 2 = right stick, 3 = L3 / R3
void dm_pad_control_set(int control, bool on);
int dm_pad_scale(void);   // 80, 100 or 120 (percent)
void dm_pad_scale_set(int pct);
int dm_pad_opacity(void);   // 25, 50, 75 or 100 (percent)
void dm_pad_opacity_set(int pct);
bool dm_pad_custom_changed(void);   // any touch customization differs from default
void dm_pad_custom_reset(void);   // restores all touch customizations to defaults
void dm_gamepad_touch_feedback(bool on);   // DM_TOUCH_HAPTICS
bool dm_setting_live(const char *env, const char *value);
bool dm_tv_connected(void);   // front_ios.m: true while an external display presents the game window
void *dm_quit_menu(void);   // front_ios.m: the menu's last item, Quit <game>, which opens the quit prompt (a retained UIMenu, shown inline)   // front_ios.m: value NULL asks whether the running game takes env at once; otherwise applies it
int front_screen_max_fps(void);   // front.h, front_ios.m: the Frame rate row offers 120 only on a 120 Hz screen (LauncherSettings.swift); the shell framework's Swift imports this header, not the app's bridging header

// In-game Cheats submenu and lightweight data memory scanner (front_ios.m -> hle_cheats.c)
typedef struct {
    uint8_t region;       // 0 = main (.data/.bss), 1 = heap
    uint8_t type;         // 1 = u8, 2 = u16, 3 = u32, 4 = u64, 5 = f32
    uint16_t reserved;
    uint64_t offset;
    uint64_t value;
} DmMenuScanHit;

bool dm_menu_cheats_loaded(void);
bool dm_menu_cheats_master(void);
void dm_menu_cheats_set_master(bool on);
int dm_menu_cheats_count(void);
const char *dm_menu_cheat_name(int i);
bool dm_menu_cheat_on(int i);
int dm_menu_cheat_kind(int i);        // 0 = plain, 1 = master, 2 = disabled (broken/dead), 3 = label
int dm_menu_cheat_flags(int i);       // DM_CHEAT_* bitmask
const char *dm_menu_cheat_section(int i);
const char *dm_menu_cheat_why(int i);
int dm_menu_cheat_baked_kind(int i);  // 0 = none, 1 = static, 2 = conditional, 3 = unbaked_code
uint64_t dm_menu_cheat_key_mask(int i);
void dm_menu_cheat_toggle(int i);
bool dm_menu_cheats_can_save(void);
const char *dm_menu_cheats_build_id(void);

int dm_menu_scan_start(int type, uint64_t target_raw, uint64_t *total_out);
int dm_menu_scan_refine(int cmp, uint64_t target_raw, uint64_t *total_out);
int dm_menu_scan_count(void);
bool dm_menu_scan_get(int index, DmMenuScanHit *out);
bool dm_menu_scan_write(uint8_t region, uint64_t offset, int type, uint64_t value_raw);
bool dm_menu_scan_format_cheat(const char *name, uint8_t region, uint64_t offset, int type, uint64_t value_raw, char *out, int cap);
bool dm_menu_scan_append_cheat(const char *name, uint8_t region, uint64_t offset, int type, uint64_t value_raw);
void dm_menu_scan_reset(void);

void dm_menu_present_view_controller(void *view_controller);
void dm_cheat_scanner_teardown(void);   // GameMenuCheats.swift (@_cdecl): dismiss scanner panel and reset session on quit

// In-game Amiibo virtual NFC reader bridge (front_ios.m -> hle_sdk16.c / loader.c)
typedef struct {
    const char *already_active_title;
    const char *already_active_message;
    const char *invalid_file_title;
    const char *invalid_file_message;
    const char *unreadable_title;
    const char *unreadable_message;
    const char *ok_title;
} DmAmiiboAlertText;

bool dm_menu_has_nfp(void);
bool dm_menu_amiibo_name(char *out, int cap);
bool dm_menu_amiibo_dir(char *out, int cap);
void dm_menu_amiibo_remove(void);
void dm_menu_amiibo_pick(const DmAmiiboAlertText *text);
void dm_menu_amiibo_scan_path(const char *path, const DmAmiiboAlertText *text);
void dm_amiibo_picker_teardown(void);
#ifdef __cplusplus
}
#endif
