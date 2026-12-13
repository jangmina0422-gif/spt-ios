# nxios.proc: an iPhone app cannot start processes (no fork / posix_spawn in the sandbox). This replaces subprocess.Popen with "processes" that run inside this one:
#   · a Python script (python3 x.py ..., -c, -m) runs in a thread, with its own sys.argv, os.environ and stdout / stderr (proxies that look up the running process);
#   · any other command goes to a handler registered with tool() (the native tools are C entry points of the app's dylibs, see tools.py);
#   · threads inherit the process of the thread that created them, so a script's worker threads write to its pipes and read its environment.
# What a real process has and this does not: its own sys.modules (a module imported by two scripts is one object), its own working directory (os.chdir is global: scripts here use
# absolute paths), os._exit (would end the app), and kill (a thread cannot be stopped: terminate / kill only mark the process).
# exec (os.execv / os.execve) is emulated: the emulated process goes on as the new program, with its pid and group (patch_nso.py runs itself again with DM_PATCH_FRONT).
# os.getpid gives an emulated process its own number, so the scripts' temporary file names (path + pid) differ between processes that run at the same time.
# Process groups: an emulated process is in its creator's group, or leads its own with start_new_session (proc_group.py: patch_nso.py's rewrites); os.killpg / os.kill /
# os.getpgid answer for the emulated ones from LIVE. Their numbers start above iOS's largest pid (99999), so they never name a real process: with numbers from 20000,
# proc_group asked the system about group 20029, found another app's (EPERM: "still there") and failed the rewrite as if patch_nso.py had left a process running.
import builtins, collections.abc, errno, io, itertools, os, re, runpy, shlex, signal, subprocess, sys, threading, time, traceback

_tls = threading.local()
BASE = 900000   # above every real pid (iOS: at most 99999)
_ids = itertools.count(BASE)
LIVE = {}   # pid → Proc of the emulated processes still running
_live_lock = threading.Lock()
REAL_POPEN = subprocess.Popen
PY_NAME = re.compile(r'python(3(\.\d+)?t?)?(\.exe)?$')


class Proc:
    def __init__(self, argv, env, cwd, out, err):
        self.pid, self.argv, self.env, self.cwd, self.out, self.err = next(_ids), list(argv), dict(env), cwd, out, err
        self.killed = False
        self.pgid = None   # its process group (Popen sets it); None: the app's own
        self.inp = None   # standard input (binary) when the caller gave one (Popen stdin)
        self.atexit = []   # (function, args, kwargs) registered while this process ran (atexit.register)


ROOT = Proc([sys.executable], dict(os.environ), os.getcwd(), None, None)   # out / err None: the real streams


def current(): return getattr(_tls, 'proc', ROOT)


# ---- threads inherit their creator's process ----
_t_init, _t_inner = threading.Thread.__init__, threading.Thread._bootstrap_inner
def _init(self, *a, **k): _t_init(self, *a, **k); self._nx_proc = current()
def _inner(self): _tls.proc = getattr(self, '_nx_proc', ROOT); _t_inner(self)


# ---- sys.stdout / sys.stderr, sys.argv, os.environ: per process ----
class _Stream(io.TextIOBase):
    def __init__(self, which, real): self._which, self._real = which, real
    def _t(self):
        p = current(); s = p.out if self._which == 'out' else p.err
        return self._real if s is None else s
    def write(self, s): return self._t().write(s)
    def writelines(self, ls): return self._t().writelines(ls)
    def flush(self):
        try: self._t().flush()
        except (ValueError, OSError): pass
    def fileno(self): return self._t().fileno()
    def isatty(self):
        try: return self._t().isatty()
        except (ValueError, OSError): return False
    def writable(self): return True
    @property
    def encoding(self): return getattr(self._t(), 'encoding', 'utf-8')
    @property
    def errors(self): return getattr(self._t(), 'errors', 'strict')
    @property
    def buffer(self): return self._t().buffer
    def __getattr__(self, n): return getattr(self._t(), n)


class _Argv(collections.abc.MutableSequence):   # not a list subclass: C code reads a list subclass's own storage, which would be the wrong process's
    def _l(self): return current().argv
    def __getitem__(self, i): return self._l()[i]
    def __setitem__(self, i, v): self._l()[i] = v
    def __delitem__(self, i): del self._l()[i]
    def __len__(self): return len(self._l())
    def insert(self, i, v): self._l().insert(i, v)
    def __iter__(self): return iter(list(self._l()))
    def __repr__(self): return repr(self._l())
    def __eq__(self, o): return list(self._l()) == list(o)
    def __add__(self, o): return list(self._l()) + list(o)
    def __radd__(self, o): return list(o) + list(self._l())   # [sys.executable] + sys.argv (patch_nso.py's exec): list.__add__ takes only lists
    def __mul__(self, n): return list(self._l()) * n
    __rmul__ = __mul__
    def copy(self): return list(self._l())


class _Environ(collections.abc.MutableMapping):
    def _d(self): return current().env
    def __getitem__(self, k): return self._d()[k]
    def __setitem__(self, k, v):
        if not isinstance(k, str) or not isinstance(v, str): raise TypeError(f'str expected, not {type(k).__name__} / {type(v).__name__}')
        self._d()[k] = v
    def __delitem__(self, k): del self._d()[k]
    def __iter__(self): return iter(list(self._d()))
    def __len__(self): return len(self._d())
    def __repr__(self): return f'environ({self._d()!r})'
    def copy(self): return dict(self._d())
    def __or__(self, o): return dict(self._d()) | dict(o)


# ---- tools: argv[0] → handler(proc) → exit code ----
TOOLS = {}            # name (basename without .exe) → handler
TOOL_PATHS = {}       # full path → handler (a tool known by where it lives, e.g. the translator under dmsh_xlate_bin)
BIN_DIR = None        # a folder of placeholder files, one per tool: shutil.which finds them, and code that hashes a tool's file has one to read


def tool(*names, paths=()):
    def reg(f):
        for n in names: TOOLS[n] = f
        for p in paths: TOOL_PATHS[os.path.normpath(p)] = f
        return f
    return reg


def handler_for(argv0):
    a = str(argv0)
    if a == sys.executable or PY_NAME.match(os.path.basename(a)): return run_python
    h = TOOL_PATHS.get(os.path.normpath(a))
    if h: return h
    n = os.path.basename(a)
    if n.endswith('.exe'): n = n[:-4]
    return TOOLS.get(n)


SCRIPT_HOOKS = {}     # a script's file name → hook(its globals), run just before its "if __name__ == '__main__':" block (nxios.splitmem for shader_split.py)


def _hooked(src, script):
    """the script's code with a call of its hook before its last top-level "if __name__ == '__main__':" block, at that block's line (other lines keep their numbers);
    None when it has no such block"""
    import ast
    tree = ast.parse(src, script)
    at = [i for i, n in enumerate(tree.body) if isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and isinstance(n.test.left, ast.Name) and n.test.left.id == '__name__'
          and len(n.test.comparators) == 1 and isinstance(n.test.comparators[0], ast.Constant) and n.test.comparators[0].value == '__main__']
    if not at: return None
    call = ast.parse('__nxios_hook__(globals())').body[0]
    for n in ast.walk(call): n.lineno = n.end_lineno = tree.body[at[-1]].lineno; n.col_offset, n.end_col_offset = 0, 0
    tree.body.insert(at[-1], call)
    return compile(tree, script, 'exec')


def run_python(proc):
    """python3 [options] script.py args | -c code args | -m module args, in this thread"""
    a, i = proc.argv[1:], 0
    while i < len(a) and a[i].startswith('-') and a[i] not in ('-', '-c', '-m'):
        i += 2 if a[i] in ('-X', '-W') else 1
    if i >= len(a): print('nxios: an interactive interpreter is not available', file=sys.stderr); return 2
    if a[i] == '-c':
        proc.argv = ['-c'] + a[i + 2:]
        exec(compile(a[i + 1], '<string>', 'exec'), {'__name__': '__main__', '__builtins__': builtins})
    elif a[i] == '-m':
        proc.argv = [a[i + 1]] + a[i + 2:]
        runpy.run_module(a[i + 1], run_name='__main__', alter_sys=False)
    else:
        script = os.path.abspath(os.path.join(proc.cwd, a[i]))
        proc.argv = [script] + a[i + 1:]
        d = os.path.dirname(script)
        if d not in sys.path: sys.path.insert(0, d)   # never taken out again: another script may be running from it
        with open(script, 'rb') as f: src = f.read()
        g = {'__name__': '__main__', '__file__': script, '__cached__': None, '__package__': None, '__spec__': None, '__builtins__': builtins}
        code, hook = None, SCRIPT_HOOKS.get(os.path.basename(script))
        if hook:
            code = _hooked(src, script); g['__nxios_hook__'] = hook
            if code is None: print(f'nxios: {os.path.basename(script)} has no main block for its hook: run as it is', file=sys.stderr, flush=True)
        exec(code or compile(src, script, 'exec'), g)
    return 0


class _Exec(BaseException):
    """os.execv / os.execve (and the os.exec* functions built on them) in an emulated process: the process goes on as the new program, with the same pid and group.
    patch_nso.py runs itself again this way when a big code module's patch area does not fit (DM_PATCH_FRONT); in the app the real call would fail (no exec on iOS),
    or replace the converter itself. A BaseException, like SystemExit, so a script's "except Exception" lets it through to Popen._main"""
    def __init__(self, path, argv, env): self.path, self.argv, self.env = path, argv, env


def _execve(path, args, env):
    if current() is ROOT: return _real_execve(path, args, env)
    raise _Exec(os.fsdecode(path), [os.fsdecode(a) for a in args], {os.fsdecode(k): os.fsdecode(v) for k, v in dict(env).items()})


def _execv(path, args):
    if current() is ROOT: return _real_execv(path, args)
    raise _Exec(os.fsdecode(path), [os.fsdecode(a) for a in args], dict(current().env))


def _getpid():   # an emulated process's own number (os.kill / os.killpg know it); the app's for the app's own threads. Scripts name temporary files with it:
    p = current()   # with the app's pid for all, two of them writing the same file at once would take the same temporary name
    return _real_getpid() if p is ROOT else p.pid


_real_execve, _real_execv, _real_getpid = os.execve, os.execv, os.getpid


def _exit_code(e):
    c = e.code
    if c is None: return 0
    if isinstance(c, int): return c
    print(c, file=sys.stderr); return 1


def _text_writer(fd, close=True):
    return os.fdopen(fd, 'w', encoding='utf-8', errors='replace', buffering=1, closefd=close)


class Popen:
    """subprocess.Popen for the emulated processes (subprocess.run / check_output / call use it too)"""
    def __init__(self, args, bufsize=-1, executable=None, stdin=None, stdout=None, stderr=None, preexec_fn=None, close_fds=True, shell=False, cwd=None, env=None,
                 universal_newlines=None, startupinfo=None, creationflags=0, restore_signals=True, start_new_session=False, pass_fds=(), *, encoding=None, errors=None,
                 text=None, **kw):
        if isinstance(args, (str, bytes, os.PathLike)): args = shlex.split(os.fsdecode(args)) if shell or isinstance(args, str) else [args]
        self.args = args
        argv = [os.fsdecode(x) for x in args]
        if executable: argv[0] = os.fsdecode(executable)
        h = handler_for(argv[0])
        if h is None: raise FileNotFoundError(errno.ENOENT, f'No such file or directory (nxios: no handler for {argv[0]})', argv[0])
        self.text_mode = bool(text or universal_newlines or encoding or errors)
        self._enc, self._err = encoding or 'utf-8', errors or 'strict'
        parent = current()
        self.stdin = self.stdout = self.stderr = None
        self._mine = []
        out = self._sink(stdout, parent.out, 'stdout')
        err = out if stderr == subprocess.STDOUT else self._sink(stderr, parent.err, 'stderr')
        inp = None   # the process's standard input, binary, for a handler that reads it (proc.inp): a pipe the caller writes, or the caller's file
        if stdin == subprocess.PIPE:
            r, w = os.pipe(); inp = os.fdopen(r, 'rb')
            self.stdin = os.fdopen(w, 'w' if self.text_mode else 'wb', **({'encoding': self._enc, 'errors': self._err} if self.text_mode else {}))
        elif stdin is not None and stdin != subprocess.DEVNULL:
            inp = os.fdopen(os.dup(stdin if isinstance(stdin, int) else stdin.fileno()), 'rb')
        self.proc = Proc(argv, env if env is not None else parent.env, os.fspath(cwd) if cwd else parent.cwd, out, err)
        self.proc.inp = inp
        self.proc.pgid = self.proc.pid if start_new_session else parent.pgid   # its own group, or its creator's (None: the app's)
        if inp is not None: self._mine.append(inp)
        self.pid, self.returncode = self.proc.pid, None
        self._t = threading.Thread(target=self._main, args=(h,), name=f'nxproc-{self.pid}-{os.path.basename(argv[0])}', daemon=True)
        self._t._nx_proc = self.proc
        with _live_lock: LIVE[self.proc.pid] = self.proc
        try: self._t.start()
        except BaseException:
            with _live_lock: LIVE.pop(self.proc.pid, None)
            raise

    def _sink(self, spec, inherit, attr):
        if spec is None: return inherit
        if spec == subprocess.PIPE:
            r, w = os.pipe()
            setattr(self, attr, os.fdopen(r, 'r' if self.text_mode else 'rb', **({'encoding': self._enc, 'errors': self._err} if self.text_mode else {})))
            s = _text_writer(w); self._mine.append(s); return s
        if spec == subprocess.DEVNULL:
            s = open(os.devnull, 'w'); self._mine.append(s); return s
        fd = spec if isinstance(spec, int) else spec.fileno()
        try: spec.flush()
        except AttributeError: pass
        s = _text_writer(os.dup(fd)); self._mine.append(s); return s

    def _main(self, h):
        _tls.proc = self.proc
        while True:
            try: rc = h(self.proc)
            except _Exec as x:   # the same process, now the new program (atexit handlers do not run on exec)
                for st in (self.proc.out, self.proc.err):
                    try: st is not None and st.flush()
                    except Exception: pass
                self.proc.argv, self.proc.env, self.proc.atexit = x.argv, x.env, []
                h = handler_for(x.path)
                if h is not None: continue
                print(f'nxios: exec {x.path}: no handler for it', file=self.proc.err if self.proc.err is not None else sys.__stderr__); rc = 127
            except SystemExit as e: rc = _exit_code(e)
            except BaseException:
                try: traceback.print_exc(file=self.proc.err if self.proc.err is not None else sys.__stderr__)
                except Exception: pass
                rc = 1
            break
        for fn, a, k in reversed(self.proc.atexit):   # what the script registered with atexit: a real process runs it as it exits
            try: fn(*a, **k)
            except BaseException:
                try: traceback.print_exc(file=self.proc.err if self.proc.err is not None else sys.__stderr__)
                except Exception: pass
        for s in self._mine:
            try: s.flush(); s.close()
            except Exception: pass
        with _live_lock: LIVE.pop(self.proc.pid, None)   # out of its group before poll() sees it end (the thread is still alive until this returns)
        self.returncode = 0 if rc is None else int(rc)

    def poll(self): return None if self._t.is_alive() else self.returncode

    def wait(self, timeout=None):
        self._t.join(timeout)
        if self._t.is_alive(): raise subprocess.TimeoutExpired(self.args, timeout)
        return self.returncode

    def communicate(self, input=None, timeout=None):
        res = {}
        def rd(name, f): res[name] = f.read()
        ts = [threading.Thread(target=rd, args=(n, f)) for n, f in (('out', self.stdout), ('err', self.stderr)) if f is not None]
        for t in ts: t.start()   # the output is read while the input goes in: a program that answers before it has read all its input would otherwise fill both pipes and wait forever
        if self.stdin is not None:   # what the caller gives goes in, then the end of the input
            try:
                if input is not None: self.stdin.write(input)
                self.stdin.close()
            except (BrokenPipeError, ValueError): pass
        t0 = time.monotonic()
        for t in ts: t.join(None if timeout is None else max(0, timeout - (time.monotonic() - t0)))
        self.wait(None if timeout is None else max(0, timeout - (time.monotonic() - t0)))
        for f in (self.stdout, self.stderr):
            if f is not None: f.close()
        return res.get('out'), res.get('err')

    def send_signal(self, sig): self.proc.killed = True
    def terminate(self): self.proc.killed = True
    def kill(self): self.proc.killed = True
    def __enter__(self): return self
    def __exit__(self, *a):
        for f in (self.stdout, self.stderr, self.stdin):
            if f is not None:
                try: f.close()
                except Exception: pass
        self.wait()
    def __del__(self): pass


def emulated(pid): return isinstance(pid, int) and pid >= BASE


def _ends(sig): return sig not in (0, signal.SIGSTOP, signal.SIGCONT, signal.SIGTSTP)   # pause / resume (proc_group) and the existence check change nothing


def _no_such():
    return ProcessLookupError(errno.ESRCH, os.strerror(errno.ESRCH))


def _killpg(pgid, sig):
    if not emulated(pgid): return _real_killpg(pgid, sig)
    with _live_lock: ms = [p for p in LIVE.values() if p.pgid == pgid]
    if not ms: raise _no_such()
    if _ends(sig):
        for p in ms: p.killed = True   # a thread cannot be stopped: marked, as terminate / kill do


def _kill(pid, sig):
    if not emulated(pid): return _real_kill(pid, sig)
    with _live_lock: p = LIVE.get(pid)
    if p is None: raise _no_such()
    if _ends(sig): p.killed = True


def _getpgid(pid):
    if not emulated(pid):
        if pid == 0 and current().pgid is not None: return current().pgid
        return _real_getpgid(pid)
    with _live_lock: p = LIVE.get(pid)
    if p is None: raise _no_such()
    return p.pgid if p.pgid is not None else _real_getpgid(0)


_real_killpg, _real_kill, _real_getpgid = os.killpg, os.kill, os.getpgid


def _which(cmd, mode=os.F_OK | os.X_OK, path=None):
    n = os.path.basename(str(cmd))
    if BIN_DIR and (n in TOOLS or PY_NAME.match(n)):
        p = os.path.join(BIN_DIR, n)
        if os.path.exists(p): return p
    return _real_which(cmd, mode, path)


_real_which = None
installed = False


def install(bin_dir=None):
    """Put the emulation in place (once): subprocess, sys.stdout / stderr / argv, os.environ, shutil.which, thread inheritance, process pools → thread pools, Capstone handles per thread"""
    global installed, BIN_DIR, _real_which
    if installed: return
    installed = True
    BIN_DIR = bin_dir
    if bin_dir:
        os.makedirs(bin_dir, exist_ok=True)
    import shutil
    _real_which = shutil.which; shutil.which = _which
    threading.Thread.__init__, threading.Thread._bootstrap_inner = _init, _inner
    ROOT.env = dict(os.environ); ROOT.argv = list(sys.argv)
    sys.stdout, sys.stderr = _Stream('out', sys.stdout), _Stream('err', sys.stderr)
    sys.argv = _Argv()
    # A script that assigns sys.argv (own_compilers.py: sys.argv = [dmsh_build.py, ...] before running it in its own process) would put a plain list there for every
    # process, and the next script would read the wrong arguments (c1_guard.py got dmsh_build's): assignments go to the running process; reads get the proxy.
    # C code reads the module dict, which keeps the proxy.
    class _Sys(type(sys)):
        @property
        def argv(self): return self.__dict__['argv']
        @argv.setter
        def argv(self, v): current().argv = list(v)
    sys.__class__ = _Sys
    os.environ = _Environ()
    subprocess.Popen = Popen
    os.killpg, os.kill, os.getpgid = _killpg, _kill, _getpgid   # the emulated processes' groups (header)
    os.execve, os.execv, os.getpid = _execve, _execv, _getpid   # exec: the same process goes on as the new program; getpid: the process's own number
    # atexit: a script's handlers run when its process (thread) ends; the app's own stay with Python's atexit
    import atexit
    _reg, _unreg = atexit.register, atexit.unregister
    def register(fn, *a, **k):
        p = current()
        if p is ROOT: return _reg(fn, *a, **k)
        p.atexit.append((fn, a, k)); return fn
    def unregister(fn):
        p = current(); p.atexit[:] = [x for x in p.atexit if x[0] is not fn]; _unreg(fn)
    atexit.register, atexit.unregister = register, unregister
    # signal: only the main thread may set a handler, and a script's process is a thread. Its handlers (SIGTERM / SIGINT → exit) would only matter for kill, which a thread
    # cannot get anyway (see the header): off the main thread the call is recorded nowhere and returns the default
    import signal
    _signal = signal.signal
    def sig(signum, handler):
        if threading.current_thread() is threading.main_thread(): return _signal(signum, handler)
        return signal.SIG_DFL
    signal.signal = sig
    from . import pools; pools.install()
    from . import cs_threads; cs_threads.install()   # the pools' threads share the engine's Capstone objects: one handle per thread, as each forked worker has its own


def placeholders():
    """One small file per registered tool in BIN_DIR (call after the tools are registered)"""
    if not BIN_DIR: return
    for n in list(TOOLS) + ['python3']:
        p = os.path.join(BIN_DIR, n)
        if not os.path.exists(p):
            with open(p, 'w') as f: f.write(f'#!/bin/sh\n# nxios: {n} runs inside the app (nxios.tools)\n')
            try: os.chmod(p, 0o755)
            except OSError: pass
