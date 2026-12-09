# The converter app's entry (Sources/PyRunner.m runs `nxios.app.run()` with NXAPP_JOB = a JSON file):
#   {"bundle", "rt", "nsp_dir", "keys", "out", "lang", "log", "args"}   args: the NSP script's other options (--show-fps, --app-name, --env-file, ...), from the app's settings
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


def _run(job):
    bundle, rt = job['bundle'], job['rt']
    os.makedirs(rt, exist_ok=True)
    _prepare_rt(bundle, rt)
    fw = os.path.join(bundle, 'Frameworks')
    os.environ['LIBCAPSTONE_PATH'] = os.path.join(fw, 'capstone.framework')   # tools/frameworkify.py put libcapstone.so there
    tools = os.path.join(fw, 'nxtools.dylib'); spvc = os.path.join(fw, 'nxspirv.dylib')
    dylibs = {'nx_extract': _entry(tools, 'nx_extract_run'), 'dmsh_xlate': _entry(tools, 'dmsh_xlate_run'), 'spirv-cross': _entry(spvc, 'nx_spirv_cross_run')}
    from nxios import ipa
    ipa.setup(rt, dylibs, kit=os.path.join(bundle, 'hostkit'), nxcc=os.path.join(fw, 'nxcc.dylib'))
    try: return ipa.build(job['nsp_dir'], job['keys'], job['out'], job.get('lang') or None, [str(a) for a in job.get('args') or ()]) or 0
    except SystemExit as e: return e.code if isinstance(e.code, int) else (0 if e.code is None else 1)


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
