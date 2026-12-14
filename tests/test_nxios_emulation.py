#!/usr/bin/env python3
# The iPhone's process emulation (nxios.proc, nxios.tools) under the engine's own code, on a Linux or Mac test bed: what each game so far needed, so a
# new game does not find the same kind of gap again.
#   conversions in one app session: a fresh import of the engine (dmsh_facts reads the game's table at import), tool_lock's own check kept
#   exec: patch_nso.py restarts itself with os.execve (a game whose code needs a far front); getpid: each process its own number
#   process groups: proc_group.run_parallel / Group (straggler check) with emulated pids
#   Capstone: one handle per thread (the rewriter's pool is threads here; a shared handle decodes wrongly)
#   commands: zstd -d -c (shader_split.py nlg4_unzs), clang++ (lzham.py: an error, not a crash), xattr -p, communicate with large input and output
# python3.14 tests/test_nxios_emulation.py   (3.14: compression.zstd, as the app's Python)
import os, shutil, subprocess, sys, tempfile, threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGINE = os.path.join(ROOT, 'upstream', 'nxnative')
sys.path[:0] = [os.path.join(ROOT, 'pyios'), os.path.join(ENGINE, 'dm', 'tools')]
from nxios import proc, ipa, tools   # noqa: E402,F401  (tools registers the command handlers)
proc.install()
fails = []


def check(name, cond, extra=''):
    print(('ok   ' if cond else 'FAIL ') + name + (f'  ({extra})' if extra else ''), flush=True)
    if not cond: fails.append(name)


W = tempfile.mkdtemp(prefix='nxios-emu-')
try:
    # ---- two conversions in one app session read each one's own game ----
    RT = os.path.join(W, 'rt'); os.makedirs(os.path.join(RT, 's2'))
    os.symlink(ENGINE, os.path.join(RT, 's2', 'nxnative'))   # a link, as a test bed may have: the purge matches the real path too
    T = os.path.join(RT, 's2', 'nxnative', 'dm', 'gfx', 'tools'); sys.path.insert(0, T)
    games = sorted(g for g in os.listdir(os.path.join(ENGINE, 'dm', 'games')) if len(g) == 16)[:2]
    if len(games) == 2:
        os.environ['DM_GAME'] = games[0]
        import dmsh_facts; a = dmsh_facts.TABLE
        os.environ['DM_GAME'] = games[1]
        dropped = ipa._fresh_engine(RT)
        import dmsh_facts; b = dmsh_facts.TABLE   # noqa: F811
        check('a second conversion imports the engine afresh', dropped > 0 and a != b, f'{dropped} modules dropped')
    else: print('skip: fewer than two games in dm/games')

    # ---- exec: the same process, now the new program ----
    again = os.path.join(W, 'again.py')
    with open(again, 'w') as f: f.write(r'''
import os, sys
if os.environ.get('AGAIN') != '1':
    print('first', os.getpid(), flush=True)
    os.execve(sys.executable, [sys.executable] + sys.argv, dict(os.environ, AGAIN='1'))
    print('BAD: exec returned')
print('second', os.getpid(), *sys.argv[1:], flush=True)
sys.exit(3)
''')
    r = subprocess.run([sys.executable, again, 'x', 'y'], capture_output=True, text=True)
    lines = r.stdout.split('\n')
    check('os.execve restarts the emulated process (patch_nso.py)', r.returncode == 3 and len(lines) >= 2 and lines[0].split()[0] == 'first' and lines[1].split()[2:] == ['x', 'y']
          and lines[0].split()[1] == lines[1].split()[1], repr(r.stdout + r.stderr)[-300:])
    check('an emulated process has its own pid', int(lines[0].split()[1]) >= proc.BASE, lines[0])
    check('the app keeps its real pid', os.getpid() == proc._real_getpid())
    r = subprocess.run([sys.executable, '-c', 'import sys; print(([sys.executable] + sys.argv)[1:], (sys.argv * 2)[1:])', 'q'], capture_output=True, text=True)
    check('sys.argv adds and repeats like a list', r.stdout.strip() == "['-c', 'q'] ['q', '-c', 'q']", r.stdout + r.stderr)

    # ---- process groups ----
    import proc_group, signal
    done = []
    proc_group.run_parallel(['a', 'b', 'c'], 2, lambda it: [sys.executable, '-c', f'print("job {it}")'], lambda it: os.path.join(W, f'log-{it}.txt'),
                            on_done=done.append)   # on_done(number of jobs finished)
    logs = [open(os.path.join(W, f'log-{it}.txt')).read().strip() for it in 'abc']
    check('proc_group.run_parallel runs every job', sorted(done) == [1, 2, 3] and logs == ['job a', 'job b', 'job c'], f'{done} {logs}')
    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(0.3)'], start_new_session=True)
    os.killpg(p.pid, 0); same = os.getpgid(p.pid) == p.pid; p.wait()
    try: os.killpg(p.pid, 0); gone = False
    except ProcessLookupError: gone = True
    check('an emulated process group lives as long as its process', same and gone)
    with proc_group.Group([sys.executable, '-c', 'import subprocess,sys; subprocess.Popen([sys.executable,"-c","import time; time.sleep(1)"])'], grace=0.2, drain=0.3) as g:
        g.finish()
    check('a straggler is still found', bool(g.stragglers))

    # ---- commands ----
    try:
        from compression import zstd as z
        raw = os.urandom(1000) * 300
        frames = z.compress(raw[:150000]) + z.compress(raw[150000:])
        out = subprocess.run(['zstd', '-d', '-c', '-q'], input=frames, capture_output=True, check=True).stdout
        check('zstd -d -c: frames on standard input (shader_split.py)', out == raw, f'{len(out)} bytes')
        src = os.path.join(W, 'x.bin'); open(src, 'wb').write(raw)
        subprocess.run(['zstd', '-q', '-19', src], check=True); os.remove(src)
        subprocess.run(['zstd', '-d', '-q', src + '.zst'], check=True)
        check('zstd file to file', open(src, 'rb').read() == raw)
    except ImportError: print('skip: no compression.zstd (Python 3.14 has it)')
    sys.path.insert(0, os.path.join(ENGINE, 'dm', 'gfx', 'tools'))
    import lzham
    old_tmp = tempfile.tempdir; tempfile.tempdir = os.path.join(W, 'tmp'); os.makedirs(tempfile.tempdir)
    try: lzham._build_dylib(); err = None
    except ValueError as e: err = str(e)
    except BaseException as e: err = f'{type(e).__name__}: {e}'
    finally: tempfile.tempdir = old_tmp
    check('lzham: no compiler is an error the caller handles (ValueError), not a crash', err is not None and not err.startswith(('FileNotFoundError', 'OSError')), err)
    r = subprocess.run(['xattr', '-p', 'user.nxios-none', W], capture_output=True, text=True)
    check('xattr -p: a missing attribute is rc 1 (romfs_image.py keeps the name)', r.returncode == 1, r.stderr.strip())
    sys.path.insert(0, os.path.join(ENGINE, 'scripts'))
    import pack_dump   # cp -c: an APFS clone (Kirby and the Forgotten Land's RomFS image for its native defaults); on Linux the handler's copy
    src = os.path.join(W, 'img.bin'); data = os.urandom(300000); open(src, 'wb').write(data)
    dst = os.path.join(W, 'staged.bin'); pack_dump.clone(src, dst)
    check('cp -c (pack_dump.clone): a handler, the copy made', open(dst, 'rb').read() == data)
    open(dst, 'wb').write(b'old'); r = subprocess.run(['cp', '-c', src, dst], capture_output=True)
    check('cp -c replaces an existing target', r.returncode == 0 and open(dst, 'rb').read() == data, r.stderr)
    os.makedirs(os.path.join(W, 'into'), exist_ok=True); r = subprocess.run(['cp', src, os.path.join(W, 'into')], capture_output=True)
    check('cp into a folder', r.returncode == 0 and open(os.path.join(W, 'into', 'img.bin'), 'rb').read() == data)
    r = subprocess.run(['cp', '-c', os.path.join(W, 'nope'), dst], capture_output=True, text=True)
    check('cp of a missing file: rc 1 and why', r.returncode == 1 and 'nope' in r.stderr, r.stderr)
    r = subprocess.run(['cp', '-R', W, os.path.join(W, 'x')], capture_output=True, text=True)
    check('cp -R: not available, said', r.returncode == 1 and 'not available' in r.stderr, r.stderr)
    big = os.urandom(1 << 20)
    res = {}
    t = threading.Thread(target=lambda: res.update(r=subprocess.run(['zstd', '-q', '-c', '-1'], input=big, capture_output=True)), daemon=True); t.start(); t.join(30)
    check('communicate: 1 MB in and out without a deadlock', not t.is_alive() and res['r'].returncode == 0)
    try:   # the rewriter's workers are threads here: one Capstone object decoded from many threads at once (patch_nso.py in_parallel)
        import capstone, struct, random
        md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM); md.detail = True
        words = [0x7100051f, 0xb9400809, 0x885ffe68, 0x8809fe7f, 0x54ffffe1, 0x35ffffe8, 0xf9000be1, 0xa9bf7bfd]
        sig = lambda i: (i.mnemonic, i.op_str, [o.type for o in i.operands])
        ref = {w: sig(next(md.disasm(struct.pack('<I', w), 0x1000))) for w in words}
        wrong = []
        def dec(seed):
            r = random.Random(seed)
            for _ in range(5000):
                w = r.choice(words)
                if sig(next(md.disasm(struct.pack('<I', w), 0x1000))) != ref[w]: wrong.append(hex(w)); return
        ts = [threading.Thread(target=dec, args=(k,)) for k in range(8)]
        for t in ts: t.start()
        for t in ts: t.join()
        check('Capstone from 8 threads at once: every instruction decoded right (a handle per thread)', not wrong, f'{len(wrong)} wrong')
    except ImportError: print('skip: no capstone')
    try: subprocess.run(['nxios-no-such-program']); missing = False
    except FileNotFoundError: missing = True
    check('an unknown program is FileNotFoundError, as on a Mac', missing)

    # ---- a provisional profile from a base-only run, the folder now with an update: moved aside and surveyed again (Taiko) ----
    ipa.RT, ipa.REPO = __import__('pathlib').Path(W), __import__('pathlib').Path(ENGINE)
    sys.path.insert(0, os.path.join(ENGINE, 'scripts')); import build_ipa_from_nsp as eng
    G = os.path.join(W, 'game'); prof = os.path.join(G, '0100383012646000_build', 'profile')
    os.makedirs(os.path.join(prof, '0100383012646000')); open(os.path.join(prof, '0100383012646000', 'game.tsv'), 'w').close()
    runs = []
    def fake_main(args):   # the cached survey registers what the profile folder holds; the inputs have v0 and an update
        builds = {'v0': {}} if os.path.isdir(prof) else None
        if builds is None: os.makedirs(prof); builds = {'v0': {}, 'v262144': {}}   # the survey again
        runs.append(sorted(builds))
        runs.append(eng.provisional_version({'v0', 'v262144'}, builds, None, prof))
    real_main = eng.main; eng.main = fake_main
    try: rc = ipa.build(G, os.path.join(W, 'prod.keys'), os.path.join(W, 'out.ipa'))
    finally: eng.main = real_main
    check('a stale provisional profile is moved aside and the game surveyed again (update added)',
          rc == 0 and runs == [['v0'], ['v0', 'v262144'], 'v262144'] and os.path.isdir(prof + '.旧-v0'), f'rc {rc}, {runs}, {os.listdir(os.path.dirname(prof))}')
    open(os.path.join(prof + '.旧-v0', 'keep'), 'w').close()
    shutil.rmtree(prof); os.makedirs(os.path.join(prof, '0100383012646000'))
    try:
        eng.main = lambda args: eng.provisional_version({'v0', 'v262144'}, {'v0': {}}, None, prof)
        rc = ipa.build(G, os.path.join(W, 'prod.keys'), os.path.join(W, 'out.ipa'))
    finally: eng.main = real_main
    check('a second stale profile gets its own name; the first is kept', rc == 1 and os.path.isfile(os.path.join(prof + '.旧-v0', 'keep')) and os.path.isdir(prof + '.旧-v0-1'),
          f'rc {rc}, {os.listdir(os.path.dirname(prof))}')
    # ---- the home screen name: an Asian release (Korean, Traditional, Simplified only) is named in the conversion language, not Korean (the first entry) ----
    from pathlib import Path as _P
    ctl = bytearray(0x4000)
    for i, n in ((12, '태고의 달인'), (13, '太鼓之達人'), (14, '太鼓之达人')): ctl[i * 0x300:i * 0x300 + len(n.encode())] = n.encode()
    os.makedirs(os.path.join(W, 'ctl'), exist_ok=True); open(os.path.join(W, 'ctl', 'control.nacp'), 'wb').write(ctl)
    names = {}
    for lang in ('zh-Hans', 'zh-Hant', 'en-US', None):
        eng._nxios_lang = lang; names[lang] = eng.extracted_app_name(None, '', _P(W) / 'ctl', _P(W) / 'none')
    eng._nxios_lang = 'zh-Hans'
    check('the app name follows the conversion language, Chinese before the first entry (Korean)',
          names == {'zh-Hans': '太鼓之达人', 'zh-Hant': '太鼓之達人', 'en-US': '太鼓之达人', None: '太鼓之达人'} and eng.extracted_app_name('自己起的', '', _P(W) / 'ctl', _P(W)) == '自己起的', str(names))
    check('no build seed under ~/.local (iOS: Operation not permitted)', eng._persist_build_seed(*range(21)) is None)
    # ---- no heap check on the iPad: a virtual-address-memory game's guessed 128 MB heap region (Taiko no Tatsujin: SetHeapSize OOM: req 0x18000000 > cap 0x8000000) ----
    sys.path.insert(0, os.path.join(ENGINE, 'dm', 'games')); import profile_guess, game as gamemod
    eng.pg = profile_guess   # main imports it (global pg)
    hp = os.path.join(W, 'heap', '0100D9A005ED6000'); os.makedirs(hp)
    open(os.path.join(hp, 'game.tsv'), 'w').write('modules\tmain sdk\nmem_reserve\t0x140000000\nmem_alias\t0x118000000\nmem_stack\t0x10000000\napp_pool\t0xCD500000\nsys_resource\t0x10000000\n')
    hg = ipa._size_heap(eng, gamemod.Game(hp))
    cap = int(hg.get('mem_reserve'), 0) - int(hg.get('mem_alias'), 0) - int(hg.get('mem_stack'), 0) - 0x10000000   # hle_svc.c mem_init_once heap_cap
    check('the heap region holds the largest heap the game can ask for (app pool − 64 MB), the block as it was, at least 1 GB of alias',
          cap >= 0xCD500000 - 0x4000000 and cap >= 0x18000000 and hg.get('mem_reserve') == '0x140000000' and int(hg.get('mem_alias'), 0) >= 0x40000000 and eng.heap_checked(hg),
          f'heap {cap:#x}, alias {hg.get("mem_alias")}')
    before = open(os.path.join(hp, 'game.tsv')).read()
    check('the next conversion keeps it (stamped as checked)', eng.heap_checked(gamemod.Game(hp)) and ipa._size_heap(eng, gamemod.Game(hp)).get('mem_alias') == hg.get('mem_alias'), before[-200:])
    # ---- a DLC short of its trailing certificate (Taiko no Tatsujin): the scan pads the file it read and reads it again ----
    import struct as _st
    def _pfs(entries):
        names = b''.join(n.encode() + b'\0' for n, _ in entries); names += b'\0' * (-len(names) % 16)
        tab, off, no = b'', 0, 0
        for n, sz in entries: tab += _st.pack('<QQII', off, sz, no, 0); off += sz; no += len(n) + 1
        return b'PFS0' + _st.pack('<II', len(entries), len(names)) + b'\0' * 4 + tab + names + b'\0' * off
    S = os.path.join(W, 'scan'); os.makedirs(S)
    open(os.path.join(S, 'base.nsp'), 'wb').write(_pfs([('a.nca', 100)]))
    dlc = _pfs([('a.nca', 1000), ('b.cnmt.nca', 300), ('c.tik', 704), ('c.cert', 1792)]); open(os.path.join(S, '[DLC]炎.nsp'), 'wb').write(dlc[:-6])
    calls = []
    def fake_contents(paths):
        calls.append(sorted(p.name for p in paths)); out = {}
        for p in paths:
            if p.name == 'base.nsp': out[p] = [('Application', 0x0100D9A005ED6000, 0)]
            elif p.stat().st_size < len(dlc): out[p] = f'{p.name}: PFS0 entry 3 lies outside the package payload (offset 2004, size 1792, available {p.stat().st_size - 144})'
            else: out[p] = [('AddOnContent', 0x0100D9A005ED7001, 0)]
        return out
    app, fam = eng.scan_nsps(_P(S), fake_contents)
    check('a DLC short of its certificate is padded where the engine read it and counted (Taiko no Tatsujin)', len(fam['dlc']) == 1 and calls[-1] == ['[DLC]炎.nsp'], f'{calls} {fam["dlc"]}')
    check('a version asked for is the engine\'s own check (no move)', not os.path.exists(prof + '.旧-v0-2') and
          eng.provisional_version({'v0', 'v262144'}, {'v0': {}}, 'v0', prof) == 'v0')
finally:
    shutil.rmtree(W, ignore_errors=True)

print(f'{len(fails)} failed: {fails}' if fails else 'all passed')
sys.exit(1 if fails else 0)
