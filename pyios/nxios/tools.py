# nxios.tools: the commands the NSP script and its tools run, as handlers inside the app (nxios.proc).
#   xcrun metal / metallib: no Apple Metal compiler on an iPhone. "Compiling" keeps the MSL source: metal -c copies the .metal to the .air, metallib copies it to the .metallib,
#     so every library file holds source; the host compiles it on the device (dm/gfx/nvn/mtl_srclib.m). The record and the versions say so, so no cache mixes them with real libraries.
#   nx_extract, dmsh_xlate, spirv-cross: C entry points of the app's dylibs (configure()); on a test bed, real executables.
#   dotnet build nx_extract: nothing to build (the tool is in nxtools.dylib): a placeholder file where the script looks for the executable.
#   which, sysctl, xcodebuild -version: what the scripts ask. sysctl says no Apple silicon Mac: the steps that boot the game in a Mac host are skipped or refused.
import ctypes, os, shutil, subprocess, sys, tempfile, threading
from .proc import tool, current, _which

METAL_VERSION = 'Apple metal version nxios-msl (MSL source kept, compiled on the device by Metal)'
SDK_VERSION = '27.0'   # the host kit's iOS SDK (Xcode 27)
SDK_PATH = '/nonexistent/nxios-sdk'   # ipa.setup: the kit's sdk/ folder


def _say(p, s): (p.out or sys.__stdout__).write(s + '\n')
def _err(p, s): (p.err or sys.__stderr__).write(s + '\n')


@tool('xcrun')
def xcrun(p):
    a = p.argv[1:]
    while a and a[0] in ('-sdk', '--sdk', '-toolchain', '--kill-cache', '-k', '--no-cache', '-n'): a = a[1:] if a[0] in ('--kill-cache', '-k', '--no-cache', '-n') else a[2:]
    if not a: _err(p, 'xcrun: no tool'); return 1
    if a[0] == '--show-sdk-version': _say(p, SDK_VERSION); return 0   # the iOS SDK the host kit was made with (check_ios_sdk only asks that there is one)
    if a[0] == '--show-sdk-build-version': _say(p, 'nxios'); return 0
    if a[0] == '--show-sdk-path': _say(p, SDK_PATH); return 0
    if a[0] in ('-f', '--find'):   # the path of a tool (dmsh_build.py / ios_metal.py run metal and metallib by path): BIN_DIR's placeholder, which runs the handler below
        w = _which(a[1]) if len(a) > 1 else None
        if not w: _err(p, f'xcrun: unable to find utility "{a[1] if len(a) > 1 else ""}"'); return 1
        _say(p, w); return 0
    t, a = a[0], a[1:]
    return _tool(p, t, a)


@tool('metal', 'metallib')
def metal_direct(p):   # metal / metallib run by the path xcrun -f gave
    return _tool(p, os.path.basename(p.argv[0]), p.argv[1:])


def _tool(p, t, a):
    if t in ('metal', 'metallib') and a[:1] in (['--version'], ['-v']): _say(p, METAL_VERSION); return 0
    if t == 'metal':
        if '-o' not in a: _err(p, 'nxios metal: no -o'); return 1
        o = a[a.index('-o') + 1]
        if '-' in a:   # the source on standard input (dmsh_pch.compile: -x metal - -o out.air)
            if p.inp is None: _err(p, 'nxios metal: - but no standard input'); return 1
            with open(o, 'wb') as f: shutil.copyfileobj(p.inp, f)
            return 0
        srcs = [x for i, x in enumerate(a) if x.endswith('.metal') and (i == 0 or a[i - 1] != '-o')]
        if len(srcs) != 1: _err(p, f'nxios metal: one .metal expected, got {srcs}'); return 1
        shutil.copyfile(srcs[0], o); return 0
    if t == 'metallib':
        if '-o' not in a: _err(p, 'nxios metallib: no -o'); return 1
        i = a.index('-o'); o = a[i + 1]; ins = [x for x in a[:i] + a[i + 2:] if not x.startswith('-')]
        if len(ins) != 1:   # vk_shaders.py / gl_shaders.py link one library from many shaders: MSL sources cannot simply be concatenated
            _err(p, f'nxios metallib: one library from {len(ins)} shaders (a Vulkan or OpenGL game) is not supported on the iPhone yet'); return 1
        with open(ins[0], 'rb') as f: head = f.read(4)
        if head == b'MTLB': _err(p, 'nxios metallib: a compiled AIR input'); return 1
        shutil.copyfile(ins[0], o); return 0
    if t == 'metal-objdump': _err(p, 'nxios: metal-objdump is not available'); return 1
    _err(p, f'nxios xcrun: {t} is not available on the iPhone'); return 1


@tool('xcodebuild')
def xcodebuild(p):
    if '-version' in p.argv: _say(p, 'Xcode nxios\nBuild version nxios (the app is linked on the device by nxcc)'); return 0
    _err(p, 'nxios: xcodebuild is not available (nxios.pack builds the app)'); return 1


@tool('xcode-select')
def xcode_select(p):
    if '-p' in p.argv or '--print-path' in p.argv: _say(p, '/Applications/Xcode.app/Contents/Developer'); return 0
    _err(p, f'nxios xcode-select: {p.argv[1:]}'); return 1


@tool('which')
def which(p):
    rc = 1
    for n in p.argv[1:]:
        w = _which(n)
        if w: _say(p, w); rc = 0
    return rc


@tool('sysctl')
def sysctl(p):
    if p.argv[-1] == 'hw.optional.arm64': _say(p, '0'); return 0   # not a Mac: no Mac host steps (heap check, run-time captures)
    _err(p, f'nxios sysctl: {p.argv[1:]}'); return 1


@tool('dotnet')
def dotnet(p):
    a = p.argv[1:]
    if a[:1] == ['build'] and '-o' in a:
        o = a[a.index('-o') + 1]; os.makedirs(o, exist_ok=True)
        proj = os.path.basename(os.path.normpath(a[1])) if len(a) > 1 else ''
        exe = proj + ('.exe' if os.name == 'nt' else '')
        with open(os.path.join(o, exe), 'w') as f: f.write(f'# nxios: {proj} runs inside the app\n')
        return 0
    if a[:1] in (['--version'], ['--info']): _say(p, '10.0.100 (nxios)'); return 0
    _err(p, f'nxios dotnet: {a} is not available'); return 1


@tool('make', 'xcodegen', 'zstd', 'sips', 'glslangValidator', 'bash')
def unavailable(p):
    _err(p, f'nxios: {os.path.basename(p.argv[0])} is not available on the iPhone ({" ".join(p.argv[1:])[:200]})'); return 127


# ---- the native tools ----
NATIVE = {}   # name → ('exec', path) | ('dylib', function(argc, argv, out_fd, err_fd) → int)
_LOCKS = {}


def configure(name, kind, target, serial=False):
    NATIVE[name] = (kind, target)
    if serial: _LOCKS[name] = threading.Lock()


def _native(name):
    def h(p):
        kind, target = NATIVE.get(name, (None, None))
        if kind is None: _err(p, f'nxios: {name} is not configured'); return 127
        if kind == 'call':   # a test bed: a Python stand-in, target(argv, cwd) → (rc, stdout bytes, stderr bytes)
            rc, o, e = target([name, *p.argv[1:]], p.cwd)
            if o: (p.out or sys.__stdout__).write(o.decode('utf-8', 'replace'))
            if e: (p.err or sys.__stderr__).write(e.decode('utf-8', 'replace'))
            return rc
        if kind == 'exec':   # a test bed: the real executable, its output copied to this process's streams
            r = subprocess.REAL_RUN([target, *p.argv[1:]], env=p.env, cwd=p.cwd, capture_output=True)
            if r.stdout: (p.out or sys.__stdout__).write(r.stdout.decode('utf-8', 'replace'))
            if r.stderr: (p.err or sys.__stderr__).write(r.stderr.decode('utf-8', 'replace'))
            return r.returncode
        args = [os.fsencode(x) for x in [name, *p.argv[1:]]]
        argv = (ctypes.c_char_p * (len(args) + 1))(*args, None)
        with tempfile.TemporaryFile() as fo, tempfile.TemporaryFile() as fe:
            lock = _LOCKS.get(name)
            if lock: lock.acquire()
            try: rc = target(len(args), argv, fo.fileno(), fe.fileno())
            finally:
                if lock: lock.release()
            for f, s in ((fo, p.out), (fe, p.err)):
                f.seek(0); t = f.read()
                if t: (s or sys.__stdout__).write(t.decode('utf-8', 'replace'))
        return rc
    return h


def register_native(xlate_path, extract_path=None, spvc_path=None):   # the engine's committed Mac executables, by path (placeholders on the device) and by name
    tool('nx_extract', paths=[extract_path] if extract_path else [])(_native('nx_extract'))
    tool('spirv-cross', paths=[spvc_path] if spvc_path else [])(_native('spirv-cross'))
    tool('dmsh_xlate', paths=[xlate_path] if xlate_path else [])(_native('dmsh_xlate'))


def _real_run(*a, capture_output=False, **k):   # subprocess.run with the real Popen (only a test bed has real executables)
    if capture_output: k['stdout'] = k['stderr'] = subprocess.PIPE
    with proc_mod.REAL_POPEN(*a, **k) as pr:
        out, err = pr.communicate()
        return subprocess.CompletedProcess(pr.args, pr.returncode, out, err)


from . import proc as proc_mod
subprocess.REAL_RUN = _real_run
