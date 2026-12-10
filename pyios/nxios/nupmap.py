# 边读边转 .nup（Switch 2）：pack_nup 用 mmap 把整个 NUP 映射进内存，可云盘的空壳文件不能 mmap（nxvfs 只接管 read / pread）。
# mmap 失败时换成 FileMap：按需 pread（nxvfs 再去云盘读），pack_nup 用到的 len、切片、struct.unpack_from、memoryview 都照常能用。
import mmap as _mmap, os, struct

_real_memoryview = memoryview
SHELLS = set()   # (st_dev, st_ino) of the cloud shells (pan.stream): read on demand, never mapped


class FileMap:
    def __init__(self, fd):
        self.fd = os.dup(fd); self.size = os.fstat(self.fd).st_size

    def __len__(self): return self.size

    def read(self, off, n):
        off = max(0, min(off, self.size)); n = max(0, min(n, self.size - off))
        out = bytearray()
        while len(out) < n:
            b = os.pread(self.fd, min(n - len(out), 16 << 20), off + len(out))
            if not b: raise OSError(f'NUP: 读到 {off + len(out):,} 字节处就没有数据了')
            out += b
        return bytes(out)

    def __getitem__(self, k):
        if isinstance(k, slice):
            a, b, st = k.indices(self.size)
            if st != 1: return self.read(a, max(0, b - a))[::st]
            return self.read(a, max(0, b - a))
        if k < 0: k += self.size
        if not 0 <= k < self.size: raise IndexError(k)
        return self.read(k, 1)[0]

    @property
    def closed(self): return self.fd < 0

    def close(self):
        if self.fd >= 0: os.close(self.fd); self.fd = -1

    def __enter__(self): return self
    def __exit__(self, *a): self.close()


class _View:   # memoryview(FileMap)：切片时才读
    def __init__(self, fm): self.fm = fm
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def __len__(self): return len(self.fm)
    def __getitem__(self, k):
        r = self.fm[k]
        return _real_memoryview(r) if isinstance(r, bytes) else r
    def release(self): pass


def memoryview(o):
    return _View(o) if isinstance(o, FileMap) else _real_memoryview(o)


class Struct:
    def __init__(self, s): self.s = s
    def unpack_from(self, buf, offset=0):
        if isinstance(buf, FileMap): return self.s.unpack(buf.read(offset, self.s.size))
        return self.s.unpack_from(buf, offset)
    def __getattr__(self, n): return getattr(self.s, n)


class _MmapModule:
    ACCESS_READ = _mmap.ACCESS_READ
    error = _mmap.error
    def __getattr__(self, n): return getattr(_mmap, n)
    @staticmethod
    def mmap(fd, length, *a, **k):
        st = os.fstat(fd)
        if length == 0 and (st.st_dev, st.st_ino) in SHELLS: return FileMap(fd)
        try: return _mmap.mmap(fd, length, *a, **k)
        except (OSError, ValueError):
            if length != 0 or os.fstat(fd).st_size == 0: raise
            return FileMap(fd)


def install(pack_nup):
    if getattr(pack_nup, '_nxios_nupmap', False): return
    pack_nup._nxios_nupmap = True
    pack_nup.mmap = _MmapModule()
    pack_nup.memoryview = memoryview
    for n, v in list(vars(pack_nup).items()):
        if isinstance(v, struct.Struct): setattr(pack_nup, n, Struct(v))
