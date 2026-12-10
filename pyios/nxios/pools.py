# Process pools → thread pools. iOS has no processes, and this Python has no _multiprocessing (so not even multiprocessing.pool.ThreadPool, which imports it).
# Initializers set module globals: in threads they set them once for all workers, with the same values.
import concurrent.futures as cf, os, threading


class ProcessPoolExecutor(cf.ThreadPoolExecutor):
    def __init__(self, max_workers=None, mp_context=None, initializer=None, initargs=(), *, max_tasks_per_child=None):
        super().__init__(max_workers or os.cpu_count() or 4, initializer=initializer, initargs=initargs)


class _Result:
    def __init__(self, fut): self._f = fut
    def get(self, timeout=None): return self._f.result(timeout)
    def wait(self, timeout=None): cf.wait([self._f], timeout)
    def ready(self): return self._f.done()
    def successful(self): return self._f.done() and self._f.exception() is None


class Pool:
    """multiprocessing.Pool on threads: map / imap / imap_unordered / starmap / apply / apply_async / close / join / terminate"""
    def __init__(self, processes=None, initializer=None, initargs=(), maxtasksperchild=None, context=None):
        self._ex = cf.ThreadPoolExecutor(processes or os.cpu_count() or 4, initializer=initializer, initargs=initargs)
    def map(self, f, it, chunksize=None): return list(self._ex.map(f, it))
    def starmap(self, f, it, chunksize=None): return list(self._ex.map(lambda a: f(*a), it))
    def imap(self, f, it, chunksize=1): return self._ex.map(f, it)
    def imap_unordered(self, f, it, chunksize=1):
        for fut in cf.as_completed([self._ex.submit(f, x) for x in it]): yield fut.result()
    def apply(self, f, args=(), kwds={}): return self._ex.submit(f, *args, **kwds).result()
    def apply_async(self, f, args=(), kwds={}, callback=None, error_callback=None):
        fut = self._ex.submit(f, *args, **kwds)
        if callback or error_callback:
            def done(x):
                e = x.exception()
                if e is None and callback: callback(x.result())
                elif e is not None and error_callback: error_callback(e)
            fut.add_done_callback(done)
        return _Result(fut)
    def map_async(self, f, it, chunksize=None, callback=None, error_callback=None):
        return self.apply_async(lambda: list(map(f, it)), callback=callback, error_callback=error_callback)
    def close(self): pass
    def join(self): self._ex.shutdown(wait=True)
    def terminate(self): self._ex.shutdown(wait=False, cancel_futures=True)
    def __enter__(self): return self
    def __exit__(self, *a): self.terminate()


def install():
    cf.ProcessPoolExecutor = ProcessPoolExecutor
    import concurrent.futures.process as cfp; cfp.ProcessPoolExecutor = ProcessPoolExecutor
    import multiprocessing as mp
    mp.Pool = Pool
    # multiprocessing.get_context('fork').Pool(...) (patch_nso.py in_parallel) and every other context's Pool: the same thread pool
    import multiprocessing.context as mpc
    mpc.BaseContext.Pool = lambda self, processes=None, initializer=None, initargs=(), maxtasksperchild=None: Pool(processes, initializer, initargs, maxtasksperchild)
    mp.cpu_count = lambda: os.cpu_count() or 4
