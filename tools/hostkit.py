#!/usr/bin/env python3
# 云端（macOS + Xcode）生成 iPhone 宿主工具包，并用官方 LLVM 21（和手机上的 nxcc 同一版本）核对手机上那套编译链接能走通。
#   1. 从 dm/host/Makefile 展开的编译命令得到源文件和参数（和 dm/ios/tools/gen_build.py 同样的做法），换成 iPhone 的设置（project.yml：iOS 26、-mcpu=apple-m1、ARC、-Os、C++17），第三方库（libvpx / dav1d / opus / spirv-cross）也在里面
#   2. 第一遍：完整 iPhone SDK。全部源文件用 clang 21 编译（-MD 记下用到的头文件），依赖 game_profile.h 的归“按游戏编”，其余直接放进工具包；
#      ios/Sources 的 Swift 用 Xcode 的 swiftc 一起编（桥接头文件）；用 ld64.lld 链接（--reproduce 记下用到的 .tbd，含间接引用的）
#   3. 只把用到的头文件和 .tbd 拷进 sdk/
#   4. 第二遍：同一路径换成只含 sdk/ 的精简 SDK，按游戏编的源文件重新编译、重新链接：目标文件和可执行文件必须和第一遍逐字节相同
# 用法: hostkit.py <dm 目录> <工具包输出目录> <LLVM 21 目录（含 bin/clang、bin/ld64.lld）>；GAME=参考游戏的配置（默认 0100346017304000）
import glob, hashlib, json, os, plistlib, re, shlex, shutil, subprocess, sys, tarfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'pyios'))
from nxios import host

dm, kit, llvm = (os.path.abspath(a) for a in sys.argv[1:4])
GAME = os.environ.get('GAME', '0100346017304000')
H = os.path.join(dm, 'host'); GEN = os.path.join(H, 'gen', GAME)
CLANG, LLD, AR = (os.path.join(llvm, 'bin', x) for x in ('clang', 'ld64.lld', 'llvm-ar'))
LINK = '/tmp/nxsdk'   # 两遍编译都通过这个路径找 SDK：第一遍指向完整 SDK，第二遍指向精简 SDK（路径相同，产物才能逐字节比较）
W = '/tmp/hostkit'
def sh(*a, **k): return subprocess.run(a, capture_output=True, text=True, check=True, **k).stdout.strip()
def run(argv):
    r = subprocess.run([CLANG if argv[0] == 'clang' else LLD if argv[0] == 'ld64.lld' else argv[0]] + argv[1:], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr
def sha(p):
    with open(p, 'rb') as f: return hashlib.sha256(f.read()).hexdigest()[:16]
def point(sdk):
    if os.path.lexists(LINK): os.remove(LINK)
    os.symlink(sdk, LINK)

SDK = sh('xcrun', '--sdk', 'iphoneos', '--show-sdk-path')
SDKV = sh('xcrun', '--sdk', 'iphoneos', '--show-sdk-version')
shutil.rmtree(kit, ignore_errors=True); shutil.rmtree(W, ignore_errors=True)
for d in ('obj', 'lib', 'sdk', 'clang'): os.makedirs(os.path.join(kit, d))
os.makedirs(W)

# ---- 1. 编译命令（和引擎的 dm/ios/tools/gen_build.py、compile_check.py 同样的做法：Xcode 工程里所有源文件共用一套头文件路径和 -D）
env = dict(os.environ, GAME=GAME)
subprocess.run(['make', '-s', '-C', H, 'game_profile', 'host_msl', 'MSL_SDK=iphoneos', f'PYTHON={sys.executable}'], check=True, env=env)
cmd = subprocess.run(['make', '-s', '-n', '-B', '-C', H, 'dmhost', 'MSL_SDK=iphoneos', f'PYTHON={sys.executable}'], capture_output=True, text=True, check=True, env=env).stdout
lines = [shlex.split(l) for l in cmd.splitlines() if l.lstrip().startswith('clang')]
lines.sort(key=lambda t: any(a.startswith(('gen/vpx/', 'gen/dav1d/', 'gen/opus/', 'gen/spirv_cross/')) for a in t))
srcs, incs_abs, defs, mkfws = [], [], [], []
for t in lines:
    for i, a in enumerate(t):
        if a == '-framework': mkfws.append(t[i + 1])
        elif a.startswith('-I'):
            d = os.path.normpath(os.path.join(H, a[2:]))
            if d not in incs_abs: incs_abs.append(d)
        elif a.startswith('-D'):
            if a not in defs: defs.append(a)
        elif a.endswith(('.c', '.m', '.S', '.cpp')): srcs.append(os.path.normpath(os.path.join(H, a)))
IOS_SRC = os.path.join(dm, 'ios', 'Sources')
srcs = [s for s in dict.fromkeys(srcs) if not os.path.splitext(s)[0].endswith('_mac') and os.path.dirname(s) != IOS_SRC]
srcs += sorted(os.path.join(IOS_SRC, f) for f in os.listdir(IOS_SRC) if f.endswith(('.c', '.m')))
for d in dict.fromkeys(os.path.dirname(s) for s in srcs):
    if d not in incs_abs: incs_abs.append(d)
incs = []
for d in incs_abs:   # 游戏配置目录 → $GEN；其它生成的目录（gen/msl-iphoneos 等）拷进工具包 → $KIT/…；其余是 dm 里的相对路径
    if d == GEN: incs.append('$GEN')
    elif d.startswith(H + '/gen/'):
        r = 'gen/' + os.path.relpath(d, H + '/gen'); shutil.copytree(d, os.path.join(kit, r), dirs_exist_ok=True); incs.append('$KIT/' + r)
    else: incs.append(os.path.relpath(d, dm))
ios = [os.path.relpath(s, dm) for s in srcs]
b = {'version': 2, 'game_ref': GAME, 'target': 'arm64-apple-ios26.0', 'min_os': '26.0', 'sdk_version': SDKV,
     'cflags': ['-Os', '-mcpu=apple-m1', '-w', '-fno-color-diagnostics', '-DNS_BLOCK_ASSERTIONS=1', '-DOBJC_OLD_DISPATCH_PROTOTYPES=0'],
     'lang': {'c': ['-std=gnu11'], 'm': ['-std=gnu11', '-fobjc-arc'], 'cpp': ['-std=c++17', '-stdlib=libc++'], 'S': []},
     'incs': incs, 'defs': defs, 'sources': {'host/main.c': {'flags': ['-Dmain=dm_main']}},
     'game': [], 'kit_objs': [], 'libs': ['lib/libclang_rt.ios.a'], 'frameworks': [], 'ldlibs': ['-lSystem', '-lobjc', '-lc++'], 'dm_files': {}}
print(f'源文件 {len(ios)}（Mac 专用的已去掉，含 libvpx / dav1d / opus / spirv-cross），头文件路径 {len(incs)}，SDK {SDKV}')

# ---- 2. 第一遍：完整 SDK
point(SDK)
shutil.copytree(glob.glob(os.path.join(llvm, 'lib', 'clang', '*', 'include'))[0], os.path.join(kit, 'clang', 'include'))
deps_all, dmused, fws = set(), set(), set()
def deps(dfile):
    with open(dfile) as f: t = f.read().replace('\\\n', ' ')
    return [os.path.normpath(p) for p in shlex.split(t.split(':', 1)[1])]
def build_all(tag):
    out = {}
    for s in ios:
        o = f'{W}/{tag}/{s.replace("/", "__")}.o'; os.makedirs(os.path.dirname(o), exist_ok=True)
        rc, msg = run(host.compile_args(kit, b, dm, GEN, s, o, LINK, ['-MD', '-MF', o + '.d']))
        if rc: sys.exit(f'编译 {s} 失败:\n{msg[-3000:]}')
        out[s] = (o, deps(o + '.d'))
    return out
p1 = build_all('p1')
for s, (o, ds) in p1.items():
    game = any(d == os.path.join(GEN, 'game_profile.h') for d in ds)
    for d in ds:
        if d.startswith(LINK + '/'):
            deps_all.add(d[len(LINK) + 1:])
            k = d.find('.framework/')
            if k > 0: fws.add(os.path.basename(d[:k]))
        elif d.startswith(dm + '/') and not d.startswith(H + '/gen/'): dmused.add(os.path.relpath(d, dm))
    if game: b['game'].append(s)
    else:
        k = 'obj/' + os.path.basename(o); shutil.copy2(o, os.path.join(kit, k)); b['kit_objs'].append(k)
for s in ios: dmused.add(s)
b['dm_files'] = {r: sha(os.path.join(dm, r)) for r in sorted(dmused)}
print(f'按游戏编 {len(b["game"])} 个，预编 {len(b["kit_objs"])} 个；用到 SDK 头文件 {len(deps_all)} 个，框架: {" ".join(sorted(fws))}')
# Swift 界面（Launcher / GameMenu / …）：与游戏无关，Xcode 的 swiftc 预编（手机上没有 Swift 编译器），桥接头文件和 project.yml 一样
swift = sorted(f for f in os.listdir(IOS_SRC) if f.endswith('.swift'))
xi = []
for d in incs: xi += ['-Xcc', '-I' + (GEN if d == '$GEN' else os.path.join(kit, d[5:]) if d.startswith('$KIT/') else os.path.join(dm, d))]
r = subprocess.run(['xcrun', '-sdk', 'iphoneos', 'swiftc', '-target', 'arm64-apple-ios26.0', '-swift-version', '5', '-O', '-wmo', '-parse-as-library', '-module-name', 'DmIOS',
                    '-import-objc-header', os.path.join(IOS_SRC, 'DmIOS-Bridging-Header.h')] + xi + [x for d in b['defs'] for x in ('-Xcc', d)] + ['-Xcc', '-fobjc-arc', '-c'] + [os.path.join(IOS_SRC, f) for f in swift]
                   + ['-o', os.path.join(kit, 'obj', 'DmSwift.o')], capture_output=True, text=True)
if r.returncode: sys.exit('swiftc 失败:\n' + r.stderr[-4000:])
b['kit_objs'].append('obj/DmSwift.o')
for f in swift + ['DmIOS-Bridging-Header.h']: b['dm_files']['ios/Sources/' + f] = sha(os.path.join(IOS_SRC, f))
print('Swift:', ' '.join(swift))
rt = glob.glob(os.path.join(os.path.dirname(sh('xcrun', '-f', 'clang')), '..', 'lib', 'clang', '*', 'lib', 'darwin', 'libclang_rt.ios.a'))
assert rt, 'Xcode 里找不到 libclang_rt.ios.a'
shutil.copy2(rt[0], os.path.join(kit, 'lib', 'libclang_rt.ios.a'))
b['frameworks'] = sorted(f for f in fws | set(mkfws) | {'UIKit', 'Foundation', 'Photos'} if os.path.exists(f'{SDK}/System/Library/Frameworks/{f}.framework/{f}.tbd'))   # 只有头文件的框架（CoreAudioTypes 等）不链接
print('链接的框架:', ' '.join(b['frameworks']))
# 伪造一个小模块测试嵌入（gen_embed.py 的 .incbin 分段 + -segprot 可写段）
fake = f'{W}/fake'; os.makedirs(fake)
with open(f'{fake}/main.fixups.tsv', 'w') as f: f.write('# TEXT_END 0x8000\n# PATCH_OFF 0x10000\n# KEY_PAGE_OFF 0x8000\n# KEY_PAGE_SIZE 0x4000\n')
with open(f'{fake}/main.patched.bin', 'wb') as f: f.write(os.urandom(0x14000))
eflags = sh(sys.executable, os.path.join(dm, 'ios', 'tools', 'gen_embed.py'), fake, f'{W}/embed.S', 'main')
def link(tag, extra=()):
    eo = f'{W}/{tag}/embed.o'
    rc, msg = run(['clang', '-target', b['target'], '-isysroot', LINK, '-resource-dir', os.path.join(kit, 'clang'), '-c', f'{W}/embed.S', '-o', eo])
    if rc: sys.exit('embed.S 编译失败:\n' + msg[-3000:])
    out = f'{W}/{tag}/DmIOS'
    rc, msg = run(host.link_args(kit, b, [p1o[s] if tag == 'p1' else f'{W}/{tag}/{s.replace("/", "__")}.o' for s in b['game']] + [eo], out, LINK, list(extra) + host.segprot(eflags)))
    if rc: sys.exit(f'链接失败 ({tag}):\n{msg[-5000:]}')
    if msg.strip(): print(msg.strip()[-1500:])
    return out
p1o = {s: p1[s][0] for s in p1}
# iOS 27 SDK 的 .tbd 只写 arm64e / arm64e.x1：LLVM 21 的 ld64.lld 不认识 arm64e.x1，也不拿 arm64e 的存根链 arm64 程序（Apple 的 ld 会）。
# 链接用的 .tbd 改写成 arm64（系统库在设备上本来就同时给 arm64 程序用）：第一遍链接从改写过的一份 .tbd 链，工具包里放的也是改写过的
TBD = f'{W}/tbdsdk'
def patch_tbd(t):
    if not re.search(r'(?<![\w.])arm64-ios(?![\w-])', t):
        return t.replace('arm64e.x1-ios', 'arm64-ios') if 'arm64e.x1-ios' in t else t.replace('arm64e-ios', 'arm64-ios')
    return re.sub(r',\s*arm64e\.x1-ios|arm64e\.x1-ios\s*,\s*', '', t)
ntbd = 0
for root, dirs, files in os.walk(SDK, followlinks=True):   # 有的框架目录是符号链接；文件按字节读写（latin-1 不改任何字节）
    for f in files:
        if f.endswith('.tbd'):
            src = os.path.join(root, f); dst = os.path.join(TBD, os.path.relpath(src, SDK))
            try:
                with open(src, 'rb') as h: t = h.read().decode('latin-1')
            except OSError as e: print('读不了', src, e); continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, 'wb') as h: h.write(patch_tbd(t).encode('latin-1'))
            ntbd += 1
print('WebKit:', sorted(os.listdir(os.path.join(SDK, 'System/Library/Frameworks/WebKit.framework'))), os.path.isfile(os.path.join(TBD, 'System/Library/Frameworks/WebKit.framework/WebKit.tbd')))
for f in ('SDKSettings.json', 'SDKSettings.plist'): shutil.copy2(os.path.join(SDK, f), os.path.join(TBD, f))
print(f'.tbd 改写成 arm64：{ntbd} 个')
point(TBD)
exe1 = link('p1', ['--reproduce', f'{W}/repro.tar'])
with tarfile.open(f'{W}/repro.tar') as t:
    tbd = set()
    for n in t.getnames():
        for pre in (LINK, TBD, os.path.realpath(TBD), SDK, os.path.realpath(SDK)):   # lld 可能记的是链接路径，也可能是解析后的真实路径
            k = n.find(pre + '/')
            if k >= 0: tbd.add(n[k + len(pre) + 1:]); break
print(f'链接用到 SDK 文件 {len(tbd)} 个')

# ---- 3. 精简 SDK
for r in sorted(deps_all | tbd | {'SDKSettings.json', 'SDKSettings.plist'}):
    s, d = os.path.join(TBD if r.endswith('.tbd') else SDK, r), os.path.join(kit, 'sdk', r)
    if os.path.isfile(s): os.makedirs(os.path.dirname(d), exist_ok=True); shutil.copy2(s, d)
    else: print('SDK 里没有（跳过）:', r)

# ---- 4. 第二遍：只用精简 SDK
point(os.path.join(kit, 'sdk'))
diff = []
for s in b['game']:
    o = f'{W}/p2/{s.replace("/", "__")}.o'; os.makedirs(os.path.dirname(o), exist_ok=True)
    rc, msg = run(host.compile_args(kit, b, dm, GEN, s, o, LINK))
    if rc: sys.exit(f'精简 SDK 编译 {s} 失败:\n{msg[-3000:]}')
    if sha(o) != sha(p1o[s]): diff.append(s)
exe2 = link('p2')
print(f'第二遍：{len(b["game"])} 个目标文件里和第一遍不同的 {len(diff)} 个 {" ".join(diff)}；可执行文件 {"相同" if sha(exe1) == sha(exe2) else "不同"}（{os.path.getsize(exe2)} 字节）')
if diff or sha(exe1) != sha(exe2): sys.exit('精简 SDK 的结果和完整 SDK 不一样')
print(sh(os.path.join(llvm, 'bin', 'llvm-objdump'), '--macho', '--private-headers', exe2).count('segname'), '个段；',
      ' '.join(sorted({l.split()[-1] for l in sh(os.path.join(llvm, 'bin', 'llvm-objdump'), '--macho', '--private-headers', exe2).splitlines() if 'segname' in l})))
print(sh(os.path.join(llvm, 'bin', 'llvm-objdump'), '--macho', '--dylibs-used', exe2))
with open(os.path.join(kit, 'build.json'), 'w', encoding='utf-8') as f: json.dump(b, f, ensure_ascii=False, indent=1)
shutil.copy2(exe2, os.path.join(W, 'DmIOS-check'))
print('工具包:', sh('du', '-sh', kit), '；', ' '.join(f'{d} {sh("du", "-sh", os.path.join(kit, d)).split()[0]}' for d in ('sdk', 'clang', 'obj', 'lib')))
