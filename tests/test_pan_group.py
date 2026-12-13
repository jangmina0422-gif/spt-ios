#!/usr/bin/env python3
# nxios.pan: the cloud listing, one entry per game. A game's base, update and DLC in different folders (by the title ID in the file names, or by
# folder names: 本体 / 主体 / 更新 / 升级 / 补丁 / DLC), several games in one folder split apart, a collection folder ("Switch游戏") not taken for a game,
# title IDs read from file headers (a ticket, or the meta NCA with header_key, as NX2Apple's PackageHeaderTitleID), an entry listed separately before (Taiko: "… · nsp主体" and "… · nsp升级v1.0.1") kept as the game's folder, and the files checked folder by folder.
# python3 tests/test_pan_group.py
import json, os, shutil, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'pyios'))
from nxios import pan   # noqa: E402
fails = []


def check(name, cond, extra=''):
    print(('ok   ' if cond else 'FAIL ') + name + (f'  ({extra})' if extra else ''), flush=True)
    if not cond: fails.append(name)


n = [0]
def F(name, size=1 << 30, tid=None):
    n[0] += 1; return {'id': f'id{n[0]}', 'name': name, 'size': size, **({'tid': tid} if tid else {})}


T = '太鼓达人咚咔 二合一大冒险 Taiko no Tatsujin Rhythmic Adventure Pack'
games = [
    (f'{T}/nsp主体', [F('Taiko no Tatsujin Rhythmic Adventure Pack[0100383012646000][v0].nsp')]),
    (f'{T}/nsp升级v1.0.1', [F('Taiko no Tatsujin Rhythmic Adventure Pack[0100383012646800][v65536].nsp', 1 << 20)]),
    ('Switch游戏/塞尔达 本体', [F('Zelda.nsp')]),
    ('Switch游戏/塞尔达 更新', [F('Zelda v1.2.nsp', 1 << 20)]),
    ('Switch游戏/马力欧赛车', [F('MK8.nsp')]),
    ('喷射战士3/本体', [F('Splatoon 3 [0100C2500FC20000][v0].nsp')]),
    ('喷射战士3/更新', [F('Splatoon 3 [0100C2500FC20800][v589824].nsp', 1 << 20)]),
    ('别处/DLC', [F('Splatoon 3 Side Order [0100C2500FC21006][v0].nsp', 1 << 20)]),
    ('混在一起', [F('Game A [0100AAAA00000000][v0].nsp'), F('Game A [0100AAAA00000800][v65536].nsp', 1 << 20), F('Game B [0100BBBB00000000][v0].nsp'), F('Game B 中文补丁.nsp', 1 << 20)]),
    ('Nintendo Switch运动/xci本体', [F('Switch Sports.xci')]),
    ('Nintendo Switch运动/upd-v1.5.0', [F('Switch Sports update.nsp', 1 << 20)]),
    ('Nintendo Switch运动/xci整合v1.5.0', [F('Switch Sports 整合.xci')]),
]
g = {name: sorted(f['name'] for f in files) for _, name, files in pan.group(games)}
check('Taiko: base and update in one entry, named after the game', sorted(g.get(T, [])) == sorted(f['name'] for _, fs in games[:2] for f in fs), list(g))
check('Zelda: 本体 / 更新 sibling folders in one entry named 塞尔达', g.get('塞尔达') == ['Zelda v1.2.nsp', 'Zelda.nsp'])
check('a collection folder is not a game', 'Switch游戏' not in g and g.get('马力欧赛车') == ['MK8.nsp'])
check('Splatoon: the DLC from another folder joins by title ID', len(g.get('喷射战士3', [])) == 3, g.get('喷射战士3'))
check('two games in one folder: split, each with its own update', g.get('Game A') and len(g['Game A']) == 2 and g.get('Game B') and len(g['Game B']) == 2, f"{g.get('Game A')} {g.get('Game B')}")
check('Switch Sports: one entry, the base that is not 整合 with its update', g.get('Nintendo Switch运动') == ['Switch Sports update.nsp', 'Switch Sports.xci'], [k for k in g if 'Switch运动' in k])

# deeper trees, as share packs have them: <collection>/<game>/本体, /更新/2.0.2, /DLC; a game folder named only "2"; games side by side in a collection folder
deep = [
    ('任天堂！肝！/游戏文件/集合啦！动物森友会 Animal Crossing New Horizons/本体', [F('动物森友会.nsp')]),
    ('任天堂！肝！/游戏文件/集合啦！动物森友会 Animal Crossing New Horizons/更新/2.0.2', [F('动物森友会 v2.0.2.nsp', 1 << 20)]),
    ('任天堂！肝！/游戏文件/集合啦！动物森友会 Animal Crossing New Horizons/DLC', [F('快乐家乐园.nsp', 1 << 20)]),
    ('任天堂！肝！/游戏文件/节奏天国 奇迹之星 Rhythm Heaven Groove/2', [F('Rhythm Heaven.nsp')]),
    ('任天堂！肝！/游戏文件/节奏天国 奇迹之星 Rhythm Heaven Groove/323', [F('Rhythm Heaven update.nsp', 1 << 20)]),
    ('任天堂！肝！/合集', [F('Cooking Mama Cookstar.nsp'), F('Big Brain Academy Brain vs Brain.nsp'), F('Big Brain Academy 1.0.1 更新.nsp', 1 << 20)]),
    ('任天堂！肝！/无名', [F('x.nsp', tid='0100E95004038000'), F('y.nsp', 1 << 20, tid='0100E95004038800')]),
    ('任天堂！肝！/别处', [F('z.nsp', 1 << 20, tid='0100E95004039001')]),
    ('任天堂！肝！/游戏文件/[ZELDA无双 封印战记][Hyrule Warriors： Age of Imprisonment]', [F('hw.nsp', tid='0100A6801AB4A000')]),
    ('任天堂！肝！/游戏文件/[ZELDA无双 封印战记][Hyrule Warriors： Age of Imprisonment]/升级档', [F('hw u.nsp', 1 << 20, tid='0100A6801AB4A800')]),
    ('任天堂！肝！/游戏文件/塞尔达传说 旷野之息 The Legend of Zelda Breath of the Wild/xci整合版', [F('botw 整合.xci', tid='01007EF00011E000')]),
    ('任天堂！肝！/游戏文件/塞尔达传说 旷野之息 The Legend of Zelda Breath of the Wild/nsp 非整合版', [F('botw.nsp', tid='01007EF00011E000'), F('botw u.nsp', 1 << 20, tid='01007EF00011E800'), F('botw dlc.nsp', 1 << 20, tid='01007EF00011F001')]),
]
g = {name: sorted(f['name'] for f in files) for _, name, files in pan.group(deep)}
check('Animal Crossing: 本体 + 更新/2.0.2 + DLC under the game folder, one entry', g.get('集合啦！动物森友会 Animal Crossing New Horizons') == ['动物森友会 v2.0.2.nsp', '动物森友会.nsp', '快乐家乐园.nsp'], list(g))
check('Rhythm Heaven: folders named "2" and "323" are not games', g.get('节奏天国 奇迹之星 Rhythm Heaven Groove') == ['Rhythm Heaven update.nsp', 'Rhythm Heaven.nsp'])
check('a collection folder with games side by side: one entry each, the update with its game',
      g.get('Cooking Mama Cookstar') == ['Cooking Mama Cookstar.nsp'] and g.get('Big Brain Academy Brain vs Brain') == ['Big Brain Academy 1.0.1 更新.nsp', 'Big Brain Academy Brain vs Brain.nsp'])
check('title IDs read from the file headers group files with no ID in their names', g.get('无名') == ['x.nsp', 'y.nsp', 'z.nsp'], g.get('无名'))
check('a game folder named only in brackets is a game, its 升级档 with it', g.get('ZELDA无双 封印战记 Hyrule Warriors： Age of Imprisonment') == ['hw u.nsp', 'hw.nsp'], list(g))
check('BotW: xci整合版 and nsp 非整合版 are one entry, the nsp with its update and DLC', g.get('塞尔达传说 旷野之息 The Legend of Zelda Breath of the Wild') == ['botw dlc.nsp', 'botw u.nsp', 'botw.nsp'], [k for k in g if '旷野' in k or '非整合' in k])
check('no entry named after a version or collection folder', not any(k in g for k in ('2', '323', '档', '本体', '更新', '游戏文件', 'nsp 非整合版')), list(g))

# the title ID from a file's header: a ticket in an NSP's table; else the meta NCA's header (AES-XTS with header_key), an NSP's or an XCI's secure partition's
import struct
from Crypto.Cipher import AES
KEY = bytes(range(32))
def xts_enc(data, key, sector):
    t = int.from_bytes(AES.new(key[16:], AES.MODE_ECB).encrypt(sector.to_bytes(16, 'big')), 'little'); masks = bytearray()
    for _ in range(len(data) // 16):
        masks += t.to_bytes(16, 'little'); t <<= 1
        if t >> 128: t = (t & ((1 << 128) - 1)) ^ 0x87
    y = AES.new(key[:16], AES.MODE_ECB).encrypt(bytes(a ^ b for a, b in zip(data, masks)))
    return bytes(a ^ b for a, b in zip(y, masks))
def nca(tid, meta=True):
    h = bytearray(0x400); h[0x200:0x204] = b'NCA3'; h[0x205] = 1 if meta else 0; h[0x210:0x218] = tid.to_bytes(8, 'little')
    return xts_enc(bytes(h[:0x200]), KEY, 0) + xts_enc(bytes(h[0x200:]), KEY, 1)
def table(magic, files, entry):
    names = b''.join(n.encode() + b'\0' for n, _ in files); off = 0; rows = b''; noff = 0
    for n, d in files:
        rows += struct.pack('<QQI', off, len(d), noff) + bytes(entry - 0x14); off += len(d); noff += len(n) + 1
    return magic + struct.pack('<III', len(files), len(names), 0) + rows + names + b''.join(d for _, d in files)
nsp_tik = table(b'PFS0', [('aa.nca', b'x' * 0x400), ('0100383012646800000000000000000b.tik', b't' * 0x2c0)], 0x18)
nsp_meta = table(b'PFS0', [('bb.nca', nca(0x0100383012646000, False)), ('cc.cnmt.nca', nca(0x0100383012646000))], 0x18)
secure = table(b'HFS0', [('dd.cnmt.nca', nca(0x0100383012647002))], 0x40)
root = table(b'HFS0', [('secure', secure)], 0x40)
card = bytearray(0x200); card[0x100:0x104] = b'HEAD'; card[0x130:0x138] = (0x200).to_bytes(8, 'little')
xci = bytes(card) + root
blobs = {'n1': nsp_tik, 'n2': nsp_meta, 'x1': xci}
class R:
    def __init__(self, f): self.b = blobs[f['id']]; self.size = len(self.b)
    def read(self, off, n): return self.b[off:off + n]
pan._Ranged = R
check('NSP: the title ID from its ticket, no keys needed', pan._probe1({'id': 'n1', 'name': 'a.nsp'}, None) == '0100383012646800')
check('NSP: the meta NCA header decrypted with header_key', pan._probe1({'id': 'n2', 'name': 'b.nsp'}, KEY) == '0100383012646000')
check('NSP without a ticket and without keys: not known ("")', pan._probe1({'id': 'n2', 'name': 'b.nsp'}, None) == '')
check('XCI: the secure partition\'s meta NCA (a DLC here)', pan._probe1({'id': 'x1', 'name': 'c.xci'}, KEY) == '0100383012647002')

# a refresh with the cloud replaced: the old separate entries become one, the converted folder kept (renamed, its build folder inside)
tree = {'': ([T], []), T: (['nsp主体', 'nsp升级v1.0.1'], []), f'{T}/nsp主体': ([], [games[0][1][0]]), f'{T}/nsp升级v1.0.1': ([], [games[1][1][0]])}
pan.browse = lambda fid: ([{'id': (fid + '/' if fid else '') + d, 'name': d} for d in tree[fid][0]], tree[fid][1], fid)
pan.login = lambda home: {'username': 't'}
pan.find_games = lambda: [(p, fs) for p, (_, fs) in tree.items() if fs]
D = tempfile.mkdtemp()
try:
    for name, key, f in ((f'{T} · nsp主体', f'{T}/nsp主体', games[0][1][0]), (f'{T} · nsp升级v1.0.1', f'{T}/nsp升级v1.0.1', games[1][1][0])):
        os.makedirs(os.path.join(D, name)); json.dump({'minatool_pan': 'game', 'path': key, 'files': [f]}, open(os.path.join(D, name, pan.MARK), 'w'))
    os.makedirs(os.path.join(D, f'{T} · nsp主体', '0100383012646000_build', 'extract'))
    pan.refresh(D)
    os.rename(os.path.join(D, T), os.path.join(D, '档'))   # what the previous version named it
    pan.refresh(D)
    left = sorted(x for x in os.listdir(D) if x != pan.HOME)
    check('refresh: one folder for the game, the build cache kept', left == [T] and os.path.isdir(os.path.join(D, T, '0100383012646000_build', 'extract')), left)
    mk = json.load(open(os.path.join(D, T, pan.MARK)))
    got = pan.recheck(os.path.join(D, T), mk)
    check('conversion finds each file in its own folder', [f['dir'] for f in got['files']] == [f'{T}/nsp主体', f'{T}/nsp升级v1.0.1'], [f.get('dir') for f in got['files']])
finally: shutil.rmtree(D, ignore_errors=True)

# ---- a package short of its trailing certificate (Taiko no Tatsujin's DLC: "PFS0 entry 3 lies outside the package payload (offset 118976, size 1792, available 120762)") ----
import socket, struct
def pfs(entries):   # [(name, size)] → a PFS0 with zero data
    names = b''.join(n.encode() + b'\0' for n, _ in entries); names += b'\0' * (-len(names) % 16)
    tab, off, no = b'', 0, 0
    for n, sz in entries: tab += struct.pack('<QQII', off, sz, no, 0); off += sz; no += len(n) + 1
    return b'PFS0' + struct.pack('<II', len(entries), len(names)) + b'\0' * 4 + tab + names + b'\0' * off
whole = pfs([('a.nca', 115000), ('b.cnmt.nca', 3584), ('c.tik', 704), ('c.cert', 1792)])
check('a package short of its certificate only: padded to its table', pan._pfs_pad(whole[:len(whole) - 6], len(whole) - 6) == len(whole))
check('a whole package: nothing to pad', pan._pfs_pad(whole, len(whole)) == 0)
check('short into the ticket (the title key): not padded, the engine skips it', pan._pfs_pad(whole[:len(whole) - 1792 - 100], len(whole) - 1792 - 100) == 0)
check('not a PFS0: not padded', pan._pfs_pad(b'\0' * 64, 10) == 0)
cut = len(whole) - 1056
class R:
    def __init__(self, f): self.f = f
    def read(self, off, n): return whole[off:min(off + n, cut)]
real_ranged = pan._Ranged; pan._Ranged = R
class Broken:
    def __init__(self, f): pass
    def read(self, off, n): raise OSError('HTTP 403')
try:
    pads, notes = pan._pfs_pads([{'id': 'd1', 'name': '[DLC]炎.nsp', 'size': cut}, {'id': 'x', 'name': 'notes.txt', 'size': 5}])
    pan._Ranged = Broken; _, notes2 = pan._pfs_pads([{'id': 'd2', 'name': 'b.nsp', 'size': 9}])
finally: pan._Ranged = real_ranged
check('stream finds the packages to pad (headers read from the cloud)', pads == {'d1': len(whole)} and notes == [], (pads, notes))
check('a header that could not be read is said in the log', notes2 and notes2[0][0] == 'b.nsp' and 'HTTP 403' in notes2[0][1], notes2)
xml = pfs([('a.nca', 115000), ('b.cnmt.nca', 3584), ('c.tik', 704), ('c.cert', 1792), ('b.cnmt.xml', 900)])
check('the certificate and a cnmt.xml after it short: padded (neither is read)', pan._pfs_pad(xml[:len(xml) - 1000], len(xml) - 1000) == len(xml))
why = pan._pfs_check(whole[:len(whole) - 1792 - 100], len(whole) - 1792 - 100)[1]
check('short into the ticket: the log says what is missing', 'c.tik' in why, why)
L = tempfile.mkdtemp(prefix='pan-pad-')
try:
    open(os.path.join(L, 'x.nsp'), 'wb').write(whole[:cut]); open(os.path.join(L, 'y.nsp'), 'wb').write(whole[:len(whole) - 2000])
    pan._pad_local(L, {'files': [{'id': 'a', 'name': 'x.nsp', 'size': cut}, {'id': 'b', 'name': 'y.nsp', 'size': len(whole) - 2000}]})
    check('a package already on the iPad, short of its certificate: zeros appended; one short into its ticket left', os.path.getsize(os.path.join(L, 'x.nsp')) == len(whole)
          and open(os.path.join(L, 'x.nsp'), 'rb').read() == whole[:cut] + bytes(len(whole) - cut) and os.path.getsize(os.path.join(L, 'y.nsp')) == len(whole) - 2000)
finally: shutil.rmtree(L, ignore_errors=True)
L = tempfile.mkdtemp(prefix='pan-pad2-')
try:   # the engine found it short: the file it reads is padded (a streaming shell grows, past the cloud file reads as zeros) and read again
    sh = os.path.join(L, '[DLC]炎.nsp'); open(sh, 'wb').write(whole[:cut])
    pan.VFS = pan.Vfs(None); pan.VFS.add('[DLC]炎.nsp', 'd1', cut); pan.VFS._read = lambda rel, src, off, n: whole[off:off + n]   # the cloud's bytes
    open(sh, 'wb').truncate(cut)   # a shell: zeros on disk
    ok1 = pan.pad_package(sh) and os.path.getsize(sh) == len(whole) and pan.VFS.vsize.get('[DLC]炎.nsp') == len(whole)
    pan.VFS.close(); pan.VFS = None
    loc = os.path.join(L, 'y.nsp'); open(loc, 'wb').write(whole[:len(whole) - 2000])
    ok2 = not pan.pad_package(loc) and os.path.getsize(loc) == len(whole) - 2000
    check('the file the engine read is padded and read again; one cut into its ticket is reported', ok1 and ok2, (ok1, ok2))
finally: shutil.rmtree(L, ignore_errors=True)
v = pan.Vfs(None); v.add('炎.nsp', 'd1', cut); v.vsize['炎.nsp'] = len(whole)
v._read = lambda rel, src, off, n: whole[off:off + n] if off + n <= cut else (_ for _ in ()).throw(AssertionError('read past the real file'))
c = socket.create_connection(('127.0.0.1', v.port)); fr = c.makefile('rb')
def ask(off, n):
    c.sendall(f'炎.nsp\t{off}\t{n}\n'.encode()); r = struct.unpack('<q', fr.read(8))[0]; return r, fr.read(r) if r > 0 else b''
r1, d1 = ask(cut - 100, 5000); r2, d2 = ask(len(whole) - 10, 100)
c.close(); v.close()
check('the streaming server answers past the real end with zeros, up to the table size', r1 == 1056 + 100 and d1 == whole[cut - 100:cut] + b'\0' * 1056 and r2 == 10 and d2 == b'\0' * 10, (r1, r2))

# ---- an XCI whose partition hashes fail (Doraemon Story of Seasons' base: "ResultFsSha256PartitionHashVerificationFailed (2002-4643)"): checked here, the damage located ----
import hashlib
def hfs(files):   # [(name, data)] → (HFS0 header, whole HFS0); each entry hashes its first 0x200 bytes
    names = b''.join(n.encode() + b'\0' for n, _ in files); names += b'\0' * (-len(names) % 16); rows, off, no = b'', 0, 0
    for n, d in files:
        k = min(0x200, len(d)); rows += struct.pack('<QQIIQ', off, len(d), no, k, 0) + hashlib.sha256(d[:k]).digest(); off += len(d); no += len(n.encode()) + 1
    head = b'HFS0' + struct.pack('<III', len(files), len(names), 0) + rows + names
    return head, head + b''.join(d for _, d in files)
def mkxci():
    rnd = __import__('random').Random(5)
    ncas = [(f'{i:032x}.nca', bytes(rnd.getrandbits(8) for _ in range(0x3000 + i * 0x800))) for i in range(5)]
    _, sec = hfs(ncas); _, upd = hfs([('u.nca', bytes(range(256)) * 8)])
    rh, root = hfs([('update', upd), ('secure', sec)])
    body = bytes(0x200) + root; body += b'\xff' * (-len(body) % 0x200)
    card = bytearray(body[:0x200]); card[0x100:0x104] = b'HEAD'; card[0x118:0x11c] = (len(body) // 0x200 - 1).to_bytes(4, 'little')
    card[0x130:0x138] = (0x200).to_bytes(8, 'little'); card[0x138:0x140] = len(rh).to_bytes(8, 'little'); card[0x140:0x160] = hashlib.sha256(rh).digest()
    whole = bytes(card) + body[0x200:]
    at3 = whole.index(ncas[3][1][:64])   # where the fourth NCA starts
    return whole, at3
X, at3 = mkxci()
L = tempfile.mkdtemp(prefix='pan-xci-'); said = []
real_say = pan.say; pan.say = lambda m: said.append(m)
try:
    def run(data, name='[本体v1.0][0100F5E0177AC000][13.0.0][中文][KR].xci'):
        q = os.path.join(L, name); open(q, 'wb').write(data); said.clear(); return pan.xci_check(q), ' '.join(said)
    v0, l0 = run(X)
    check('XCI check: a good file is said to be good (then the converter read it wrong)', '坏了' not in v0 and '都对' in l0, l0[-120:])
    bad = bytearray(X); bad[at3 + 5] ^= 1; v1, l1 = run(bytes(bad))
    check('XCI check: a damaged entry is named, with where the damage starts', '坏了' in v1 and '1 处校验不对' in v1 and '00000000000000000000000000000003.nca' in v1 and '短了' not in v1, v1)
    cut = X[:at3 - 100] + X[at3 - 94:]; v2, l2 = run(cut)   # 6 bytes lost before the fourth NCA, as an upload that drops bytes
    check('XCI check: bytes lost in the middle: short by 6 bytes, everything after is wrong', '卡头说的短了 6 字节' in v2 and '2 处校验不对' in v2 and '之前的都对' in v2, v2)
    # streamed from the cloud: the check reads the cloud directly and compares with what the conversion read through its cache
    class H:
        def __init__(self, blob): self.blob = blob
        def request(self, m, url, h, b, t): a, z = map(int, h['Range'][6:].split('-')); return 206, self.blob[a:z + 1]
    real_http = pan.http
    def streamed(cloud, cached):
        name = 'd.xci'; open(os.path.join(L, name), 'wb').truncate(len(cloud))
        pan.VFS = pan.Vfs(None); pan.VFS.add(name, 'f1', len(cloud)); pan.VFS._url = lambda rel, api, stale=None: 'https://cos/x'
        pan.VFS._read = lambda rel, src, off, n: cached[off:off + n]; pan.http = lambda: H(cloud)
        try: said.clear(); return pan.xci_check(os.path.join(L, name)), ' '.join(said)
        finally: pan.VFS.close(); pan.VFS = None; pan.http = real_http
    v3, l3 = streamed(bytes(bad), bytes(bad))
    check('XCI check, streamed: damaged in the cloud and read the same way: the cloud file itself', '坏了' in v3 and '网盘里的这个文件本身就是这样' in l3, l3[-160:])
    v4, l4 = streamed(bytes(bad), X)
    check('XCI check, streamed: the conversion read something else than the cloud has: the converter is named', '转换器读网盘出了错' in l4, l4[-160:])
finally: pan.say = real_say; shutil.rmtree(L, ignore_errors=True)
from nxios import why
log = '\n'.join(['[RED] 游戏文件读不出来，找不到本体：x.xci 坏了：1 处校验不对、6 处对', json.dumps({'ev': 'say', 'msg': '[RED] no base game NSP found in /x (title ID 0100F5E0177AC000)'})])
t, d = why.explain(log, 1)
check('the failure reason: the base is there but unreadable, not missing', t == '游戏文件读不出来' and '不是缺本体' in d, d)
check('the failure reason: a folder with no base at all still says so', why.explain('[RED] 这个游戏文件夹里没有「本体」\n[RED] no base game NSP found in /x', 1)[0] == why.BASE)
# two cloud files whose names differ only in Chinese characters keep separate cache files
C = tempfile.mkdtemp(prefix='pan-cache-')
try:
    v = pan.Vfs(C); v.add('[DLC]炎.nsp', 'a', 10); v.add('[DLC]雷.nsp', 'b', 10)
    v._disk_put('[DLC]炎.nsp', 0, b'A' * 10); v._disk_put('[DLC]雷.nsp', 0, b'B' * 10)
    got = v._disk_get('[DLC]炎.nsp', v.files['[DLC]炎.nsp'], 0); v.close()
    check('cache: [DLC]炎.nsp and [DLC]雷.nsp do not share a cache file', got == b'A' * 10 and len([f for f in os.listdir(C) if f.endswith('.bin')]) == 2, (got, os.listdir(C)))
finally: shutil.rmtree(C, ignore_errors=True)
print(f'{len(fails)} failed: {fails}' if fails else 'all passed')
sys.exit(1 if fails else 0)
