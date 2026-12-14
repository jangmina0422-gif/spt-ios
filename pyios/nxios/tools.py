# nxios.tools: the commands the NSP script and its tools run, as handlers inside the app (nxios.proc).
#   xcrun metal / metallib: no Apple Metal compiler on an iPhone. "Compiling" keeps the MSL source: metal -c copies the .metal to the .air, metallib copies it to the .metallib,
#     so every library file holds source; the host compiles it on the device (dm/gfx/nvn/mtl_srclib.m). The record and the versions say so, so no cache mixes them with real libraries.
#   nx_extract, dmsh_xlate, spirv-cross: C entry points of the app's dylibs (configure()); on a test bed, real executables.
#   dotnet build nx_extract: nothing to build (the tool is in nxtools.dylib): a placeholder file where the script looks for the executable.
#   zstd: Python's compression.zstd. xattr -p: the attribute, by getxattr. cp [-c]: clonefile, else a copy. clang / cc / gcc: no compiler on an iPhone, an error (rc 1) the caller reports.
#   which, sysctl, xcodebuild -version: what the scripts ask. sysctl says no Apple silicon Mac: the steps that boot the game in a Mac host are skipped or refused.
import ctypes, os, re, shutil, subprocess, sys, tempfile, threading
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


@tool('make', 'xcodegen', 'sips', 'glslangValidator', 'bash')
def unavailable(p):
    _err(p, f'nxios: {os.path.basename(p.argv[0])} is not available on the iPhone ({" ".join(p.argv[1:])[:200]})'); return 127


@tool('clang', 'clang++', 'cc', 'c++', 'gcc', 'g++')
def compiler(p):   # a tool that builds a helper library at run time (lzham.py) and loads it: iOS loads no library made on the device, so the build fails as a compiler error would (rc 1), which the caller reports, not as a missing program
    if p.argv[1:2] in (['--version'], ['-v']): _say(p, 'nxios: no C compiler on the iPhone'); return 1
    _err(p, f'nxios: {os.path.basename(p.argv[0])}: no C compiler on the iPhone (iOS does not load a library built on the device)'); return 1


def _bytes_out(p, b):   # binary data on the process's standard output (a pipe's writer is text: its buffer takes bytes)
    s = p.out or sys.__stdout__
    s.flush(); s.buffer.write(b); s.buffer.flush()


@tool('zstd', 'unzstd', 'zstdcat')
def zstd(p):   # the zstd command, by Python's compression.zstd (shader_split.py nlg4_unzs: zstd -d -c -q with the frames on standard input)
    from compression import zstd as z
    name = os.path.basename(p.argv[0]); a = p.argv[1:]
    dec, to_out, out, level, files = name != 'zstd', name == 'zstdcat', None, 3, []
    i = 0
    while i < len(a):
        x = a[i]; i += 1
        if x == '--': files += a[i:]; break
        if x in ('-d', '--decompress', '--uncompress'): dec = True
        elif x in ('-z', '--compress'): dec = False
        elif x in ('-c', '--stdout'): to_out = True
        elif x == '-o': out = a[i]; i += 1
        elif x in ('-V', '--version'): _say(p, f'*** zstd command line interface (nxios, libzstd {z.zstd_version}) ***'); return 0
        elif re.fullmatch(r'-[0-9]+', x): level = int(x[1:])
        elif x == '-' or not x.startswith('-'): files.append(x)
        elif re.fullmatch(r'-[cdfkqvz]+', x):   # combined short flags (-dcq)
            dec = dec or 'd' in x and 'z' not in x; to_out = to_out or 'c' in x
        # other options (-q, -f, -k, --rm, -T#, --long...) do not change the bytes
    if not files: files = ['-']
    work = z.decompress if dec else (lambda b: z.compress(b, level))
    for f in files:
        try:
            if f == '-':
                if p.inp is None: _err(p, 'zstd: no standard input'); return 1
                data = p.inp.read()
            else:
                with open(f, 'rb') as fh: data = fh.read()
            res = work(data)
        except (OSError, z.ZstdError) as e: _err(p, f'zstd: {f}: {e}'); return 1
        if to_out or (f == '-' and out is None): _bytes_out(p, res); continue
        dst = out or (f[:-4] if dec and f.endswith('.zst') else f + '.zst' if not dec else None)
        if dst is None: _err(p, f'zstd: {f}: unknown suffix (.zst expected)'); return 1
        with open(dst, 'wb') as fh: fh.write(res)
    return 0


@tool('cp')
def cp(p):
    """cp [-c] [-p] [-f] SRC... DST (pack_dump.clone: `cp -c` for an APFS clone, else the caller copies; Kirby and the Forgotten Land clones its 5.7 GB RomFS image to set its
    60 fps scene mode in the copy). -c clones (clonefile: instant, no space on the same volume), falling back to a copy as the caller would; a folder (-R) is not needed"""
    a = p.argv[1:]; flags = set()
    while a and a[0].startswith('-') and len(a[0]) > 1 and a[0] != '--':
        flags.update(a[0][1:]); a = a[1:]
    if a[:1] == ['--']: a = a[1:]
    if flags - set('cpfXv'): _err(p, f'nxios cp: options {"".join(sorted(flags - set("cpfXv")))} are not available on the iPhone'); return 1
    if len(a) < 2: _err(p, 'usage: cp [-c] source target'); return 64
    srcs, dst = a[:-1], a[-1]
    if len(srcs) > 1 and not os.path.isdir(dst): _err(p, f'cp: {dst} is not a directory'); return 1
    rc = 0
    for src in srcs:
        to = os.path.join(dst, os.path.basename(src.rstrip('/'))) if os.path.isdir(dst) else dst
        if os.path.isdir(src): _err(p, f'cp: {src} is a directory (not copied).'); rc = 1; continue
        try:
            if 'c' in flags and _clone(src, to): continue
            shutil.copy2(src, to) if 'p' in flags or 'c' in flags else shutil.copyfile(src, to)
        except OSError as e: _err(p, f'cp: {to if os.path.exists(src) else src}: {e.strerror or e}'); rc = 1
    return rc


def _clone(src, dst):   # clonefile(2) (Darwin): True when dst is now a clone of src
    try: f = ctypes.CDLL(None, use_errno=True).clonefile
    except (OSError, AttributeError): return False   # not Darwin (a test bed)
    f.restype, f.argtypes = ctypes.c_int, (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32)
    if os.path.lexists(dst) and not os.path.isdir(dst): os.unlink(dst)   # cp replaces the target; clonefile will not
    return f(os.fsencode(src), os.fsencode(dst), 0) == 0


@tool('xattr')
def xattr(p):   # xattr -p NAME FILE (romfs_image.py guest: a case-collision name's guest name); other uses are not needed on the iPhone
    a = [x for x in p.argv[1:] if x not in ('-s',)]
    if len(a) == 3 and a[0] == '-p':
        try: v = _getxattr(a[2], a[1])
        except OSError as e: _err(p, f'xattr: {a[2]}: {e.strerror or e}'); return 1
        _say(p, v.decode('utf-8', 'replace')); return 0
    if a[:1] in (['-c'], ['-cr'], ['-rc']): return 0   # clearing Finder data before codesign: nothing to clear on the iPhone
    _err(p, f'nxios xattr: {p.argv[1:]} is not available on the iPhone'); return 1


def _getxattr(path, name):
    if hasattr(os, 'getxattr'): return os.getxattr(path, name)   # Linux (a test bed)
    libc = ctypes.CDLL(None, use_errno=True)
    f = libc.getxattr; f.restype = ctypes.c_ssize_t
    f.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int)   # Darwin: path, name, value, size, position, options
    pb, nb = os.fsencode(path), name.encode()
    n = f(pb, nb, None, 0, 0, 0)
    if n < 0: e = ctypes.get_errno(); raise OSError(e, os.strerror(e))
    buf = ctypes.create_string_buffer(n)
    n = f(pb, nb, buf, n, 0, 0)
    if n < 0: e = ctypes.get_errno(); raise OSError(e, os.strerror(e))
    return buf.raw[:n]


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
