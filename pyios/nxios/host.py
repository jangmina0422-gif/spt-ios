# 在手机上编游戏宿主（替代 build_ipa.sh 里的 xcodegen + xcodebuild）。
# 宿主工具包（云端 tools/hostkit.py 生成，和 dm 源码同一版本）里有：
#   build.json   要按游戏编的源文件和参数（从 dm/host/Makefile 展开的编译命令得来）、链接参数、用到的 dm 文件的指纹
#   sdk/         iPhone SDK 里实际用到的头文件和链接存根（.tbd）
#   clang/       clang 自带头文件（-resource-dir）
#   obj/         与游戏无关、已经编好的目标文件（含第三方库 libvpx / dav1d / opus / spirv-cross，和 Swift 写的界面 DmSwift.o）
#   gen/         引擎生成的与游戏无关的头文件（gen/msl-iphoneos：宿主自己的 Metal 着色器）
#   lib/         libclang_rt.ios.a
# 编译和链接都通过调用方给的 cc(argv) / ld(argv) 执行：手机上是 nxcc.dylib，云端核对时是官方 LLVM 21 的 clang / ld64.lld。
# 两边用的是这里生成的同一套命令行。
import hashlib, json, os, shlex

def load(kit):
    with open(os.path.join(kit, 'build.json'), encoding='utf-8') as f: return json.load(f)

def check_sources(kit, dm, b=None):   # 工具包里预编的部分和手机上的 dm 源码必须是同一版本：逐个核对用到的 dm 文件
    b = b or load(kit); bad = []
    here = set(b.get('game') or ())   # 按游戏在手机上编的源文件：内容可以和工具包不同（spt-ios 的本地补丁改它们，例如 DmGamepad.m 的 DM_TOUCH_HIDE）；头文件和预编部分照样要一致
    for rel, sha in b['dm_files'].items():
        if rel in here: continue
        p = os.path.join(dm, rel)
        try:
            with open(p, 'rb') as f: h = hashlib.sha256(f.read()).hexdigest()[:16]
        except OSError: h = 'missing'
        if h != sha: bad.append(f'{rel} ({h} / {sha})')
    return bad

def inc_dir(kit, dm, gen, d):   # build.json 的头文件路径：$GEN = 本游戏的 game_profile.h 目录，$KIT/… = 工具包里生成好的目录，其余是 dm 里的相对路径
    if d == '$GEN': return gen
    if d.startswith('$KIT/'): return os.path.join(kit, d[5:])
    return os.path.join(dm, d)

def compile_args(kit, b, dm, gen, src, obj, sysroot=None, extra=()):
    s = b['sources'].get(src, {})
    a = ['clang', '-target', b['target'], '-isysroot', sysroot or os.path.join(kit, 'sdk'), '-resource-dir', os.path.join(kit, 'clang')]
    ext = src.rsplit('.', 1)[-1]
    a += b['cflags']
    if 'lang' in b: a += b['lang'].get(ext, [])
    elif ext == 'm': a += b.get('objcflags', [])
    for d in b['incs']: a.append('-I' + inc_dir(kit, dm, gen, d))
    a += b['defs'] + s.get('flags', []) + list(extra)
    return a + ['-c', os.path.join(dm, src), '-o', obj]

def segprot(flags):   # gen_embed.py 打印的 -Wl,-segprot,__DMxW,rw,rw → ld64.lld 的参数
    out = []
    for f in flags.split():
        p = f.split(',')
        if p[0] == '-Wl' and len(p) == 5 and p[1] == '-segprot': out += ['-segprot', p[2], p[3], p[4]]
        elif f: raise ValueError('gen_embed.py 打印了不认识的链接参数: ' + f)
    return out

def link_args(kit, b, objs, out, sysroot=None, extra=()):
    sr = sysroot or os.path.join(kit, 'sdk')
    a = ['ld64.lld', '-arch', 'arm64', '-platform_version', 'ios', b['min_os'], b['sdk_version'], '-syslibroot', sr, '-o', out]
    a += list(objs) + [os.path.join(kit, o) for o in b['kit_objs']] + [os.path.join(kit, l) for l in b['libs']]
    a += ['-L', sr + '/usr/lib/swift', '-rpath', '/usr/lib/swift', '-rpath', '@executable_path/Frameworks']
    for f in b['frameworks']: a += ['-framework', f]
    return a + b['ldlibs'] + list(extra)

def in_process(cc, a, tmpdir):
    """汇编文件（.S）：clang 驱动会另起子进程跑 -cc1as，iOS 不许（posix_spawn: Operation not permitted）。
    先用 -### 让驱动只打印它要跑的各步命令，再把每一步（-cc1 / -cc1as）直接交给进程内的 clang 执行；
    中间临时文件改放到 tmpdir 里。"""
    rc, msg = cc(a[:1] + ['-###'] + a[1:])
    if rc != 0: return rc, msg
    jobs = [shlex.split(l) for l in msg.splitlines() if l.startswith(' "')]
    if not jobs: return 1, 'clang -### 没有给出命令:\n' + msg
    ren = {}
    for k, j in enumerate(jobs[:-1]):   # 前几步的输出是临时文件
        if '-o' in j:
            t = j[j.index('-o') + 1]
            ren[t] = os.path.join(tmpdir, f'job{k}-' + os.path.basename(t))
    out = []
    for j in jobs:
        if len(j) < 2 or j[1] not in ('-cc1', '-cc1as'):
            return 1, '这一步不能在进程内执行: ' + ' '.join(j[:3])
        rc, m = cc(['clang'] + [ren.get(x, x) for x in j[1:]])
        out.append(m)
        if rc != 0: break
    for t in ren.values():
        try: os.remove(t)
        except OSError: pass
    return rc, ''.join(out)

def build(kit, dm, gen, work, cc, ld, embed=None, embed_flags='', out=None, sysroot=None, log=print, progress=None):
    """编出宿主可执行文件。gen = 放 game_profile.h 的目录；embed = gen_embed.py 生成的 .S（可选）。
    cc / ld 收到完整 argv，返回 (退出码, 输出文字)。返回可执行文件路径；失败抛 RuntimeError。"""
    b = load(kit)
    bad = check_sources(kit, dm, b)
    if bad: raise RuntimeError('宿主工具包和 dm 源码不是同一版本: ' + '; '.join(bad[:5]) + (f' 等 {len(bad)} 个' if len(bad) > 5 else ''))
    od = os.path.join(work, 'obj'); os.makedirs(od, exist_ok=True)
    objs, todo = [], [s for s in b['game']]
    if embed: todo.append(None)
    for i, src in enumerate(todo):
        if src is None:   # 嵌入的游戏模块
            o = os.path.join(od, 'embed.o')
            a = ['clang', '-target', b['target'], '-isysroot', sysroot or os.path.join(kit, 'sdk'), '-resource-dir', os.path.join(kit, 'clang'), '-c', embed, '-o', o]
            name = 'embed.S'
        else:
            o = os.path.join(od, src.replace('/', '__') + '.o'); a = compile_args(kit, b, dm, gen, src, o, sysroot); name = src
        if progress: progress(i, len(todo), name)
        rc, msg = in_process(cc, a, od) if src is None else cc(a)
        if rc != 0: raise RuntimeError(f'编译 {name} 失败 ({rc}):\n{msg[-4000:]}')
        objs.append(o)
    out = out or os.path.join(work, 'DmIOS')
    if progress: progress(len(todo), len(todo), '链接')
    rc, msg = ld(link_args(kit, b, objs, out, sysroot, segprot(embed_flags)))
    if rc != 0: raise RuntimeError(f'链接失败 ({rc}):\n{msg[-4000:]}')
    if msg.strip(): log(msg.strip()[-2000:])
    return out
