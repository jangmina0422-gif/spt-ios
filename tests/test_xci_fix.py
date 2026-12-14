#!/usr/bin/env python3
# nxios.pan.xci_fix: an XCI a tool rebuilt without updating its SHA-256s. Doraemon Story of Seasons: Friends of the Great Kingdom's base XCI in the cloud is 368 MB shorter
# than its card header says (the update partition taken out), its root partition table holds only `secure`, and not one hash in it matches (the card header's root hash,
# the secure partition table's, each NCA's first 0x200 bytes), while every entry lies inside the file. nx_extract (LibHac) stops on the first: Sha256PartitionHashVerificationFailed.
#   · the hashes are worked out again from what the file holds, inner first (an NCA's hash sits in its partition table, which the root table hashes, which the card header hashes);
#   · only those 32-byte fields change: in place for a file on the iPad, through the reading service for a file read from the cloud (the cloud file and the cache stay as they are);
#   · a file with an entry outside it (content really missing) is left alone and reported as before;
#   · the conversion reads the fixed file again, and says so; still unreadable, it says the content itself is bad.
# python3 tests/test_xci_fix.py
import hashlib, os, socket, struct, sys, tempfile, types
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'pyios'))
from nxios import ipa, pan   # noqa: E402
fails = []


def check(name, cond, extra=''):
    print(('ok   ' if cond else 'FAIL ') + name + (f'  ({extra})' if extra else ''), flush=True)
    if not cond: fails.append(name)


said = []
pan.say = lambda m: said.append(str(m))


def hfs0(entries, hts_of=lambda nm, sz: 0x200):
    """entries: [(name, bytes)] -> (header with zeroed hashes, data, [(hash field offset in header, hash target start in data, size)])"""
    strings = b''.join(nm.encode() + b'\0' for nm, _ in entries)
    strings += b'\0' * (-len(strings) % 0x20)
    hdr = bytearray(b'HFS0' + struct.pack('<II', len(entries), len(strings)) + b'\0' * 4)
    data, no, targets = b'', 0, []
    for nm, body in entries:
        hts = min(hts_of(nm, len(body)), len(body))
        targets.append((len(hdr) + 0x20, len(data), hts))
        hdr += struct.pack('<QQIIQ', len(data), len(body), no, hts, 0) + b'\0' * 32
        no += len(nm.encode()) + 1; data += body
    return hdr + strings, data, targets


def make_xci(valid=True, cut=0, card_like=False):
    """A cartridge dump as the tool left it: only `secure` in the root table, the card header's data end 368 MB beyond the file. valid: hashes right (as a real card); else all zero.
    card_like: the root table as on a card: an update partition, an empty normal one (an HFS0 with no entries), a logo one of size 0, then secure"""
    ncas = [('91aeaec05c817283a9aa047e172556bc.nca', os.urandom(0x3000)), ('7f5650980a9a02e3a52387fcf7dceec5.nca', os.urandom(0x1200)),
            ('f86a7661adf8fb336e2aa056ea66895d.cnmt.nca', os.urandom(0x400))]
    sh, sdata, st = hfs0(ncas)
    sh = bytearray(sh)
    if valid:
        for f, at, n in st: sh[f:f + 32] = hashlib.sha256(sdata[at:at + n]).digest()
    secure = bytes(sh) + sdata
    parts = [('secure', secure, len(sh))]
    if card_like:
        uh, udata, ut = hfs0([('0a1b2c3d4e5f60718293a4b5c6d7e8f9.nca', os.urandom(0x800))]); uh = bytearray(uh)
        if valid: uh[ut[0][0]:ut[0][0] + 32] = hashlib.sha256(udata[:0x200]).digest()
        empty = b'HFS0' + struct.pack('<II', 0, 0) + b'\0' * 4
        parts = [('update', bytes(uh) + udata, len(uh)), ('normal', empty, len(empty)), ('logo', b'', 0)] + parts
    rh, _, rt = hfs0([(nm, d) for nm, d, _ in parts], hts_of=lambda nm, sz: next(k for x, _, k in parts if x == nm))
    rh = bytearray(rh)
    if valid:
        for (f, at, n), (nm, d, k) in zip(rt, parts): rh[f:f + 32] = hashlib.sha256(d[:k]).digest()
    root_at = 0xF000
    body = bytearray(root_at) + rh + b''.join(d for _, d, _ in parts)
    card = bytearray(0x200); card[0x100:0x104] = b'HEAD'
    struct.pack_into('<I', card, 0x118, (len(body) + (368 << 20)) // 0x200 - 1)
    struct.pack_into('<QQ', card, 0x130, root_at, len(rh))
    if valid: card[0x140:0x160] = hashlib.sha256(bytes(rh)).digest()
    body[:0x200] = card
    return bytes(body[:len(body) - cut] if cut else body)


def libhac_reads(read, size):
    """What LibHac checks before nx_extract can list the NCAs: the root table's entry for secure against the secure table, and each NCA's first 0x200 bytes"""
    head = pan._xci_head(read)
    _, root = pan._hfs0(read, head[2])
    for nm, at, sz, ht, hts, h, _ in root:
        if hashlib.sha256(read(ht, hts)).digest() != h: return 'Sha256PartitionHashVerificationFailed (2002-4643)'
        if not sz: continue
        _, ents = pan._hfs0(read, at)
        for x in ents:
            if x[3] + x[4] > size or hashlib.sha256(read(x[3], x[4])).digest() != x[5]: return 'Sha256PartitionHashVerificationFailed (2002-4643)'
    return [('Application', 0x0100F5E0177AC000, 0)]


good = make_xci(True)
check('a test XCI with right hashes passes the LibHac-like check', libhac_reads(lambda o, n: good[o:o + n], len(good)) != 'Sha256PartitionHashVerificationFailed (2002-4643)')

D = tempfile.mkdtemp(prefix='xci-fix-')
pan.VFS = None

# a file on the iPad
bad = make_xci(False)
p = os.path.join(D, '[本体v1.0][0100F5E0177AC000][13.0.0][中文][KR].xci'); open(p, 'wb').write(bad)
check('the tool-made XCI fails as on the iPad', libhac_reads(lambda o, n: bad[o:o + n], len(bad)) == 'Sha256PartitionHashVerificationFailed (2002-4643)')
said.clear()
check('xci_fix fixes it', pan.xci_fix(p) is True, said)
now = open(p, 'rb').read()
check('then LibHac reads it', isinstance(libhac_reads(lambda o, n: now[o:o + n], len(now)), list))
diff = [i for i in range(len(bad)) if bad[i] != now[i]]
fields = set()
head = pan._xci_head(lambda o, n: now[o:o + n]); _, root = pan._hfs0(lambda o, n: now[o:o + n], head[2])
fields.update(range(0x140, 0x160))
for r in root:
    fields.update(range(r[6], r[6] + 32))
    for x in pan._hfs0(lambda o, n: now[o:o + n], r[1])[1]: fields.update(range(x[6], x[6] + 32))
check('only hash fields changed, the size too', len(now) == len(bad) and set(diff) <= fields, len(set(diff) - fields))
check('the log says what was done and why', any('5 处校验值' in m and '没有升级分区' in m and '比卡头说的小 368 MB' in m and '改在了这个文件里' in m for m in said), said)
said.clear()
check('a second xci_fix finds nothing to do', pan.xci_fix(p) is False)
said.clear(); r = pan.xci_check(p)
check('xci_check then finds every hash right', '0 处对' not in r and '校验不对' not in r, r)

# a dump with the card's partitions (an update one, an empty normal one, a size-0 logo one) whose hashes went wrong the same way
cl = make_xci(True, card_like=True)
check('card-like test XCI with right hashes passes', isinstance(libhac_reads(lambda o, n: cl[o:o + n], len(cl)), list))
said.clear(); r = pan.xci_check(os.path.join(D, 'x.xci') if open(os.path.join(D, 'x.xci'), 'wb').write(cl) else '')
check('xci_check: every hash right in a card-like XCI', '校验不对' not in r and '0 处对' not in r, r)
check('xci_fix leaves a right card-like XCI alone', pan.xci_fix(os.path.join(D, 'x.xci')) is False and open(os.path.join(D, 'x.xci'), 'rb').read() == cl)
cb = make_xci(False, card_like=True); open(os.path.join(D, 'x.xci'), 'wb').write(cb)
said.clear()
check('xci_fix fixes a card-like XCI with wrong hashes', pan.xci_fix(os.path.join(D, 'x.xci')) is True, said)
fx = open(os.path.join(D, 'x.xci'), 'rb').read()
check('and LibHac reads it', isinstance(libhac_reads(lambda o, n: fx[o:o + n], len(fx)), list))
check('the log counts 4 NCAs, 4 partitions and the card header', any('9 处校验值' in m and '4 项游戏文件的开头' in m for m in said), said)

# content really missing: an entry runs past the end of the file
short = make_xci(False, cut=0x300)
q = os.path.join(D, 'short.xci'); open(q, 'wb').write(short)
check('a file missing its end is not "fixed"', pan.xci_fix(q) is False and open(q, 'rb').read() == short)

# a file read from the cloud (边读边转)
cloud = make_xci(False)
B = 1 << 14
class H:
    def request(self, m, url, h, b, t):
        a, z = map(int, h['Range'][6:].split('-')); return 206, cloud[a:z + 1]
pan.http = lambda: H()
v = pan.Vfs(None); v.B = B; v.AHEAD = 0
name = '[本体v1.0][0100F5E0177AC000][13.0.0][中文][KR].xci'
v.add(name, 'f1', len(cloud)); v._url = lambda rel, api, stale=None: 'https://cos/x'
pan.VFS = v
c = socket.create_connection(('127.0.0.1', v.port)); fr = c.makefile('rb')
def ask(off, n):
    c.sendall(f'{name}\t{off}\t{n}\n'.encode()); k = struct.unpack('<q', fr.read(8))[0]; return fr.read(k) if k > 0 else b''
def served(off, n):
    out = b''
    while len(out) < n:
        b = ask(off + len(out), n - len(out))
        if not b: break
        out += b
    return out
check('from the cloud: fails before', libhac_reads(served, len(cloud)) == 'Sha256PartitionHashVerificationFailed (2002-4643)')
said.clear()
check('from the cloud: xci_fix fixes it', pan.xci_fix(os.path.join(D, name)) is True, said)
check('from the cloud: what the converter reads now passes', isinstance(libhac_reads(served, len(cloud)), list))
whole = served(0, len(cloud))
open(p, 'wb').write(cloud); pan.VFS = None; pan.xci_fix(p); pan.VFS = v
check('from the cloud: served bytes = the same fix made in place', whole == open(p, 'rb').read())
check('from the cloud: the cache keeps the cloud bytes', v._read(name, v.files[name], 0, len(cloud)) == cloud)
check('from the cloud: the log says the cloud file stays as it is', any('网盘里的文件不变' in m for m in said), said)
check('reads across a patched field and of a single byte in one', served(0x140 - 3, 40) == whole[0x140 - 3:0x140 + 37] and served(0x141, 1) == whole[0x141:0x142])
c.close(); v.close(); pan.VFS = None

# the conversion: the folder scan reads the fixed file again
said.clear()
open(p, 'wb').write(bad)
calls = []
def contents_of(paths):
    calls.append([Path(x).name for x in paths]); out = {}
    for x in paths:
        d = open(x, 'rb').read(); out[x] = libhac_reads(lambda o, n: d[o:o + n], len(d))
    return out
class BuildError(Exception): pass
b = types.SimpleNamespace(BuildError=BuildError)
def scan(nsp_dir, co, want=None):
    r = co([Path(p)])
    if not isinstance(r[Path(p)], list): raise BuildError('no base game NSP found in ' + nsp_dir)
    return r
b.scan_nsps = scan
ipa._explain_missing_base(b)
import contextlib, io
out = io.StringIO()
with contextlib.redirect_stdout(out): r = b.scan_nsps(D, contents_of)
check('the scan reads the fixed XCI again and goes on', isinstance(r[Path(p)], list) and len(calls) == 2, calls)
check('and says it read', '重算校验值以后读出来了' in out.getvalue(), out.getvalue())

# fixed, yet still unreadable (the content itself is bad): said so, not "no base game"
open(p, 'wb').write(bad)
def contents_bad(paths):
    return {x: 'invalid NCA header magic' if open(x, 'rb').read(0x160)[0x140:0x160] != b'\0' * 32 else 'Sha256PartitionHashVerificationFailed (2002-4643)' for x in paths}
out = io.StringIO()
try:
    with contextlib.redirect_stdout(out): b.scan_nsps(D, contents_bad)
    check('still unreadable: the scan fails', False)
except BuildError: pass
check('still unreadable: says the content itself is bad', '校验值按实际内容重算过，还是读不出来（invalid NCA header magic）' in out.getvalue(), out.getvalue())

import shutil
shutil.rmtree(D, ignore_errors=True)
print('all passed' if not fails else f'{len(fails)} failed: {fails}')
sys.exit(1 if fails else 0)
