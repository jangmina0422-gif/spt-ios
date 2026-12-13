# The converter app's entry (Sources/PyRunner.m runs `nxios.app.run()` with NXAPP_JOB = a JSON file):
#   {"bundle", "rt", "nsp_dir", "keys", "out", "lang", "log", "args", "lang_fallback", "result"}   args: the NSP script's other options (--show-fps, --app-name, --env-file, ...), from the app's settings
# All output (the NSP script's JSON progress events and the tools' text) goes to the job's log file, which the app's screen follows.
# The runtime folder rt (nxnative: written to while converting) is copied out of the read-only app bundle when the bundle's copy changed.
import ctypes, json, os, shutil, sys, traceback


def _prepare_rt(bundle, rt):
    src = os.path.join(bundle, 'rt')
    with open(os.path.join(src, 'VERSION'), encoding='utf-8') as f: want = f.read().strip()
    try:
        with open(os.path.join(rt, 'VERSION'), encoding='utf-8') as f: have = f.read().strip()
    except OSError: have = ''
    if have != want:
        print(f'nxios: preparing the runtime folder ({have or "new"} → {want})', flush=True)
        shutil.rmtree(os.path.join(rt, 's2'), ignore_errors=True)
        shutil.copytree(os.path.join(src, 's2'), os.path.join(rt, 's2'))
        shutil.copy2(os.path.join(src, 'VERSION'), os.path.join(rt, 'VERSION'))


def _entry(lib, sym):
    f = getattr(ctypes.CDLL(lib), sym)
    f.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_char_p), ctypes.c_int, ctypes.c_int]; f.restype = ctypes.c_int
    return f


def _stamp():   # which converter build this is: the commit of pyios (written by the build or tools/patch_ipa.py), so a log shows whether the new app was installed
    try:
        with open(os.path.join(os.path.dirname(__file__), 'STAMP'), encoding='utf-8') as f: s = f.read().strip()
    except OSError: return 'unknown'
    import calendar, re, time   # 打包时写的是 UTC：换成这台 iPad 的本地时间
    m = re.search(r'(\d{4}-\d\d-\d\d \d\d:\d\d) UTC', s)
    if m:
        try: s = s.replace(m.group(0), time.strftime('%Y-%m-%d %H:%M', time.localtime(calendar.timegm(time.strptime(m.group(1), '%Y-%m-%d %H:%M')))))
        except ValueError: pass
    return s


def _check_modules():   # the modules the engine's check imports, with the real reason when one fails (its own message says only "missing")
    import importlib
    for m in ('lz4.block', 'capstone', 'fontTools', 'zbic', 'compression.zstd'):
        try: importlib.import_module(m)
        except Exception as e: print(f'nxios: import {m} failed: {type(e).__name__}: {e}', flush=True)


def _run(job):
    bundle, rt = job['bundle'], job['rt']
    print(f'nxios: converter {_stamp()}', flush=True)
    os.makedirs(rt, exist_ok=True)
    _prepare_rt(bundle, rt)
    fw = os.path.join(bundle, 'Frameworks')
    os.environ['LIBCAPSTONE_PATH'] = os.path.join(fw, 'capstone.framework')   # tools/frameworkify.py put libcapstone.so there
    tools = os.path.join(fw, 'nxtools.dylib'); spvc = os.path.join(fw, 'nxspirv.dylib')
    dylibs = {'nx_extract': _entry(tools, 'nx_extract_run'), 'dmsh_xlate': _entry(tools, 'dmsh_xlate_run'), 'spirv-cross': _entry(spvc, 'nx_spirv_cross_run')}
    _check_modules()   # after LIBCAPSTONE_PATH: capstone finds its library through it
    os.environ['NXIOS_LAUNCHER_DEFAULTS'] = json.dumps(job.get('defaults') or {})   # nxios.pack: the game's launcher defaults (rotation, picture shape, LAN play)
    from nxios import ipa, pack, pan
    pre = pan.before_build(job['nsp_dir'], bundle, job.get('keys'))   # MinaTool 云盘: the 网盘 entry (refresh the list, no build), or a game still in the cloud (download it first)
    if pre and pre[0] == 'home': return pre[1]
    pack.SEPARATE = None
    args = []; rc = None
    try:   # 占位一定要放回来、云盘读取一定要停（准备时出错也一样），不然这个游戏会从列表里消失
        ipa.setup(rt, dylibs, kit=os.path.join(bundle, 'hostkit'), nxcc=os.path.join(fw, 'nxcc.dylib'))
        _space(job['nsp_dir'])
        from nxios import expt
        args = expt.apply(job['nsp_dir'], [str(a) for a in job.get('args') or ()], os.path.join(rt, 'tmp'))   # 实验功能.txt
        rc = ipa.build(job['nsp_dir'], job['keys'], job['out'], job.get('lang') or None, args, bool(job.get('lang_fallback'))) or 0
    except SystemExit as e: rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        if pre: pan.after_build(job['nsp_dir'], pre[1], pre[2], ok=rc == 0)   # 没成功：边读边转的缓存留着，下次接着用
    if rc == 0 and '--survey-only' in args:
        print('只扫描（实验功能）：没有打包 IPA，扫描报告在游戏文件夹的 <游戏ID>_survey/survey.md', flush=True)
        return rc
    if rc == 0 and job.get('result'):
        try: _result(job['nsp_dir'], job['result'])
        except Exception as e: print(f'nxios: game name / icon not found ({e})', flush=True)
        if pack.SEPARATE:
            try: _separate(job['nsp_dir'], *pack.SEPARATE)
            except Exception as e: print(f'[RED] 没能放出外置游戏数据: {type(e).__name__}: {e}', flush=True); rc = 1
    if rc == 0 and '--survey-only' not in args: _amiibo(job['nsp_dir'], rt)
    if rc == 0 and pre and pre[3] == 'game' and os.path.isfile(job['out']):   # 网盘的游戏：做好了就删掉下载的游戏文件和工作文件，只留 IPA（和外置数据）
        try: pan.cleanup(job['nsp_dir'], job.get('result'))
        except Exception as e: print(f'nxios: 清理下载的文件时出错: {type(e).__name__}: {e}', flush=True)
    return rc


SEPARATE_DIR = '拷进游戏App的文件'


GAME_EXTS = ('.nsp', '.nsz', '.xci', '.xcz', '.nup')


def _space(nsp_dir):
    """转换前的空间检查（同电脑版 BuildSpace）：至少要有游戏文件那么大的空间，.nsz / .xcz 解压时按 3.5 倍算；同一个文件只算一次
    （电脑版 v1.5.4 的修复：一个 .nup 同时是本体、更新、DLC）；上次已经解包好的版本不用再占空间。只是提醒，不拦着"""
    import glob
    seen, need = set(), 0
    for n in os.listdir(nsp_dir):
        p = os.path.join(nsp_dir, n)
        if n.startswith('.') or not n.lower().endswith(GAME_EXTS) or not os.path.isfile(p): continue
        key = os.path.realpath(p)
        if key in seen: continue
        seen.add(key)
        try: b = os.path.getsize(p)
        except OSError: continue
        need += b * 3 + b // 2 if n.lower().endswith(('.nsz', '.xcz')) else b
    done = 0
    for v in glob.glob(os.path.join(glob.escape(nsp_dir), '*_build', 'extract', 'v*')):
        if os.path.basename(v)[1:].isdigit() and all(os.path.exists(os.path.join(v, f)) for f in ('extract.key', 'ExeFS/main', 'RomFS.img')):
            for r, _, fs in os.walk(v):
                for f in fs:
                    try: done += os.path.getsize(os.path.join(r, f))
                    except OSError: pass
    need = max(need - done, 0)
    try: st = os.statvfs(nsp_dir); free = st.f_bavail * st.f_frsize
    except OSError: return
    gb = lambda x: f'{x / 2**30:.1f} GB'
    if need and free < need:
        print(f'[RED] 空间可能不够：这个游戏至少要 {gb(need)}，iPad 只剩 {gb(free)}（这是最少的估计）。转换会照常开始；中途空间用完会停下，'
              f'腾出空间后再点转换会接着做', flush=True)
    elif need: print(f'nxios: 空间检查：至少要 {gb(need)}，iPad 还有 {gb(free)}', flush=True)


def _amiibo(nsp_dir, rt):
    """电脑版的虚拟 Amiibo 库：这个游戏能用的 amiibo 生成到「拷进游戏App的文件/amiibo」（实验功能.txt 里 虚拟amiibo=关 就不做）"""
    import glob, re
    from nxios import amiibo, expt
    if not expt.amiibo_on(nsp_dir): return
    tids = sorted({m.group(1).upper() for d in glob.glob(os.path.join(glob.escape(nsp_dir), '*_build'))
                   for m in [re.match(r'([0-9A-Fa-f]{16})_build$', os.path.basename(d))] if m})
    if not tids: return
    try: n = amiibo.write_for_game(os.path.join(nsp_dir, SEPARATE_DIR), tids, os.path.join(rt, 'cache'))
    except Exception as e: print(f'nxios: 没能生成虚拟 amiibo（{type(e).__name__}: {e}），不影响游戏', flush=True); return
    if n: print(f'虚拟 amiibo：这个游戏能用的 {n} 个已放到「{SEPARATE_DIR}/amiibo」，和别的文件一起拷进游戏 App 的文件夹；游戏内菜单 → Amiibo 点一个就是扫描', flush=True)
    else: print('虚拟 amiibo：这个游戏没有能用的 amiibo', flush=True)


def _place(src, dst):   # a hard link (no extra space; the build folder is on the same disk), else a copy
    if os.path.isdir(src):
        shutil.copytree(src, dst, copy_function=_place); return dst
    try: os.link(src, dst)
    except OSError: shutil.copy2(src, dst)
    if os.path.getsize(dst) != os.path.getsize(src): raise OSError(f'{dst}: size differs from {src}')
    return dst


def _separate(nsp_dir, romfs, aoc):
    """--romfs separate: the game files the game app takes from its Documents (dm/ios main.m: Documents/romfs.img or a Documents/romfs folder,
    and the DLC images Documents/aoc/<index>.img). They go into one folder in the game folder, laid out as they go into the game app's folder,
    so the user copies its contents there with the Files app. (The Swift side's <name>-romfs folder stayed empty; it is no longer used.)"""
    d = os.path.join(nsp_dir, SEPARATE_DIR)
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    if not os.path.exists(romfs): raise FileNotFoundError(f'游戏数据不在 {romfs}')
    _place(romfs, os.path.join(d, 'romfs.img' if os.path.isfile(romfs) else 'romfs'))
    dlc = []
    if aoc:
        os.makedirs(os.path.join(d, 'aoc'))
        for n in sorted(os.listdir(aoc)):
            if n.startswith('.'): continue
            _place(os.path.join(aoc, n), os.path.join(d, 'aoc', n)); dlc.append(n)
    size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(d) for f in fs)
    print(f'外置游戏数据（{size / 2**20:.0f} MB）已放到「{SEPARATE_DIR}」文件夹：' + ('romfs.img' if os.path.isfile(romfs) else 'romfs/') + (f' + aoc/（DLC {len(dlc)} 个）' if dlc else ''), flush=True)
    print(f'  装好游戏后，用“文件”App 把「{SEPARATE_DIR}」里面的东西全部拷进该游戏 App 的文件夹（和 env.txt 同一层）', flush=True)


NACP_ORDER = (14, 13, 0, 2)   # the Windows tool's order for the folder name: Simplified Chinese, Traditional Chinese, American English, Japanese, then any


def _nacp_name(path):
    import struct, zlib
    b = open(path, 'rb').read(); t = b[:0x3000]
    try:
        z = zlib.decompress(b[2:2 + struct.unpack_from('<H', b)[0]], -15)
        if len(z) == 0x6000: t = z
    except Exception: pass
    names = []
    for i in range(len(t) // 0x300):
        n = t[i * 0x300:i * 0x300 + 0x200].split(b'\0', 1)[0]
        try: names.append(n.decode('utf-8').strip())
        except UnicodeDecodeError: names.append('')
    for i in (*NACP_ORDER, *range(len(names))):
        if i < len(names) and names[i] and names[i].isprintable(): return names[i]
    return ''


def _result(nsp_dir, out):   # what the app needs after a build: the game's name (to rename the folder), its icon (to put in the folder), the game data image (--romfs separate)
    import glob
    vs = []
    for d in glob.glob(os.path.join(glob.escape(nsp_dir), '*_build')):
        for sub in ('extract', 'info'):
            vs += [v for v in glob.glob(os.path.join(glob.escape(d), sub, 'v*')) if os.path.basename(v)[1:].isdigit()]
    vs.sort(key=lambda v: int(os.path.basename(v)[1:]))
    name = icon = ''
    for v in [vs[0]] + vs[::-1] if vs else []:   # the base game's name first (an update keeps it), the newest icon
        if not name and os.path.isfile(os.path.join(v, 'control.nacp')): name = _nacp_name(os.path.join(v, 'control.nacp'))
    for v in vs[::-1]:
        if os.path.isfile(os.path.join(v, 'icon.jpg')): icon = os.path.join(v, 'icon.jpg'); break
    romfs = ''   # --romfs separate: the game files go out through _separate now, not the Swift side's <name>-romfs folder
    with open(out, 'w', encoding='utf-8') as f: json.dump({'name': name, 'icon': icon, 'romfs': romfs}, f, ensure_ascii=False)


def run(path=None):
    with open(path or os.environ['NXAPP_JOB'], encoding='utf-8') as f: job = json.load(f)
    log = open(job['log'], 'a', encoding='utf-8', buffering=1)
    from nxios import proc
    proc.ROOT.out = proc.ROOT.err = log   # the emulated processes' root: what the pipeline prints (once nxios.proc is installed)
    if not isinstance(sys.stdout, proc._Stream): sys.stdout = sys.stderr = log   # before that (the first run)
    try: start = os.path.getsize(job['log'])
    except OSError: start = 0
    try: rc = _run(job)
    except BaseException: traceback.print_exc(file=log); rc = 99
    done = {'ev': 'app_done', 'rc': rc}
    if rc:   # 失败：最后用一句话说清楚原因（缺本体，还是别的）
        try:
            from nxios import why
            log.flush()
            with open(job['log'], encoding='utf-8', errors='replace') as f: f.seek(start); text = f.read()
            done['why'], line = why.explain(text, rc)
            print(f'[RED] {line}', file=log, flush=True)
        except Exception as e: print(f'nxios: 没能总结失败原因: {type(e).__name__}: {e}', file=log, flush=True)
    print(json.dumps(done, ensure_ascii=False), file=log, flush=True)
    return rc
