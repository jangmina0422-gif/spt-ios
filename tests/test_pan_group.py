#!/usr/bin/env python3
# nxios.pan: the cloud listing, one entry per game. A game's base, update and DLC in different folders (by the title ID in the file names, or by
# folder names: 本体 / 主体 / 更新 / 升级 / 补丁 / DLC), several games in one folder split apart, a collection folder ("Switch游戏") not taken for a game,
# an entry listed separately before (Taiko: "… · nsp主体" and "… · nsp升级v1.0.1") kept as the game's folder, and the files checked folder by folder.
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
def F(name, size=1 << 30):
    n[0] += 1; return {'id': f'id{n[0]}', 'name': name, 'size': size}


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
check('Switch Sports: the update goes with the base xci, not the 整合 one', len(g.get('Nintendo Switch运动 · xci本体', [])) == 2 and g.get('Nintendo Switch运动 · xci整合v1.5.0') == ['Switch Sports 整合.xci'])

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
    left = sorted(x for x in os.listdir(D) if x != pan.HOME)
    check('refresh: one folder for the game, the build cache kept', left == [T] and os.path.isdir(os.path.join(D, T, '0100383012646000_build', 'extract')), left)
    mk = json.load(open(os.path.join(D, T, pan.MARK)))
    got = pan.recheck(os.path.join(D, T), mk)
    check('conversion finds each file in its own folder', [f['dir'] for f in got['files']] == [f'{T}/nsp主体', f'{T}/nsp升级v1.0.1'], [f.get('dir') for f in got['files']])
finally: shutil.rmtree(D, ignore_errors=True)
print(f'{len(fails)} failed: {fails}' if fails else 'all passed')
sys.exit(1 if fails else 0)
