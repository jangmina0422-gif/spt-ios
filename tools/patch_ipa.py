#!/usr/bin/env python3
# Replaces the app's Python files (pyios/: nxios, nsz and the stand-ins) in a built SPTConvert.ipa with this checkout's, without a Mac:
# they are plain files in the bundle and the IPA is unsigned (the user's signing app signs it). Native code, the engine (rt/) and Info.plist are not touched.
# Also builds nxvfs.dylib (nxvfs/nxvfs.c, cloud games read while converting) with LLVM's clang + ld64.lld against the IPA's own hostkit/sdk and puts it in Frameworks/.
# Also syncs the engine (rt/s2/nxnative) with this checkout's upstream/nxnative (spt-ios's local patches included) and gives rt/VERSION a new value when it changed,
# so the app copies the new engine out of its bundle on the next conversion (nxios.app._prepare_rt).
# --app ZIP: the converter's own app compiled by Xcode (.github/workflows/app-ios.yml: SPTConvert-app.zip): its files replace the IPA's (executable, Info.plist, Assets.car, ...).
# --unrar ZIP: unrar.dylib (.github/workflows/unrar-ios.yml: unrar-ios.zip, RAR archives in self-extracting .exe) goes to Frameworks/, its license next to it.
# Usage: tools/patch_ipa.py <in.ipa> <out.ipa> [--app SPTConvert-app.zip] [--unrar unrar-ios.zip]
import hashlib, os, sys, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(ROOT, 'pyios')
SHIPPED = ('nxios', 'nsz', 'zstandard.py', 'enlighten.py', 'fontTools')   # what .github/workflows/converter-ios.yml copies into <App>/pyios
args = sys.argv[1:]
app_zip = None
if '--app' in args: i = args.index('--app'); app_zip = args[i + 1]; del args[i:i + 2]
unrar_zip = None
if '--unrar' in args: i = args.index('--unrar'); unrar_zip = args[i + 1]; del args[i:i + 2]
src, dst = args[0], args[1]
ENGINE = os.path.join(ROOT, 'upstream', 'nxnative')
with zipfile.ZipFile(src) as zi:
    app = next(n.split('/')[1] for n in zi.namelist() if n.startswith('Payload/') and n.count('/') >= 2)
    pre = f'Payload/{app}/pyios/'
    new = {}
    for top in SHIPPED:
        p = os.path.join(PY, top)
        files = [p] if os.path.isfile(p) else [os.path.join(d, f) for d, ds, fs in os.walk(p) if '__pycache__' not in d for f in fs if not f.endswith('.pyc')]
        for f in files: new[pre + os.path.relpath(f, PY).replace(os.sep, '/')] = f
    import subprocess, time
    stamp = os.path.join(PY, 'nxios', 'STAMP')
    with open(stamp, 'w') as f: f.write(subprocess.run(['git', '-C', ROOT, 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True).stdout.strip() + time.strftime(' (python patch %Y-%m-%d %H:%M UTC)', time.gmtime()) + '\n')
    new[pre + 'nxios/STAMP'] = stamp
    import tempfile
    tmp = tempfile.mkdtemp(prefix='nxvfs-')
    sdkpre = f'Payload/{app}/hostkit/sdk/'
    for n in zi.namelist():
        if n.startswith(sdkpre) and not n.endswith('/') and ('/usr/include/' in n or n.endswith('.tbd') or 'SDKSettings' in n):
            out = os.path.join(tmp, 'sdk', n[len(sdkpre):]); os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, 'wb') as f: f.write(zi.read(n))
    dylib = os.path.join(tmp, 'nxvfs.dylib')
    subprocess.run(['sh', os.path.join(ROOT, 'tools', 'build_nxvfs.sh'), os.path.join(tmp, 'sdk'), dylib], check=True)
    new[f'Payload/{app}/Frameworks/nxvfs.dylib'] = dylib
    # zbic（Switch 系统 22+ / Switch 2 游戏）：真的扩展替换 pyios/zbic.py 那个只会报错的替身
    pyfw = os.path.join(tmp, 'fw', 'Python.framework'); os.makedirs(pyfw, exist_ok=True)
    with open(os.path.join(pyfw, 'Python'), 'wb') as f: f.write(zi.read(f'Payload/{app}/Frameworks/Python.framework/Python'))
    inc = subprocess.run(['uv', 'run', '--no-project', '--python', '3.14', 'python', '-c', "import sysconfig;print(sysconfig.get_paths()['include'])"], capture_output=True, text=True).stdout.strip()
    zd = os.path.join(tmp, 'zbic')
    subprocess.run(['sh', os.path.join(ROOT, 'tools', 'build_zbic_ios.sh'), os.path.join(tmp, 'sdk'), os.path.join(tmp, 'fw'), inc, zd], check=True)
    zfw = f'Payload/{app}/Frameworks/zbic.framework/'
    with open(os.path.join(zd, 'zbic.origin'), 'w') as f: f.write('python/site-packages/zbic.cpython-314-iphoneos.so')
    with open(os.path.join(zd, 'zbic.fwork'), 'w') as f: f.write('Frameworks/zbic.framework/zbic')
    plist = zi.read(f'Payload/{app}/Frameworks/lz4.block._block.framework/Info.plist').decode().replace('lz4.block._block', 'zbic').replace('lz4.block.-block', 'zbic')
    with open(os.path.join(zd, 'Info.plist'), 'w') as f: f.write(plist)
    for n in ('zbic', 'zbic.origin', 'Info.plist', 'LICENSE'): new[zfw + n] = os.path.join(zd, n)
    new[f'Payload/{app}/python/site-packages/zbic.cpython-314-iphoneos.fwork'] = os.path.join(zd, 'zbic.fwork')
    # the engine: every file of upstream/nxnative at rt/s2/nxnative (what converter-ios.yml copies), and a VERSION naming this content
    rtpre = f'Payload/{app}/rt/s2/nxnative/'
    eng = {}
    for d, ds, fs in os.walk(ENGINE):
        ds[:] = [x for x in ds if x not in ('__pycache__', '.git')]
        for f in fs:
            if f.endswith('.pyc'): continue
            full = os.path.join(d, f); eng[rtpre + os.path.relpath(full, ENGINE).replace(os.sep, '/')] = full
    have = {n for n in zi.namelist() if n.startswith(rtpre) and not n.endswith('/')}
    eng_changed = [n for n in eng if n not in have or open(eng[n], 'rb').read() != zi.read(n)]
    eng_gone = sorted(have - set(eng))
    # the iPhone builds the host from the kit's prebuilt objects and these dm sources (nxios.host.check_sources): every dm file the kit was built with must be the same,
    # and so must the shader chain version, which the converter writes into dm/gfx/nvn/dmsh_chain.h when the tools it is made of changed (dmsh_chain.py FILES)
    kit = __import__('json').loads(zi.read(f'Payload/{app}/hostkit/build.json'))
    bad = []
    for rel, sha in kit['dm_files'].items():
        if rel in set(kit.get('game') or ()): continue
        try: h = hashlib.sha256(open(os.path.join(ENGINE, 'dm', rel), 'rb').read()).hexdigest()[:16]
        except OSError: h = 'missing'
        if h != sha: bad.append(f'{rel} ({h} / kit {sha})')
    import re, subprocess
    chain = subprocess.run([sys.executable, os.path.join(ENGINE, 'dm/gfx/tools/dmsh_chain.py')], capture_output=True, text=True).stdout.split()
    head = re.search(r'#define DMSH_CHAIN "(.*)"', open(os.path.join(ENGINE, 'dm/gfx/nvn/dmsh_chain.h')).read())
    if not chain or not head or chain[-1] != head.group(1):
        bad.append(f'the shader chain version is {chain[-1] if chain else "?"}, dmsh_chain.h holds {head.group(1) if head else "none"}: a chain file changed (dmsh_chain.py FILES)')
    if bad: sys.exit('patch_ipa: the engine no longer matches the host kit, the iPhone would stop at the app build: ' + '; '.join(bad[:5]))
    if eng_changed or eng_gone:
        h = hashlib.sha256()
        for n in sorted(eng): h.update(n.encode() + b'\0' + hashlib.sha256(open(eng[n], 'rb').read()).digest())
        ver = os.path.join(tmp, 'VERSION')
        with open(ver, 'w') as f: f.write('spt-' + h.hexdigest()[:16] + '\n')
        new[f'Payload/{app}/rt/VERSION'] = ver
        for n in eng_changed: new[n] = eng[n]
        print(f'engine: {len(eng_changed)} file(s) changed or added, {len(eng_gone)} removed: ' + ', '.join(n[len(rtpre):] for n in eng_changed[:8]) + (' …' if len(eng_changed) > 8 else ''))
    # the converter's own app built on a Mac
    if app_zip:
        az = zipfile.ZipFile(app_zip)
        top = next(n.split('/')[0] for n in az.namelist() if n.endswith('.app/') or '.app/' in n)
        ad = os.path.join(tmp, 'app'); az.extractall(ad)
        for n in az.namelist():
            if n.endswith('/'): continue
            rel = n[len(top) + 1:]
            new[f'Payload/{app}/{rel}'] = os.path.join(ad, n)
        print(f'app: {sum(1 for n in az.namelist() if not n.endswith("/"))} file(s) from {os.path.basename(app_zip)}')
    if unrar_zip:
        uz = zipfile.ZipFile(unrar_zip); ud = os.path.join(tmp, 'unrar'); uz.extractall(ud)
        new[f'Payload/{app}/Frameworks/unrar.dylib'] = os.path.join(ud, 'unrar.dylib')
        new[f'Payload/{app}/Frameworks/unrar-license.txt'] = os.path.join(ud, 'unrar-license.txt')
        print(f'unrar: {os.path.getsize(os.path.join(ud, "unrar.dylib"))} bytes from {os.path.basename(unrar_zip)}')
    gone = set(eng_gone)
    natives = {k for k in new if not k.startswith(pre)}
    fw = f'Payload/{app}/Frameworks/nxvfs.dylib'
    changed = added = removed = 0
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zo:
        for info in zi.infolist():
            n = info.filename
            if n in gone: removed += 1; continue
            if n in natives:
                data = open(new.pop(n), 'rb').read(); changed += data != zi.read(n); zo.writestr(info, data); continue
            if n.startswith(pre) and not n.endswith('/'):
                if n not in new: removed += 1; continue   # gone from the checkout
                data = open(new.pop(n), 'rb').read()
                if data != zi.read(n): changed += 1
                zo.writestr(info, data); continue
            zo.writestr(info, zi.read(n))
        for n, f in sorted(new.items()):
            i = zipfile.ZipInfo(n, date_time=(2026, 1, 1, 0, 0, 0)); i.external_attr = (0o100755 if n.endswith(('.dylib', '/zbic')) or os.access(f, os.X_OK) else 0o100644) << 16; i.compress_type = zipfile.ZIP_DEFLATED
            zo.writestr(i, open(f, 'rb').read()); added += 1
print(f'{changed} changed, {added} added, {removed} removed → {dst}')
