#!/usr/bin/env python3
# Replaces the app's Python files (pyios/: nxios, nsz and the stand-ins) in a built SPTConvert.ipa with this checkout's, without a Mac:
# they are plain files in the bundle and the IPA is unsigned (the user's signing app signs it). Native code, the engine (rt/) and Info.plist are not touched.
# Also builds nxvfs.dylib (nxvfs/nxvfs.c, cloud games read while converting) with LLVM's clang + ld64.lld against the IPA's own hostkit/sdk and puts it in Frameworks/.
# Usage: tools/patch_ipa.py <in.ipa> <out.ipa>
import os, sys, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(ROOT, 'pyios')
SHIPPED = ('nxios', 'nsz', 'zstandard.py', 'enlighten.py', 'fontTools')   # what .github/workflows/converter-ios.yml copies into <App>/pyios
src, dst = sys.argv[1], sys.argv[2]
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
    # Info.plist：开启音频后台模式，让转换切到后台也能继续（nxios.bg 转换时保持一个无声音频会话）
    import plistlib
    infop = f'Payload/{app}/Info.plist'
    info = plistlib.loads(zi.read(infop))
    modes = set(info.get('UIBackgroundModes') or []); modes.add('audio')
    info['UIBackgroundModes'] = sorted(modes)
    plist_out = os.path.join(tmp, 'Info.plist'); open(plist_out, 'wb').write(plistlib.dumps(info, fmt=plistlib.FMT_BINARY))
    new[infop] = plist_out
    natives = {k for k in new if not k.startswith(pre)}
    fw = f'Payload/{app}/Frameworks/nxvfs.dylib'
    changed = added = removed = 0
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zo:
        for info in zi.infolist():
            n = info.filename
            if n in natives:
                data = open(new.pop(n), 'rb').read(); changed += data != zi.read(n); zo.writestr(info, data); continue
            if n.startswith(pre) and not n.endswith('/'):
                if n not in new: removed += 1; continue   # gone from the checkout
                data = open(new.pop(n), 'rb').read()
                if data != zi.read(n): changed += 1
                zo.writestr(info, data); continue
            zo.writestr(info, zi.read(n))
        for n, f in sorted(new.items()):
            i = zipfile.ZipInfo(n, date_time=(2026, 1, 1, 0, 0, 0)); i.external_attr = (0o100755 if n.endswith(('.dylib', '/zbic')) else 0o100644) << 16; i.compress_type = zipfile.ZIP_DEFLATED
            zo.writestr(i, open(f, 'rb').read()); added += 1
print(f'{changed} changed, {added} added, {removed} removed → {dst}')
