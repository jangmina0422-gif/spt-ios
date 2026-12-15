# nxios.ipa: the NSP script (nxnative scripts/build_ipa_from_nsp.py) on an iPhone, inside the app.
#   setup(rt): the process emulation (nxios.proc), the tool handlers (nxios.tools), the native tools, and what the chain's checks need on a device
#   build(nsp_dir, keys, out_ipa, language): the script's own steps; its build_ipa.sh (xcodegen + xcodebuild) is replaced by nxios.pack
# rt: the runtime folder: s2/ (porter and nxnative), bin/ (placeholders), tmp/
#   NXIOS_EXEC_<TOOL>=path (nx_extract, dmsh_xlate, spirv_cross): a test bed runs those executables instead of the dylibs' entry points
import os, re, sys, time
from pathlib import Path
from . import proc, tools

RT = None
REPO = None


def _fast_threads():
    """iOS 默认把 Python 线程当后台任务，调度到省电（小）核上；转换器是前台、用户在等，把每个新线程的 QoS 提到
    USER_INITIATED，让系统用性能（大）核跑。给线程池（concurrent.futures）的线程和普通 threading.Thread 都加上。"""
    if sys.platform not in ('ios', 'darwin') or getattr(_fast_threads, 'done', False): return
    _fast_threads.done = True
    import ctypes, concurrent.futures as cf, threading
    try: libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
    except OSError: return
    QOS_USER_INITIATED = 0x19
    def bump():
        try: libc.pthread_set_qos_class_self_np(QOS_USER_INITIATED, 0)
        except Exception: pass
    bump()   # 主线程
    _run = threading.Thread.run
    def run(self):
        bump(); _run(self)
    threading.Thread.run = run
    orig = cf.ThreadPoolExecutor.__init__
    def init(self, *a, **k):
        user = k.get('initializer')
        def ini(*ia):
            bump()
            if user: user(*ia)
        k['initializer'] = ini; k['initargs'] = k.get('initargs', ())
        orig(self, *a, **k)
    cf.ThreadPoolExecutor.__init__ = init


def _fresh_engine(rt):
    """Every conversion starts with the engine's modules imported afresh. nxios.proc shares sys.modules between the emulated processes, and the app's Python lives on
    from one conversion to the next, so a module imported for one game kept what it read then: dmsh_facts.py and tbdr_budget.py take the game's tables at import
    (DM_GAME), so the next game in the same app session would have used the first game's; own_compilers.py's check_tools stayed in tool_lock and broke the next
    setup (TypeError: check_tools() takes 0 positional arguments). Within one conversion the scripts still share modules, as before. → how many were dropped"""
    s2 = os.path.join(str(rt), 's2')
    bases = tuple({os.path.abspath(s2) + os.sep, os.path.realpath(s2) + os.sep})   # as imported (sys.path holds rt's own spelling) and resolved (/var → /private/var)
    gone = 0
    for name, m in list(sys.modules.items()):
        f = getattr(m, '__file__', None)
        if not isinstance(f, str) or not f.endswith(('.py', '.pyc')): continue
        try: paths = (os.path.abspath(f), os.path.realpath(f))
        except (OSError, ValueError): continue
        if any(x.startswith(bases) for x in paths): del sys.modules[name]; gone += 1
    if gone:
        import importlib; importlib.invalidate_caches()
    return gone


def setup(rt, dylibs=None, kit=None, nxcc=None):
    """dylibs: {'nx_extract': fn, 'dmsh_xlate': fn, 'spirv-cross': fn}, each fn(argc, argv, out_fd, err_fd) (ctypes); without one, NXIOS_EXEC_<TOOL> names an executable.
    kit: the host kit folder (default rt/hostkit); nxcc: the path of nxcc.dylib (the compiler the host is built with on the device)"""
    global RT, REPO
    RT = Path(rt); REPO = RT / 's2' / 'nxnative'
    gone = _fresh_engine(rt)
    if gone: print(f'nxios: the engine\'s modules imported afresh for this conversion ({gone} from the last one dropped)', flush=True)
    proc.install(bin_dir=str(RT / 'bin'))
    xlate = REPO / 'dm/gfx/tools/dmsh_xlate_bin/dmsh_xlate'
    extract = REPO / 'dm/tools/nx_extract_bin/nx_extract'
    spvc = REPO / 'dm/gfx/tools/spirv_cross_bin/spirv-cross'
    tools.register_native(str(xlate), str(extract), str(spvc))
    for name in ('nx_extract', 'dmsh_xlate', 'spirv-cross'):
        fn = (dylibs or {}).get(name)
        exe = os.environ.get('NXIOS_EXEC_' + name.upper().replace('-', '_'))
        if fn: tools.configure(name, 'dylib', fn, serial=name == 'nx_extract')
        elif exe: tools.configure(name, 'exec', exe)
    from . import pack; proc.tool('bash')(pack.bash)
    pack.KIT = str(kit or RT / 'hostkit')
    tools.SDK_PATH = os.path.join(pack.KIT, 'sdk')   # xcrun --show-sdk-path: the kit's copy of the iOS SDK
    if nxcc:
        from .cc import Nxcc
        pack.NXCC = Nxcc(str(nxcc))
    proc.placeholders()
    # the engine's Mac executables: placeholders where it keeps them (the scripts stat them and run them by path; nxios.proc runs the dylibs' entry points instead)
    for f, what in ((xlate, 'nxtools.dylib (built from dm/gfx/tools/dmsh_xlate)'), (extract, 'nxtools.dylib (built from dm/tools/nx_extract)'), (spvc, 'nxspirv.dylib (SPIRV-Cross)')):
        f.parent.mkdir(parents=True, exist_ok=True)
        if not f.exists(): f.write_text(f'nxios: {f.name} is part of {what}\n')
        os.chmod(f, 0o755)   # tool_lock finds SPIRV-Cross with shutil.which
    # the chain lock records the Mac's prebuilt translator and Apple's compilers: here the translator is built from the in-repo source (dmsh_xlate --source-sha checks that) and
    # the libraries hold MSL source; as own_compilers.py does for a Mac's own compilers, the differences are noted, not fatal
    # dmsh_build.py runs (through own_compilers.py, in this process: nxios.proc shares the modules) tool_lock.check_tools first. Here the translator is nxtools.dylib built from the
    # in-repo source (dmsh_xlate --source-sha checks that), SPIRV-Cross is nxspirv.dylib and the libraries hold MSL source: as own_compilers.py does for a Mac's own compilers, those
    # differences from the lock are noted, not fatal; a translator from other source, or one that does not run, still stops the build
    sys.path.insert(0, str(REPO / 'dm/gfx/tools')); import tool_lock
    # the module's own check, kept on the module: setup runs for every conversion, nxios.proc shares modules between them, and own_compilers.py puts its own
    # check_tools (no arguments) in tool_lock's place on every run, so the second conversion in one app session took that one for the strict check and stopped the
    # iOS shaders: "TypeError: check_tools() takes 0 positional arguments but 1 was given" (Shin chan: Shiro and the Coal Town after another game)
    strict = tool_lock.__dict__.setdefault('_nxios_strict', tool_lock.check_tools)
    def check_tools(check_metal=True):
        bad = strict(check_metal)
        keep = [b for b in bad if b.startswith('the translator') or (b.endswith('/ actual missing') and not b.startswith('metal_'))]
        note = [b for b in bad if b not in keep]
        if note: print('note: iPhone build: translator and SPIRV-Cross from the in-repo source in the app, MSL kept as source (compiled on the device); not the lock\'s tools: ' + '; '.join(note), flush=True)
        return keep
    tool_lock.check_tools = check_tools
    os.environ['DMSH_PCH'] = '0'   # dmsh_pch.py: no precompiled Metal header (the "compile" keeps source; nothing to precompile)
    os.environ['DMSH_PROCS'] = '0'   # dmsh_build.py: finish shaders in threads of its own process (its forked workers and their store pipes need processes)
    os.environ.setdefault('J', str(min(max(os.cpu_count() or 6, 4), 12)))   # 着色器翻译的线程数：按 iPad 的核数（引擎默认写死 8）
    if mb := _split_mem_mb(): os.environ.setdefault('DM_SPLIT_MEM_MB', str(mb))   # 拆着色器时大文件同时读进内存的上限（nxios.splitmem）
    from . import memwatch, splitmem; proc.SCRIPT_HOOKS['shader_split.py'] = splitmem.install
    memwatch.start()   # 内存快到 iOS 的上限时在日志里记一行（被杀掉时日志里什么都不会留下）   # 拆着色器：大 Unity 包映射着读，大文件轮流读（不改 shader_split.py：它算在着色器链版本号里）
    _fast_threads()   # 工作线程提到「用户发起」优先级，别被 iOS 丢到省电小核上（着色器翻译慢的主因）
    os.environ['DM_ALLOW_OTHER_METAL'] = '1'   # own_compilers.py --check-metal: the "compiler" keeps MSL source (nxios.tools xcrun)
    os.environ.setdefault('TMPDIR', str(RT / 'tmp')); (RT / 'tmp').mkdir(exist_ok=True)
    if os.name == 'nt':   # a Windows test bed: the tools look up Apple's clonefile in the process (ctypes.CDLL(None)), which Windows cannot open; they fall back to a copy without it
        import ctypes
        real = ctypes.CDLL
        class _NoSymbols:
            def __getattr__(self, n): raise AttributeError(n)
        ctypes.CDLL = lambda name, *a, **k: _NoSymbols() if name is None else real(name, *a, **k)


def _split_mem_mb():
    """拆着色器（shader split）时，大文件同时读进内存的总量上限（MB）：这台 iPad 现在还能用的内存的 1/3，256~1536 之间。引擎的「进程池」在这里是线程，
    共用转换器的一份内存；超过 iOS 给 App 的上限，系统直接杀掉转换器，日志里一个字也不留（太鼓达人 咚咚雷音祭在 4 GB 的 iPad Air 4 上）"""
    if sys.platform != 'ios': return 0
    try:
        import ctypes
        f = ctypes.CDLL(None).os_proc_available_memory; f.restype, f.argtypes = ctypes.c_size_t, []
        avail = f()
    except (OSError, AttributeError): avail = 0
    return max(256, min(1536, (avail // 3) >> 20)) if avail else 512


STEP_NAMES = {   # 引擎的步骤名 → 中文（没列的就原样显示）
    'iOS shaders': 'iOS 着色器', 'shaders': '着色器', 'compiling': '编译着色器', 'translating': '转换着色器',
    'decompress NSZ': '解压 NSZ', 'decompress XCZ': '解压 XCZ', 'extract': '解包', 'extracting': '解包',
    'RomFS': '游戏数据', 'pack': '打包', 'packing': '打包', 'sign': '签名', 'IPA': '打包 IPA',
}


def _bar_progress(b):
    """引擎每发一个进度事件（{"ev":"progress", done, total, eta}），再画一条会就地更新的进度条行（{"ev":"step"}），
    转换器界面只认 step 行，不显示 done/total，所以着色器编译时看着像卡住"""
    import json, time
    orig = b.PROG._json
    last = [0.0]
    from . import memwatch
    def _json(obj):
        orig(obj)
        try:
            if obj.get('ev') in ('stage', 'progress') and obj.get('name'):
                memwatch.STAGE = ' · '.join(STEP_NAMES.get(x, x) for x in (obj.get('name'), obj.get('step')) if x)
            if obj.get('ev') != 'progress': return
            done, total = obj.get('done'), obj.get('total')
            now = time.time()
            if not done or not total: return
            if now - last[0] < 1 and obj.get('frac', 0) < 0.999: return
            last[0] = now
            name = STEP_NAMES.get(obj.get('name') or '', obj.get('name') or '')
            step = STEP_NAMES.get(obj.get('step') or '', obj.get('step') or '')
            what = f'{name} · {step}' if step and step not in name else (name or step or '进度')
            frac = min(max((done / total), 0.0), 1.0); k = int(frac * 24)
            unit = obj.get('unit')
            if unit == 'B': amt = f'{done / 2**30:.2f} / {total / 2**30:.2f} GB'
            else: amt = f'{done:,} / {total:,}' + (f' {unit}' if unit else '')
            txt = f'{what}  {"━" * k}{"─" * (24 - k)}  {frac * 100:.0f}%  {amt}'
            eta = obj.get('eta')
            if eta and frac < 0.999:
                txt += f'  还剩约 {int(eta // 60)} 分钟' if eta >= 90 else f'  还剩约 {int(eta)} 秒'
            print(json.dumps({'ev': 'step', 'step': txt}, ensure_ascii=False), flush=True)
        except Exception: pass
    b.PROG._json = _json


KINDS = {'Application': '本体', 'Patch': '更新', 'AddOnContent': 'DLC', 'Delta': '增量更新', 'DataPatch': '数据更新'}


def _explain_missing_base(b):
    """引擎只说 no base game NSP found：把文件夹里每个游戏文件到底是什么（本体 / 更新 / DLC、游戏 ID、版本）用中文说出来"""
    scan = b.scan_nsps
    def scan_nsps(nsp_dir, contents_of, want=None):
        seen, checked = {}, {}
        def co(paths):
            r = contents_of(paths)
            short = [q for q, m in r.items() if isinstance(m, str) and 'lies outside the package payload' in m]
            if short:   # 太鼓达人的 DLC：只缺了末尾的证书。对引擎读的这个文件本身补齐，再读一次
                from nxios import pan
                print(f'{len(short)} 个游戏文件比文件表说的短：', flush=True)
                again = [q for q in short if pan.pad_package(str(q))]
                if again: r.update(contents_of(again))
            hashed = [q for q, m in r.items() if isinstance(m, str) and 'HashVerificationFailed' in m and str(q).lower().endswith(('.xci', '.xcz'))]
            if hashed:   # 哆啦A梦牧场物语的本体 XCI：分区校验不对。被工具改过、只是校验值没更新的，重算校验值再读；改不了的自己核对一遍，说清楚是文件坏了（哪里）还是读错了
                from nxios import pan
                print(f'{len(hashed)} 个 XCI 的分区校验不对：', flush=True)
                fixed = [q for q in hashed if pan.xci_fix(str(q))]
                if fixed: r.update(contents_of(fixed))
                for q in hashed:
                    m = r.get(q)
                    if q not in fixed: checked[q] = pan.xci_check(str(q))
                    elif isinstance(m, str):
                        checked[q] = f'{Path(q).name} 坏了：校验值按实际内容重算过，还是读不出来（{m}）：文件里的内容本身不对'
                        print(f'  {checked[q]}', flush=True)
                    else: print(f'  {Path(q).name}：重算校验值以后读出来了', flush=True)
            seen.update(r); return r
        try: return scan(nsp_dir, co, want)
        except b.BuildError as e:
            if 'no base game' in str(e):
                unread = {p: m for p, m in seen.items() if isinstance(m, str)}
                if unread:   # 本体在，只是读不出来：不说「没有本体」
                    print('[RED] 游戏文件读不出来，找不到本体：' + '；'.join(checked.get(p) or f'{Path(p).name}（{m}）' for p, m in unread.items()), flush=True)
                    print('  文件夹里的游戏文件：', flush=True)
                else: print('[RED] 这个游戏文件夹里没有「本体」（游戏 ID 结尾是 000 的那个文件），只有：', flush=True)
                for p, m in seen.items():
                    if isinstance(m, str): what = f'读不出来（{m}）'
                    else: what = '、'.join(f'{KINDS.get(t, t)}（游戏 ID {i:016X}，版本 v{v}）' for t, i, v in m) or '不是本体、更新或 DLC'
                    print(f'  {Path(p).name}：{what}', flush=True)
                if unread: print('  读不出来的文件要换一份好的：重新上传或重新下载它（上面写了哪里不对）；有 NSP 版的本体也可以换成 NSP', flush=True)
                else: print('  更新和 DLC 要和本体一起才能转：把本体放进同一个文件夹（网盘里放进同一个网盘文件夹，再对「网盘」点一次刷新）', flush=True)
            raise
    b.scan_nsps = scan_nsps


class _StaleProfile(BaseException):   # not an Exception: cli lets it through (its finally still restores the environment), build moves the profile aside and runs again
    def __init__(self, root, builds, version):
        super().__init__(root); self.root, self.builds, self.version = Path(root), list(builds), version


def _stale_profile(b):
    """上次转换（例如只有本体时）留下的临时配置只登记了旧版本，这次文件夹里多了更新：引擎拒绝打包并要求手动换个空文件夹重新分析。
    转换器替用户做这件事：把旧配置改名留着（不删除），重新分析一次"""
    pick = b.provisional_version
    def provisional_version(have, builds, requested, profile_root):
        version = requested or max(have, key=b.vnum)
        if not requested and version in have and version not in builds and builds:
            raise _StaleProfile(profile_root, builds, version)
        return pick(have, builds, requested, profile_root)
    b.provisional_version = provisional_version


NAME_ORDER = ('zh-Hans', 'zh-Hant', 'en-US', 'ja')   # 同转换器给文件夹起名的顺序（app.NACP_ORDER）


def nacp_names(nacp, path):
    """{语言代码: 名字}，和引擎的 nacp.names 一样，只是名字里的全角空格（U+3000）、不换行空格这类空白不算「不能显示」：
    引擎用 str.isprintable() 判断，Python 认为这些字符不可打印，于是整个名字作废。日文、中文的游戏名常带全角空格（ドラえもん　のび太の牧場物語）"""
    out = {}
    for (code, _), t in zip(nacp.LANGUAGES, _titles(path)):
        if t: out[code] = t
    return out


def _titles(path):   # control.nacp 标题区每个语言的名字（空白统一成普通空格、去掉首尾）；读不出来的是 ''
    import struct, zlib
    try: b = Path(path).read_bytes()
    except OSError: return []
    t = b[:0x3000]
    if len(b) >= 2:
        try:
            d = zlib.decompressobj(-15); z = d.decompress(b[2:2 + struct.unpack_from('<H', b)[0]], 0x6000 + 1)
            if d.eof and len(z) == 0x6000: t = z
        except zlib.error: pass
    out = []
    for i in range(len(t) // 0x300):
        raw = t[i * 0x300:i * 0x300 + 0x200].split(b'\0', 1)[0]
        try: n = raw.decode('utf-8')
        except UnicodeDecodeError: out.append(''); continue
        if not all(ch.isprintable() or ch.isspace() for ch in n): out.append(''); continue   # 控制字符之类：不是名字
        out.append(re.sub(r'\s+', ' ', n).strip())
    return out


def _app_name(b):
    """桌面上的 App 名：引擎取 control.nacp 里第一个有名字的语言（美式英语排第一），亚洲版游戏（只有韩 / 繁 / 简）就成了韩文名。
    没在设置里填名字时，按转换的语言、简体、繁体、英语、日语的顺序取，再是别的有名字的语言（名字里的全角空格不算坏字）。
    control.nacp 里一个名字都读不出来（或者没有这个文件）时，引擎会停下（no game name in the base extraction）：用游戏文件夹的名字（哆啦A梦 大雄的牧场物语）"""
    pick = b.extracted_app_name
    def extracted_app_name(requested, configured, game, base, profile_name=''):
        if not (requested or configured):
            nacp = getattr(b, 'nacp', None) or __import__('nacp')   # main imports it (global nacp) before naming the app
            for ctrl in (Path(game) / 'control.nacp', Path(base) / 'control.nacp'):
                ns = nacp_names(nacp, ctrl)
                for c in dict.fromkeys(x for x in (b._nxios_lang, b.LANG_NEAR.get(b._nxios_lang), *NAME_ORDER, *ns) if x):
                    if ns.get(c): return ns[c]
        got = pick(requested, configured, game, base, profile_name)
        if got or requested or configured: return got
        folder = re.sub(r'\s+', ' ', os.path.basename(os.path.normpath(getattr(b, '_nxios_nsp_dir', '') or ''))).strip()
        if folder:
            have = [p for p in (Path(game) / 'control.nacp', Path(base) / 'control.nacp') if p.is_file()]
            print(f'control.nacp 里读不出游戏名（{"文件在，名字都是空的或读不出来" if have else "解出来的游戏里没有这个文件"}）：App 名用游戏文件夹的名字「{folder}」', flush=True)
        return folder
    b.extracted_app_name = extracted_app_name


def _heap_guess(b):
    """有「虚拟地址内存」（NPDM system resource）又自己设堆的游戏：引擎猜一个 5 GB 的块、堆区只有 128 MB，再在 Mac 上启动游戏一次（heap check）看它要多少堆、改配置。
    iPad 上没有这一步（不能在转换器里启动游戏），配置就停在 128 MB，游戏一 SetHeapSize 就崩（太鼓达人：要 384 MB）。
    这里照 heap check 的规则（profile_guess.heap_signals）按「游戏能要的最大的堆」来分：应用内存池 − 64 MB 给堆区，块里剩下的给 alias 区（至少 1 GB；
    iPad 地址空间够时游戏启动时会把 alias 区扩到 16 GB，profile 里的 mem_alias 只决定堆区留多大）。只是地址空间，不是内存"""
    rw = b.rewrite
    def rewrite(py, repo, exe_dir, out, env, logs, g, provisional=False, *a, **k):
        g = rw(py, repo, exe_dir, out, env, logs, g, provisional, *a, **k)
        try:
            if provisional and not b.heap_checked(g) and b.pg.heap_check_needed(exe_dir): g = _size_heap(b, g)
        except Exception as e: b.say(f'[RED] nxios: heap region left as guessed ({type(e).__name__}: {e})')
        return g
    b.rewrite = rewrite


def _size_heap(b, g):
    MiB = 1 << 20
    reserve, alias, stack, pool = (int(g.get(k), 0) for k in ('mem_reserve', 'mem_alias', 'mem_stack', 'app_pool'))
    heap, req = reserve - 0x10000000 - stack - alias, pool - 64 * MiB
    p = g.dir / 'game.tsv'
    stamp = lambda how: b.atomic_text(p, p.read_text(encoding='utf-8') + f'\n# heap check: {time.strftime("%Y-%m-%d")}, not run on the iPad (it boots the game on a Mac): {how}\n')
    if req <= heap:
        stamp(f'the {heap // MiB} MB heap region already holds the app pool less 64 MB'); return type(g)(g.dir)
    why = (f'no heap check on the iPad: the heap region takes the largest heap the game can ask for (the {pool // MiB} MB app pool less 64 MB) instead of {heap // MiB} MB, '
           'the alias region the rest of the block (the game widens it to 16 GB where the iPad has the address space)')
    sig = {k: (v, why) for k, (v, _) in b.pg.heap_signals(f'SetHeapSize OOM: req {req:#x}', g).items() if k in ('mem_alias', 'mem_reserve') and g.get(k, '') != v}
    if sig: g = b.set_keys(g, sig, 'Heap region on the iPad')
    stamp('heap region from the app pool' + (f'; set {", ".join(f"{k} {v}" for k, (v, _) in sig.items())}' if sig else ''))
    b.say('heap check: not on the iPad (it boots the game on a Mac); ' + (', '.join(f'{k} {v}' for k, (v, _) in sig.items()) or 'nothing to change') + f': {why}')
    print(f'这个游戏自己设堆内存，引擎原来只猜了 {heap // MiB} MB（Mac 上会启动游戏量一下，iPad 上量不了）：改成按最大能要的 {req // MiB} MB 留地址空间', flush=True)
    return type(g)(g.dir)


def _no_seed(b):
    """引擎做完后在 ~/.local（iOS 不让写，日志里一行红字）存一份「build seed」：Mac 上不用 NSP 和 prod.keys 就能重新打包用的。
    转换器没有这个功能，转换完还会删工作文件省空间，就不存了"""
    b._persist_build_seed = lambda *a, **k: None


def _is_shell(p):   # 边读边转的空壳（nxios.pan.stream 放的，读它时从云盘取）
    from nxios import nupmap
    try: st = os.stat(p)
    except (OSError, TypeError): return False
    return (st.st_dev, st.st_ino) in nupmap.SHELLS


NXSHA = 'extract.nxios'   # 解包好的文件夹里：解包它的 nx_extract 的源码 sha（_adopt 只认同一个 nx_extract 解的）


def _adopt(b, dst, name, base, upd, app, repo):
    """边读边转的游戏，上次已经解包好但引擎不认的（extract.key 里记着空壳的修改时间，以前每次转换都变：见 pan._shell_mtime）：
    游戏包的内容编号（NCA 的哈希）、版本、是否放过损坏文件都和上次解包时一样（RomFS.img.id），镜像大小也对，解包程序也是同一个，
    就把 extract.key（和网页的 html.key）改成这次的，引擎接着用，不再从头解包（几十分钟，还要再占一份游戏那么大的空间）"""
    if not any(_is_shell(p) for p in (base, upd) if p): return
    kf, idf, img = dst / 'extract.key', dst / 'RomFS.img.id', dst / 'RomFS.img'
    if not (kf.is_file() and idf.is_file() and img.is_file() and (dst / 'ExeFS' / 'main').exists()): return
    flags = b.extract_flags(app); key = b.extraction_key(repo, 'program', (base, upd), flags)
    old, _, note = kf.read_text().partition('\n')
    if old == key: return
    sha = b.nx_extract_source_sha(repo)
    if (dst / NXSHA).is_file() and (dst / NXSHA).read_text().strip() != sha: return   # 换了解包程序：照引擎的规矩重新解包
    import json
    have = json.loads(idf.read_text())
    if have.pop('bytes', None) != img.stat().st_size: return
    have.pop('sha256', None)
    want = b.image_identity(app, name, base, upd)
    if None in want['contents'] or have != json.loads(json.dumps(want)): return
    kf.write_text(f'{key}\n{note.strip()}\n')
    hk = dst / 'html.key'
    if (dst / 'html').is_dir() and hk.is_file(): hk.write_text(f'{b.extraction_key(repo, "html pages", (base, upd), flags)}\n')
    print(f'nxios: 上次从云盘解包好的 {name} 接着用（游戏包的内容和上次解包时一样），不用重新解包', flush=True)


def _drop_cloud_cache():
    from nxios import pan
    v = pan.VFS
    if v is None or v.closed: return
    freed = v.drop_disk()
    if not freed: return
    try: st = os.statvfs(os.path.dirname(v.cache_dir)); free = f'，iPad 现在还有 {st.f_bavail * st.f_frsize / 2**30:.1f} GB'
    except (OSError, TypeError): free = ''
    print(f'边读边转：游戏解包好了，从云盘读到的 {freed / 2**30:.2f} GB 本机缓存删掉，给后面的步骤腾地方{free}'
          f'（再转换这个游戏直接用解包好的文件，不用再从云盘读）', flush=True)


def _cloud_extract(b):
    """边读边转的游戏：上次解包好的接着用（_adopt）；解包都做完就删掉从云盘读到的本机缓存（pan.Vfs.drop_disk），腾出一份游戏那么大的空间
    给着色器和打包 IPA（王国之泪：缓存 16.5 GB + 解包 15.9 GB 以后，打包前只剩不到 5 GB，引擎停下了）。
    解包都做完：一个程序的游戏是 _run_build_pipeline 开始时（解包、网页、DLC 都在它前面）；几个程序的游戏（profile 的 programs）是
    other_programs 做完别的程序以后（它们从同一个包解包，缓存留到那时）"""
    import functools
    real_extract, real_run, real_other = b.extract, b._run_build_pipeline, b.other_programs
    @functools.wraps(real_extract)
    def extract(nx, keys, ex, name, base, upd, logs, app, repo, marker=None):
        dst = ex / name
        try: _adopt(b, dst, name, base, upd, app, repo)
        except Exception as e: print(f'nxios: 没能核对上次解包好的 {name}（{type(e).__name__}: {e}），照常解包', flush=True)
        out = real_extract(nx, keys, ex, name, base, upd, logs, app, repo, marker)
        try: (Path(out) / NXSHA).write_text(b.nx_extract_source_sha(repo) + '\n')
        except Exception: pass
        return out
    @functools.wraps(real_run)   # call_pipeline 按函数签名传参数：wraps 让它看到原来的签名
    def run(*a, **k):
        g, args = k.get('g'), k.get('args')
        try: multi = bool(g is not None and g.get('programs', '')) or getattr(args, 'in_programs', None) is not None
        except Exception: multi = True
        if not multi: _drop_cloud_cache()
        return real_run(*a, **k)
    @functools.wraps(real_other)
    def other_programs(*a, **k):
        r = real_other(*a, **k)
        args = a[0] if a else k.get('args')
        if getattr(args, 'in_programs', None) is None: _drop_cloud_cache()
        return r
    b.extract, b._run_build_pipeline, b.other_programs = extract, run, other_programs


def _move_aside(root, builds):
    """profile → profile.旧-v0（已有就加编号）：引擎的规矩是不删用户的数据"""
    tag = '-'.join(str(x) for x in builds)[:60] or 'old'
    for n in range(100):
        new = root.with_name(f'{root.name}.旧-{tag}' + (f'-{n}' if n else ''))
        if not new.exists():
            root.rename(new); return new
    raise OSError(f'{root}: too many old profiles')


def build(nsp_dir, keys, out_ipa, language=None, extra=(), lang_fallback=False):
    """lang_fallback: the Windows tool's 不支持时自动换繁体中文，再不行用默认 (a language the game lacks: Traditional Chinese, else English, else the game's first, instead of stopping)"""
    sys.path.insert(0, str(REPO / 'scripts'))
    import build_ipa_from_nsp as b
    if not getattr(b, '_nxios_wrapped', False):
        b._nxios_wrapped = True
        pick, rm = b.game_language, b.rmtree
        def game_language(want, asked, have):
            if b._nxios_fallback and have and want not in have and b.LANG_NEAR.get(want) not in have:
                for alt in ('zh-Hant', 'en-US', 'en-GB'):
                    if alt in have: b.say(f'the game has no {want}: {alt} instead'); return alt
                return pick(want, False, have)
            return pick(want, asked, have)
        def rmtree(p):   # the extracted files deleted (--no-keep-extracted): keep each version's name and icon for the app (renaming the folder, the folder's icon)
            p = Path(p)
            if p.name == 'extract' and p.is_dir():
                import shutil
                for v in p.glob('v*'):
                    for f in ('control.nacp', 'icon.jpg'):
                        if (v / f).is_file(): (p.parent / 'info' / v.name).mkdir(parents=True, exist_ok=True); shutil.copy2(v / f, p.parent / 'info' / v.name / f)
            rm(p)
        b.game_language, b.rmtree = game_language, rmtree
        _explain_missing_base(b)
        _stale_profile(b)
        _app_name(b)
        _heap_guess(b)
        _no_seed(b)
        _cloud_extract(b)
        _bar_progress(b)   # 把引擎的进度事件也画成一条会更新的进度条（转换器界面只显示步骤名，不显示 done/total）
    import pack_nup
    from nxios import nupmap
    nupmap.install(pack_nup)   # .nup read straight from the cloud: no mmap of the shell
    b._nxios_fallback = lang_fallback
    b._nxios_lang = language; b._nxios_nsp_dir = str(nsp_dir)
    b.TOOL_PATHS = [str(RT / 'bin')]
    if os.name == 'nt': b.can_clone = lambda d: False   # a Windows test bed: clonefile is Apple's (the iPhone has it)
    argv = [str(nsp_dir), '-k', str(keys), '-o', str(out_ipa), '--progress', 'json', '--no-heap-check', '--gpu', 'none', '--allow-other-metal', *extra]   # --gpu none: the pipeline archive needs metal-tt (a Mac tool)
    if language: argv += ['-l', language]
    for again in (False, True):
        try: return b.cli(argv)
        except _StaleProfile as s:
            if again: b.PROG.say(f'[RED] the provisional profile at {s.root} still describes {", ".join(s.builds)}, not {s.version}'); return 1
            new = _move_aside(s.root, s.builds)
            print(f'上次转换留下的临时配置只登记了 {", ".join(s.builds)}，这次文件夹里要转的是 {s.version}（多了更新）：'
                  f'旧配置改名为 {new.name} 留着，重新分析游戏', flush=True)
            b.say(f'stale provisional profile ({", ".join(s.builds)}, inputs select {s.version}): moved to {new}, surveying again')


if __name__ == '__main__':   # test bed: python3 -m nxios.ipa <rt> <nsp_dir> <keys> <out.ipa> [language]
    setup(sys.argv[1])
    sys.exit(build(*sys.argv[2:5], *(sys.argv[5:6] or [None])))
