# 转换时盯着内存。iOS 把内存超过上限的 App 直接杀掉，日志里一个字也不留（星之卡比 探索发现 + 星耀世界：拆着色器到 79% 时转换器没了，日志停在进度条上）。
# 还能用的内存（os_proc_available_memory：离被系统杀掉还有多少）降到 LOW 以下以后，每到一个新低（再少 STEP）就在日志里记一行，写着正在做哪一步：
# 被杀之前的最后几行就是证据。nxios.splitmem 也用 avail() 决定拆着色器时要不要让后面的文件等一等。
import sys, threading, time

LOW, STEP = 768 << 20, 128 << 20
STAGE = ''   # 正在做的步骤（nxios.ipa 的进度钩子更新）
_fn = None
_lock = threading.Lock()
_w = None


def avail():
    """这个进程离被 iOS 因为内存杀掉还有多少字节；不是 iOS、查不到时 None"""
    global _fn
    if _fn is None:
        try:
            if sys.platform != 'ios': raise OSError
            import ctypes
            f = ctypes.CDLL(None).os_proc_available_memory; f.restype, f.argtypes = ctypes.c_size_t, []
            _fn = f
        except (OSError, AttributeError): _fn = False
    return (_fn() or None) if _fn else None   # 0：这个进程没有上限（不是 App）


def _real_out():
    o = sys.stdout
    return getattr(o, '_real', o)   # nxios.proc 的按「进程」分的 stdout 底下那个：转换器自己的日志


def say(msg):
    try: o = _w.out if _w else _real_out(); o.write(msg + '\n'); o.flush()
    except (ValueError, OSError): pass


class _Watch(threading.Thread):
    def __init__(self, get, every, out):
        super().__init__(name='nxios-memwatch', daemon=True)
        self.get, self.every, self.out = get, every, out
        self.low = None; self.stop = threading.Event()

    def reset(self): self.low = None

    def run(self):
        while not self.stop.wait(self.every):
            try: a = self.get()
            except Exception: continue
            if a is None or a >= LOW: continue
            if self.low is None or a <= self.low - STEP:
                self.low = a
                say(f'nxios: 内存紧张：转换器还能用 {a >> 20} MB 就会被 iOS 关掉（正在：{STAGE or "转换"}）')


def start(get=avail, every=0.5, out=None):
    """每次转换开始时调用：第一次开一个线程盯着，以后只把「新低」清掉。不是 iOS（get() 是 None）时什么都不做，返回 None"""
    global _w
    if get() is None: return None
    with _lock:
        if _w is None or not _w.is_alive():
            _w = _Watch(get, every, out or _real_out()); _w.start()
        else: _w.reset()
        return _w


def stop():
    global _w
    with _lock:
        if _w: _w.stop.set(); _w = None
