# Copies the part of nxnative (MIT, in the Switch tool's s2/nxnative) that the cloud builds of the iPhone host need into upstream/nxnative/:
# the host and graphics sources, the iOS app sources, the third-party code they compile, the profile tools and one game profile (for a compile check).
# Usage: python tools/sync_upstream.py [s2/nxnative folder]
import os, shutil, sys
SRC = sys.argv[1] if len(sys.argv) > 1 else r'D:\NX2\Switch移植工具\tools\s2\nxnative'
DST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'upstream', 'nxnative')
PARTS = ['LICENSE', 'dm/host', 'dm/gfx/gl', 'dm/gfx/metal', 'dm/gfx/nvn', 'dm/gfx/tex', 'dm/gfx/vk', 'dm/ios', 'dm/third_party/libvpx', 'dm/third_party/stb_vorbis',
         'dm/third_party/vulkan-headers', 'dm/third_party/bcdec', 'dm/games/game.py', 'dm/games/settings.py', 'dm/games/settings.tsv', 'dm/games/profile_guess.py',
         'dm/games/0100346017304000', 'dm/tools/nacp.py', 'dm/tools/make_ext_font.py']
SKIP = ('__pycache__', '.orig-srclib', '.orig', '.DS_Store')
shutil.rmtree(DST, ignore_errors=True)
n = 0
for p in PARTS:
    s, d = os.path.join(SRC, p), os.path.join(DST, p)
    if not os.path.exists(s): print('missing (skipped):', p); continue
    if os.path.isdir(s):
        shutil.copytree(s, d, ignore=lambda dirpath, names: [x for x in names if x.endswith(SKIP) or '.orig' in x or x in ('gen', 'tests')])
    else:
        os.makedirs(os.path.dirname(d), exist_ok=True); shutil.copy2(s, d)
import glob
for s in glob.glob(os.path.join(SRC, 'dm', 'gfx', '*.[ch]')):   # the graphics root's own sources (hle_vi.c ...: the Makefile's ../gfx/*.c)
    shutil.copy2(s, os.path.join(DST, 'dm', 'gfx', os.path.basename(s)))
for r, ds, fs in os.walk(DST): n += len(fs)
print(f'{n} files → {DST}')
