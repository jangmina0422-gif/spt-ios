# spt-ios: a stand-in for enlighten (terminal progress bars; it needs curses, which iOS Python does not have). nsz draws its bars with it;
# here they only count, and every other call does nothing. The conversion's own progress comes from the engine's log.


class Counter:
    def __init__(self, *args, **kwargs):
        self.count = kwargs.get('count', 0); self.total = kwargs.get('total', 0); self.desc = kwargs.get('desc', '')

    def update(self, incr=1, *args, **kwargs): self.count += incr

    def __getattr__(self, name): return lambda *args, **kwargs: None


class Manager:
    def counter(self, *args, **kwargs): return Counter(*args, **kwargs)

    def status_bar(self, *args, **kwargs): return Counter()

    def __getattr__(self, name): return lambda *args, **kwargs: None


def get_manager(*args, **kwargs): return Manager()
