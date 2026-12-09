#!/usr/bin/env python3
# The iOS launcher's settings for one game, from settings.tsv (its header describes the columns): the rows whose condition holds for the game, with the game's defaults, as JSON.
# build_ipa.sh writes it into the app as dm/launcher.json; Launcher.swift draws the screen from it (an app without the file starts the game at once).
# Usage: settings.py <game id> <rewritten modules dir> <control.nacp> <out.json> [other rewritten module dirs...]   (DM_GAMES_DIR finds provisional profiles, as in game.py; build:<VAR> defaults come from the environment;
#   GFXAPI is the packer's graphics API, SETTINGS_PLATFORM the app's platform: ios (default) or mac, whose launcher is the Mac front end)
import json, os, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / 'tools'))
import game, nacp, nso_syms

SECTIONS = ('Game', 'Controls', 'Performance')   # headings on the single settings screen
SCHEMA = 1   # launcher.json's version (docs/launcher.schema.json); it grows only by optional fields, so a reader of 1 reads every 1
# The meta column's keys, each with the pattern its value must match. A key is added here, in docs/frontends.md and in
# docs/launcher.schema.json together (test_launcher_settings.py checks that the three agree); a reader ignores keys it does not know
META = {
    'level': r'basic',                       # a setting a front end shows first; without it, the front end decides
    'needs': r'DM_[A-Z0-9_]+=[^;=]+',        # <VAR>=<value>: a sub-setting, drawn only while the row that sets <VAR> has that value
}


def meta(text, n):
    """The meta column as {key: value}: key=value pairs separated by ;, each key from META once, its value matching its pattern"""
    out = {}
    for pair in filter(None, (p.strip() for p in text.split(';'))):
        key, eq, value = pair.partition('=')
        if not eq or key not in META: sys.exit(f'settings.tsv:{n}: unknown meta key {pair!r} (keys: {", ".join(META)})')
        if key in out: sys.exit(f'settings.tsv:{n}: meta key {key} given twice')
        if not re.fullmatch(META[key], value): sys.exit(f'settings.tsv:{n}: meta {key}={value!r} does not match {META[key]}')
        out[key] = value
    return out


def render_base(g):
    """The profile's render_base ("<w>x<h> <w>x<h>": the 3D views' base size docked, then handheld, which DM_RENDER_SCALE scales) as
    {"docked": [w, h], "handheld": [w, h]} (plus optional "cap" from render_cap), for a front end to show the render scale in pixels; None when the profile has none"""
    v = g.get('render_base', '')
    if not v: return None
    m = re.fullmatch(r'\s*(\d+)x(\d+)\s+(\d+)x(\d+)\s*', v)
    if not m: sys.exit(f'{g.id}: render_base is "<w>x<h> <w>x<h>" (docked, then handheld): {v}')
    out = {'docked': [int(m[1]), int(m[2])], 'handheld': [int(m[3]), int(m[4])]}
    c = g.get('render_cap', '')   # the largest size the stub draws in each mode, when it only lowers the size the mode picks from a larger base (Pokemon Pokopia)
    if c:
        k = re.fullmatch(r'\s*(\d+)x(\d+)\s+(\d+)x(\d+)\s*', c)
        if not k: sys.exit(f'{g.id}: render_cap is "<w>x<h> <w>x<h>" (docked, then handheld): {c}')
        out['cap'] = {'docked': [int(k[1]), int(k[2])], 'handheld': [int(k[3]), int(k[4])]}
    return out


def rows():
    for n, line in enumerate((HERE / 'settings.tsv').read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip() or line.startswith('#'): continue
        c = line.split('\t')
        if len(c) not in (7, 8, 9): sys.exit(f'settings.tsv:{n}: 7 to 9 columns expected, {len(c)} found')
        if c[5] not in SECTIONS: sys.exit(f'settings.tsv:{n}: unknown section: {c[5]}')
        yield n, c + [''] * (9 - len(c))


def fixups_keys(path):   # '# KEY<TAB>value' header rows of a rewriter table, as {KEY: value}
    if not path.is_file(): return {}
    return {m[1]: m[2].strip() for m in re.finditer(r'^# (\w+)\t(.*)$', path.read_text(encoding='utf-8'), re.M)}


UNKNOWN_LANGUAGES = 'This game\'s files do not list its languages, so some of these may not be in the game. It may then show another one.'


def game_modules(folder):   # main and the NROs nro.tsv lists, the modules loader.c dm_game_imports reads
    folder = Path(folder)
    names, table = ['main'], folder / 'nro.tsv'
    if table.is_file():
        names += [w[0] for w in (l.split() for l in table.read_text(encoding='utf-8').splitlines()) if w and not w[0].startswith('#') and w[0] != 'refused']
    return [p for p in (folder / f'{n}.patched.bin' for n in names) if p.is_file()]


def sdk_modules(folder):   # sdk and subsdk<N> modules, as loader.c dm_sdk_modules reads them
    folder = Path(folder)
    mods = [p for p in folder.glob('*.patched.bin') if re.fullmatch(r'(?:sdk|subsdk\d+)\.patched\.bin', p.name)]
    return sorted(mods, key=lambda p: (0 if p.name == 'sdk.patched.bin' else 1, 0 if p.name == 'sdk.patched.bin' else int(p.name[6:-12])))


def build(gid, patched, control, other_programs=()):
    platform = os.environ.get('SETTINGS_PLATFORM') or 'ios'
    if platform not in ('ios', 'mac'): sys.exit(f'SETTINGS_PLATFORM must be ios or mac: {platform}')
    g = game.load(gid)
    macros = dict(re.findall(r'^#define (DM_GAME_\w+) (.*)$', game.header_one(g), re.M))   # the host's own defaults, as it is compiled for this game
    keys = fixups_keys(Path(patched) / 'main.fixups.tsv')
    mac_mic = platform == 'mac' and nso_syms.audio_input_capable(
        p for folder in (patched, *other_programs) for p in Path(folder).glob('*.patched.bin'))
    vi_hdr, vi_res = [], []   # read once, when a row asks: main is large
    have = nacp.languages(control)
    langs = [(c, n) for c, n in nacp.LANGUAGES if not have or c in have]   # no list (a dump or a NUP has no control data, none of its packages may): any language may be the game's, as DM_LANG and the NSP script's check take it

    def macro(name, n):
        if name not in macros: sys.exit(f'settings.tsv:{n}: no {name} in the game profile header (game.py header)')
        return macros[name].strip('"')

    def shown(cond, n):
        if '&' in cond: return all(shown(c, n) for c in cond.split('&'))
        if cond == 'always': return True
        if cond == 'mac-mic': return mac_mic
        if cond == 'vi-hdr':
            if not vi_hdr: vi_hdr.append(nso_syms.imports_prefix((m for folder in (patched, *other_programs) for m in game_modules(folder)), '_ZN2nn2vi21QueryDisplayHdrStatus'))
            return vi_hdr[0]
        if cond == 'vi-res':
            if not vi_res:
                found = False
                for folder in (patched, *other_programs):
                    mods = game_modules(folder)
                    if nso_syms.imports_prefix(mods, '_ZN2nn2vi31QueryDisplayBufferMaxResolution'):
                        found = True; break
                    if (nso_syms.imports_prefix(mods, '_ZN2nn2vi12ListDisplays')
                            or nso_syms.imports_prefix(mods, '_ZN2nn2oe27GetDefaultDisplayResolution')) and any(
                            b'spec: Ounce' in p.read_bytes() for p in sdk_modules(folder)):
                        found = True; break
                vi_res.append(found)
            return vi_res[0]
        if cond == 'languages>1': return len(langs) > 1
        if cond.startswith('fixups:'): return cond[7:] in keys
        if cond.startswith('gfxapi:'): return os.environ.get('GFXAPI', '') == cond[7:]
        if cond.startswith('platform:'): return platform == cond[9:]
        m = re.fullmatch(r'(DM_GAME_\w+)(!=|==)(.*)', cond)
        if m: return (macro(m[1], n) == m[3]) == (m[2] == '==')
        sys.exit(f'settings.tsv:{n}: unknown condition {cond}')

    def value(d, n):
        if '|' in d:
            parts = d.split('|')
            if len(parts) != 2 or not all(parts): sys.exit(f'settings.tsv:{n}: platform default is <ios>|<mac>: {d}')
            d = parts[0] if platform == 'ios' else parts[1]
        if d.startswith('DM_GAME_'): return macro(d, n)
        if d.startswith('build:'):
            v = os.environ.get(d[6:], '')
            return {'YES': '1', 'NO': '0', '': '0'}.get(v, v)   # build_ipa.sh's yes / no switches
        return d

    def takes(kind, values):   # the values a row's variable can take, for needs; None when any (a range, the game's languages)
        if kind == 'toggle': return {'1', '0'} if values == '-' else set(values.split('/'))
        if kind == 'choice' and values != 'languages': return {v.split('?', 1)[0].split('=', 1)[0] for v in values.split(',')}
        return None

    def offered(v, n):   # value=label?cond&cond: an option only some games or platforms have
        parts = v.split('?', 1)
        return len(parts) == 1 or all(shown(c, n) for c in parts[1].split('&'))

    out, table, base = [], {r[1][0]: takes(r[1][1], r[1][2]) for r in rows()}, render_base(g)
    for n, (var, kind, values, default, cond, section, label, note, extra) in rows():
        m = meta(extra, n)
        if 'needs' in m:
            need, want = m['needs'].split('=', 1)
            if need not in table: sys.exit(f'settings.tsv:{n}: needs names a variable no row sets: {m["needs"]}')
            can = table[need]
            if can is not None and want not in can: sys.exit(f'settings.tsv:{n}: needs a value {need} never takes: {want} (it takes {", ".join(sorted(can))})')
        if not shown(cond, n): continue
        s = {'env': var, 'kind': kind, 'section': section, 'label': label, 'note': note, 'default': value(default, n), **m}
        if var == 'DM_RENDER_SCALE' and base: s['base'] = base   # the render scale in pixels, for the console mode chosen
        if kind == 'choice':
            opts = [list(l) for l in langs] if values == 'languages' else [v.split('?', 1)[0].split('=', 1) for v in values.split(',') if offered(v, n)]
            if any(len(o) != 2 for o in opts): sys.exit(f'settings.tsv:{n}: choice values are value=label,...')
            if s['default'] not in [o[0] for o in opts]: s['default'] = opts[0][0]   # a default the game does not offer (a language it lacks): its first
            s['options'] = opts
            if values == 'languages' and not have: s['note'] = UNKNOWN_LANGUAGES
        elif kind == 'range':
            lo, hi, st = (float(x) for x in values.split(':'))
            if var == 'DM_RENDER_SCALE' and keys.get('RENDER_SCALE', '1') != '1':   # a stub that also raises the size: up to its largest scale (the rewriter's RENDER_SCALE, hex as every header value)
                hi = float(int(keys['RENDER_SCALE'], 16))
            s.update(min=lo, max=hi, step=st)
        elif kind == 'toggle':
            if s['default'] not in ('0', '1'): sys.exit(f'settings.tsv:{n}: a toggle defaults to 0 or 1: {s["default"]}')
            on_off = ['1', '0'] if values == '-' else values.split('/')
            if len(on_off) != 2 or not all(on_off) or on_off[0] == on_off[1]: sys.exit(f'settings.tsv:{n}: toggle values are - or <on>/<off>: {values}')
            s.update(on=on_off[0], off=on_off[1], default=on_off[0] if s['default'] == '1' else on_off[1])   # the default as the value the variable takes
        else: sys.exit(f'settings.tsv:{n}: unknown kind {kind}')
        out.append(s)
    return {'schema': SCHEMA, 'game': g.id, 'settings': out}


if __name__ == '__main__':
    if len(sys.argv) < 5: sys.exit('usage: settings.py <game id> <rewritten modules dir> <control.nacp> <out.json> [other rewritten module dirs...]')
    d = build(*sys.argv[1:4], other_programs=sys.argv[5:])
    # nx2apple-a14: the iOS launcher's setting names and choices in Chinese (NX2Apple's own zh strings, launch.set.* / launch.opt.*); DM_LAUNCHER_ZH=0 at build time keeps English
    if os.environ.get('DM_LAUNCHER_ZH', '1') != '0':
        _zh = json.loads(r"""{"DM_DISPLAY_RES.1080": "1080p", "DM_DISPLAY_RES.1440": "1440p", "DM_DISPLAY_RES.2160": "4K", "DM_DISPLAY_RES.720": "720p", "DM_DISPLAY_RES.auto": "自动", "DM_FPS_TARGET.120": "120 fps", "DM_FPS_TARGET.30": "30 fps", "DM_FPS_TARGET.40": "40 fps", "DM_FPS_TARGET.60": "60 fps", "DM_FULLSCREEN.0": "窗口", "DM_FULLSCREEN.1": "全屏", "DM_HDR.0": "关", "DM_HDR.1": "BT.2446", "DM_HDR.2": "游戏自带 HDR", "DM_KBD_PLAYER.default": "合用", "DM_KBD_PLAYER.default.note": "所有键盘和第一只手柄共用一个席位。", "DM_KBD_PLAYER.each": "多键盘", "DM_KBD_PLAYER.each.note": "每块物理键盘按下映射按键时各自占一个席位。配合「按任意键加入」可按按键顺序决定席位。\n需要 macOS「输入监控」权限（授权后重启游戏生效，生效前按「独立」运行）。", "DM_KBD_PLAYER.separate": "独立", "DM_KBD_PLAYER.separate.note": "所有键盘共占一个独立席位，按下映射按键时加入。配合「按任意键加入」可按按键顺序决定键盘与手柄的席位。", "DM_LANG.de": "德语", "DM_LANG.en-GB": "英式英语", "DM_LANG.en-US": "美式英语", "DM_LANG.es": "西班牙语", "DM_LANG.es-419": "拉丁美洲西班牙语", "DM_LANG.fr": "法语", "DM_LANG.fr-CA": "加拿大法语", "DM_LANG.it": "意大利语", "DM_LANG.ja": "日语", "DM_LANG.ko": "韩语", "DM_LANG.nl": "荷兰语", "DM_LANG.pl": "波兰语", "DM_LANG.pt": "葡萄牙语", "DM_LANG.pt-BR": "巴西葡萄牙语", "DM_LANG.ru": "俄语", "DM_LANG.th": "泰语", "DM_LANG.zh-Hans": "简体中文", "DM_LANG.zh-Hant": "繁体中文", "DM_MENU_BUTTON.dim": "闲置变暗", "DM_MENU_BUTTON.fade": "自动隐藏", "DM_MENU_BUTTON.off": "关", "DM_NVN_ANISO.0": "游戏默认", "DM_NVN_ANISO.16": "16x", "DM_NVN_ANISO.2": "2x", "DM_NVN_ANISO.4": "4x", "DM_NVN_ANISO.8": "8x", "DM_NVN_TEX_MIP_SKIP.0": "极致", "DM_NVN_TEX_MIP_SKIP.1": "推荐", "DM_NVN_TEX_MIP_SKIP.2": "流畅", "DM_OPMODE.0": "掌机模式", "DM_OPMODE.1": "底座模式", "DM_PICTURE_FIT.fill": "填充", "DM_PICTURE_FIT.fit": "适应", "DM_PRESENT_INTERVAL.display": "60 fps", "DM_PRESENT_INTERVAL.game": "30 fps", "DM_PRESENT_UPSCALE.metalfx": "MetalFX", "DM_PRESENT_UPSCALE.off": "标准", "DM_PSO_WARM_MAX.0": "无限制", "DM_PSO_WARM_MAX.12000": "12000", "DM_PSO_WARM_MAX.20000": "20000", "DM_PSO_WARM_MAX.3000": "3000", "DM_PSO_WARM_MAX.30000": "30000", "DM_PSO_WARM_MAX.6000": "6000", "DM_ROTATION.auto": "自动", "DM_ROTATION.landscape": "横屏", "DM_ROTATION.portrait": "竖屏", "DM_SCREEN_ASPECT.0": "16:9（Switch）", "DM_SCREEN_ASPECT.1.43": "iPhone Duo 屏幕（1.43:1）", "DM_SCREEN_ASPECT.1.6": "MacBook（16:10）", "DM_SCREEN_ASPECT.auto": "匹配屏幕", "DM_SCREEN_ASPECT.portrait-full": "竖框全面屏", "DM_STICK_DEADZONE_L.0": "关", "DM_STICK_DEADZONE_L.10": "10%", "DM_STICK_DEADZONE_L.15": "15%", "DM_STICK_DEADZONE_L.20": "20%", "DM_STICK_DEADZONE_L.25": "25%", "DM_STICK_DEADZONE_L.30": "30%", "DM_STICK_DEADZONE_L.40": "40%", "DM_STICK_DEADZONE_L.5": "5%", "DM_STICK_DEADZONE_L.50": "50%", "DM_STICK_DEADZONE_L.default": "默认", "DM_STICK_DEADZONE_R.0": "关", "DM_STICK_DEADZONE_R.10": "10%", "DM_STICK_DEADZONE_R.15": "15%", "DM_STICK_DEADZONE_R.20": "20%", "DM_STICK_DEADZONE_R.25": "25%", "DM_STICK_DEADZONE_R.30": "30%", "DM_STICK_DEADZONE_R.40": "40%", "DM_STICK_DEADZONE_R.5": "5%", "DM_STICK_DEADZONE_R.50": "50%", "DM_STICK_DEADZONE_R.default": "默认", "DM_TOUCH_SIZE.large": "大", "DM_TOUCH_SIZE.medium": "中", "DM_TOUCH_SIZE.small": "小", "DM_TOUCH_STICK.corner": "角落", "DM_TOUCH_STICK.higher": "靠上", "DM_TOUCH_STICK.inward": "靠内", "DM_UPSCALER.game": "游戏自带", "DM_UPSCALER.metalfx": "MetalFX", "NXKIT_LANGUAGE.": "与 Mac 相同", "NXKIT_OP_MODE.docked": "电视模式（底座）", "NXKIT_OP_MODE.handheld": "掌机模式", "DM_AUDIO_MIX": "与其他音频混音", "DM_AUDIO_MIX.note": "让游戏声音与其他 App 的音频同时播放，而不是中断它们。", "DM_BC6H_RGB9E5": "降采样 HDR 贴图", "DM_BC6H_RGB9E5.note": "在不支持硬件 BC 贴图的设备上节省内存，HDR 贴图的精度会略有下降。", "DM_DISPLAY_RES": "电视分辨率", "DM_DISPLAY_RES.note": "越高渲染的像素越多，运行会更慢且更易发热。", "DM_DYNAMIC_RESOLUTION": "动态分辨率", "DM_DYNAMIC_RESOLUTION.note": "允许游戏在负载较高时降低分辨率。关闭后保持所选主机模式的完整分辨率。", "DM_FPS_HOLD": "帧延迟时保持", "DM_FPS_TARGET": "帧率", "DM_FRAMEGEN": "帧生成", "DM_FRAMEGEN.note": "在游戏以 30 帧绘制时通过在每两帧之间合成一帧来输出每秒 60 帧。比原生 60 帧更省负载和发热，输入延迟高于原生 60 帧，快速运动时可能出现拖影。", "DM_FULLSCREEN": "显示模式", "DM_HDR": "HDR", "DM_HDR.note": "在 HDR（EDR）屏幕上呈现更明亮的画面。屏幕更亮会消耗更多电量。", "DM_KBD_PLAYER": "键盘模式", "DM_KBD_PLAYER.note": "合用：所有键盘和第一只手柄共用一个席位。独立：所有键盘共占一个独立席位，按下映射按键时加入。多键盘：每块物理键盘按下映射按键时各自占一个席位。配合「按任意键加入」可按按键顺序决定键盘与手柄的席位。多键盘需要 macOS「输入监控」权限（授权后重启游戏生效，生效前按「独立」运行）。", "DM_LANG": "游戏语言", "DM_MENU_BUTTON": "菜单按钮", "DM_METAL_HUD": "性能 HUD", "DM_MIC": "麦克风", "DM_MIC.note": "让游戏使用你的麦克风。开启后启动游戏时，macOS 会请求访问权限。", "DM_MIC_GAIN": "麦克风增益", "DM_NETWORK": "局域网联机", "DM_NETWORK.note": "自动发现同一 Wi-Fi 下的其他玩家。使用有线网络时可手动输入对方地址。开启后系统会请求本地网络权限。若未看到对方，请手动添加地址。", "DM_NVN_ANISO": "纹理过滤", "DM_NVN_ANISO.note": "让斜视角下的地面与墙面更清晰。16x 在 Mac 上几乎不增加开销。", "DM_NVN_ENC_THREAD": "编码线程", "DM_NVN_PREFETCH": "着色器预取", "DM_NVN_PREFETCH.note": "在后台加载每个程序的着色器库，无论是否有绘制用到它们。", "DM_NVN_TEX_MIP_SKIP": "贴图画质", "DM_NVN_TEX_MIP_SKIP.note": "跳过大型静态贴图的顶层细节以节省显存并降温。下次启动游戏生效。", "DM_OPMODE": "主机模式", "DM_PAD_BACKGROUND": "后台保持手柄输入", "DM_PAD_BACKGROUND.note": "切换到其他窗口时手柄仍可继续操作游戏，键盘和鼠标仍会暂停输入。", "DM_PAD_PRESS_TO_JOIN": "按任意键加入", "DM_PAUSE_ON_FOCUS_LOSS": "失去焦点时暂停", "DM_PAUSE_ON_FOCUS_LOSS.note": "游戏窗口切到后台时暂停逻辑、画面与音频，切回前台后自动恢复。", "DM_PICTURE_FIT": "画面", "DM_PICTURE_FIT.note": "填充会裁切游戏的 16:9 画面以铺满屏幕。边缘附近的血条、字幕或地图可能被裁掉。不裁切的全屏画面需要为每个游戏单独打补丁。", "DM_PRESENT_INTERVAL": "帧率", "DM_PRESENT_SNAP": "帧缓冲", "DM_PRESENT_SNAP.note": "显示延迟最多增加一帧。", "DM_PRESENT_UPSCALE": "超分", "DM_PRESENT_UPSCALE.note": "占用更多 GPU 时间，可能增加发热。", "DM_PSO_MTL4": "Metal 4 管线", "DM_PSO_MTL4.note": "保留管线存档，占用更多内存。", "DM_PSO_PREBUILD": "预先构建管线", "DM_PSO_PREBUILD.note": "首次启动需要等待几分钟，仅此一次。", "DM_PSO_WARM_MAX": "启动预热着色器上限", "DM_PSO_WARM_MAX.note": "限制首帧前预热的着色器数量（本机已用列表会优先预热，即便设为无限制也会受内存上限提前停止）。数值越小启动越快、内存占用越低，但游玩过程中会有更多着色器编译。", "DM_RENDER_SCALE": "渲染比例", "DM_ROTATION": "屏幕方向", "DM_RUMBLE": "游戏震动", "DM_RUMBLE_GAIN": "震动强度", "DM_RUMBLE_MIN": "震动下限", "DM_SCREEN_ASPECT": "画面比例", "DM_SCREEN_ASPECT.note": "更高的画面比例会渲染更多像素，可能增加 GPU 耗时与发热。选择竖框全面屏时，竖屏画面会延伸至屏幕顶部并越过灵动岛。", "DM_SHOW_FPS": "帧率显示", "DM_STICK_DEADZONE_L": "左摇杆死区", "DM_STICK_DEADZONE_R": "右摇杆死区", "DM_SW2": "Switch 2 手柄", "DM_SW2.note": "通过蓝牙使用 Joy-Con 2 和 Pro Controller 2：游戏中按住手柄上的同步键即可配对（在 iPhone 和 iPad 上每次启动后需重新按住）。系统会请求一次蓝牙访问权限。", "DM_TOUCH_HAPTICS": "触控反馈", "DM_TOUCH_SIZE": "大小", "DM_TOUCH_SIZE.note": "屏幕控件的大小。尺寸放不下时，控件会向中等尺寸靠拢。", "DM_TOUCH_STICK": "左摇杆", "DM_TOUCH_STICK.note": "屏幕控件中左摇杆所在的位置。", "DM_UPSCALER": "游戏自带超分", "DM_VARIABLE_STEP": "可变帧率", "DM_VARIABLE_STEP.note": "按每帧实际耗时推进游戏进度。高负载场景可在 30 到 60 fps 之间平滑运行。", "DM_VIEWPORT_CUSTOM": "自定义画面视口", "DM_VIEWPORT_CUSTOM.note": "横屏时缩放并移动游戏画面，同时保持画面比例与屏幕触控按键位置不变。", "DM_VIEWPORT_SCALE": "画面大小", "DM_VIEWPORT_SCALE.note": "横屏下相对于适应屏幕尺寸的比例。", "DM_VIEWPORT_X": "水平位置", "DM_VIEWPORT_X.note": "负值向左移动，正值向右移动。", "DM_VIEWPORT_Y": "垂直位置", "DM_VIEWPORT_Y.note": "负值向上移动，正值向下移动。", "MAC_GAME_MODE": "macOS 游戏模式", "MAC_GAME_MODE.note": "全屏游玩时提高蓝牙手柄采样率并降低音频延迟。如果在你的 Mac 上游玩几分钟后出现掉帧，请保持关闭（macOS 可能会将 GPU 锁定在低频）。", "NXKIT_FULLSCREEN": "全屏", "NXKIT_FULLSCREEN.note": "窗口以全屏打开。", "NXKIT_HOME_MENU": "HOME 菜单", "NXKIT_HOME_MENU.note": "短按手柄的 Home 键打开 HOME 菜单。", "NXKIT_HOME_QUIT": "按住 Home 键退出", "NXKIT_HOME_QUIT.note": "按住手柄的 Home 键 2 秒，游戏会询问是否退出。", "NXKIT_LANGUAGE": "游戏语言", "NXKIT_METAL_HUD": "性能 HUD", "NXKIT_METAL_HUD.note": "在游戏上方显示 Metal 的 HUD：帧率、帧时间和 GPU 时间。", "NXKIT_OP_MODE": "主机模式", "NXKIT_OP_MODE.note": "游戏看到的模式：插在底座上的主机的电视画面，或掌机模式的屏幕。为触摸屏设计的游戏在掌机模式下效果最好。", "NXKIT_PAUSE_UNFOCUSED": "在后台暂停", "NXKIT_PAUSE_UNFOCUSED.note": "游戏窗口失去焦点时暂停游戏。", "NXKIT_RUMBLE": "震动", "NXKIT_RUMBLE_GAIN": "震动强度", "NXKIT_RUMBLE_MIN": "最轻的震动", "NXKIT_RUMBLE_MIN.note": "比这更弱的震动不会让手柄震动。"}""")
        for _s in d['settings']:
            _s['label'] = _zh.get(_s['env'], _s['label'])
            for _o in _s.get('options', []):
                if len(_o) == 2: _o[1] = _zh.get(_s['env'] + '.' + _o[0], _o[1])
        _notes = json.loads(r"""{"DM_NVN_TEX_MIP_SKIP": ["Skips top mip levels of large static textures to save GPU memory and reduce heat. Takes effect on next launch.", "大的静态贴图跳过最高几级细节，省显存、减少发热。下次启动生效。"], "DM_VARIABLE_STEP": ["Advances the game by the time each frame took. Heavy scenes can run between 30 and 60 fps.", "按每帧实际用的时间推进游戏。场景复杂时帧率会在 30 到 60 之间变化。"], "DM_FRAMEGEN": ["Shows 60 frames a second while the game draws 30 by synthesizing a frame between each two presents. Less work and heat than 60 fps, with more input delay than real 60; fast motion can smear.", "游戏画 30 帧，在每两帧之间补出一帧，显示成每秒 60 帧。比真正的 60 帧省电、发热少，但操作延迟更大，快速移动时画面可能拖影。"], "DM_DYNAMIC_RESOLUTION": ["Lets the game lower its resolution under load. Turn off to keep full resolution for the selected console mode.", "游戏负担重时允许自动降低分辨率。关掉则始终保持所选主机模式的完整分辨率。"], "DM_DISPLAY_RES": ["Higher renders more pixels: slower and warmer.", "越高画的像素越多：更慢、更热。"], "DM_PRESENT_UPSCALE": ["Uses more GPU time and can increase heat.", "会多用 GPU，可能更热。"], "DM_HDR": ["Brighter picture on an HDR (EDR) screen. A brighter screen uses more power.", "在 HDR（EDR）屏幕上画面更亮。屏幕越亮越耗电。"], "DM_NVN_ANISO": ["Sharper ground and walls seen at an angle. 16x costs little on a Mac.", "斜着看的地面和墙壁更清晰。在 Mac 上 16x 几乎没有额外负担。"], "DM_PAUSE_ON_FOCUS_LOSS": ["Suspends the game, graphics, and audio until its window is active again.", "窗口不在最前面时，暂停游戏、画面和声音，回到前台再继续。"], "DM_VIEWPORT_CUSTOM": ["Sizes and moves the landscape picture while keeping its shape and the touch controls in place.", "调整横屏画面的大小和位置，保持画面比例，触控按键位置不变。"], "DM_VIEWPORT_SCALE": ["Relative to Fit, in landscape.", "相对于「适应屏幕」的大小，横屏时生效。"], "DM_VIEWPORT_X": ["Negative moves left; positive moves right.", "负数往左移，正数往右移。"], "DM_VIEWPORT_Y": ["Negative moves up; positive moves down.", "负数往上移，正数往下移。"], "DM_AUDIO_MIX": ["Plays game audio alongside other apps instead of stopping them.", "游戏声音和其他 App 的声音同时播放，不会把它们停掉。"], "DM_TOUCH_SIZE": ["The size of the on-screen controls. Controls move toward medium when a size does not fit the screen.", "屏幕上触控按键的大小。屏幕放不下时会自动往「中」靠。"], "DM_TOUCH_STICK": ["Where the left stick of the on-screen controls sits.", "屏幕触控按键里左摇杆的位置。"], "DM_KBD_PLAYER": ["Shared: All keyboards and the first controller play as one player. Separate: All keyboards share one separate player, joining on their first mapped key press. Per keyboard: Each physical keyboard joins as its own player on its first mapped key press. Combine with Press a button to join to choose player order across keyboards and controllers. Per keyboard requires macOS Input Monitoring (applied after restarting the app; uses Separate until granted).", "共用：所有键盘和第一个手柄算同一个玩家。分开：所有键盘合起来算另一个玩家，按下第一个映射键时加入。每个键盘：每个实体键盘各算一个玩家，按下第一个映射键时加入。配合「按键加入」可以决定键盘和手柄的玩家顺序。「每个键盘」需要 macOS 的输入监控权限（重启 App 后生效，授权前按「分开」处理）。"], "DM_PAD_BACKGROUND": ["Controllers keep playing the game while another window is in front. The keyboard and the mouse still stop.", "别的窗口在前面时，手柄仍然可以操作游戏。键盘和鼠标还是会停。"], "DM_SW2": ["Plays Joy-Con 2 and Pro Controller 2 over Bluetooth: hold Sync on one during the game to pair it (on iPhone and iPad, after each start). The system asks once for Bluetooth access.", "通过蓝牙使用 Joy-Con 2 和 Pro 手柄 2：在游戏中按住手柄上的配对键即可连接（iPhone 和 iPad 每次启动后都要重新配对）。系统会询问一次蓝牙权限。"], "DM_NETWORK": ["Finds other players on the same Wi-Fi. For Ethernet, enter peer addresses. The system asks for local network access when this is turned on. If a player does not appear, add their address.", "寻找同一 Wi-Fi 下的其他玩家。用有线网络时请输入对方地址。打开时系统会询问本地网络权限。找不到某位玩家时，手动添加他的地址。"], "DM_MIC": ["Lets the game hear your microphone. macOS asks for access when you launch with this enabled.", "让游戏使用麦克风。打开后启动时 macOS 会询问权限。"], "DM_SCREEN_ASPECT": ["Taller shapes render more pixels and can increase GPU time and heat. Portrait full screen extends the portrait picture to the top of the screen past the Dynamic Island.", "画面越高画的像素越多，GPU 负担和发热会增加。「竖屏全屏」会把竖屏画面一直延伸到屏幕顶部（灵动岛上方）。"], "DM_PRESENT_SNAP": ["Up to one frame more display latency.", "画面显示最多晚一帧。"], "DM_PSO_MTL4": ["Keeps a pipeline archive; uses more memory.", "保存渲染管线存档，会多用一些内存。"], "DM_PSO_PREBUILD": ["The first start waits a few minutes for it, once.", "第一次启动要等几分钟，只等一次。"], "DM_PSO_WARM_MAX": ["Caps how many shaders prepare before the first frame (your device's list warms first and memory limits still stop prewarm early even with No limit). Lower values save startup time and memory, with more shader compilation during play.", "限制第一帧之前预先准备的着色器数量（本机记录的列表先准备；即使选「不限」，内存不够时也会提前停止）。数值越小启动越快、越省内存，但玩的时候现场编译着色器会更多。"], "DM_NVN_PREFETCH": ["Loads each program's shader libraries in the background, whether a draw uses them or not.", "在后台加载每个程序的着色器库，不管这一帧有没有用到。"], "DM_BC6H_RGB9E5": ["Saves memory on devices without hardware BC textures, with slightly less precise HDR textures.", "在不支持 BC 贴图的设备上省内存，HDR 贴图的精度稍低一点。"], "_UNKNOWN_LANGUAGES": ["This game's files do not list its languages, so some of these may not be in the game. It may then show another one.", "这个游戏的文件里没有列出支持的语言，所以这里有些语言游戏里可能没有，选了可能会显示成别的语言。"]}""")   # the English note each was written for: a note settings.tsv changes stays English
        for _s in d['settings']:
            for _k in (_s['env'], '_UNKNOWN_LANGUAGES'):
                if _k in _notes and _s.get('note') == _notes[_k][0]: _s['note'] = _notes[_k][1]
    Path(sys.argv[4]).write_text(json.dumps(d, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print(' '.join(s['env'] for s in d['settings']))
