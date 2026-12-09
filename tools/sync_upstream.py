# Copies nxnative (MIT, in the Switch tool's s2/nxnative) into upstream/nxnative/: what the iPhone converter app runs (scripts/, dm/ minus the Android port and tests)
# and what the cloud builds of the host compile. Prebuilt binaries are left out (the app has them as dylibs), and so is anything that looks like keys.
# Usage: python tools/sync_upstream.py [s2/nxnative folder]
import os, shutil, sys
SRC = sys.argv[1] if len(sys.argv) > 1 else r'D:\NX2\Switch移植工具\tools\s2\nxnative'
DST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'upstream', 'nxnative')
PARTS = ['LICENSE', 'scripts', 'dm']
SKIP_DIRS = {'__pycache__', 'gen', 'tests', 'bin', 'obj', 'android', '.git', '.vs'}
SKIP_EXT = ('.a', '.dll', '.so', '.exe', '.pdb', '.dylib', '.nupkg', '.keys', '.DS_Store', '.pyc', '.ipa', '.nsp', '.xci')
def ignore(d, names):
    return [x for x in names if x in SKIP_DIRS or x.endswith(SKIP_EXT) or '.orig' in x or 'keys' in x.lower() and not x.endswith(('.py', '.md'))]
shutil.rmtree(DST, ignore_errors=True)
for p in PARTS:
    s, d = os.path.join(SRC, p), os.path.join(DST, p)
    if os.path.isdir(s): shutil.copytree(s, d, ignore=ignore)
    else: os.makedirs(os.path.dirname(d), exist_ok=True); shutil.copy2(s, d)
n = size = 0; big = []
for r, ds, fs in os.walk(DST):
    for f in fs:
        z = os.path.getsize(os.path.join(r, f)); n += 1; size += z
        if z > 5 << 20: big.append(f'{z >> 20} MB {os.path.relpath(os.path.join(r, f), DST)}')
print(f'{n} files, {size >> 20} MB → {DST}')
for b in big: print('  large:', b)
