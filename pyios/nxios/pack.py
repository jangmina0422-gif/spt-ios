# nxios.pack: what dm/ios/tools/build_ipa.sh (NX2Apple's) does on a Mac (xcodegen + xcodebuild + pack_ipa.py), on the iPhone, for its one-app path:
#   the host compiled and linked by nxcc from the host kit (nxios.host), the app bundle assembled here (Info.plist, tables, fonts, icons), then the same pack_ipa.py.
# The NSP script runs `bash dm/ios/tools/build_ipa.sh <out.ipa>` with the game's settings in the environment; nxios.proc routes that here (bash()).
# Its output lines keep build_ipa.sh's "[time] step" form: the NSP script's progress watcher moves its stages on from them ("pack IPA" starts "IPA pack").
# Not here (refused with a reason): --prepare-xcode, DM_FRAMEWORK / DM_FRAMEWORK_ONLY (route C), PROGRAMS_TSV (a game of several programs), DM_IOS_VARIANT, the offline
# pipeline archive (metal-tt: the device builds the bases at its first start, as with DM_PSO_GPUS=none), and the ad-hoc signature with entitlements (the install tool signs).
import glob, json, os, plistlib, re, shutil, subprocess, sys, time
from . import host, image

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


def _identity(v, what='DM_ROMFS_IDENTITY'):
    v = (v or '').rstrip('\n').rstrip('\r')
    if v and ('\n' in v or '\r' in v or not v.startswith('DMROMFSID1 ') or len(v) <= len('DMROMFSID1 ')): raise Fail(f"invalid {what} (expected 'DMROMFSID1 ...')")
    return v


def _launcher_defaults(path, spec):
    """The converter's own defaults for launcher rows (the app's settings: rotation, picture shape, LAN play): {env: value} as JSON. Only the row's default changes,
    so the player can still change it in the launcher and the in-game menu (an env.txt line would lock the row). A value the row does not offer is left out."""
    try: want = json.loads(spec or '{}')
    except ValueError: return
    if not want: return
    with open(path, encoding='utf-8') as f: j = json.load(f)
    done = []
    for row in j.get('settings', []):
        v = want.get(row.get('env'))
        if v is None: continue
        ok = v in [o[0] for o in row.get('options', [])] if row.get('kind') == 'choice' else v in (row.get('on'), row.get('off')) if row.get('kind') == 'toggle' else False
        if ok: row['default'] = v; done.append(f"{row['env']}={v}")
    with open(path, 'w', encoding='utf-8') as f: json.dump(j, f, ensure_ascii=False, indent=1)
    if done: t('launcher defaults from the converter: ' + ' '.join(done))


SEPARATE = None   # (RomFS image or folder, DLC folder or '') of the last build with the game files left out of the IPA


def build(env, sh, args):
    dm = os.path.abspath(os.path.join(os.path.dirname(sh), '..', '..'))
    py = sys.executable
    def run(*a, what=None, extra_env=None, ok_fail=False):
        r = subprocess.run([str(x) for x in a], capture_output=True, text=True, env=dict(env, **(extra_env or {})))
        if r.returncode:
            if ok_fail: return None
            raise Fail(f'{what or os.path.basename(str(a[1]))}: {(r.stderr or r.stdout).strip()[-1500:]}')
        return r.stdout.strip()
    if '--prepare-xcode' in args: raise Fail('--prepare-xcode needs Xcode on a Mac')
    for k, why in (('DM_FRAMEWORK_ONLY', 'the shell framework (route C)'), ('PROGRAMS_TSV', 'a game of several programs'), ('DM_IOS_VARIANT', 'an embedded code variant')):
        if env.get(k): raise Fail(f'{why} ({k}) is not built on the iPhone yet')
    if env.get('DM_FRAMEWORK', '0') == '1': raise Fail('DM_FRAMEWORK=1 (the game in DmGame.framework) is not built on the iPhone yet')
    G = env.get('GAME') or ''
    if not G: raise Fail('GAME is not set')
    game = lambda *a: run(py, f'{dm}/games/game.py', *a, what='game profile ' + ' '.join(a))
    GD = game('dir', G); gp = lambda k: game(G, k)
    if not os.path.isfile(f'{GD}/game.tsv'): raise Fail(f'no game profile {GD}/game.tsv')
    W = env.get('W') or ''
    if not W: raise Fail(f'W is not set: W=<NSP folder>/{G}-work')
    ent = env.get('DM_ENTITLEMENTS')
    if ent is None and os.path.isfile(f'{GD}/app.entitlements'): ent = f'{GD}/app.entitlements'
    PKG = gp('package')
    ROMFS = env.get('ROMFS') or (f'{W}/data/{PKG}/RomFS.img' if os.path.isfile(f'{W}/data/{PKG}/RomFS.img') else f'{W}/data/{PKG}/RomFS')
    PATCHED = env.get('PATCHED') or f'{W}/build/patched_{PKG}'
    MSL_IOS = env.get('MSL_IOS') or f'{W}/build/ios/dmsh_b'; AOC = env['AOC'] if 'AOC' in env else f'{W}/data/aoc'
    OUT_IPA = args[0] if args else os.path.join(os.path.dirname(W), gp('ipa'))
    O = f'{W}/build/ios/pkg'
    MARKER = gp('romfs_marker')
    NACP = f'{W}/data/v0/control.nacp'
    if not os.path.isfile(NACP): NACP = os.path.join(os.path.dirname(ROMFS), 'control.nacp')
    name = env.get('DM_DISPLAY_NAME') or run(py, f'{dm}/tools/nacp.py', NACP, what=f'no game name in {NACP} (re-extract with nx_extract, or set DM_DISPLAY_NAME)')
    VNACP = os.path.join(os.path.dirname(ROMFS), 'control.nacp')
    if not os.path.isfile(VNACP): VNACP = f'{W}/data/v0/control.nacp'
    ver = env.get('DM_APP_VERSION')
    if not ver:
        ver = run(py, f'{dm}/tools/nacp.py', '--version', VNACP, ok_fail=True)
        if not ver: t(f'no display version in {VNACP}: the app version is 1.0'); ver = '1.0'
    VNACP = env.get('CONTROL') or VNACP
    team = env.get('DM_TEAM_ID') or '0000000000'
    bid = env.get('DM_BUNDLE_ID') or ('org.nxnative.' + G.lower() + (f'.{team}' if team != '0000000000' else ''))
    cat = gp('app_category'); fps = 'YES' if env.get('DM_SHOW_FPS', '0') == '1' else 'NO'; lang = env.get('DM_LANG') or 'en-US'
    fork = ','.join(l.strip() for l in _read(f'{dm}/fork_patches.txt').splitlines() if l.strip())

    # ---- check_program
    if not os.path.isfile(f'{PATCHED}/main.fixups.tsv'): raise Fail(f'no rewritten main in {PATCHED} (run dm/tools/patch_nso.py first)')
    MODS = game('modules', G, PATCHED).split()
    for m in MODS:
        if not (os.path.isfile(f'{PATCHED}/{m}.patched.bin') and os.path.isfile(f'{PATCHED}/{m}.fixups.tsv')): raise Fail(f'no rewritten module {PATCHED}/{m} (run dm/tools/patch_nso.py first)')
    copy = env.get('DM_COPY_ROMFS') or ('YES' if env.get('DM_FULL_ROMFS') else 'NO')   # the fork's default: the slim IPA, the game files go to Documents/romfs.img
    rid = _identity(env.get('DM_ROMFS_IDENTITY'))
    if copy == 'NO' and not os.path.exists(ROMFS) and rid: t(f'game files: absent at {ROMFS}, using DM_ROMFS_IDENTITY')
    else: run(py, f'{dm}/tools/romfs.py', ROMFS, MARKER, what=f'no RomFS at {ROMFS} (missing {MARKER})')
    V = next((m.group(1) for m in re.finditer(r'^#define DMSH_CHAIN "(.*)"', _read(f'{dm}/gfx/nvn/dmsh_chain.h'), re.M)), '')
    lib = lambda *a: run(py, f'{dm}/tools/shader_lib.py', *a, ok_fail=True)
    gfx = env.get('GFXAPI') or ''
    if not gfx: gfx = 'nvn' if lib('has', f'{MSL_IOS}/b-{V}') is not None else 'vulkan' if os.path.isfile(f'{MSL_IOS}/vk/vk_shaders.metallib') else 'gl' if os.path.isfile(f'{MSL_IOS}/gl/gl_shaders.metallib') else 'nvn'
    if gfx in ('vulkan', 'gl'): raise Fail(f'{gfx} games are not supported on the iPhone yet (their one Metal library links many shaders; the device compiles MSL source one shader at a time)')
    if gfx == 'nvn':
        if not (V and lib('has', f'{MSL_IOS}/b-{V}') is not None): raise Fail(f'no iOS shader libraries {MSL_IOS}/b-{V} (IOSOUT={MSL_IOS} dmsh_build.py ...)')
        if env.get('DM_PARTIAL_SHADERS', '0') == '1': t('partial iOS shaders (DM_PARTIAL_SHADERS=1): skipping full inputs.tsv and c1_full.tsv stamp check')
        else:
            IN = run(py, f'{dm}/gfx/tools/dmsh_chain.py', '--inputs', what=f'dmsh_chain.py --inputs (game profile {GD})', extra_env={'DM_GAME': G})
            stamp = (lib('cat', f'{MSL_IOS}/b-{V}', 'inputs.tsv') or '').splitlines()
            if f'game\t{G}' not in stamp or f'inputs\t{IN}' not in stamp: raise Fail(f'the iOS shader libraries {MSL_IOS}/b-{V} are not a full build from this profile\'s current tables (inputs {IN}): build them again')
            if not re.match(rf'# chain b-{re.escape(V)} inputs {re.escape(IN)}( |$)', _read(f'{GD}/c1_full.tsv').split('\n', 1)[0]): raise Fail(f'{GD}/c1_full.tsv is missing or not made from these libraries (chain {V}, inputs {IN})')
        if os.path.getsize(f'{GD}/gl_capture.tsv') if os.path.isfile(f'{GD}/gl_capture.tsv') else 0:
            if not (os.path.isfile(f'{MSL_IOS}/gl/gl_shaders.metallib') and os.path.isfile(f'{MSL_IOS}/gl/gl_shaders.tsv')): raise Fail(f'no supplemental GL shader library and table at {MSL_IOS}/gl')
    MSLDIR = gfx if gfx == 'none' else f'b-{V}'
    t(f'app: {name} {ver} ({bid}), language {lang}' + (', frame-rate counter on' if fps == 'YES' else ''))

    # ---- Gen: game profile header, embedded modules, tables
    t('generate Gen/ (host sources, embedded modules, tables)')
    shutil.rmtree(O, ignore_errors=True); gen = f'{O}/gen'; os.makedirs(gen)
    game('header', G, f'{gen}/game_profile.h')
    jit = os.path.join(os.path.dirname(ROMFS), 'jit', 'jit.img')
    eflags = run(py, f'{dm}/ios/tools/gen_embed.py', *(['--jit', jit] if os.path.isfile(jit) else []), PATCHED, f'{O}/embed.S', *MODS, what='gen_embed')
    app = f'{O}/DmIOS.app'; d = f'{app}/dm'; os.makedirs(d)
    for pat in ('*.fixups.tsv', '*.gates.tsv', '*.cuts.tsv', '*.obs.tsv', '*.exefs.tsv'):
        for f in glob.glob(f'{glob.escape(PATCHED)}/{pat}'): shutil.copy2(f, d)   # escape：游戏文件夹名常带 [v1.1.0] 这种方括号，不转义 glob 会把它当通配符，一个表都复制不到
    for m in MODS:   # 游戏启动时第一件事就是读 main.fixups.tsv：少了游戏一打开就闪退，在这里就拦下
        if not os.path.isfile(f'{d}/{m}.fixups.tsv'): raise Fail(f'the rewriter table {m}.fixups.tsv did not reach the app ({d})')
    if os.path.isdir(f'{PATCHED}/cheats'): shutil.copytree(f'{PATCHED}/cheats', f'{d}/cheats')
    for f in ('cheat_trampolines.tsv', 'nro.tsv'):
        if os.path.isfile(f'{PATCHED}/{f}'): shutil.copy2(f'{PATCHED}/{f}', d)
    opt = ('shader_pairs.tsv', 'pso_pairs.tsv', 'bc3_keep_rgba8.tsv')
    if gfx == 'nvn':
        need = ['shader_map.tsv'] + ([] if env.get('DM_PARTIAL_SHADERS', '0') == '1' else ['c1_full.tsv'])
        for f in need: shutil.copy2(f'{GD}/{f}', d)
        if env.get('DM_PARTIAL_SHADERS', '0') == '1': t('partial iOS shaders (DM_PARTIAL_SHADERS=1): omitting c1_full.tsv and cb_extent.tsv')
        elif os.path.isfile(f'{GD}/cb_extent.tsv'): shutil.copy2(f'{GD}/cb_extent.tsv', d)
        else: t(f'no {GD}/cb_extent.tsv: the host copies whole uniform bindings')
        for f in opt:
            if os.path.isfile(f'{GD}/{f}'): shutil.copy2(f'{GD}/{f}', d)
    elif gfx != 'none' and os.path.isfile(f'{GD}/shader_map.tsv'): shutil.copy2(f'{GD}/shader_map.tsv', d)
    if os.path.isfile(f'{GD}/pso_manifest.tsv.gz'): shutil.copy2(f'{GD}/pso_manifest.tsv.gz', d)
    elif os.path.isfile(f'{GD}/pso_manifest.tsv'): shutil.copy2(f'{GD}/pso_manifest.tsv', d)
    else: t(f'no {GD}/pso_manifest.tsv(.gz): no bundled prewarm seed list')
    t('launcher: ' + run(py, f'{dm}/games/settings.py', G, PATCHED, VNACP, f'{d}/launcher.json', what='launcher settings (dm/games/settings.py)', extra_env={'GFXAPI': gfx}))
    _launcher_defaults(f'{d}/launcher.json', env.get('NXIOS_LAUNCHER_DEFAULTS'))
    if os.path.isfile(VNACP): shutil.copy2(VNACP, f'{d}/control.nacp')
    else: t(f'[RED] no control data at {VNACP}: fs::GetCacheStorageMax fails in the app')
    if gfx == 'nvn': t('no pipeline archive on the iPhone (metal-tt is a Mac tool): the device builds the pipeline bases at its first start if it takes the Metal 4 path')
    try:
        with open(f'{d}/launcher.json', encoding='utf-8') as f: ld = next((s['default'] for s in json.load(f)['settings'] if s['env'] == 'DM_LANG'), '')
    except (OSError, ValueError, KeyError) as e: raise Fail(f'launcher settings ({d}/launcher.json): {e}')
    if ld and ld != lang: t(f'game language: the game has no {lang}; packing {ld}, its first'); lang = ld
    if env.get('DM_ENV_FILE'):
        shutil.copy2(env['DM_ENV_FILE'], f'{d}/env.txt')
        t('env: ' + ' '.join(l for l in _read(env['DM_ENV_FILE']).splitlines() if not l.startswith('#')))
    stamp = (_read(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'STAMP')).split() or [''])[0]
    if stamp:   # 游戏日志开头会有「boot: env SPT_CONVERTER=…」：一眼看出装着的游戏是哪个转换器做的（不是新做的就是没重装）
        with open(f'{d}/env.txt', 'a', encoding='utf-8') as f: f.write(f'\n# 做这个游戏的转换器版本\nSPT_CONVERTER={stamp}\n')
        t(f'converter stamp in the game: SPT_CONVERTER={stamp}')
    fd = os.path.join(KIT, 'font')
    if env.get('STD_FONT'): t('STD_FONT: the iPhone build packs the kit\'s shared fonts (made in the cloud from Arial Unicode); STD_FONT is not used')
    shutil.copytree(fd, f'{d}/font')

    # ---- the host, compiled and linked on the device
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
    shutil.copy2(exe, f'{app}/DmIOS'); os.chmod(f'{app}/DmIOS', 0o755)

    # ---- icon, Info.plist
    icon = env.get('DM_ICON') or os.path.join(os.path.dirname(ROMFS), 'icon.jpg')
    info_icons = {}
    if os.path.isfile(icon):
        try: info_icons = image.icons(icon, app); t(f'app icon: {icon}')
        except Exception as e: raise Fail(f'the icon {icon} is not an image that can be read ({e}): give a JPEG or PNG')
    else: t(f'no app icon ({icon} not found): the home-screen icon stays blank')
    b = host.load(KIT)
    land = ['UIInterfaceOrientationLandscapeRight', 'UIInterfaceOrientationLandscapeLeft']
    info = {
        'CFBundleDevelopmentRegion': 'en', 'CFBundleExecutable': 'DmIOS', 'CFBundleIdentifier': bid, 'CFBundleInfoDictionaryVersion': '6.0',
        'CFBundleName': 'DmIOS', 'CFBundleDisplayName': name, 'CFBundlePackageType': 'APPL', 'CFBundleShortVersionString': ver, 'CFBundleVersion': ver,
        'CFBundleSupportedPlatforms': ['iPhoneOS'], 'MinimumOSVersion': b['min_os'], 'UIDeviceFamily': [1, 2], 'LSRequiresIPhoneOS': True,
        'UIRequiredDeviceCapabilities': ['arm64'], 'DTPlatformName': 'iphoneos', 'DTPlatformVersion': b['sdk_version'], 'DTSDKName': 'iphoneos' + b['sdk_version'],
        'UILaunchScreen': {},
        # dm/ios/project.yml's info properties
        'UIFileSharingEnabled': True, 'LSSupportsOpeningDocumentsInPlace': True,
        'UISupportedInterfaceOrientations': land,
        'UISupportedInterfaceOrientations~ipad': ['UIInterfaceOrientationPortrait', 'UIInterfaceOrientationPortraitUpsideDown'] + land,
        'UIStatusBarHidden': True, 'UIViewControllerBasedStatusBarAppearance': False,
        'LSApplicationCategoryType': cat, 'DMShowFPS': fps, 'DMLanguage': lang, 'DMForkPatches': fork, 'LSSupportsGameMode': True,
        'GCSupportsControllerUserInteraction': True,
        'NSBluetoothAlwaysUsageDescription': 'Plays Nintendo Switch 2 controllers over Bluetooth while you hold Sync on one.',
        'NSLocalNetworkUsageDescription': 'Finds other players on this Wi-Fi for local play.',
        'NSBonjourServices': ['_http._tcp'],
        'NSPhotoLibraryAddUsageDescription': 'Saves the screenshots you take in the game to your photo library.',
        'GCSupportedGameControllers': [{'ProfileName': 'ExtendedGamepad'}], 'CADisableMinimumFrameDurationOnPhone': True,
        'UIApplicationSceneManifest': {'UIApplicationSupportsMultipleScenes': False, 'UISceneConfigurations': {
            'UIWindowSceneSessionRoleApplication': [{'UISceneConfigurationName': 'Default', 'UISceneDelegateClassName': 'SceneDelegate'}],
            'UIWindowSceneSessionRoleExternalDisplayNonInteractive': [{'UISceneConfigurationName': 'TV', 'UISceneDelegateClassName': 'DmTVSceneDelegate'}]}},
        'DMTitleID': G,
        **info_icons}
    url = env.get('DM_PREWARM_UPLOAD_URL')
    if url is None: url = _read(f'{dm}/services/prewarm-inbox/endpoint.txt').strip()
    if gfx == 'nvn' and url: info['DMPrewarmUploadURL'] = url
    commit = _read(os.path.join(dm, '..', '.nxnative-commit')).strip() or _read(os.path.join(dm, '..', '.engine-id')).strip()
    if commit: info['DMCommit'] = commit; t(f'source: {commit}')
    if MSLDIR.startswith('b-'): info['DMChain'] = MSLDIR[2:]
    if env.get('DM_METAL_CAPTURE', '0') == '1': info['MetalCaptureEnabled'] = True; t('Metal frame capture: enabled (DM_METAL_CAPTURE=1)')
    with open(f'{app}/Info.plist', 'wb') as f: plistlib.dump(info, f, fmt=plistlib.FMT_BINARY)
    with open(f'{app}/PkgInfo', 'w') as f: f.write('APPL????')
    if ent != '':
        try:
            with open(ent or os.devnull, 'rb') as f: want = plistlib.load(f) if ent else {'com.apple.developer.kernel.increased-memory-limit': True}
        except Exception: want = {}
        t('entitlements the game asks for (the install tool signs; turn them on there if it offers): ' + ', '.join(sorted(want)) if want else 'entitlements: none')

    # ---- pack (as build_ipa.sh: the app, then the shader libraries, add-on content and RomFS straight from where they are)
    P = 'Payload/DmIOS.app'
    skip = [x for s in ('_CodeSignature', 'embedded.mobileprovision', 'msl', 'aoc', 'romfs', 'romfs.img', 'romfs.id', 'html', 'jit', 'romfs_programs') for x in ('--skip', f'{P}/{s}')]
    maps = []
    beside = os.path.dirname(ROMFS)
    if copy == 'NO':
        global SEPARATE; SEPARATE = (ROMFS, AOC if AOC and os.path.isdir(AOC) else '')   # nxios.app: puts them beside the IPA for the user to copy into the game app
        t('no game files in the IPA (DM_COPY_ROMFS=NO): the app takes Documents/romfs.img')
        if os.path.isfile(ROMFS):
            rid = run(py, '-I', f'{dm}/tools/romfs_image.py', '--identity', ROMFS, G, ver, PKG, what=f'identity of {ROMFS}')
        if rid:
            with open(f'{O}/romfs.id', 'w') as f: f.write(rid + '\n')
            maps.append(f'{P}/romfs.id={O}/romfs.id'); t(f'game files identity: {rid}')
    elif os.path.isfile(ROMFS): maps.append(f'{P}/romfs.img={ROMFS}')
    else: maps.append(f'{P}/romfs={ROMFS}')
    if AOC and os.path.isdir(AOC):
        if copy != 'NO': maps.append(f'{P}/aoc={AOC}'); t('add-on content packed into the IPA: ' + ' '.join(sorted(os.listdir(AOC))))
        else: t('add-on content alongside the game data (DM_FULL_ROMFS=1 packs it): ' + ' '.join(sorted(os.listdir(AOC))))
    if MSLDIR != 'none': maps.append(f'{P}/msl/{MSLDIR}={MSL_IOS}/{MSLDIR}')
    maps.append(f'{P}={app}')
    if gfx == 'nvn' and os.path.isfile(f'{GD}/gl_capture.tsv') and os.path.getsize(f'{GD}/gl_capture.tsv'): maps.append(f'{P}/msl/gl={MSL_IOS}/gl')
    for sub, what in (('html', 'offline HTML pages'), ('jit', 'nn::jit image'), ('romfs_programs', "other programs' RomFS")):
        if os.path.isdir(f'{beside}/{sub}'): maps.append(f'{P}/{sub}={beside}/{sub}'); t(f'{what}: {beside}/{sub}')
    t('pack IPA (already-compressed game files stored, everything else deflated)')
    opts = ['--store', gp('zip_store')]
    if env.get('IOS_PULL', '1') != '1': opts += ['--skip-suffix', '_bp.metallib']
    if env.get('DM_SHADER_FILES', '0') == '1': opts.append('--shader-files')
    r = subprocess.run([py, f'{dm}/ios/tools/pack_ipa.py', OUT_IPA, *opts, *skip, *maps], env=dict(env))
    if r.returncode: raise Fail('pack_ipa')
    t(f'done: {OUT_IPA} ({os.path.getsize(OUT_IPA) >> 20} MB)')
    return 0
