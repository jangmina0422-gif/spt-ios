#!/usr/bin/env python3
# The converter on the 4 GB iPad Air 4 ended with no word in its log at 79% of Kirby and the Forgotten Land + Star-Crossed Worlds' shader split (20,712 files,
# 7,201 HAL .cmp containers, each read whole and inflated whole by shader_split.py, in as many threads as the iPad has cores). iOS ends an app past its memory limit.
#   · nxios.splitmem.weight: a file counts with what it inflates to (HAL's size-prefixed frames, a zstd frame's content size, Yaz0), so a 20 MB .cmp that inflates
#     to 200 MB takes its turn among the large ones;
#   · _Share.enter: close to iOS's limit the next file waits for one being read (one always goes on);
#   · nxios.memwatch: each new low of the memory left, under 768 MB, is a line in the log with the step it happened in.
# python3 tests/test_split_memory.py
import io, os, struct, sys, tempfile, threading, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'pyios'))
from nxios import memwatch, splitmem   # noqa: E402
fails = []


def check(name, cond, extra=''):
    print(('ok   ' if cond else 'FAIL ') + name + (f'  ({extra})' if extra else ''), flush=True)
    if not cond: fails.append(name)


D = tempfile.mkdtemp(prefix='split-mem-')
def f(name, data):
    p = os.path.join(D, name); open(p, 'wb').write(data); return p, len(data)

MB = 1 << 20
try:
    from compression import zstd   # Python 3.14
    frame = zstd.compress(b'\0' * (5 * MB))
except ImportError:
    frame = b'\x28\xb5\x2f\xfd' + bytes([0xa0]) + struct.pack('<I', 5 * MB) + b'\0' * 32   # single segment, 4-byte content size
p, n = f('a.cmp', struct.pack('<I', 200 * MB) + b'\x28\xb5\x2f\xfd' + b'\0' * 64)
check('HAL .cmp (zstd): the file and its 4-byte size', splitmem.weight(p, n) == n + 200 * MB, splitmem.weight(p, n))
p, n = f('b.cmp', struct.pack('<I', 9 * MB) + b'\x04\x22\x4d\x18' + b'\0' * 64)
check('HAL .cmp (LZ4 frame)', splitmem.weight(p, n) == n + 9 * MB)
p, n = f('c.zs', frame)
check('a zstd file: its frame content size', splitmem.weight(p, n) == n + 5 * MB, splitmem.weight(p, n))
p, n = f('d.zs', b'\x28\xb5\x2f\xfd' + bytes([0x00, 0x58]) + b'\0' * 64)   # no content size in the header
check('a zstd file without a content size: four times the file', splitmem.weight(p, n) == 5 * n)
p, n = f('e.szs', b'Yaz0' + struct.pack('>I', 3 * MB) + b'\0' * 64)
check('Yaz0: its size', splitmem.weight(p, n) == n + 3 * MB)
p, n = f('g.bin', b'BNSH\0\0\0\0' + b'\0' * 64)
check('anything else: the file', splitmem.weight(p, n) == n)
check('a file gone: its size', splitmem.weight(os.path.join(D, 'nope'), 7) == 7)
check('zstd header sizes: 2-byte field is +256', splitmem._zstd_size(b'\x28\xb5\x2f\xfd' + bytes([0x40, 0x58]) + struct.pack('<H', 10)) == 266)

# close to the limit: the next file waits for one being read; one always goes on
left = [2048 * MB]
sh = splitmem._Share(0, avail=lambda: left[0])
order = []
def job(name, hold):
    sh.enter(); order.append(('in', name)); time.sleep(hold); order.append(('out', name)); sh.leave()
t1 = threading.Thread(target=job, args=('a', 0.6)); t1.start(); time.sleep(0.1)
left[0] = 300 * MB   # memory went low while a is read
said = []
memwatch.say = lambda m: said.append(m)
t2 = threading.Thread(target=job, args=('b', 0.05)); t2.start()
t1.join(); t2.join()
check('the second file waited for the first', order == [('in', 'a'), ('out', 'a'), ('in', 'b'), ('out', 'b')], order)
check('the log says why it is slower, once', len(said) == 1 and '还能用 300 MB' in said[0], said)
order.clear(); t = threading.Thread(target=job, args=('c', 0.01)); t.start(); t.join(timeout=2)
check('alone, a file goes on even with little memory left', order == [('in', 'c'), ('out', 'c')], order)
sh2 = splitmem._Share(0, avail=lambda: None)
order.clear(); ts = [threading.Thread(target=job, args=(k, 0.2)) for k in 'xy']
sh_ = sh; sh = sh2
for t in ts: t.start()
time.sleep(0.1); both = sum(1 for e in order if e[0] == 'in')
for t in ts: t.join()
check('off iOS (no limit known): no waiting', both == 2, order)
sh = sh_

# the share of DM_SPLIT_MEM_MB counts what a file inflates to
g = {'open': open, 'os': os}
seen = []
def real_scan(args): seen.append(args[1]); time.sleep(0.05); return args[1]
g['scan_file'] = real_scan
os.environ['DM_SPLIT_MEM_MB'] = '256'
import types
sys.modules.setdefault('romfs', types.SimpleNamespace(mmap=__import__('mmap')))
splitmem.install(g)
share = g['_nxios_splitmem']
took = []
real_take = share.take
share.take = lambda n: (took.append(n), real_take(n))[1]
g['scan_file']((os.path.join(D, 'a.cmp'), 'a.cmp'))
check('install: a .cmp holds what it inflates to', took and took[0] >= 200 * MB and seen == ['a.cmp'], took)
check('install: the share is given back', share.used == 0 and share.running == 0)
check('install: range jobs pass through', g['scan_file']((1, 2, 3)) == 2)

# memwatch: each new low under 768 MB, with the step
lows = iter([2000, 900, 700, 690, 650, 560, 800, 400, 380] + [380] * 50)
out = io.StringIO()
memwatch.say = lambda m: (out.write(m + '\n'))
memwatch.STAGE = 'shader split · splitting'
w = memwatch.start(get=lambda: next(lows) * MB, every=0.01, out=out)
time.sleep(0.4); memwatch.stop()
lines = out.getvalue().splitlines()
check('memwatch: a line at each new low 128 MB below the last', [l.split('还能用 ')[1].split(' MB')[0] for l in lines] == ['700', '560', '400'], lines)
check('memwatch: says the step', all('正在：shader split · splitting' in l for l in lines), lines)
check('memwatch: nothing off iOS', memwatch.start(get=lambda: None) is None)

import shutil
shutil.rmtree(D, ignore_errors=True)
print('all passed' if not fails else f'{len(fails)} failed: {fails}')
sys.exit(1 if fails else 0)
