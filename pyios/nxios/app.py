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
        with open(os.path.join(os.path.dirname(__file__), 'STAMP'), encoding='utf-8') as f: return f.read().strip()
    except OSError: return 'unknown'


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
    from nxios import ipa
    ipa.setup(rt, dylibs, kit=os.path.join(bundle, 'hostkit'), nxcc=os.path.join(fw, 'nxcc.dylib'))
    try: rc = ipa.build(job['nsp_dir'], job['keys'], job['out'], job.get('lang') or None, [str(a) for a in job.get('args') or ()], bool(job.get('lang_fallback'))) or 0
    except SystemExit as e: rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    if rc == 0 and job.get('result'):
        try: _result(job['nsp_dir'], job['result'])
        except Exception as e: print(f'nxios: game name / icon not found ({e})', flush=True)
    return rc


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
    for d in glob.glob(os.path.join(nsp_dir, '*_build')):
        for sub in ('extract', 'info'):
            vs += [v for v in glob.glob(os.path.join(d, sub, 'v*')) if os.path.basename(v)[1:].isdigit()]
    vs.sort(key=lambda v: int(os.path.basename(v)[1:]))
    name = icon = ''
    for v in [vs[0]] + vs[::-1] if vs else []:   # the base game's name first (an update keeps it), the newest icon
        if not name and os.path.isfile(os.path.join(v, 'control.nacp')): name = _nacp_name(os.path.join(v, 'control.nacp'))
    for v in vs[::-1]:
        if os.path.isfile(os.path.join(v, 'icon.jpg')): icon = os.path.join(v, 'icon.jpg'); break
    romfs = next((os.path.join(v, 'RomFS.img') for v in vs[::-1] if os.path.isfile(os.path.join(v, 'RomFS.img'))), '')   # --romfs separate: the image the game app takes as Documents/romfs.img
    with open(out, 'w', encoding='utf-8') as f: json.dump({'name': name, 'icon': icon, 'romfs': romfs}, f, ensure_ascii=False)


def run(path=None):
    with open(path or os.environ['NXAPP_JOB'], encoding='utf-8') as f: job = json.load(f)
    log = open(job['log'], 'a', encoding='utf-8', buffering=1)
    from nxios import proc
    proc.ROOT.out = proc.ROOT.err = log   # the emulated processes' root: what the pipeline prints (once nxios.proc is installed)
    if not isinstance(sys.stdout, proc._Stream): sys.stdout = sys.stderr = log   # before that (the first run)
    try: rc = _run(job)
    except BaseException: traceback.print_exc(file=log); rc = 99
    print(json.dumps({'ev': 'app_done', 'rc': rc}), file=log, flush=True)
    return rc
