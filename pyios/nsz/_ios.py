# spt-ios: what this copy of nsz 5.0.0 (MIT, from PyPI) needs on iOS, where a process cannot start another one.
# nsz's main() always makes a multiprocessing.Manager (a server process) for its compression pool; decompressing (-D) never uses it,
# so this Manager gives the same objects for one process: a list, a queue, a value and a lock.
import queue, threading, types


class Manager:
    def list(self): return []
    def dict(self): return {}
    def Queue(self): return queue.Queue()
    def Value(self, typecode, value): return types.SimpleNamespace(value=value)
    def Lock(self): return threading.Lock()
    def shutdown(self): pass
