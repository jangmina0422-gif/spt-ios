# nxios.pack: what dm/ios/tools/build_ipa.sh does on a Mac (xcodegen + xcodebuild + pack_ipa.py), on the iPhone:
#   the host compiled and linked by nxcc from the host kit (nxios.host), the app bundle assembled here (Info.plist, tables, fonts, icons), then the same pack_ipa.py.
# The NSP script runs `bash dm/ios/tools/build_ipa.sh <out.ipa>` with the game's settings in the environment; nxios.proc routes that here (bash()).
# Its output lines keep build_ipa.sh's "[time] step" form: the NSP script's progress watcher moves its stages on from them ("pack IPA" starts "IPA pack").
import glob, os, plistlib, re, shutil, subprocess, sys, time
from . import font, host, image

KIT = None      # the host kit folder (set by nxios.ipa.setup)
NXCC = None     # an nxios.cc.Nxcc (set by nxios.ipa.setup); without one only a test bed goes on (NXIOS_NO_HOST=1: no host, the IPA does not run)


class Fail(Exception): pass


def t(msg): print(f'[{time.strftime("%H:%M:%S")}] {msg}', flush=True)


def bash(p):
    a = p.argv[1:]
    if a and a[0].endswith('build_ipa.sh'):
        try: return build(p.env, os.path.join(p.cwd or os.getcwd(), a[0]), a[1:])
        except Fail as e: t(f'FAIL: {e}'); return 1
    print(f'nxios: bash is not available ({" ".join(a)[:200]})', file=sys.stderr); return 127


def _read(p):
    try:
        with open(p, encoding='utf-8') as f: return f.read()
    except OSError: return ''


def build(env, sh, args):
    dm = os.path.abspath(os.path.join(os.path.dirname(sh), '..', '..'))
    py = sys.executable
    def run(*a, what=None, extra_env=None):
        r = subprocess.run([str(x) for x in a], capture_output=True, text=True, env=dict(env, **(extra_env or {})))
        if r.returncode: raise Fail(f'{what or os.path.basename(str(a[1]))}: {(r.stderr or r.stdout).strip()[-1500:]}')
        return r.stdout.strip()
    if '--prepare-xcode' in args: raise Fail('--prepare-xcode needs Xcode on a Mac')
    G = env.get('GAME') or ''
    if not G: raise Fail('GAME is not set')
    game = lambda *a: run(py, f'{dm}/games/game.py', *a, what='game profile ' + ' '.join(a))
    GD = game('dir', G); gp = lambda k: game(G, k)
    W = env.get('W') or ''
    if not W: raise Fail(f'W is not set: W=<NSP folder>/{G}-work')
    PKG = gp('package')
    PATCHED = env.get('PATCHED') or f'{W}/build/patched_{PKG}'; ROMFS = env.get('ROMFS') or f'{W}/data/{PKG}/RomFS'
    MSL_IOS = env.get('MSL_IOS') or f'{W}/build/ios/dmsh_b'; AOC = env['AOC'] if 'AOC' in env else f'{W}/data/aoc'
    OUT_IPA = args[0] if args else os.path.join(os.path.dirname(W), gp('ipa'))
    O = f'{W}/build/ios/pkg'
    MODS = gp('modules').split(); MARKER = gp('romfs_marker')
    NACP = f'{W}/data/v0/control.nacp'
    if not os.path.isfile(NACP): NACP = os.path.join(os.path.dirname(ROMFS), 'control.nacp')
    name = env.get('DM_DISPLAY_NAME') or run(py, f'{dm}/tools/nacp.py', NACP, what=f'no game name in {NACP}')
    VNACP = os.path.join(os.path.dirname(ROMFS), 'control.nacp')
    if not os.path.isfile(VNACP): VNACP = f'{W}/data/v0/control.nacp'
    ver = env.get('DM_APP_VERSION')
    if not ver:
        try: ver = run(py, f'{dm}/tools/nacp.py', '--version', VNACP)
        except Fail: t(f'no display version in {VNACP}: the app version is 1.0'); ver = '1.0'
    bid = env.get('DM_BUNDLE_ID') or 'org.nxnative.' + G.lower()
    cat = gp('app_category'); fps = 'YES' if env.get('DM_SHOW_FPS', '0') in ('1', 'YES') else 'NO'; lang = env.get('DM_LANG') or 'en-US'
    for m in MODS:
        if not (os.path.isfile(f'{PATCHED}/{m}.patched.bin') and os.path.isfile(f'{PATCHED}/{m}.fixups.tsv')): raise Fail(f'no rewritten module {PATCHED}/{m} (run dm/tools/patch_nso.py first)')
    if not os.path.exists(os.path.join(ROMFS, MARKER)): raise Fail(f'no RomFS at {ROMFS} (missing {MARKER})')
    V = next((m.group(1) for m in re.finditer(r'^#define DMSH_CHAIN "(.*)"', _read(f'{dm}/gfx/nvn/dmsh_chain.h'), re.M)), '')
    gfx = env.get('GFXAPI') or ''
    has_b = bool(glob.glob(f'{MSL_IOS}/b-{V}/*_b.metallib'))
    if not gfx: gfx = 'nvn' if has_b else 'vulkan' if os.path.isfile(f'{MSL_IOS}/vk/vk_shaders.metallib') else 'gl' if os.path.isfile(f'{MSL_IOS}/gl/gl_shaders.metallib') else 'nvn'
    if gfx in ('vulkan', 'gl'): raise Fail(f'{gfx} games are not supported on the iPhone yet (their one Metal library links many shaders; the device compiles MSL source one shader at a time)')
    if not (V and has_b): raise Fail(f'no iOS shader libraries {MSL_IOS}/b-{V} (IOSOUT={MSL_IOS} dmsh_build.py ...)')
    IN = run(py, f'{dm}/gfx/tools/dmsh_chain.py', '--inputs', what='dmsh_chain.py --inputs', extra_env={'DM_GAME': G})
    stamp = _read(f'{MSL_IOS}/b-{V}/inputs.tsv').splitlines()
    if f'game\t{G}' not in stamp or f'inputs\t{IN}' not in stamp: raise Fail(f'the iOS shader libraries {MSL_IOS}/b-{V} are not a full build from this profile\'s current tables (inputs {IN}): build them again')
    if not _read(f'{GD}/c1_full.tsv').startswith(f'# chain b-{V} inputs {IN} '): raise Fail(f'{GD}/c1_full.tsv is missing or not made from these libraries (chain {V}, inputs {IN})')
    t(f'app: {name} {ver} ({bid}), language {lang}' + (', frame-rate counter on' if fps == 'YES' else ''))

    # ---- the host: game profile header + embedded modules, compiled and linked on the device
    t('generate Gen/ (host sources, embedded modules, tables)')
    shutil.rmtree(O, ignore_errors=True); gen = f'{O}/gen'; os.makedirs(gen)
    game('header', G, f'{gen}/game_profile.h')
    eflags = run(py, f'{dm}/ios/tools/gen_embed.py', PATCHED, f'{O}/embed.S', *MODS, what='gen_embed')
    t('xcodebuild (the host, compiled on the device by nxcc)')   # the step name the NSP script's watcher knows
    if NXCC:
        t0 = time.time()
        def prog(i, n, what): t(f'  compile {i + 1}/{n}: {what}' if i < n else '  link')
        try: exe = host.build(KIT, dm, gen, O, NXCC.cc, NXCC.ld, f'{O}/embed.S', eflags, progress=prog, log=t)
        except RuntimeError as e: raise Fail(str(e))
        t(f'host: {os.path.getsize(exe) >> 20} MB in {time.time() - t0:.0f} s ({NXCC.version})')
    elif env.get('NXIOS_NO_HOST') == '1':
        exe = f'{O}/DmIOS'; open(exe, 'wb').close(); t('host: skipped (NXIOS_NO_HOST=1, a test bed without nxcc): this IPA does not run')
    else: raise Fail('no compiler: nxcc.dylib is not loaded')

    # ---- the app bundle
    app = f'{O}/DmIOS.app'; d = f'{app}/dm'; os.makedirs(d)
    shutil.copy2(exe, f'{app}/DmIOS'); os.chmod(f'{app}/DmIOS', 0o755)
    for pat in ('*.fixups.tsv', '*.gates.tsv', '*.cuts.tsv', '*.obs.tsv'):
        for f in glob.glob(f'{PATCHED}/{pat}'): shutil.copy2(f, d)
    if os.path.isfile(f'{PATCHED}/nro.tsv'): shutil.copy2(f'{PATCHED}/nro.tsv', d)
    for f in ('shader_map.tsv', 'pso_manifest.tsv', 'c1_full.tsv'): shutil.copy2(f'{GD}/{f}', d)
    if os.path.isfile(f'{GD}/cb_extent.tsv'): shutil.copy2(f'{GD}/cb_extent.tsv', d)
    else: t(f'no {GD}/cb_extent.tsv: the host copies whole uniform bindings')
    t('launcher: ' + run(py, f'{dm}/games/settings.py', G, PATCHED, VNACP, f'{d}/launcher.json', what='launcher settings (dm/games/settings.py)'))
    if env.get('DM_ENV_FILE'): shutil.copy2(env['DM_ENV_FILE'], f'{d}/env.txt')
    os.makedirs(f'{d}/font')
    shutil.copy2(os.path.join(KIT, 'font', 'nintendo_ext.ttf'), f'{d}/font/nintendo_ext.ttf')   # make_ext_font.py needs fontTools: made once in the cloud, with the kit
    if env.get('STD_FONT'): shutil.copy2(env['STD_FONT'], f'{d}/font/standard.ttf'); t(f'standard font: {env["STD_FONT"]}')
    else:
        got = font.pick(lang, f'{d}/font/standard.ttf')
        t(f'standard font: {got}' if got else '[RED] no system font for the standard shared font: the game draws no text')
    icon = env.get('DM_ICON') or os.path.join(os.path.dirname(ROMFS), 'icon.jpg')
    info_icons = {}
    if os.path.isfile(icon):
        try: info_icons = image.icons(icon, app); t(f'app icon: {icon}')
        except Exception as e: t(f'app icon: cannot convert {icon} ({e}): the home-screen icon stays blank')
    else: t(f'no app icon ({icon} not found): the home-screen icon stays blank')
    b = host.load(KIT)
    info = {
        'CFBundleDevelopmentRegion': 'en', 'CFBundleExecutable': 'DmIOS', 'CFBundleIdentifier': bid, 'CFBundleInfoDictionaryVersion': '6.0',
        'CFBundleName': 'DmIOS', 'CFBundleDisplayName': name, 'CFBundlePackageType': 'APPL', 'CFBundleShortVersionString': ver, 'CFBundleVersion': ver,
        'CFBundleSupportedPlatforms': ['iPhoneOS'], 'MinimumOSVersion': b['min_os'], 'UIDeviceFamily': [1, 2], 'LSRequiresIPhoneOS': True,
        'UIRequiredDeviceCapabilities': ['arm64', 'metal'], 'DTPlatformName': 'iphoneos', 'DTPlatformVersion': b['sdk_version'], 'DTSDKName': 'iphoneos' + b['sdk_version'],
        'UILaunchScreen': {},
        # project.yml's info properties
        'UIFileSharingEnabled': True, 'LSSupportsOpeningDocumentsInPlace': True,
        'UISupportedInterfaceOrientations': ['UIInterfaceOrientationLandscapeRight', 'UIInterfaceOrientationLandscapeLeft'],
        'UIRequiresFullScreen': True, 'UIStatusBarHidden': True, 'UIViewControllerBasedStatusBarAppearance': False,
        'LSApplicationCategoryType': cat, 'DMShowFPS': fps, 'DMLanguage': lang, 'LSSupportsGameMode': True,
        'GCSupportsControllerUserInteraction': True, 'GCSupportedGameControllers': [{'ProfileName': 'ExtendedGamepad'}], 'CADisableMinimumFrameDurationOnPhone': True,
        'UIApplicationSceneManifest': {'UIApplicationSupportsMultipleScenes': False, 'UISceneConfigurations': {'UIWindowSceneSessionRoleApplication': [
            {'UISceneConfigurationName': 'Default', 'UISceneDelegateClassName': 'SceneDelegate'}]}},
        **info_icons}
    with open(f'{app}/Info.plist', 'wb') as f: plistlib.dump(info, f, fmt=plistlib.FMT_BINARY)
    with open(f'{app}/PkgInfo', 'w') as f: f.write('APPL????')

    # ---- pack (as build_ipa.sh: the app, then the shader libraries, add-on content and RomFS straight from where they are)
    P = 'Payload/DmIOS.app'; msldir = f'b-{V}'
    maps = [f'{P}={app}', f'{P}/msl/{msldir}={MSL_IOS}/{msldir}']
    if AOC and os.path.isdir(AOC): maps.append(f'{P}/aoc={AOC}'); t('add-on content: ' + ' '.join(sorted(os.listdir(AOC))))
    maps.append(f'{P}/romfs={ROMFS}')
    t('pack IPA (already-compressed game files stored, everything else deflated)')
    r = subprocess.run([py, f'{dm}/ios/tools/pack_ipa.py', OUT_IPA, '--store', gp('zip_store'), '--skip', f'{P}/msl', '--skip', f'{P}/aoc', '--skip', f'{P}/romfs', *maps], env=dict(env))
    if r.returncode: raise Fail('pack_ipa')
    t(f'done: {OUT_IPA} ({os.path.getsize(OUT_IPA) >> 20} MB)')
    return 0
