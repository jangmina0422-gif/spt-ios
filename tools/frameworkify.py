#!/usr/bin/env python3
# Moves every native Python module (.so) of the app into Frameworks/<name>.framework, as CPython's own iOS app layout does: signing tools always sign frameworks,
# not always loose .so files in the bundle. The .so is replaced by <module>.fwork (the binary's path relative to the bundle), which CPython's
# AppleFrameworkLoader on iOS follows (relative to dirname(sys.executable) = the bundle); <binary>.origin keeps the original location for __file__.
# capstone's libcapstone.so (loaded by ctypes, not imported) goes to Frameworks/capstone.framework/libcapstone.so; nxios.app points LIBCAPSTONE_PATH there.
# Usage: frameworkify.py <App.app>
import os, plistlib, re, subprocess, sys

app = os.path.abspath(sys.argv[1]); fw = os.path.join(app, 'Frameworks'); os.makedirs(fw, exist_ok=True)
roots = [os.path.join(app, 'python', 'lib', 'python3.14', 'lib-dynload'), os.path.join(app, 'python', 'site-packages')]

def make(name, exe, src):
    d = os.path.join(fw, name + '.framework'); os.makedirs(d, exist_ok=True)
    b = os.path.join(d, exe); os.replace(src, b)
    subprocess.run(['install_name_tool', '-id', f'@rpath/{name}.framework/{exe}', b], check=True, capture_output=True)
    ident = 'local.spt.converter.' + re.sub(r'[^A-Za-z0-9.-]', '-', name)
    with open(os.path.join(d, 'Info.plist'), 'wb') as f:
        plistlib.dump({'CFBundleExecutable': exe, 'CFBundleIdentifier': ident, 'CFBundleName': name, 'CFBundlePackageType': 'FMWK',
                       'CFBundleInfoDictionaryVersion': '6.0', 'CFBundleShortVersionString': '1.0', 'CFBundleVersion': '1',
                       'CFBundleSupportedPlatforms': ['iPhoneOS'], 'MinimumOSVersion': '13.0'}, f)
    return b

n = 0
for root in roots:
    for d, _, fs in os.walk(root):
        for f in fs:
            if not f.endswith('.so'): continue
            p = os.path.join(d, f); rel = os.path.relpath(p, app)
            if f == 'libcapstone.so':
                make('capstone', 'libcapstone.so', p); n += 1; continue
            mod = f.split('.')[0]
            pkg = os.path.relpath(d, root).replace(os.sep, '.')
            name = mod if pkg == '.' else f'{pkg}.{mod}'
            b = make(name, name, p)
            with open(p[:-3] + '.fwork', 'w') as w: w.write(os.path.relpath(b, app))
            with open(b + '.origin', 'w') as w: w.write(rel)
            n += 1
print(f'{n} native modules moved into frameworks')
