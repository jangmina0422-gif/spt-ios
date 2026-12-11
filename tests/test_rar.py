#!/usr/bin/env python3
# nxios.rar / nxios.unpack on real RAR archives made with RARLAB's rar: RAR5 / RAR4, stored / compressed / solid, data encrypted,
# names encrypted too, Chinese names and passwords, a password in the archive comment, a self-extracting .exe whose archive starts
# after 5 MB (UnRAR's own limit was 4 MB), multi-volume archives (.partN.rar / .r00, the first one inside an .exe, the others found in its folder;
# a missing volume named), and a wrong password (NeedPassword).
# UNRAR_LIB=<unrar/build.sh host output> RAR_BIN=<rar> [RAR4_BIN=<rar 6.x: RAR 7 no longer makes RAR4 archives>] python3 tests/test_rar.py
import os, random, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'pyios'))
from nxios import rar, unpack   # noqa: E402

LIB, RAR, RAR4 = os.environ['UNRAR_LIB'], os.environ['RAR_BIN'], os.environ.get('RAR4_BIN')
fails = []


class F:   # what pan.CloudFile gives: read_at only
    def __init__(self, p): self.fh, self.reads, self.bytes = open(p, 'rb'), 0, 0
    def read_at(self, off, n):
        self.fh.seek(off); b = self.fh.read(n); self.reads += 1; self.bytes += len(b); return b


def check(name, cond, extra=''):
    print(('ok   ' if cond else 'FAIL ') + name + (f'  ({extra})' if extra else ''), flush=True)
    if not cond: fails.append(name)


def make_src(d):
    rnd = random.Random(7)
    files = {
        'Game [0100000000010000][v0].nsp': b'PFS0' + rnd.randbytes(3 << 20),
        '子文件夹/更新 [0100000000010800][v65536].nsp': b'PFS0' + bytes(1 << 20) + rnd.randbytes(1 << 20),
        '说明.txt': '解压后把游戏文件拷进去\n'.encode() * 50,
    }
    for n, b in files.items():
        p = os.path.join(d, n); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'wb') as f: f.write(b)
    os.makedirs(os.path.join(d, '空文件夹'), exist_ok=True)
    return files


def build(work, src, name, opts, comment=None):
    out = os.path.join(work, name)
    args = [RAR4 if '-ma4' in opts else RAR, 'a', '-r', '-idq', '-ep1', *opts]
    if comment is not None:
        cf = os.path.join(work, name + '.cmt'); open(cf, 'w', encoding='utf-8').write(comment); args.append('-z' + cf)
    subprocess.run(args + [out, os.path.join(src, '*')], check=True)
    return out


def sfx(work, arc, name, junk):   # a Windows stub in front of the archive: strings, and then the archive
    rnd = random.Random(1)
    out = os.path.join(work, name)
    with open(out, 'wb') as o:
        o.write(b'MZ' + rnd.randbytes(junk // 2) + 'GetProcAddress\0LoadLibraryW\0Setup.exe\0'.encode() + rnd.randbytes(junk - junk // 2))
        o.write(open(arc, 'rb').read())
    return out


def run(work, files, name, path, passwords=('nope', 'wrong'), expect_err=None, msg='', folder=None):
    """folder：同一个文件夹里的其他文件（分卷压缩包的其余各卷）"""
    dest = os.path.join(work, 'out-' + name); shutil.rmtree(dest, ignore_errors=True); os.makedirs(dest)
    f = F(path); size = os.path.getsize(path)
    vols = rar.Volumes(os.path.basename(path), lambda: [{'name': os.path.basename(p), 'size': os.path.getsize(p), 'path': p} for p in folder or []],
                       lambda x: F(x['path']), lambda m: None)
    try:
        out = unpack.unpack(f, size, dest, list(passwords), None, LIB, vols)
    except Exception as e:
        check(name, expect_err is not None and isinstance(e, expect_err) and msg in str(e), f'{type(e).__name__}: {e}'); return
    if expect_err: check(name, False, f'expected {expect_err.__name__}, got {len(out)} files'); return
    got = {}
    for d, ds, fs in os.walk(dest):
        for n in fs: got[os.path.relpath(os.path.join(d, n), dest).replace(os.sep, '/')] = open(os.path.join(d, n), 'rb').read()
    want = {}
    for n, b in files.items():   # unpack() moves game files in subfolders to the top
        want[os.path.basename(n) if n.lower().endswith(unpack.GAME_EXTS) else n] = b
    check(name, got == want and not any(n.endswith('.unpacking') for n in got),
          f'{len(got)} files, read {f.bytes / 2**20:.1f} MB of {size / 2**20:.1f} MB in {f.reads} reads' if got == want else f'got {sorted(got)} want {sorted(want)}')


def main():
    work = tempfile.mkdtemp(prefix='rartest-')
    src = os.path.join(work, 'src'); os.makedirs(src)
    files = make_src(src)
    try:
        run(work, files, 'rar5 stored', build(work, src, 'a.rar', ['-m0']))
        run(work, files, 'rar5 compressed solid', build(work, src, 'b.rar', ['-m5', '-s']))
        run(work, files, 'rar5 data password', build(work, src, 'c.rar', ['-m1', '-pabc123']), passwords=['x', 'y', 'abc123', 'z'])
        run(work, files, 'rar5 Chinese password, names encrypted', build(work, src, 'd.rar', ['-m0', '-hp游戏仓库']), passwords=['nope', '游戏仓库'])
        if RAR4:
            run(work, files, 'rar4 data password (no check value)', build(work, src, 'e.rar', ['-ma4', '-m0', '-pns.nsyxck.com']),
                passwords=['wrong1', 'ns.nsyxck', 'ns.nsyxck.com'])
            run(work, files, 'rar4 compressed, data password', build(work, src, 'e2.rar', ['-ma4', '-m3', '-pzz9']), passwords=['wrong1', 'zz', 'zz9'])
            run(work, files, 'rar4 compressed solid, names encrypted', build(work, src, 'f.rar', ['-ma4', '-m3', '-s', '-hpQwerty']), passwords=['a', 'Qwerty'])
            run(work, files, 'sfx, rar4', sfx(work, build(work, src, 'h.rar', ['-ma4', '-m2']), 'h.exe', 300 << 10))
        else: print('skip RAR4 (no RAR4_BIN)')
        c = build(work, src, 'g.rar', ['-m0', '-pzzpw42'], comment='Path=Game\nSilent=1\nOverwrite=1\n本游戏由 NS游戏仓库 分享\n解压密码：zzpw42\n')
        run(work, files, 'sfx 5 MB stub, password in the comment', sfx(work, c, 'g.exe', 5 << 20), passwords=['nope'])
        run(work, files, 'wrong password only', build(work, src, 'i.rar', ['-m0', '-psecret']), passwords=['nope'], expect_err=unpack.NeedPassword)
        def parts(stem):
            import glob
            return sorted(glob.glob(os.path.join(work, stem + '.part*.rar')) + glob.glob(os.path.join(work, stem + '.r[0-9][0-9]')))
        build(work, src, 'j.rar', ['-m0', '-v1m']); j = parts('j')
        run(work, files, f'rar5 {len(j)} volumes', j[0], folder=j[1:])
        build(work, src, 'k.rar', ['-m1', '-v1m', '-pvol9']); k = parts('k')
        run(work, files, 'sfx first volume (.exe) + .partN.rar, password', sfx(work, k[0], 'k.exe', 300 << 10), passwords=['x', 'vol9'], folder=k)
        run(work, files, 'missing volume named', j[0], folder=j[1:2], expect_err=unpack.UnpackError, msg='缺第 3 卷（文件名一般是「j.part3.rar」）')
        if RAR4:
            build(work, src, 'n.rar', ['-ma4', '-m0', '-v1m', '-vn']); n = parts('n')
            run(work, files, f'rar4 old-style volumes (.exe + {len(n)} .rNN)', sfx(work, os.path.join(work, 'n.rar'), 'n.exe', 200 << 10), folder=n)
        # comment_passwords
        cp = rar.comment_passwords('Setup=x.exe\n解压密码：【ns.nsyxck.com】\nPassword = Abc_1\n欢迎 光临')
        check('comment passwords', cp[:2] == ['ns.nsyxck.com', 'Abc_1'] and 'Setup=x.exe' not in cp, repr(cp[:6]))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
