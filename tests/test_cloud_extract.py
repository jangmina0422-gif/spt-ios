#!/usr/bin/env python3
# A game read from the cloud (边读边转) and the space it takes. The Legend of Zelda: Tears of the Kingdom (16.5 GB from the cloud, 40.4 GB free): the local cache of what
# was read (16.46 GB) and the extraction (15.9 GB) were both still on the iPad when the shaders were done, and the engine stopped before packing the IPA, "less than 5
# GB free on the volume". The next conversion would also have extracted the game again: the engine keys an extraction by each package's name, size and modification
# time, and the cloud shells were made anew, with a new time, for every conversion.
#   · a shell's time comes from the cloud file (id and size): the same in every conversion;
#   · an extraction made from shells under an older time is taken again when its packages hold the same contents (RomFS.img.id) and nx_extract is the same;
#   · once the game is extracted, the local cache is deleted (reading still works, from the cloud);
#   · the failure reason for the engine's "less than N GB free" is the iPad's space; the space check counts the cache while extracting.
# python3.14 tests/test_cloud_extract.py
import contextlib, inspect, io, json, os, shutil, struct, sys, tempfile, types
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGINE = os.path.join(ROOT, 'upstream', 'nxnative')
sys.path[:0] = [os.path.join(ROOT, 'pyios'), os.path.join(ENGINE, 'dm', 'tools'), os.path.join(ENGINE, 'scripts')]
from nxios import ipa, pan, nupmap, why, app   # noqa: E402
import build_ipa_from_nsp as eng   # noqa: E402
fails = []


def check(name, cond, extra=''):
    print(('ok   ' if cond else 'FAIL ') + name + (f'  ({extra})' if extra else ''), flush=True)
    if not cond: fails.append(name)


def pfs0(names):   # an NSP's PFS0 header listing these files (each 0x10 bytes of zeros)
    st = b''.join(n.encode() + b'\0' for n in names); st += b'\0' * (-len(st) % 4)
    ents, off, no = b'', 0, 0
    for n in names: ents += struct.pack('<QQII', off, 0x10, no, 0); off += 0x10; no += len(n) + 1
    return b'PFS0' + struct.pack('<III', len(names), len(st), 0) + ents + st + b'\0' * off


said = []
real_say, real_http = pan.say, pan.http
pan.say = lambda m: said.append(str(m))
B = 1 << 16
cloud = os.urandom(10 * B + 5)
calls = []
class H:
    def request(self, m, url, h, b, t):
        a, z = map(int, h['Range'][6:].split('-')); calls.append(a // B); return 206, cloud[a:z + 1]
pan.http = lambda: H()

W = tempfile.mkdtemp(prefix='cloud-extract-')
try:
    # ---- the shell's time ----
    f = {'id': 'abc123', 'size': 16 * 2**30}
    t = pan._shell_mtime(f)
    check('a shell\'s time is the same in every conversion', t == pan._shell_mtime(dict(f)))
    check('another upload (id) or size: another time', t != pan._shell_mtime({'id': 'abc124', 'size': f['size']}) and t != pan._shell_mtime({'id': 'abc123', 'size': f['size'] + 1}))
    p = os.path.join(W, 'shell.nsp'); open(p, 'wb').close(); os.utime(p, ns=(t, t))
    check('a shell\'s time is one the file takes', os.stat(p).st_mtime_ns == t, os.stat(p).st_mtime_ns)

    # ---- an extraction made from shells under an older time is taken again (the engine's own key and identity) ----
    repo, app_id, name = Path(ENGINE), 0x0100F2C0115B6000, 'v786432'
    G = Path(W) / 'game'; G.mkdir()
    base, upd = G / 'base.nsp', G / 'update.nsp'
    base.write_bytes(pfs0(['0123456789abcdef0123456789abcdef.nca', 'fedcba9876543210fedcba9876543210.cnmt.nca']))
    upd.write_bytes(pfs0(['11111111111111111111111111111111.nca', '22222222222222222222222222222222.cnmt.nca']))
    for q in (base, upd): os.utime(q, ns=(1_700_000_000_123_456_789, 1_700_000_000_123_456_789))   # the time of the last conversion's shells
    dst = G / '0100F2C0115B6000_build' / 'extract' / name
    (dst / 'ExeFS').mkdir(parents=True); (dst / 'ExeFS' / 'main').write_bytes(b'NSO0'); (dst / 'html').mkdir()
    (dst / 'RomFS.img').write_bytes(os.urandom(4096))
    flags = eng.extract_flags(app_id)
    old_key = eng.extraction_key(repo, 'program', (base, upd), flags)
    (dst / 'extract.key').write_text(f'{old_key}\n304,250 files, 15.9 GB\n')
    (dst / 'html.key').write_text(f'{eng.extraction_key(repo, "html pages", (base, upd), flags)}\n')
    ident = eng.image_identity(app_id, name, base, upd) | {'bytes': 4096, 'sha256': '0' * 64}
    (dst / 'RomFS.img.id').write_text(json.dumps(ident, sort_keys=True) + '\n')
    for q in (base, upd):   # this conversion's shells: another time
        t = pan._shell_mtime({'id': q.name, 'size': q.stat().st_size}); os.utime(q, ns=(t, t))
    new_key = eng.extraction_key(repo, 'program', (base, upd), flags)
    check('the shells\' new time changes the engine\'s key (it would extract the game again)', new_key != old_key and eng.reused(dst / 'extract.key', new_key) is None)

    def adopt(shells=True):
        nupmap.SHELLS.clear()
        if shells:
            for q in (base, upd): s = q.stat(); nupmap.SHELLS.add((s.st_dev, s.st_ino))
        out = io.StringIO()
        with contextlib.redirect_stdout(out): ipa._adopt(eng, dst, name, base, upd, app_id, repo)
        return out.getvalue()

    def reset():
        (dst / 'extract.key').write_text(f'{old_key}\n304,250 files, 15.9 GB\n')
        (dst / 'html.key').write_text('old\n')
        (dst / 'RomFS.img.id').write_text(json.dumps(ident, sort_keys=True) + '\n')
        (dst / ipa.NXSHA).unlink(missing_ok=True)

    reset(); out = adopt(shells=False)
    check('packages on the iPad (not shells): the engine\'s rule stands', eng.reused(dst / 'extract.key', new_key) is None and not out, out)
    reset(); (dst / ipa.NXSHA).write_text('0123456789abcdef\n'); out = adopt()
    check('another nx_extract made it: extracted again, as the engine does', eng.reused(dst / 'extract.key', new_key) is None and not out, out)
    reset(); (dst / 'RomFS.img.id').write_text(json.dumps(ident | {'contents': [['00' * 16], []]}, sort_keys=True)); out = adopt()
    check('other contents in the packages (another dump): extracted again', eng.reused(dst / 'extract.key', new_key) is None and not out, out)
    reset(); (dst / 'RomFS.img.id').write_text(json.dumps(ident | {'allow_damaged': True}, sort_keys=True)); out = adopt()
    check('made letting damaged files through: extracted again', eng.reused(dst / 'extract.key', new_key) is None, out)
    reset(); (dst / 'RomFS.img.id').write_text(json.dumps(ident | {'bytes': 4095}, sort_keys=True)); out = adopt()
    check('an image of another size: extracted again', eng.reused(dst / 'extract.key', new_key) is None, out)
    reset(); out = adopt()
    check('same contents, same nx_extract: the engine reuses the extraction', eng.reused(dst / 'extract.key', new_key) == '304,250 files, 15.9 GB' and '接着用' in out, out)
    check('its offline pages too', eng.reused(dst / 'html.key', eng.extraction_key(repo, 'html pages', (base, upd), flags)) is not None)
    reset(); (dst / ipa.NXSHA).write_text(eng.nx_extract_source_sha(repo) + '\n'); out = adopt()
    check('made by this nx_extract (its mark): reused', eng.reused(dst / 'extract.key', new_key) is not None and '接着用' in out, out)
    out = adopt()
    check('a key that already matches: nothing to say', not out, out)

    # ---- the hooks: extract marks its nx_extract; the pipeline's start deletes the local cache ----
    seen = []
    def fake_extract(nx, keys, ex, name, base, upd, logs, app, repo, marker=None): seen.append(name); return ex / name
    def fake_run(args, repo, prepare_xcode, platform, *, g=None, xcode_projects=None): seen.append('run'); return 7
    def fake_other(args, g, first=None, *, provisional=False): seen.append('other'); return {}
    fb = types.SimpleNamespace(extract=fake_extract, _run_build_pipeline=fake_run, other_programs=fake_other, extract_flags=eng.extract_flags, extraction_key=eng.extraction_key,
                               nx_extract_source_sha=eng.nx_extract_source_sha, image_identity=eng.image_identity)
    real_sig = inspect.signature(fake_run)
    ipa._cloud_extract(fb)
    check('the pipeline keeps its signature (call_pipeline passes arguments by it)', inspect.signature(fb._run_build_pipeline) == real_sig, inspect.signature(fb._run_build_pipeline))
    (dst / ipa.NXSHA).unlink(missing_ok=True)
    with contextlib.redirect_stdout(io.StringIO()): r = fb.extract(None, None, dst.parent, name, base, upd, None, app_id, repo)
    check('an extraction is marked with its nx_extract', r == dst and (dst / ipa.NXSHA).read_text().strip() == eng.nx_extract_source_sha(repo))

    C = os.path.join(W, 'nsp', pan.CACHE_DIR); os.makedirs(os.path.dirname(C))
    v = pan.Vfs(C); v.B = B; v.AHEAD = 0
    v.add('g.nsp', 'f1', len(cloud)); v._url = lambda rel, api, stale=None: 'https://cos/x'
    other = os.path.join(C, 'archive.bin'); open(other, 'wb').write(b'x' * 100)   # an unpacked archive's cache (CloudFile) shares the folder
    got = v._read('g.nsp', v.files['g.nsp'], 0, 6 * B)
    check('reading fills the local cache', got == cloud[:6 * B] and v.cached_bytes() == 6 * B, v.cached_bytes())
    pan.VFS = v; calls.clear()
    class Prof(dict): pass
    multi, one = Prof(programs='1 x 2 y'), Prof()
    with contextlib.redirect_stdout(io.StringIO()): fb._run_build_pipeline(args=types.SimpleNamespace(in_programs=None), repo=2, prepare_xcode=3, platform=4, g=multi)
    check('a game of several programs: the cache stays while the others are extracted', os.path.exists(v._cache_path('g.nsp')) and seen[-1] == 'run')
    with contextlib.redirect_stdout(io.StringIO()): fb._run_build_pipeline(args=types.SimpleNamespace(in_programs={'program_of': 1}), repo=2, prepare_xcode=3, platform=4, g=one)
    with contextlib.redirect_stdout(io.StringIO()): fb.other_programs(types.SimpleNamespace(in_programs={'program_of': 1}), one)
    check('… and while one of them is built', os.path.exists(v._cache_path('g.nsp')))
    out = io.StringIO()
    with contextlib.redirect_stdout(out): r = fb.other_programs(types.SimpleNamespace(in_programs=None), multi)
    check('… then, once the first program\'s build has made the others, deleted', not os.path.exists(v._cache_path('g.nsp')) and seen[-1] == 'other' and '本机缓存删掉' in out.getvalue(), out.getvalue())
    v.close(); calls.clear()
    v = pan.Vfs(C); v.B = B; v.AHEAD = 0
    v.add('g.nsp', 'f1', len(cloud)); v._url = lambda rel, api, stale=None: 'https://cos/x'
    v._read('g.nsp', v.files['g.nsp'], 0, 6 * B); pan.VFS = v; calls.clear()
    out = io.StringIO()
    with contextlib.redirect_stdout(out): r = fb._run_build_pipeline(args=types.SimpleNamespace(in_programs=None), repo=2, prepare_xcode=3, platform=4, g=one)
    check('the pipeline runs on', r == 7 and seen[-1] == 'run')
    check('once extracted: the cache of the cloud files is deleted', not os.path.exists(v._cache_path('g.nsp')) and not os.path.exists(v._cache_path('g.nsp') + '.map'))
    check('the other cache in the folder stays', os.path.isfile(other))
    check('it says how much was freed', '本机缓存删掉' in out.getvalue() and 'iPad 现在还有' in out.getvalue(), out.getvalue())
    check('nothing counted as kept for the next conversion', v.cached_bytes() == 0)
    v.cache.clear()   # the blocks in memory gone too (48 of them are kept)
    got = v._read('g.nsp', v.files['g.nsp'], 0, 2 * B + 3)
    check('reading still works, from the cloud', got == cloud[:2 * B + 3] and calls == [0, 1, 2], calls)
    check('and no longer writes a cache', not os.path.exists(v._cache_path('g.nsp')))
    out = io.StringIO()
    with contextlib.redirect_stdout(out): fb._run_build_pipeline(1, 2, 3, 4)
    check('a second call: nothing more to say', '缓存' not in out.getvalue(), out.getvalue())
    v.close(); pan.VFS = None

    v = pan.Vfs(C); v.B = B; v.AHEAD = 0; v.add('g.nsp', 'f1', len(cloud)); v._url = lambda rel, api, stale=None: 'https://cos/x'
    v._read('g.nsp', v.files['g.nsp'], 0, B); v.close()
    v = pan.Vfs(C); v.B = B; v.add('g.nsp', 'f1', len(cloud))
    check('without the pipeline (a failure while extracting): the cache stays for the next conversion', v.kept == B, v.kept)
    v.close()

    # ---- the space check counts the cache while extracting ----
    S = 2**30
    N = os.path.join(W, 'spc'); os.makedirs(N)
    with open(os.path.join(N, 'game.nsp'), 'wb') as o: o.truncate(S)
    v = pan.Vfs(os.path.join(N, pan.CACHE_DIR)); v.add('game.nsp', 'id9', S); pan.VFS = v
    out = io.StringIO()
    with contextlib.redirect_stdout(out): app._space(N)
    check('space: the game, the cache while extracting and the engine\'s 6 GB', '至少要 8.0 GB' in out.getvalue(), out.getvalue().strip())
    v.close(); pan.VFS = None
    out = io.StringIO()
    with contextlib.redirect_stdout(out): app._space(N)
    check('space: a game on the iPad, the game and 6 GB', '至少要 7.0 GB' in out.getvalue(), out.getvalue().strip())

    # ---- the failure reason ----
    tail = ('{"ev": "say", "msg": "[RED] less than 5 GB free on the volume of /private/var/mobile/Containers/Data/Application/X/Documents/塞尔达传说 王国之泪", "t": 1}\n'
            '边读边转：从云盘读了 16.46 GB（转换程序读了 1081669 次）\n')
    title, detail = why.explain(tail, 1)
    check('"less than 5 GB free on the volume": the iPad\'s space', title == 'iPad 空间不够', (title, detail))
finally:
    pan.say, pan.http = real_say, real_http
    nupmap.SHELLS.clear()
    shutil.rmtree(W, ignore_errors=True)

print(f'{len(fails)} failed' if fails else 'all passed')
sys.exit(1 if fails else 0)
