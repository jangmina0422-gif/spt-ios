#!/usr/bin/env python3
# The app's name from control.nacp. Doraemon Story of Seasons (01002C100E414000, its HK update 1.1.1) stopped after the update's extraction: "no game name in the base extraction".
# The engine's nacp.name takes the first non-empty title and gives up when it is not str.isprintable(), which a full-width space (U+3000) or a no-break space is not to Python,
# and Japanese and Chinese titles have them. nxios.ipa's wrapper:
#   · reads the names with those spaces as spaces (and leaves out names with control characters), in the converter's language order, then any language with a name;
#   · with no name at all (or no control.nacp), names the app after the game's folder, and says so, rather than stop the conversion.
# python3 tests/test_app_name.py
import os, struct, sys, tempfile, types, zlib, contextlib, io
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'pyios'))
sys.path.insert(0, os.path.join(ROOT, 'upstream', 'nxnative', 'dm', 'tools'))
import nacp   # noqa: E402  the engine's
from nxios import ipa, app   # noqa: E402
fails = []


def check(name, cond, extra=''):
    print(('ok   ' if cond else 'FAIL ') + name + (f'  ({extra})' if extra else ''), flush=True)
    if not cond: fails.append(name)


def make_nacp(names, compressed=False):   # names: {language index: name}
    area = bytearray(0x300 * (32 if compressed else 16))
    for i, n in names.items(): b = n.encode('utf-8'); area[i * 0x300:i * 0x300 + len(b)] = b
    d = bytearray(0x4000)
    if compressed:
        c = zlib.compressobj(9, zlib.DEFLATED, -15); z = c.compress(bytes(area)) + c.flush()
        d[:2] = struct.pack('<H', len(z)); d[2:2 + len(z)] = z
    else: d[:0x3000] = area
    return bytes(d)


D = tempfile.mkdtemp(prefix='app-name-')
game, base = Path(D) / 'game', Path(D) / 'extract' / 'v458752'
game.mkdir(); base.mkdir(parents=True)
folder = os.path.join(D, '哆啦A梦 大雄的牧场物语 Doraemon Story of Seasons')

def wrapper(lang='zh-Hans'):
    b = types.SimpleNamespace(nacp=nacp, _nxios_lang=lang, LANG_NEAR={}, _nxios_nsp_dir=folder)
    b.extracted_app_name = lambda r, c, g, bs, p='': r or c or nacp.name(Path(g) / 'control.nacp') or nacp.name(Path(bs) / 'control.nacp') or p   # the engine's
    ipa._app_name(b)
    return b

asian = make_nacp({2: 'ドラえもん　のび太の牧場物語', 13: '哆啦A夢　大雄的牧場物語', 14: '哆啦A梦　大雄的牧场物语'})
(base / 'control.nacp').write_bytes(asian)
check("the engine's own reading finds no name (as on the iPad)", nacp.name(base / 'control.nacp') == '')
b = wrapper()
check('the wrapper reads it, full-width space as a space', b.extracted_app_name('', '', game, base) == '哆啦A梦 大雄的牧场物语')
check('in the language converted to (Japanese)', wrapper('ja').extracted_app_name('', '', game, base) == 'ドラえもん のび太の牧場物語')
check('a language without a name: the order, then any', wrapper('ko').extracted_app_name('', '', game, base) == '哆啦A梦 大雄的牧场物语')
(base / 'control.nacp').write_bytes(make_nacp({12: '도라에몽 목장 이야기'}))
check('only a name in another language (Korean, a no-break space)', wrapper().extracted_app_name('', '', game, base) == '도라에몽 목장 이야기')
(base / 'control.nacp').write_bytes(make_nacp({0: 'Bad\x01Name', 14: '哆啦A梦 牧场物语'}))
check('a name with a control character is left out', wrapper('en-US').extracted_app_name('', '', game, base) == '哆啦A梦 牧场物语')
(base / 'control.nacp').write_bytes(make_nacp({14: '哆啦A梦　牧场物语'}, compressed=True))
check('a compressed title area (newer SDKs)', wrapper().extracted_app_name('', '', game, base) == '哆啦A梦 牧场物语')
check('a name given in the settings wins', wrapper().extracted_app_name('我的名字', '', game, base) == '我的名字')

(base / 'control.nacp').write_bytes(make_nacp({}))
out = io.StringIO()
with contextlib.redirect_stdout(out): got = wrapper().extracted_app_name('', '', game, base)
check('no name in control.nacp: the folder name', got == '哆啦A梦 大雄的牧场物语 Doraemon Story of Seasons', got)
check('and it says why', '文件在，名字都是空的或读不出来' in out.getvalue(), out.getvalue())
os.remove(base / 'control.nacp')
out = io.StringIO()
with contextlib.redirect_stdout(out): got = wrapper().extracted_app_name('', '', game, base)
check('no control.nacp: the folder name', got == '哆啦A梦 大雄的牧场物语 Doraemon Story of Seasons' and '没有这个文件' in out.getvalue(), out.getvalue())
check('the engine profile name still comes before the folder', wrapper().extracted_app_name('', '', game, base, 'Kirby') == 'Kirby')

p = Path(D) / 'c.nacp'; p.write_bytes(asian)
check('the folder rename (app._nacp_name) reads it too', app._nacp_name(str(p)) == '哆啦A梦 大雄的牧场物语')

import shutil
shutil.rmtree(D, ignore_errors=True)
print('all passed' if not fails else f'{len(fails)} failed: {fails}')
sys.exit(1 if fails else 0)
