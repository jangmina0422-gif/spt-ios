# shader_split.py on the iPad without running out of memory. Its "process pool" is threads here (nxios.pools), all in the converter's one memory, and iOS ends an app
# past its memory limit with no error at all. Taiko no Tatsujin Rhythm Festival (a cartridge with its DLC, Unity) ended the converter on a 4 GB iPad Air 4 at the end
# of the split: the split read Data/data.unity3d (a UnityFS bundle, gigabytes) whole, decoded all of it and copied every file in it, about three times the bundle.
#   · a large UnityFS bundle is mapped instead of read: read() of the whole file gives an mmap, which unityfs.bundle_files reads block by block, decoding only the
#     blocks of the serialized files (not the textures, audio and video of the .resS / .resource nodes). Mapped file pages are not the app's memory to iOS;
#   · whole files of 32 MB and more hold a share of DM_SPLIT_MEM_MB (set by nxios.ipa from the memory the iPad has left) while they are read: large files take
#     turns, small ones never wait.
# shader_split.py itself stays as it is: it is one of the files the shader chain version is made of (dmsh_chain.py FILES), which the prebuilt host kit is compiled
# with, so the change is made to the running script (nxios.proc SCRIPT_HOOKS runs install with its globals before its main block).
import mmap as _mmap, os, threading

UNITYFS = b'UnityFS\0'
MAPPED = 64 << 20   # a UnityFS bundle at least this large is mapped
BIG = 32 << 20      # a whole file at least this large holds a share of DM_SPLIT_MEM_MB


def budget():
    return int(os.environ.get('DM_SPLIT_MEM_MB') or 0) << 20


class _Share:
    """min(n, budget) of the budget while a large file is read: large files wait while others hold it, one larger than all of it until it is alone"""
    def __init__(self, cap):
        self.cap, self.used, self.cv = cap, 0, threading.Condition()

    def take(self, n):
        w = min(n, self.cap) if self.cap and n >= BIG else 0
        if w:
            with self.cv:
                self.cv.wait_for(lambda: self.used == 0 or self.used + w <= self.cap)
                self.used += w
        return w

    def give(self, w):
        if w:
            with self.cv: self.used -= w; self.cv.notify_all()


class _MappedFile:
    """a file object whose read() of the whole file, from its start, is an mmap of it (a large UnityFS bundle); anything else is the file's own"""
    def __init__(self, f, romfs_mmap): self._f, self._mmap = f, romfs_mmap
    def read(self, n=-1):
        if (n is None or n < 0) and self._f.tell() == 0:
            try: return self._mmap.mmap(self._f.fileno(), 0, access=_mmap.ACCESS_READ)
            except (OSError, ValueError): pass   # a file the system cannot map (a cloud placeholder): read whole, as before
        return self._f.read() if n is None else self._f.read(n)
    def __getattr__(self, k): return getattr(self._f, k)
    def __iter__(self): return iter(self._f)
    def __enter__(self): return self
    def __exit__(self, *a): self._f.close()


def install(g):
    """g: shader_split.py's globals, before its main block runs"""
    import romfs
    real_open, real_scan_file, getsize = g['open'], g['scan_file'], g['os'].path.getsize
    share = _Share(budget())

    def open_(file, mode='r', *a, **k):
        f = real_open(file, mode, *a, **k)
        if mode != 'rb' or not isinstance(file, (str, bytes, os.PathLike)): return f
        try:
            if getsize(file) < MAPPED: return f
            head = f.read(8); f.seek(0)
        except (OSError, ValueError): return f
        return _MappedFile(f, romfs.mmap) if head == UNITYFS else f

    def scan_file(args):
        if not share.cap or len(args) != 2: return real_scan_file(args)   # archive range jobs read parts of their archive
        try: n = getsize(args[0])
        except (OSError, ValueError): n = 0
        w = share.take(n)
        try: return real_scan_file(args)
        finally: share.give(w)

    g['open'], g['scan_file'] = open_, scan_file
    g['_nxios_splitmem'] = share
