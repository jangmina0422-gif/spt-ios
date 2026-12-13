#!/usr/bin/env python3
# The shader split's Unity bundles without the memory: unityfs.bundle_files gives the same nodes as before (every block decoded, every node copied), one at a time; with
# serialized_only it decodes only the blocks of the serialized files (not the .resS / .resource textures, audio and video after them), a large LZMA block as a stream
# stopped at the last one; it reads an mmap of the file as it reads bytes. On the iPad, nxios.splitmem (hooked into the running shader_split.py by nxios.proc, the
# file itself unchanged) maps a large bundle instead of reading it, with the same result, and holds large whole-file reads to DM_SPLIT_MEM_MB at once. Data/data.unity3d
# of Taiko no Tatsujin Rhythm Festival (a cartridge with its DLC) ended the converter on a 4 GB iPad Air 4 at the end of the split, with no error in the log.
# python3 tests/test_unity_bundle.py   (needs the lz4 package)
import io, lzma, mmap, os, random, struct, sys, tempfile, threading, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENG = os.path.join(ROOT, 'upstream/nxnative/dm')
sys.path[:0] = [os.path.join(ENG, 'gfx/tools'), os.path.join(ENG, 'tools')]
import lz4.block   # noqa: E402
import unityfs   # noqa: E402
fails = []


def check(name, cond, extra=''):
    print(('ok   ' if cond else 'FAIL ') + name + (f'  ({extra})' if extra else ''), flush=True)
    if not cond: fails.append(name)


LZMA_FILTER = {'id': lzma.FILTER_LZMA1, 'dict_size': 1 << 20, 'lc': 3, 'lp': 0, 'pb': 2}
LZMA_PROPS = bytes([(2 * 5 + 0) * 9 + 3]) + struct.pack('<I', 1 << 20)


def comp(raw, kind):
    if kind == 0: return raw
    if kind == 1:
        c = lzma.LZMACompressor(lzma.FORMAT_RAW, filters=[LZMA_FILTER]); return LZMA_PROPS + c.compress(raw) + c.flush()
    return lz4.block.compress(raw, store_size=False, mode='high_compression' if kind == 3 else 'default')


def serialized(n, ver, rnd):   # a serialized file's header (is_serialized), then filler
    b = bytearray(rnd.randbytes(n))
    b[16] = 0
    if ver >= 22:
        struct.pack_into('>IIII', b, 0, 0, 0, ver, 0); struct.pack_into('>Iqq', b, 20, 64, n, 128)
    else:
        struct.pack_into('>IIII', b, 0, 64, n, ver, 128)
    return bytes(b)


def bundle(nodes, kind, chunk, fmt=7, info_at_end=False, pad=False):
    """[(name, bytes)] → a UnityFS bundle: the nodes back to back, cut into blocks of chunk bytes (one block when chunk is None), each compressed with kind"""
    data = b''.join(x for _, x in nodes)
    cuts = [data] if chunk is None else [data[i:i + chunk] for i in range(0, len(data), chunk)] or [b'']
    blocks = [(len(c), comp(c, kind)) for c in cuts]
    info = bytes(16) + struct.pack('>i', len(blocks)) + b''.join(struct.pack('>IIH', u, len(c), kind) for u, c in blocks)
    info += struct.pack('>i', len(nodes)); off = 0
    for name, x in nodes:
        info += struct.pack('>qqI', off, len(x), 4) + name.encode() + b'\0'; off += len(x)
    cinfo = comp(info, 2)
    flags = 2 | (0x80 if info_at_end else 0) | (0x200 if pad else 0)
    head = b'UnityFS\0' + struct.pack('>I', fmt) + b'5.x.x\0' + b'2020.3.48f1\0'
    fixed = len(head) + 20
    p = (fixed + 15) & ~15 if fmt >= 7 else fixed
    body = b''
    if not info_at_end: body += cinfo
    q = p + len(body)
    if pad: body += bytes(((q + 15) & ~15) - q)
    body += b''.join(c for _, c in blocks)
    if info_at_end: body += cinfo
    size = p + len(body)
    return head + struct.pack('>qIII', size, len(cinfo), len(info), flags) + bytes(p - fixed) + body


def old_bundle_files(d):   # unityfs.bundle_files before: every block decoded into one buffer, every node copied from it
    _, _, csz, usz, flags, p = unityfs._bundle_header(d)
    if flags & 0x80: info_raw = d[len(d) - csz:]
    else: info_raw = d[p:p + csz]; p += csz
    info = unityfs._decomp(info_raw, usz, flags & 0x3f)
    q = 16; nb = struct.unpack_from('>i', info, q)[0]; q += 4
    blocks = []
    for _ in range(nb):
        u, c, f = struct.unpack_from('>IIH', info, q); q += 10; blocks.append((u, c, f))
    nn = struct.unpack_from('>i', info, q)[0]; q += 4
    nodes = []
    for _ in range(nn):
        off, sz, f = struct.unpack_from('>qqI', info, q); q += 20
        name, q = unityfs._cstr(info, q); nodes.append((off, sz, name))
    if flags & 0x200: p = (p + 15) & ~15
    out = bytearray()
    for u, c, f in blocks:
        out += unityfs._decomp(d[p:p + c], u, f & 0x3f); p += c
    return [(name, bytes(out[off:off + sz])) for off, sz, name in nodes]


rnd = random.Random(7)
nodes = [('CAB-1', serialized(300_000, 22, rnd)), ('CAB-1.resS', rnd.randbytes(700_000)), ('globalgamemanagers', serialized(90_001, 17, rnd)),
         ('tiny', b'xy'), ('empty', b''), ('CAB-2.resource', rnd.randbytes(250_000)), ('level0', serialized(400, 22, rnd))]
want_ser = [(n, x) for n, x in nodes if unityfs.is_serialized(x)]
check('the test bundle has serialized and other nodes', [n for n, _ in want_ser] == ['CAB-1', 'globalgamemanagers', 'level0'])

for kind in (0, 1, 2, 3):
    for chunk in (None, 131072, 4096):
        for fmt, at_end, pad in ((6, False, False), (7, False, True), (7, True, False)):
            d = bundle(nodes, kind, chunk, fmt, at_end, pad)
            tag = f'kind {kind}, {"one block" if chunk is None else f"{chunk}-byte blocks"}, format {fmt}{", info at end" if at_end else ""}{", padded" if pad else ""}'
            old = old_bundle_files(d)
            check(f'{tag}: every node as before', list(unityfs.bundle_files(d, serialized_only=False)) == old == nodes)
            check(f'{tag}: serialized_only gives the serialized nodes as before', list(unityfs.bundle_files(d)) == [(n, x) for n, x in old if unityfs.is_serialized(x)] == want_ser)

# a large LZMA block is decoded as a stream (BIG lowered so the small test block counts as large): the same nodes, and decoding stops at the last serialized node
d = bundle(nodes, 1, None)
big, unityfs._Blocks.BIG = unityfs._Blocks.BIG, 0
try:
    check('LZMA stream: every node as before', list(unityfs.bundle_files(d, serialized_only=False)) == nodes)
    seen = []
    RealDec = lzma.LZMADecompressor   # unityfs.lzma is this lzma module: the spy replaces the class there
    class Spy:
        def __init__(s, *a, **k): s.d = RealDec(*a, **k)
        def decompress(s, data, max_length=-1): r = s.d.decompress(data, max_length); seen.append(len(r)); return r
        def __getattr__(s, n): return getattr(s.d, n)
    unityfs.lzma.LZMADecompressor = Spy
    try: got = list(unityfs.bundle_files(d, serialized_only=True))
    finally: unityfs.lzma.LZMADecompressor = RealDec
    last = sum(len(x) for _, x in nodes)   # the stream runs to the end: level0 is the last node
    check('LZMA stream: serialized_only as before', got == want_ser)
    check('LZMA stream: read forward once (no restart)', sum(seen) == last, f'{sum(seen)} decoded of {last}')
    nodes2 = [nodes[0], nodes[2], ('CAB-big.resS', rnd.randbytes(3_000_000))]
    d2 = bundle(nodes2, 1, None); seen.clear()
    unityfs.lzma.LZMADecompressor = Spy
    try: got = list(unityfs.bundle_files(d2, serialized_only=True))
    finally: unityfs.lzma.LZMADecompressor = RealDec
    need = len(nodes[0][1]) + len(nodes[2][1]) + 48
    check('LZMA stream: the .resS after the serialized files is not decoded', got == nodes2[:2] and sum(seen) <= need, f'{sum(seen)} decoded, {need} needed')
finally:
    unityfs._Blocks.BIG = big

# LZ4 blocks of the .resS / .resource nodes are not decoded with serialized_only
calls = []
real_decomp = unityfs._decomp
unityfs._decomp = lambda raw, size, kind: (calls.append(size), real_decomp(raw, size, kind))[1]
try:
    d = bundle(nodes, 2, 4096); list(unityfs.bundle_files(d, serialized_only=True))
finally:
    unityfs._decomp = real_decomp
total = sum(len(x) for _, x in nodes)
decoded = sum(calls)
check('LZ4 blocks: only those of serialized nodes are decoded', decoded < total * 0.5, f'{decoded} of {total} bytes')

# an mmap of the file is read as bytes are
with tempfile.TemporaryDirectory() as t:
    for kind in (0, 1, 3):
        path = os.path.join(t, f'b{kind}.bundle')
        with open(path, 'wb') as f: f.write(bundle(nodes, kind, 65536))
        with open(path, 'rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
            check(f'mmap input, kind {kind}: the same nodes', list(unityfs.bundle_files(m, serialized_only=False)) == nodes and list(unityfs.bundle_files(m)) == want_ser)
check('bundle_payload still finds a prefixed bundle', unityfs.bundle_payload(b'\0' * 70 + bundle(nodes, 2, None)) == bundle(nodes, 2, None))

# shader_split.py on the iPad (nxios.splitmem, hooked into the running script by nxios.proc): the file on disk is not changed (the shader chain version is made of it),
# a large bundle is mapped and gives what the read gave, and large whole-file reads share DM_SPLIT_MEM_MB
sys.path.insert(0, os.path.join(ROOT, 'pyios'))
from nxios import proc, splitmem   # noqa: E402
import builtins, contextlib, hashlib, subprocess   # noqa: E402
SPLIT = os.path.join(ENG, 'gfx/tools/shader_split.py')
chain = subprocess.run([sys.executable, os.path.join(ENG, 'gfx/tools/dmsh_chain.py')], capture_output=True, text=True).stdout.split()
head = open(os.path.join(ENG, 'gfx/nvn/dmsh_chain.h')).read()
check('the shader chain version is still the one dmsh_chain.h holds (shader_split.py unchanged)', bool(chain) and f'"{chain[-1]}"' in head, chain[-1:] or '?')
os.environ['DM_SPLIT_MEM_MB'] = '64'
os.environ.setdefault('DM_GAME', '0100A6301214E000')   # shader_split needs a game profile to load (Fire Emblem Engage: a Unity game)
src = open(SPLIT, 'rb').read()
code = proc._hooked(src, SPLIT)
plain = compile(src, SPLIT, 'exec')
check('the hook goes in before the main block', code is not None)
g = {'__name__': 'shader_split_hook_test', '__file__': SPLIT, '__builtins__': builtins, '__nxios_hook__': splitmem.install}   # not __main__: the hook runs, main() does not
sys.path.insert(0, os.path.dirname(SPLIT))
try: exec(code, g); loaded = True
except BaseException as e:   # noqa: BLE001
    check('shader_split.py loads with the hook', False, repr(e)); loaded = False
if loaded:
    check('the hook ran with the script\'s globals', isinstance(g.get('_nxios_splitmem'), splitmem._Share) and g['_nxios_splitmem'].cap == 64 << 20)
    lines = {c.co_name: c.co_firstlineno for c in plain.co_consts if hasattr(c, 'co_firstlineno')}
    moved = [n for n, ln in lines.items() if n in g and n not in ('open', 'scan_file') and getattr(getattr(g[n], '__code__', None), 'co_firstlineno', ln) != ln]   # the two the hook replaces
    check('the script\'s line numbers are unchanged', not moved, moved[:5])
    got = []
    real_objs = unityfs.serialized_objects
    def objs(x, common, want=None, trees=None, by_version=None):
        got.append(bytes(x[:64]) + len(x).to_bytes(8, 'little')); return iter(())
    unityfs.serialized_objects = objs
    g['COMMON'] = {0: 'AABB'}
    orig_shaders = g['unity_shaders']; seen_input = []
    def spy_shaders(d, *a, **k): seen_input.append(type(d).__name__); return orig_shaders(d, *a, **k)
    g['unity_shaders'] = spy_shaders
    try:
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, 'data.unity3d')
            with open(path, 'wb') as f: f.write(bundle(nodes, 3, 131072))
            mapped = splitmem.MAPPED
            splitmem.MAPPED = 1 << 40
            try: r_read = g['scan_file_in']((path, 'Data/data.unity3d'))
            finally: splitmem.MAPPED = mapped
            a = list(got); got.clear(); read_input = list(seen_input); seen_input.clear()
            splitmem.MAPPED = 1
            try: r_map = g['scan_file_in']((path, 'Data/data.unity3d'))
            finally: splitmem.MAPPED = mapped
            b = list(got)
            with open(path, 'rb') as f: small = bytes(f.read(100))
        check('a small bundle is read as before', read_input == ['bytes'], read_input)
        check('a large bundle is mapped, not read', seen_input == ['mmap'], seen_input)
        # serialized_objects runs twice per serialized file (unity_shaders, unity_compute): 3 files → 6
        check('mapped: the same result and the same serialized files as the read', r_map == r_read and a == b and len(a) == 6, f'{len(a)} / {len(b)}, {r_map!r:.200} vs {r_read!r:.200}')
        check('a partial read of a large bundle is the file\'s own', small[:8] == b'UnityFS\0')
    finally:
        unityfs.serialized_objects = real_objs; g['unity_shaders'] = orig_shaders; g['COMMON'] = None

    share = splitmem._Share(64 << 20)
    held, peak, lock = [0], [0], threading.Lock()
    def job(n):
        w = share.take(n)
        try:
            with lock: held[0] += w; peak[0] = max(peak[0], held[0]); alone = held[0] == w
            time.sleep(0.02)
            with lock: held[0] -= w
            return alone
        finally: share.give(w)
    sizes = [40 << 20] * 6 + [200 << 20] * 2 + [1 << 20] * 20
    rnd.shuffle(sizes)
    res = {}
    ts = [threading.Thread(target=lambda i=i, n=n: res.__setitem__(i, (n, job(n)))) for i, n in enumerate(sizes)]
    [t.start() for t in ts]; [t.join() for t in ts]
    check('large reads never hold more than DM_SPLIT_MEM_MB together', peak[0] <= 64 << 20, f'peak {peak[0] >> 20} MB')
    check('a file larger than the share runs alone among large files', all(a for n, a in res.values() if n >= 64 << 20))
    check('small files do not wait', share.take(1 << 20) == 0 and share.used == 0)

# nxios.proc runs a script with its hook: a script without a main block runs as it is
with tempfile.TemporaryDirectory() as t:
    s1 = os.path.join(t, 'hooked.py'); s2 = os.path.join(t, 'nomain.py')
    open(s1, 'w').write('x = 1\nif __name__ == "__main__":\n    print("main", HOOKED, x)\n')
    open(s2, 'w').write('print("plain")\n')
    proc.SCRIPT_HOOKS.update({'hooked.py': lambda g: g.__setitem__('HOOKED', 'yes'), 'nomain.py': lambda g: g.__setitem__('HOOKED', 'yes')})
    class P: pass
    out = io.StringIO(); err = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for sc in (s1, s2):
                p = P(); p.argv, p.cwd = [sys.executable, sc], t; proc.run_python(p)
    finally:
        proc.SCRIPT_HOOKS.pop('hooked.py'); proc.SCRIPT_HOOKS.pop('nomain.py')
    check('run_python: the hook runs before the main block', out.getvalue().splitlines() == ['main yes 1', 'plain'], out.getvalue())
    check('run_python: a script with no main block says so and runs', 'no main block' in err.getvalue())

print('all ok' if not fails else f'{len(fails)} failed: {fails}')
sys.exit(1 if fails else 0)
