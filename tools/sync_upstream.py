# Copies the engine into upstream/nxnative/: what the iPhone converter app runs (scripts/, dm/ minus the Android port and tests) and what the cloud builds of the host compile.
# The engine is NX2Apple's (github.com/LNPANDY/NX2Apple, MIT): seedds/nxnative at NX2Apple's pin plus its patch queue, the same engine the Windows Switch tool builds IPAs with.
# Make the tree in an NX2Apple checkout: python3 tools/engine.py tree --out <folder>   (it writes .engine-id = <nxnative pin>-<patch series digest>)
# Prebuilt binaries are left out (the app has them as dylibs), and so is anything that looks like keys. Then tools/local_patches.py applies this repository's changes (on-device MSL).
# Usage: python tools/sync_upstream.py <engine tree folder>
import os, shutil, subprocess, sys
SRC = sys.argv[1]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DST = os.path.join(ROOT, 'upstream', 'nxnative')
PARTS = ['LICENSE', 'scripts', 'dm', '.engine-id', '.upstream-ref']
SKIP_DIRS = {'__pycache__', 'gen', 'tests', 'bin', 'obj', 'android', '.git', '.vs'}
SKIP_EXT = ('.a', '.dll', '.so', '.exe', '.pdb', '.dylib', '.nupkg', '.keys', '.DS_Store', '.pyc', '.ipa', '.nsp', '.xci')
SKIP_FILES = {('dmsh_xlate_bin', 'dmsh_xlate'), ('spirv_cross_bin', 'spirv-cross'), ('nx_extract_bin', 'nx_extract')}   # Mac executables: the app runs nxtools.dylib / nxspirv.dylib (nxios.ipa.setup writes placeholders)
def ignore(d, names):
    return [x for x in names if x in SKIP_DIRS or x.endswith(SKIP_EXT) or '.orig' in x or (os.path.basename(d), x) in SKIP_FILES
            or 'keys' in x.lower() and not x.endswith(('.py', '.md', '.h', '.c', '.m', '.swift', '.tsv'))]
shutil.rmtree(DST, ignore_errors=True)
for p in PARTS:
    s, d = os.path.join(SRC, p), os.path.join(DST, p)
    if not os.path.exists(s): print('missing (skipped):', p); continue
    if os.path.isdir(s): shutil.copytree(s, d, ignore=ignore)
    else: os.makedirs(os.path.dirname(d), exist_ok=True); shutil.copy2(s, d)
subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'local_patches.py'), DST], check=True)
# The A14 patch (graphics fixes, iPad rotation, Chinese launcher), then drop its .bak copies.
subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'apply_a14.py'), DST], check=True)
for r, ds, fs in os.walk(DST):
    for f in fs:
        if f.endswith('.bak'): os.remove(os.path.join(r, f))
n = size = 0; big = []
for r, ds, fs in os.walk(DST):
    for f in fs:
        z = os.path.getsize(os.path.join(r, f)); n += 1; size += z
        if z > 5 << 20: big.append(f'{z >> 20} MB {os.path.relpath(os.path.join(r, f), DST)}')
print(f'{n} files, {size >> 20} MB → {DST}')
for b in big: print('  large:', b)
