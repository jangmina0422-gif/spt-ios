# nxios.pack: what dm/ios/tools/build_ipa.sh does on a Mac (xcodegen + xcodebuild + pack_ipa.py), on the iPhone: the host compiled and linked by nxcc, the bundle assembled here.
import os, sys


def bash(p):
    a = p.argv[1:]
    if a and a[0].endswith('build_ipa.sh'):
        return build(p, a[1:])
    print(f'nxios: bash is not available ({" ".join(a)[:200]})', file=sys.stderr); return 127


def build(p, args):
    env = p.env
    keys = ('GAME', 'W', 'PATCHED', 'ROMFS', 'MSL_IOS', 'GFXAPI', 'DM_DISPLAY_NAME', 'DM_BUNDLE_ID', 'AOC', 'DM_LANG', 'DM_APP_VERSION', 'DM_ICON', 'DM_SHOW_FPS', 'DM_GAMES_DIR', 'DM_GAMES_FIRST')
    print('nxios pack: ' + ' '.join(args))
    for k in keys: print(f'  {k}={env.get(k, "")}')
    print('nxios pack: not written yet', file=sys.stderr)
    return 1
