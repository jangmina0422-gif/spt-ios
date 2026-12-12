# nxios.cs_threads: one Capstone handle per thread.
# A Capstone handle is not thread-safe: its decoder keeps state in the handle while it fills an instruction's details, and ctypes lets go of the GIL
# during cs_disasm. On a Mac the rewriter's workers are forked processes (patch_nso.py in_parallel), each with its own copy of the module's Cs; on the
# iPhone they are threads (nxios.pools) sharing one. Two threads decoding at once then get instructions with missing or extra operands:
# 'cmp w8, #1' with one operand, which raised IndexError in spin_lock (Taiko no Tatsujin: Rhythmic Adventure Pack, subsdk0). Worse, a decode that is
# merely wrong could rewrite the code wrongly without any error. So capstone.Cs becomes a Cs whose handle is per thread: a thread's first use opens
# its own handle with the object's options (mode, detail, syntax, unsigned immediates, skipdata), and it is closed when the thread or the Cs ends.
import ctypes, threading


class _Handle:   # a thread's handle: closed when the thread's local storage or the Cs goes away
    __slots__ = ('h', 'close', 'gen')
    def __init__(self, h, close, gen=0): self.h, self.close, self.gen = h, close, gen
    def __del__(self):
        try:
            if self.h is not None and self.h.value: self.close(ctypes.byref(self.h))
        except Exception: pass


def make(capstone):
    Base, lib = capstone.Cs, capstone._cs
    if getattr(Base, '_nxios_per_thread', False): return Base

    class Cs(Base):
        _nxios_per_thread = True

        def __init__(self, arch, mode):
            self.__dict__['_nx_local'] = threading.local()
            self.__dict__['_nx_mnem'] = []   # mnemonic_setup calls, replayed on a new handle
            super().__init__(arch, mode)

        @property
        def csh(self):
            loc = self.__dict__.get('_nx_local')
            if loc is None: return None
            hold = getattr(loc, 'hold', None)
            if hold is not None and hold.gen != self.__dict__.get('_nx_gen', 0): hold = None   # options changed since this thread's handle was opened
            if hold is None:
                if '_detail' not in self.__dict__: return None   # still in Base.__init__ on another thread: not possible, but no new handle then
                hold = self._nx_open()
            return hold.h

        @csh.setter
        def csh(self, v):   # Base.__init__: c_size_t() before cs_open fills it, None when it fails
            loc = self.__dict__.get('_nx_local')
            if loc is not None: loc.hold = None if v is None else _Handle(v, lib.cs_close, self.__dict__.get('_nx_gen', 0))

        def _nx_open(self):
            h = ctypes.c_size_t()
            st = lib.cs_open(self.arch, self._mode, ctypes.byref(h))
            if st != capstone.CS_ERR_OK: raise capstone.CsError(st)
            hold = _Handle(h, lib.cs_close, self.__dict__.get('_nx_gen', 0))
            opts = []
            if self._syntax is not None: opts.append((capstone.CS_OPT_SYNTAX, self._syntax))
            if self._detail: opts.append((capstone.CS_OPT_DETAIL, capstone.CS_OPT_ON))
            if self._imm_unsigned: opts.append((capstone.CS_OPT_UNSIGNED, capstone.CS_OPT_ON))
            if self._skipdata:
                opts.append((capstone.CS_OPT_SKIPDATA_SETUP, ctypes.cast(ctypes.byref(self._skipdata_opt), ctypes.c_void_p)))
                opts.append((capstone.CS_OPT_SKIPDATA, capstone.CS_OPT_ON))
            opts += [(capstone.CS_OPT_MNEMONIC, m) for m in self._nx_mnem]
            for o, v in opts:
                st = lib.cs_option(h, o, v)
                if st != capstone.CS_ERR_OK: raise capstone.CsError(st)
            self._nx_local.hold = hold
            return hold

        _OPTS = frozenset(('_detail', '_syntax', '_imm_unsigned', '_skipdata', '_mode', '_skipdata_mnem'))

        def __setattr__(self, k, v):   # an option set in one thread (Base sets it on that thread's handle first): the other threads' handles reopen with it
            loc = self.__dict__.get('_nx_local')
            if k in self._OPTS and loc is not None and '_detail' in self.__dict__ and self.__dict__.get(k) != v:
                object.__setattr__(self, k, v)
                g = self.__dict__.get('_nx_gen', 0) + 1; self.__dict__['_nx_gen'] = g
                hold = getattr(loc, 'hold', None)
                if hold is not None: hold.gen = g   # this thread's handle already has it
                return
            object.__setattr__(self, k, v)

        def mnemonic_setup(self, id, mnem):
            Base.mnemonic_setup(self, id, mnem)
            opt = capstone._cs_opt_mnem(); opt.id = id; opt.mnemonic = mnem.encode() if mnem is not None else None
            self._nx_mnem.append(ctypes.cast(ctypes.byref(opt), ctypes.c_void_p)); self.__dict__.setdefault('_nx_keep', []).append(opt)
            self.__dict__['_nx_gen'] = self.__dict__.get('_nx_gen', 0) + 1; self._nx_local.hold.gen = self.__dict__['_nx_gen']

        def __del__(self): pass   # each thread's handle closes itself (_Handle) when the Cs and its thread-local storage go

    Cs.__name__ = Cs.__qualname__ = 'Cs'
    return Cs


def install():
    """capstone.Cs → the per-thread Cs, before the engine imports capstone's names (from capstone import *). False without Capstone (a test bed)"""
    try: import capstone
    except ImportError: return False
    capstone.Cs = make(capstone)
    return True
