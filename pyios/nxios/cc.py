# nxcc.dylib（clang + ld64.lld，LLVM 21.1.8）的调用：cc(argv) / ld(argv) → (退出码, 输出文字)
#   - LLVM 的命令行选项是全局的，同一时间只能跑一个：所有调用在一个专用线程上排队执行
#   - 这个线程的栈给 16 MB（clang 解析深层嵌套的代码要大栈；Python 线程默认的栈在 iOS 上只有 512 KB）
#   - nxcc 把输出写到进程的 1 号和 2 号文件描述符：调用期间临时指到一个文件，结束后取回
import ctypes, os, queue, tempfile, threading

STACK = 16 << 20


class Nxcc:
    def __init__(self, path):
        self.lib = ctypes.CDLL(path)
        for n in ('nxcc_clang', 'nxcc_ld64'):
            f = getattr(self.lib, n); f.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_char_p)]; f.restype = ctypes.c_int
        self.lib.nxcc_version.restype = ctypes.c_char_p
        self.version = self.lib.nxcc_version().decode()
        self.q = queue.Queue()
        old = threading.stack_size(STACK)
        try: threading.Thread(target=self._worker, name='nxcc', daemon=True).start()
        finally: threading.stack_size(old)

    def _worker(self):
        while True:
            fn, argv, box, done = self.q.get()
            try: box.append(self._call(fn, argv))
            except BaseException as e: box.append((-1, f'nxcc: {e!r}'))
            done.set()

    @staticmethod
    def _call(fn, argv):
        with tempfile.TemporaryFile() as tmp:
            o1, o2 = os.dup(1), os.dup(2)
            try:
                os.dup2(tmp.fileno(), 1); os.dup2(tmp.fileno(), 2)
                arr = (ctypes.c_char_p * (len(argv) + 1))(*[a.encode() for a in argv], None)
                rc = fn(len(argv), arr)
            finally:
                os.dup2(o1, 1); os.dup2(o2, 2); os.close(o1); os.close(o2)
            tmp.seek(0)
            return rc, tmp.read().decode('utf-8', 'replace')

    def _run(self, fn, argv):
        box, done = [], threading.Event()
        self.q.put((fn, list(argv), box, done)); done.wait()
        return box[0]

    def cc(self, argv): return self._run(self.lib.nxcc_clang, argv)
    def ld(self, argv): return self._run(self.lib.nxcc_ld64, argv)
