#!/usr/bin/env python3
# nxios.pan's cloud reading (边读边转) across an interrupted conversion and an iOS suspension. Taiko no Tatsujin Rhythm Festival: the converter was suspended for two
# hours (the iPad locked) after reading 1.3 of 8.86 GB, and on return nx_extract's first read failed (Input/output error): iOS takes back a suspended app's sockets,
# the reading service's listener among them. The next conversion started from 0 GB again, as the first one had, since the local cache was deleted on failure.
#   · the cache survives a failed conversion: each block's CRC32 in a .map beside it, a re-uploaded file (another id or size) starts over, a damaged block is read again;
#   · the reading service listens again on the same port when its listener breaks, or when the converter was suspended (a long gap between its 2-second accepts);
#   · the failure reason names the suspension only when a read failed.
# python3 tests/test_pan_resume.py
import json, os, shutil, socket, struct, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'pyios'))
from nxios import pan, why   # noqa: E402
fails = []


def check(name, cond, extra=''):
    print(('ok   ' if cond else 'FAIL ') + name + (f'  ({extra})' if extra else ''), flush=True)
    if not cond: fails.append(name)


said = []
real_say, real_http = pan.say, pan.http
pan.say = lambda m: said.append(str(m))
B = 1 << 16   # small blocks for the test
cloud = os.urandom(10 * B + 123)
calls = []
class H:
    def request(self, m, url, h, b, t):
        a, z = map(int, h['Range'][6:].split('-')); calls.append(a // B); return 206, cloud[a:z + 1]
pan.http = lambda: H()


def vfs(cache, fid='f1', size=len(cloud)):
    v = pan.Vfs(cache); v.B = B; v.AHEAD = 0
    v.add('g.xci', fid, size); v._url = lambda rel, api, stale=None: 'https://cos/x'
    return v


C = tempfile.mkdtemp(prefix='pan-resume-')
try:
    v = vfs(C)
    got = v._read('g.xci', v.files['g.xci'], 0, 4 * B + 7)
    check('first conversion: read from the cloud', got == cloud[:4 * B + 7] and sorted(set(calls)) == [0, 1, 2, 3, 4], calls)
    v.close(); calls.clear()
    v = vfs(C)
    check('next conversion: the blocks read last time are kept', v.kept == 5 * B, v.kept)
    got = v._read('g.xci', v.files['g.xci'], 0, 6 * B)
    check('next conversion: kept blocks come from the cache, only the rest from the cloud', got == cloud[:6 * B] and calls == [5], calls)
    check('progress counts kept blocks as read', v.got.get('g.xci') == 6 * B, v.got)
    v.close(); calls.clear()
    with open(v._cache_path('g.xci'), 'r+b') as f: f.seek(2 * B + 5); f.write(b'\0\0\0')   # a block damaged on disk
    v = vfs(C)
    got = v._read('g.xci', v.files['g.xci'], 0, 6 * B)
    check('a damaged cached block (CRC32) is read from the cloud again', got == cloud[:6 * B] and calls == [2], calls)
    v.close(); calls.clear()
    with open(v._cache_path('g.xci') + '.map', 'a') as f: f.write('7 12')   # a half-written last line (its block never reached the cache file)
    v = vfs(C); calls.clear()
    check('a half-written .map line is left out', v.kept == 6 * B and not v.disk['g.xci'][7], v.kept)
    got = v._read('g.xci', v.files['g.xci'], 7 * B, 10)
    check('a half-written .map line: its block is read from the cloud', got == cloud[7 * B:7 * B + 10] and calls == [7], calls)
    v.close()
    v = vfs(C, fid='f2')
    check('a re-uploaded file (another id) does not use the old cache', v.kept == 0 and not os.path.exists(v._cache_path('g.xci')), v.kept)
    got = v._read('g.xci', v.files['g.xci'], B, 10)
    v.close()
    check('the last block (shorter) is cached and checked too', vfs(C, fid='f2').kept == B)

    # the conversion's end: kept on failure, deleted on success; other games' old caches pruned
    docs = tempfile.mkdtemp(prefix='pan-docs-')
    try:
        g1 = os.path.join(docs, 'game1'); g2 = os.path.join(docs, 'game2'); g3 = os.path.join(docs, 'game3')
        for g in (g1, g2, g3):
            os.makedirs(os.path.join(g, pan.CACHE_DIR)); open(os.path.join(g, pan.CACHE_DIR, 'x.bin'), 'wb').write(b'x')
        pan._drop_shells(g1, keep_cache=True)
        check('a failed conversion keeps its cache', os.path.isdir(os.path.join(g1, pan.CACHE_DIR)))
        pan._drop_shells(g1)
        check('a finished conversion deletes it', not os.path.exists(os.path.join(g1, pan.CACHE_DIR)))
        old = time.time() - (pan.CACHE_DAYS + 1) * 86400
        os.utime(os.path.join(g2, pan.CACHE_DIR, 'x.bin'), (old, old))
        pan._prune_caches(docs, g3)
        check('another game\'s cache unused for days is deleted, a recent one kept', not os.path.exists(os.path.join(g2, pan.CACHE_DIR)) and os.path.isdir(os.path.join(g3, pan.CACHE_DIR)))
        os.utime(os.path.join(g3, pan.CACHE_DIR, 'x.bin'), (old, old))
        pan._prune_caches(docs, g3)
        check('the cache of the game being converted is never pruned', os.path.isdir(os.path.join(g3, pan.CACHE_DIR)))
    finally: shutil.rmtree(docs, ignore_errors=True)
finally: shutil.rmtree(C, ignore_errors=True)


def ask(port, rel, off, n):
    s = socket.create_connection(('127.0.0.1', port), timeout=10)
    try:
        s.sendall(f'{rel}\t{off}\t{n}\n'.encode()); f = s.makefile('rb')
        r = struct.unpack('<q', f.read(8))[0]; return r, f.read(r) if r > 0 else b''
    finally: s.close()


# the reading service listens again when its listener breaks (iOS took it back) or after a suspension
v = vfs(None)
try:
    port = v.port
    check('the service answers', ask(port, 'g.xci', 10, 5) == (5, cloud[10:15]))
    v.ss.close()   # as iOS reclaiming the listening socket: accept fails
    time.sleep(0.5)
    ok = False
    for _ in range(30):
        try: ok = ask(port, 'g.xci', B, 4) == (4, cloud[B:B + 4]); break
        except OSError: time.sleep(0.2)
    check('a broken listener: listening again on the same port', ok and v.port == port, v.port)
    said.clear(); v.PAUSE = 1.0   # the 2-second accept timeout now counts as a suspension
    time.sleep(2.6)
    check('a long gap between accepts: counted as a suspension and said', v.paused >= 1.0 and any('暂停了约' in m for m in said), said[-1:])
    check('after a suspension the service still answers on its port', ask(v.port, 'g.xci', 0, 3) == (3, cloud[:3]) and v.port == port)
    moved = []
    v.on_port = moved.append
    real_listen = pan.Vfs._listen
    pan.Vfs._listen = staticmethod(lambda p: real_listen(0) if p == 0 else (_ for _ in ()).throw(OSError(48, 'Address already in use')))
    try:
        v.PAUSE = 1e9; v.ss.close(); time.sleep(0.5)
        for _ in range(60):
            if moved: break
            time.sleep(0.2)
    finally: pan.Vfs._listen = real_listen
    check('the port cannot be had again: another port, and nxvfs is told', moved and moved[0] == v.port != port and ask(v.port, 'g.xci', 0, 2) == (2, cloud[:2]), moved)
finally: v.close()

# the failure reason
log = '\n'.join([json.dumps({'ev': 'say', 'msg': "---- exefs.log ----\nSystem.IO.IOException: Input/output error : '/x/g.xci'"}),
                 '[RED] nx_extract exit code 1', '[RED] 转换器被 iOS 暂停了约 2 小时 3 分钟（锁屏、按了电源键或切到了别的 App）：回来以后从网盘读文件可能断了'])
t, d = why.explain(log, 1)
check('failure reason: suspended, then a read failed: the suspension', t == '转换中途被 iOS 暂停了' and '2 小时 3 分钟' in d and '不用重读' in d, d)
log2 = '\n'.join(['[RED] prod.keys has no master_key_13', '[RED] 转换器被 iOS 暂停了约 5 分钟（锁屏、按了电源键或切到了别的 App）：回来以后从网盘读文件可能断了'])
t2, d2 = why.explain(log2, 1)
check('failure reason: suspended, but nothing failed to read: the real reason', t2 == '密钥太旧', d2)
check('durations', (pan._dur(30), pan._dur(300), pan._dur(7413), pan._dur(7200)) == ('30 秒', '5 分钟', '2 小时 4 分钟', '2 小时'), (pan._dur(30), pan._dur(300), pan._dur(7413), pan._dur(7200)))

pan.say, pan.http = real_say, real_http
print(f'{len(fails)} failed: {fails}' if fails else 'all passed')
sys.exit(1 if fails else 0)
