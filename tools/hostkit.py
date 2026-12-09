#!/usr/bin/env python3
# 云端（macOS + Xcode）生成 iPhone 宿主工具包，并用官方 LLVM 21（和手机上的 nxcc 同一版本）核对手机上那套编译链接能走通。
#   1. 从 dm/host/Makefile 展开的编译命令得到源文件和参数（和 dm/ios/tools/gen_build.py 同样的做法），换成 iPhone 的设置（project.yml：iOS 26、-mcpu=apple-a18、ARC、-Os）
#   2. 第一遍：完整 iPhone SDK。全部源文件用 clang 21 编译（-MD 记下用到的头文件），依赖 game_profile.h 的归“按游戏编”，其余直接放进工具包；
#      Launcher.swift 用 Xcode 的 swiftc 编；libvpx 编成静态库；用 ld64.lld 链接（--reproduce 记下用到的 .tbd，含间接引用的）
#   3. 只把用到的头文件和 .tbd 拷进 sdk/
#   4. 第二遍：同一路径换成只含 sdk/ 的精简 SDK，按游戏编的源文件重新编译、重新链接：目标文件和可执行文件必须和第一遍逐字节相同
# 用法: hostkit.py <dm 目录> <工具包输出目录> <LLVM 21 目录（含 bin/clang、bin/ld64.lld）>；GAME=参考游戏的配置（默认 0100346017304000）
import glob, hashlib, json, os, plistlib, shlex, shutil, subprocess, sys, tarfile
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

# ---- 1. 编译命令
sh('make', '-s', '-C', H, 'game_profile', f'GAME={GAME}')
lines = [shlex.split(l) for l in sh('make', '-s', '-n', '-B', '-C', H, 'dmhost', f'GAME={GAME}').splitlines() if l.lstrip().startswith('clang')]
main = [t for t in lines if '-o' in t and t[t.index('-o') + 1] == 'dmhost']
assert len(main) == 1, 'make -n 里找不到 dmhost 的编译命令'
def rel(p): return os.path.relpath(os.path.normpath(os.path.join(H, p)), dm).replace(os.sep, '/')
srcs, incs, defs = [], [], []
for t in main[0]:
    if t.startswith('-I'):
        d = '$GEN' if os.path.normpath(os.path.join(H, t[2:])) == GEN else rel(t[2:])
        if d not in incs: incs.append(d)
    elif t.startswith('-D'): defs.append(t)
    elif t.endswith(('.c', '.m', '.S')): srcs.append(rel(t))
for s in srcs:   # gen_build.py：每个源文件所在的目录也进头文件路径
    d = os.path.dirname(s)
    if d not in incs: incs.append(d)
vpx = [rel(t[t.index('-c') + 1]) for t in lines if '-c' in t and 'libvpx' in t[t.index('-c') + 1]]
ios = [s for s in srcs if not os.path.splitext(os.path.basename(s))[0].endswith('_mac')]
ios += sorted('ios/Sources/' + f for f in os.listdir(os.path.join(dm, 'ios', 'Sources')) if f.endswith(('.m', '.c')))
b = {'version': 1, 'game_ref': GAME, 'target': 'arm64-apple-ios26.0', 'min_os': '26.0', 'sdk_version': SDKV,
     'cflags': ['-Os', '-std=gnu11', '-mcpu=apple-a18', '-w', '-fno-color-diagnostics', '-DNS_BLOCK_ASSERTIONS=1', '-DOBJC_OLD_DISPATCH_PROTOTYPES=0'],
     'objcflags': ['-fobjc-arc'], 'incs': incs, 'defs': defs, 'sources': {'host/main.c': {'flags': ['-Dmain=dm_main']}},
     'game': [], 'kit_objs': [], 'libs': ['lib/libvpx.a', 'lib/libclang_rt.ios.a'], 'frameworks': [], 'ldlibs': ['-lSystem', '-lobjc'], 'dm_files': {}}
print(f'源文件 {len(ios)}（Mac 专用的已去掉），libvpx {len(vpx)}，头文件路径 {len(incs)}，SDK {SDKV}')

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
for s in ios + vpx: dmused.add(s)
b['dm_files'] = {r: sha(os.path.join(dm, r)) for r in sorted(dmused)}
print(f'按游戏编 {len(b["game"])} 个，预编 {len(b["kit_objs"])} 个；用到 SDK 头文件 {len(deps_all)} 个，框架: {" ".join(sorted(fws))}')
# Launcher.swift：与游戏无关，Xcode 的 swiftc 预编（手机上没有 Swift 编译器）
r = subprocess.run(['xcrun', '-sdk', 'iphoneos', 'swiftc', '-target', 'arm64-apple-ios26.0', '-O', '-wmo', '-parse-as-library', '-module-name', 'DmIOS',
                    '-c', os.path.join(dm, 'ios', 'Sources', 'Launcher.swift'), '-o', os.path.join(kit, 'obj', 'Launcher.o')], capture_output=True, text=True)
if r.returncode: sys.exit('swiftc 失败:\n' + r.stderr[-3000:])
b['kit_objs'].append('obj/Launcher.o'); dmused.add('ios/Sources/Launcher.swift'); b['dm_files']['ios/Sources/Launcher.swift'] = sha(os.path.join(dm, 'ios/Sources/Launcher.swift'))
# libvpx（Makefile：-O2 -I$(VPX) -I$(VPX)/config）
vo = []
for s in vpx:
    o = f'{W}/vpx/{s.replace("/", "__")}.o'; os.makedirs(os.path.dirname(o), exist_ok=True)
    rc, msg = run(['clang', '-target', b['target'], '-isysroot', LINK, '-resource-dir', os.path.join(kit, 'clang'), '-O2', '-mcpu=apple-a18', '-w',
                   '-I' + os.path.join(dm, 'third_party/libvpx'), '-I' + os.path.join(dm, 'third_party/libvpx/config'), '-c', os.path.join(dm, s), '-o', o, '-MD', '-MF', o + '.d'])
    if rc: sys.exit(f'编译 {s} 失败:\n{msg[-3000:]}')
    deps_all.update(d[len(LINK) + 1:] for d in deps(o + '.d') if d.startswith(LINK + '/'))
    vo.append(o)
subprocess.run([AR, 'rcs', os.path.join(kit, 'lib', 'libvpx.a')] + vo, check=True)
rt = glob.glob(os.path.join(os.path.dirname(sh('xcrun', '-f', 'clang')), '..', 'lib', 'clang', '*', 'lib', 'darwin', 'libclang_rt.ios.a'))
assert rt, 'Xcode 里找不到 libclang_rt.ios.a'
shutil.copy2(rt[0], os.path.join(kit, 'lib', 'libclang_rt.ios.a'))
b['frameworks'] = sorted(f for f in fws | {'UIKit', 'Foundation'} if os.path.exists(f'{SDK}/System/Library/Frameworks/{f}.framework/{f}.tbd'))   # 只有头文件的框架（CoreAudioTypes 等）不链接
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
exe1 = link('p1', ['--reproduce', f'{W}/repro.tar'])
with tarfile.open(f'{W}/repro.tar') as t:
    tbd = set()
    for n in t.getnames():
        for pre in (LINK, SDK, os.path.realpath(SDK)):   # lld 可能记的是链接路径，也可能是解析后的真实路径
            k = n.find(pre + '/')
            if k >= 0: tbd.add(n[k + len(pre) + 1:]); break
print(f'链接用到 SDK 文件 {len(tbd)} 个')

# ---- 3. 精简 SDK
for r in sorted(deps_all | tbd | {'SDKSettings.json', 'SDKSettings.plist'}):
    s, d = os.path.join(SDK, r), os.path.join(kit, 'sdk', r)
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
