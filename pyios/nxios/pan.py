# MinaTool 云盘：在网盘里认出游戏，下载到 iPad 再转换。界面不用改（转换器 App 只列出放着 .nsp 的文件夹）：
#   - 转换器的文件夹里有一个「网盘」文件夹，里面的 网盘.nsp 是个小文本文件（不是游戏），转换器就把「网盘」列成一个游戏；
#     对它点「转换」= 登录 / 刷新网盘里的游戏列表：网盘里每个放着游戏文件（nsp / nsz / xci / xcz）的文件夹，
#     在转换器的文件夹里建一个同名文件夹，里面放一个 网盘.nsp（记着要下载哪些文件）
#   - 对这样的游戏文件夹点「转换」：先把网盘里的文件下载进来（断点续传），再照常转换
#   - 登录：在「网盘」文件夹里把 登录码.txt 改名成 App 云盘页「网页登录码」显示的码（例如 ABCD-2345.txt），
#     或者放一个 网盘账号.txt（两行：账号=…  密码=…）。登录状态由 iOS 保存（和浏览器的 cookie 一样），过期了再给一次
# 网络：iPhone 上的 Python 没有 ssl 模块，HTTPS 走系统的 NSURLConnection（ctypes 调 Objective-C）；别的平台（测试）走 urllib
import hashlib, json, os, re, shutil, sys, time, zlib

BASE = os.environ.get('NXIOS_PAN_BASE', 'https://api-r905qr.mina.center')
HOME = '网盘'                    # 转换器文件夹里的入口文件夹
MARK = '网盘.nsp'                # 占位文件（入口和每个网盘游戏都用这个名字）
GAME_EXTS = ('.nsp', '.nsz', '.xci', '.xcz', '.nup')   # .nup：Switch 2 等打包成一个 NUP 容器的游戏（本体、更新、DLC 在一个文件里）
CHUNK = 32 << 20                 # 每次请求下载 32 MB（NSURLConnection 一次把内容放进内存）
CODE_RE = re.compile(r'^([A-Za-z0-9]{4}-[A-Za-z0-9]{4})(\.txt)?$')


def say(msg): print(msg, flush=True)


class PanError(Exception): pass


# ---------------------------------------------------------------- HTTP
class _ObjC:
    """NSURLConnection.sendSynchronousRequest（同步，不用 block）。cookie 自动存在 App 的 NSHTTPCookieStorage 里，重定向（到腾讯云 COS）自动跟随。"""
    def __init__(self):
        import ctypes as C
        self.C = C
        self.objc = C.CDLL('/usr/lib/libobjc.A.dylib')
        C.CDLL('/System/Library/Frameworks/Foundation.framework/Foundation')
        self.objc.objc_getClass.restype = C.c_void_p; self.objc.objc_getClass.argtypes = [C.c_char_p]
        self.objc.sel_registerName.restype = C.c_void_p; self.objc.sel_registerName.argtypes = [C.c_char_p]
        self.objc.objc_autoreleasePoolPush.restype = C.c_void_p
        self.objc.objc_autoreleasePoolPop.argtypes = [C.c_void_p]
        self._send = C.cast(self.objc.objc_msgSend, C.c_void_p).value

    def cls(self, n): return self.objc.objc_getClass(n.encode())

    def msg(self, obj, sel, *args, restype=None, argtypes=()):
        C = self.C
        if restype is None: restype = C.c_void_p
        f = C.CFUNCTYPE(restype, C.c_void_p, C.c_void_p, *argtypes)(self._send)
        return f(obj, self.objc.sel_registerName(sel.encode()), *args)

    def nsstr(self, s): return self.msg(self.cls('NSString'), 'stringWithUTF8String:', s.encode(), argtypes=(self.C.c_char_p,))

    def pystr(self, o):
        if not o: return ''
        p = self.msg(o, 'UTF8String', restype=self.C.c_char_p)
        return p.decode('utf-8', 'replace') if p else ''

    def request(self, method, url, headers=None, body=None, timeout=120.0):
        C = self.C
        pool = self.objc.objc_autoreleasePoolPush()
        try:
            u = self.msg(self.cls('NSURL'), 'URLWithString:', self.nsstr(url), argtypes=(C.c_void_p,))
            if not u: raise PanError(f'网址不对: {url}')
            r = self.msg(self.cls('NSMutableURLRequest'), 'requestWithURL:cachePolicy:timeoutInterval:', u, 1, timeout,
                         argtypes=(C.c_void_p, C.c_ulong, C.c_double))
            self.msg(r, 'setHTTPMethod:', self.nsstr(method), restype=C.c_void_p, argtypes=(C.c_void_p,))
            for k, v in (headers or {}).items():
                self.msg(r, 'setValue:forHTTPHeaderField:', self.nsstr(v), self.nsstr(k), argtypes=(C.c_void_p, C.c_void_p))
            if body is not None:
                d = self.msg(self.cls('NSData'), 'dataWithBytes:length:', body, len(body), argtypes=(C.c_char_p, C.c_ulong))
                self.msg(r, 'setHTTPBody:', d, argtypes=(C.c_void_p,))
            if self.cls('NSURLConnection'):
                resp, err = C.c_void_p(), C.c_void_p()
                data = self.msg(self.cls('NSURLConnection'), 'sendSynchronousRequest:returningResponse:error:', r, C.byref(resp), C.byref(err),
                                argtypes=(C.c_void_p, C.c_void_p, C.c_void_p))
                resp, err = resp.value, err.value
                out = self._bytes(data)
            else: resp, err, out = self._session(r, timeout)
            if not resp and err and self.msg(err, 'code', restype=C.c_long) == -1012:
                return 401, out   # NSURLErrorUserCancelledAuthentication: what the system makes of a 401 answer (no login) when nobody handles the challenge
            if not resp:
                why = self.pystr(self.msg(err, 'localizedDescription')) if err else '没有回应'
                raise PanError(f'连不上网盘: {why}')
            fu = self.msg(resp, 'URL')   # 跟随重定向后的最终地址（云盘文件真正所在的腾讯云 COS）
            _tls.final = self.pystr(self.msg(fu, 'absoluteString')) if fu else url
            return self.msg(resp, 'statusCode', restype=C.c_long), out
        finally:
            self.objc.objc_autoreleasePoolPop(pool)


    def _bytes(self, data):
        C = self.C
        if not data: return b''
        n = self.msg(data, 'length', restype=C.c_ulong)
        return C.string_at(self.msg(data, 'bytes'), n) if n else b''

    def _session(self, r, timeout):
        """没有 NSURLConnection 时（以后的 iOS）：NSURLSession dataTaskWithRequest:completionHandler:，完成回调是用 ctypes 拼出来的全局 block"""
        import threading
        C = self.C
        box, done = {}, threading.Event()
        CB = C.CFUNCTYPE(None, C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p)
        def invoke(_blk, data, resp, err):
            box['out'] = self._bytes(data)
            if resp: self.msg(resp, 'retain')
            if err: self.msg(err, 'retain')
            box['resp'], box['err'] = resp, err
            done.set()
        cb = CB(invoke)
        class Desc(C.Structure): _fields_ = [('reserved', C.c_ulong), ('size', C.c_ulong)]
        class Block(C.Structure): _fields_ = [('isa', C.c_void_p), ('flags', C.c_int32), ('reserved', C.c_int32), ('invoke', C.c_void_p), ('desc', C.c_void_p)]
        desc = Desc(0, C.sizeof(Block))
        isa = C.addressof(C.c_char.in_dll(C.CDLL(None), '_NSConcreteGlobalBlock'))   # libSystem's global block class
        blk = Block(isa, 1 << 28, 0, C.cast(cb, C.c_void_p).value, C.addressof(desc))
        sess = self.msg(self.cls('NSURLSession'), 'sharedSession')
        task = self.msg(sess, 'dataTaskWithRequest:completionHandler:', r, C.addressof(blk), argtypes=(C.c_void_p, C.c_void_p))
        self.msg(task, 'resume')
        if not done.wait(timeout + 30): self.msg(task, 'cancel'); raise PanError('网盘没有回应（超时）')
        return box.get('resp'), box.get('err'), box.get('out', b'')


class _Urllib:
    """测试用（不是 iOS 的时候）：urllib + 存在文件里的 cookie"""
    def __init__(self, cookie_file=None):
        import http.cookiejar, urllib.request
        self.jar = http.cookiejar.LWPCookieJar(cookie_file) if cookie_file else http.cookiejar.CookieJar()
        if cookie_file and os.path.exists(cookie_file): self.jar.load(ignore_discard=True, ignore_expires=True)
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.file = cookie_file

    def request(self, method, url, headers=None, body=None, timeout=120.0):
        import urllib.error, urllib.request
        req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
        try:
            with self.op.open(req, timeout=timeout) as r: st, out = r.status, r.read(); _tls.final = r.geturl()
        except urllib.error.HTTPError as e: st, out = e.code, e.read(); _tls.final = url
        except OSError as e: raise PanError(f'连不上网盘: {e}')
        if self.file: self.jar.save(ignore_discard=True, ignore_expires=True)
        return st, out


import threading as _threading
_tls = _threading.local()   # 每个线程最近一次请求的最终地址


def final_url(): return getattr(_tls, 'final', '')


_http = None
def http():
    global _http
    if _http is None:
        _http = _ObjC() if sys.platform == 'ios' else _Urllib(os.environ.get('NXIOS_PAN_COOKIES'))
    return _http


def _json(status, body, what):
    try: d = json.loads(body.decode('utf-8')) if body else {}
    except ValueError: d = {}
    if status == 401 or status == 403: raise PanError('NOLOGIN' if status == 401 else (d.get('detail') if isinstance(d.get('detail'), str) else '没有权限'))
    if status >= 400 or not isinstance(d, dict):
        raise PanError(f'{what}失败（HTTP {status}）' + (f'：{d["detail"]}' if isinstance(d.get('detail'), str) else ''))
    return d


def api(path, method='GET', body=None):
    b = json.dumps(body).encode() if body is not None else None
    h = {'Accept': 'application/json'}
    if b is not None: h['Content-Type'] = 'application/json'
    st, out = http().request(method, BASE + path, h, b, 60.0)
    return _json(st, out, path)


# ---------------------------------------------------------------- 登录
def login(home):
    """有登录码文件 / 账号文件就登录（用过的登录码文件删掉）；然后确认已经登录"""
    for n in sorted(os.listdir(home)):
        m = CODE_RE.match(n)
        if m:
            p = os.path.join(home, n)
            try: os.remove(p)
            except OSError: pass
            say(f'用登录码 {m.group(1)} 登录网盘…')
            try: api('/pan/code', 'POST', {'code': m.group(1).upper()})
            except PanError as e:
                if str(e) == 'NOLOGIN': raise PanError(f'登录码 {m.group(1)} 不对或已经过期：在 App 里重新取一个')
                raise
            break
    else:
        acc = next((p for p in (os.path.join(home, '网盘账号.txt'), os.path.join(os.path.dirname(home), '网盘账号.txt')) if os.path.isfile(p)), '')   # 「网盘」文件夹里，或转换器最上层
        if acc:
            kv = {}
            for line in open(acc, encoding='utf-8-sig', errors='replace'):
                if '=' in line or '＝' in line:
                    k, v = re.split('[=＝]', line, 1); kv[k.strip()] = v.strip()
            user, pw = kv.get('账号') or kv.get('username'), kv.get('密码') or kv.get('password')
            if user and pw:
                try: return api('/cloud/api/me')
                except PanError as e:
                    if str(e) != 'NOLOGIN': raise
                say(f'用账号 {user} 登录网盘…')
                try: api('/pan/login', 'POST', {'username': user, 'password': pw})
                except PanError as e:
                    if str(e) == 'NOLOGIN': raise PanError(f'网盘账号或密码不对（{os.path.basename(acc)} 里的 账号={user}）')
                    raise
    try: return api('/cloud/api/me')
    except PanError as e:
        if str(e) == 'NOLOGIN':
            raise PanError('还没有登录网盘：打开 MinaTool App 的云盘页，点「网页登录码」，'
                           f'然后在“文件”App 里把「{HOME}」文件夹里的 登录码.txt 改名成那个码（例如 ABCD-2345.txt），再点一次「{HOME}」的转换')
        raise


# ---------------------------------------------------------------- 找游戏
def browse(folder):
    """一个文件夹里的全部子文件夹和文件（分页取完：文件夹也可能分在几页里，按 id 去重）"""
    folders, files, seen, off, path = [], [], set(), 0, None
    for _ in range(500):
        d = api('/cloud/api/browse?' + _q({'folder': folder, 'q': '', 'offset': off, 'sort': 'name', 'order': 'asc'}))
        if path is None: path = d.get('path')
        new = 0
        for f in d.get('folders') or []:
            k = ('d', f.get('id'))
            if k not in seen: seen.add(k); folders.append(f); new += 1
        got = d.get('files') or []
        for f in got:
            k = ('f', f.get('id'))
            if k not in seen: seen.add(k); files.append(f); new += 1
        off += len(got)
        if not got or not new or off >= int(d.get('total') or 0): break
    return folders, files, path


def _q(d):
    import urllib.parse
    return urllib.parse.urlencode(d)


def find_games(limit=3000):
    """网盘里放着游戏文件的文件夹 → [(文件夹路径, [文件…])]；网盘最上层直接放的游戏文件算一个「网盘根目录」"""
    out, todo, seen, listing, other = [], [('', '')], 0, [], 0
    OTHER.clear()
    global COMPLETE; COMPLETE = True
    while todo:
        fid, path = todo.pop(0)
        seen += 1
        if seen > limit: say(f'网盘里文件夹太多，只看了前 {limit} 个'); COMPLETE = False; break
        folders, files, _ = browse(fid)
        games = [f for f in files if is_game(f)]
        if games: out.append((path or '网盘根目录', games))
        rest = [f for f in files if f not in games]
        if rest: OTHER.append((path or '网盘根目录', rest))
        listing.append(f'[{path or "网盘根目录"}]  {len(folders)} 个文件夹，{len(files)} 个文件')
        for f in files:
            ok = f in games; other += not ok
            listing.append(f'  {"游戏 " if ok else "     "}{f.get("name")}  {int(f.get("size") or 0) / 2**30:.2f} GB')
        skip = [f for f in folders if SKIP_DIR.search(f.get('name', ''))]   # 「历史版本[不用下载]」：分享的人说了不用下载的旧版本，不并进游戏
        if skip: listing.append('  （跳过：' + '、'.join(f.get('name', '') for f in skip) + '）')
        todo += [(f['id'], (path + '/' if path else '') + f['name']) for f in folders if f.get('id') and f not in skip]
    global LISTING; LISTING = listing
    say(f'网盘里看了 {seen} 个文件夹：{sum(len(g) for _, g in out)} 个游戏文件，{other} 个别的文件（清单见「{HOME}」文件夹里的 网盘文件清单.txt）')
    if other:   # 别的文件是什么（Switch 2 游戏可能是别的格式：散文件夹、分卷、压缩包…）
        import collections
        ext, where = collections.Counter(), collections.Counter()
        for p, fs in OTHER:
            for f in fs:
                n = f.get('name', ''); e = os.path.splitext(n)[1].lower() or '(没有扩展名)'
                ext[e] += 1
            where[p] += len(fs)
        say('  别的文件的类型：' + '，'.join(f'{e} {k} 个' for e, k in ext.most_common(10)))
        say('  别的文件最多的文件夹：' + '；'.join(f'{p}（{k} 个）' for p, k in where.most_common(5)))
    return out


SKIP_DIR = re.compile(r'不用下载|无需下载|不需要下载')
LISTING = []
COMPLETE = True   # 上次 find_games 看完了整个网盘（没看完时不删网盘里「没有了」的游戏）


def is_sfx(f):   # 下载站的 Windows 自解压包（游戏压在里面）：转换时在 iPad 上直接解开
    return f.get('name', '').lower().endswith('.exe') and int(f.get('size') or 0) >= 1 << 30


def is_game(f): return f.get('name', '').lower().endswith(GAME_EXTS) or is_sfx(f)


OTHER = []   # [(网盘路径, [不是游戏的文件…])]


def _safe(n):   # 本机文件夹名（网盘文件夹的名字）
    n = re.sub(r'[/\\:\0]', '_', n).strip().strip('.')
    return n[:80] or '未命名'


def _fname(n):
    """网盘文件在本机的文件名。太长时截短主名、保留扩展名：引擎按扩展名（.nsp / .xci …）认游戏文件，以前和文件夹名一样截到 80 个字，
    下载站那种很长的文件名连扩展名一起截掉了，转换时就「没有认得的游戏文件」。按字节算（文件名最多 255 字节，留出 .part）"""
    n = re.sub(r'[/\\:\0]', '_', n).strip().strip('.') or '未命名'
    if len(n.encode()) <= 240: return n
    stem, ext = os.path.splitext(n)
    if not ext or len(ext.encode()) > 16: stem, ext = n, ''
    return stem.encode()[:240 - len(ext.encode())].decode('utf-8', 'ignore').rstrip() + ext


def _migrate(d, f):   # 以前截到 80 个字的本机文件名（_safe）：改成现在的名字，已经下载好的不用再下
    old, new = _safe(f['name']), _fname(f['name'])
    if old == new: return
    for suf in ('', '.part'):
        o, n = os.path.join(d, old + suf), os.path.join(d, new + suf)
        if os.path.isfile(o) and not os.path.exists(n):
            try: os.replace(o, n)
            except OSError: pass


def _read_mark(p):
    try:
        if os.path.getsize(p) > 1 << 20: return None
        d = json.load(open(p, encoding='utf-8'))
        return d if isinstance(d, dict) and d.get('minatool_pan') else None
    except (OSError, ValueError): return None


def ensure_home(docs):
    """转换器文件夹里的「网盘」入口：每次转换都确认它在（第一次装好新版、转换任意一个游戏后，列表里就有「网盘」）"""
    home = os.path.join(docs, HOME)
    os.makedirs(home, exist_ok=True)
    m = os.path.join(home, MARK)
    if not _read_mark(m) and os.path.isfile(m) and os.path.getsize(m) < 1 << 20:
        # 自己做的入口：把任意小文件（例如 网盘账号.txt）改名成 网盘.nsp 放在转换器最上层，转换器会把它移进「网盘」文件夹并列出来。
        # 里面写着账号密码就存成 网盘账号.txt，再换成正式的占位
        with open(m, 'rb') as f: raw = f.read()
        text = raw.decode('utf-8-sig', 'replace')
        if raw[:4] != b'PFS0' and ('账号' in text or 'username' in text) and not os.path.exists(os.path.join(home, '网盘账号.txt')):
            with open(os.path.join(home, '网盘账号.txt'), 'w', encoding='utf-8') as f: f.write(text)
    if not _read_mark(m):
        with open(m, 'w', encoding='utf-8') as f: json.dump({'minatool_pan': 'home', 'note': '这不是游戏：对「网盘」点转换 = 刷新网盘里的游戏列表'}, f, ensure_ascii=False)
    has_acc = os.path.exists(os.path.join(home, '网盘账号.txt')) or os.path.exists(os.path.join(docs, '网盘账号.txt'))
    if has_acc:   # 用账号密码登录时不需要登录码文件
        try: os.remove(os.path.join(home, '登录码.txt'))
        except OSError: pass
    elif not any(CODE_RE.match(n) for n in os.listdir(home)) and not os.path.exists(os.path.join(home, '登录码.txt')):
        with open(os.path.join(home, '登录码.txt'), 'w', encoding='utf-8') as f: f.write('把这个文件改名成 MinaTool App 云盘页「网页登录码」显示的码，例如 ABCD-2345.txt\n')
    with open(os.path.join(home, '网盘说明.txt'), 'w', encoding='utf-8') as f:
        f.write(f'''MinaTool 云盘 → 转换器
1. 登录（第一次，或者登录过期后）：MinaTool App 云盘页点「网页登录码」，在“文件”App 里把本文件夹里的「登录码.txt」改名成那个码（例如 ABCD-2345.txt）。
   也可以放一个「网盘账号.txt」，内容两行：账号=你的账号  密码=你的密码（明文保存在本机）。
2. 回到转换器，下拉刷新，对「{HOME}」点「转换」：这一步不打包，只是读网盘。网盘里每个放着游戏文件（nsp/nsz/xci/xcz/nup，或下载站的 .exe 自解压包）的文件夹，
   都会在转换器里出现一个同名文件夹（里面的 {MARK} 是个记录，不是游戏）。一个游戏的本体、更新、DLC 合成一项：文件名里有 title ID（例如 [0100…000] / [0100…800]）就按它认，
   没有就按文件夹名（同一个游戏文件夹下的「本体 / 主体」「更新 / 升级 / 补丁」「DLC」子文件夹）认。
3. 下拉刷新，对想玩的游戏点「转换」：转换时直接从网盘读游戏文件，不下载到本机（转换器要一直开着）；这样做不了时自动改成先下载。
''')
    return home


VARIANT = re.compile(r'(非整合|整合版|完整版|中文版|汉化版|免安装|简体|繁体|中文|汉化|v\d|ver|upd|update|patch|更新|升级|补丁|dlc|aoc|追加|季票|扩展|本体|主体|整合|合集|base|xci|nsp|nsz|xcz|版本|历史|旧版|最新|old|latest)', re.I)
UPDLIKE = re.compile(r'(upd|update|patch|更新|升级|补丁|dlc|aoc|追加|季票|扩展)', re.I)
DLCLIKE = re.compile(r'(dlc|aoc|追加|季票|扩展)', re.I)
UPDVER = re.compile(r'\[v[1-9]\d{4,}\]', re.I)   # 文件名里的版本号：[v0] 是本体，[v65536]、[v131072]… 是更新
TID_RE = re.compile(r'(?<![0-9a-f])(01[0-9a-f]{14})(?![0-9a-f])', re.I)   # 文件名里的 title ID（[0100383012646000]）
HEADER_EXTS = ('.nsp', '.nsz', '.xci', '.xcz')


def _kind(t):   # title ID → (本体的 title ID, 'base' | 'upd' | 'dlc')：本体 …000，更新 …800，DLC 是本体 + 0x1000 + 编号
    low = t & 0xFFF
    if low == 0: return t, 'base'
    if low == 0x800: return t - 0x800, 'upd'
    return (t & ~0xFFF) - 0x1000, 'dlc'


def title_of(name, where='', tid=None):
    """一个游戏文件属于哪个游戏、是什么：(本体的 title ID 或 None, 'base' | 'upd' | 'dlc')。
    先看文件头里读出来的 title ID（tid，probe），再看文件名里的；都没有就看文件名、再看所在的版本文件夹名里的「更新 / 升级 / 补丁 / DLC」"""
    if tid: return _kind(int(tid, 16))
    m = TID_RE.search(name)
    if m: return _kind(int(m.group(1), 16))
    if DLCLIKE.search(name): return None, 'dlc'
    if UPDLIKE.search(name) or UPDVER.search(name): return None, 'upd'
    if DLCLIKE.search(where): return None, 'dlc'
    if UPDLIKE.search(where): return None, 'upd'
    return None, 'base'


def _variant_only(s): return not _stem(s)   # 文件夹名只是「nsp主体」「升级补丁 v1.1.0」「2.0.2」「历史版本」这种版本说明，不是游戏名


def _stem(s):   # 游戏名：去掉 [..] (..) 【..】、扩展名、title ID、版本说明；只剩「档」「2」「323」「非 版」这种时 ''（不是游戏名）
    s = re.sub(r'\.(nsp|nsz|xci|xcz|nup|exe)$', '', s, flags=re.I)
    s = TID_RE.sub(' ', s)
    def clean(t):
        t = re.sub(r'v?\d+(\.\d+)+', ' ', t, flags=re.I)   # 版本号（中文后面紧跟的也算：「更新v1.0.2」）
        t = re.sub(r'[\s_\-·.]+', ' ', VARIANT.sub(' ', t)).strip()
        return t if len(re.sub(r'[\W_\d]+', '', t, flags=re.U)) >= 2 else ''
    out = clean(re.sub(r'[\[\(（【][^\]\)）】]*[\]\)）】]', ' ', s))
    return out or clean(re.sub(r'[\[\]\(\)（）【】]', ' ', s))   # 整个名字都在方括号里（[ZELDA无双 封印战记][Hyrule Warriors…]）：括号里的就是游戏名


def _name_of(s):   # 显示用的游戏名：文件夹名本身（只有方括号时去掉括号）
    t = _stem(s)
    if t: return s if not s.startswith(('[', '【')) else (re.sub(r'[\[\]【】]+', ' ', s).strip() or s)
    return s


# ---------------------------------------------------------------- 游戏文件头里的 title ID（NX2Apple frontend/Sources/NXCore/PackageHeaderTitleID.swift 的做法）
# NSP / NSZ：文件表里的票据（<rights ID>.tik，前 16 位就是 title ID）不用密钥；没有票据时读元数据 NCA（.cnmt.nca）的头，用 prod.keys 的 header_key 解开（AES-128-XTS），
# 0x210 处是 title ID。XCI / XCZ：卡头 → 根 HFS0 → secure 分区 → 元数据 NCA 的头。只用 HTTP Range 读几百字节到几十 KB，不下载游戏文件；结果记在「网盘」文件夹里，下次刷新不再读
def _header_key(keys):
    try:
        with open(keys, encoding='utf-8', errors='replace') as f: text = f.read(1 << 20)
    except (OSError, TypeError, ValueError): return None
    for line in text.splitlines():
        k, _, v = line.partition('=')
        if k.strip().lower() == 'header_key':
            try: b = bytes.fromhex(v.strip())
            except ValueError: return None
            return b if len(b) == 32 else None
    return None


def _xts_sector(data, key, sector):   # Nintendo AES-128-XTS 的一个 0x200 扇区（tweak 是大端的扇区号）
    from Crypto.Cipher import AES
    t = int.from_bytes(AES.new(key[16:], AES.MODE_ECB).encrypt(sector.to_bytes(16, 'big')), 'little')
    masks = bytearray()
    for _ in range(len(data) // 16):
        masks += t.to_bytes(16, 'little')
        t <<= 1
        if t >> 128: t = (t & ((1 << 128) - 1)) ^ 0x87
    y = AES.new(key[:16], AES.MODE_ECB).decrypt(bytes(a ^ b for a, b in zip(data, masks)))
    return bytes(a ^ b for a, b in zip(y, masks))


def _nca_id(raw, key):
    """一个 NCA 头（前 0x400 字节）→ (title ID, 是不是元数据 NCA)；解不开时 None"""
    if len(raw) < 0x400: return None
    h = raw[0x200:0x400]
    if h[:4] not in (b'NCA3', b'NCA2'):
        if not key: return None
        h = _xts_sector(h, key, 1)
        if h[:4] not in (b'NCA3', b'NCA2'): return None
    t = int.from_bytes(h[0x10:0x18], 'little')
    return (t, h[5] == 1) if t else None


class _Ranged:
    """网盘文件的一小段（HTTP Range）：问一次真正的下载地址，以后直接读那里"""
    def __init__(self, f): self.api, self.size, self.url = f'{BASE}/cloud/api/files/{f["id"]}/download', int(f.get('size') or 0), None
    def read(self, off, n):
        n = max(0, min(n, self.size - off))
        if n <= 0: return b''
        for _ in range(3):
            if self.url is None:
                st, _ = http().request('GET', self.api, {'Range': 'bytes=0-0'}, None, 60.0)
                if st == 401: raise PanError('网盘登录过期了：重新登录后再刷新')
                u = final_url() if st in (200, 206) else ''
                self.url = u if u and not u.startswith(BASE) else self.api
            st, body = http().request('GET', self.url, {'Range': f'bytes={off}-{off + n - 1}'}, None, 60.0)
            if st == 206 and len(body) >= n: return bytes(body[:n])
            self.url = None
        raise OSError(f'HTTP {st}')


def _table(r, at, entry, limit):
    """PFS0（entry 0x18）/ HFS0（entry 0x40）文件表 → [(小写的名字, 绝对偏移, 大小)]；不是这种表时 None"""
    import struct
    head = r.read(at, 0x8000)
    magic = b'PFS0' if entry == 0x18 else b'HFS0'
    if len(head) < 0x10 or head[:4] != magic: return None
    n, sb = struct.unpack_from('<II', head, 4)
    if not 0 < n <= 4096 or sb > 1 << 20: return None
    tb = n * entry + sb
    if 0x10 + tb > len(head): head = r.read(at, 0x10 + tb)
    if len(head) < 0x10 + tb: return None
    start, out = at + 0x10 + tb, []
    for k in range(n):
        off, size, no = struct.unpack_from('<QQI', head, 0x10 + k * entry)
        if no >= sb or start + off > limit: continue
        name = head[0x10 + n * entry + no:0x10 + tb].split(b'\0', 1)[0].decode('utf-8', 'replace').lower()
        if name: out.append((name, start + off, size))
    return out


def _probe1(f, key):
    """一个网盘游戏文件的 title ID（16 位十六进制）；认不出 ''；网络出错 None（下次再试）"""
    r = _Ranged(f); low = f.get('name', '').lower(); ids = []
    try:
        if low.endswith(('.nsp', '.nsz')):
            ents = _table(r, 0, 0x18, r.size) or []
            for name, _, _ in ents:
                m = re.fullmatch(r'([0-9a-f]{16})[0-9a-f]{16}\.tik', name)
                if m: ids.append(int(m.group(1), 16))
            metas = [(o, z) for name, o, z in ents if name.endswith(('.cnmt.nca', '.cnmt.ncz'))]
        else:
            metas = []
            for base in (0, 0x1000):   # 有的 XCI 前面多 0x1000 字节的卡密钥区
                card = r.read(base, 0x140)
                if len(card) < 0x140 or card[0x100:0x104] != b'HEAD': continue
                root = _table(r, base + int.from_bytes(card[0x130:0x138], 'little'), 0x40, r.size) or []
                sec = next(((o, z) for name, o, z in root if name == 'secure'), None)
                if sec: metas = [(o, z) for name, o, z in _table(r, sec[0], 0x40, sec[0] + sec[1]) or [] if name.endswith(('.cnmt.nca', '.cnmt.ncz'))]
                if metas: break
        if not ids and key:
            for o, z in metas[:8]:
                got = _nca_id(r.read(o, 0x400), key)
                if got and got[1]: ids.append(got[0])
    except (OSError, PanError) as e:
        if '登录' in str(e): raise
        return None
    except Exception: return ''
    if not ids: return ''
    best = next((t for t in ids if t & 0x1FFF == 0), None) or next((t for t in ids if t & 0xFFF == 0), None) or ids[0]   # 一个文件里本体、更新都有时算本体
    return f'{best:016X}'


def probe(found, keys=None, cache_dir=None, limit=800):
    """文件名里没有 title ID 的 nsp / nsz / xci / xcz：从文件头读出来，放进 f['tid']（结果按 文件编号:大小 记下来，下次刷新不再读）"""
    import concurrent.futures
    key = _header_key(keys) if keys else None
    cp = os.path.join(cache_dir, '.网盘游戏ID.json') if cache_dir else None
    try: cache = json.load(open(cp, encoding='utf-8')) if cp else {}
    except (OSError, ValueError): cache = {}
    if not isinstance(cache, dict): cache = {}
    ck = lambda f: f'{f.get("id")}:{int(f.get("size") or 0)}:{"k" if key else "-"}'
    files = [f for _, fs in found for f in fs]
    todo = [f for f in files if not TID_RE.search(f.get('name', '')) and f.get('name', '').lower().endswith(HEADER_EXTS)
            and ck(f) not in cache and not (key and cache.get(ck(f)[:-1] + '-'))][:limit]
    if todo:
        say(f'读 {len(todo)} 个游戏文件的文件头认游戏（title ID）：只读几 KB，不下载' + ('' if key else '；没找到 prod.keys，xci 和没有票据的 nsp 认不出'))
        t0, done = time.time(), 0
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            for f, t in zip(todo, ex.map(lambda f: _probe1(f, key), todo)):
                done += 1
                if t is not None: cache[ck(f)] = t
                if time.time() - t0 > 2: say(f'  文件头：{done} / {len(todo)}'); t0 = time.time()
        if cp:
            try:
                with open(cp, 'w', encoding='utf-8') as o: json.dump(cache, o)
            except OSError: pass
    n = 0
    for f in files:
        t = cache.get(ck(f)) or cache.get(ck(f)[:-1] + '-')
        if t: f['tid'] = t; n += 1
    if n: say(f'从文件头认出 {n} 个游戏文件是哪个游戏')
    return n


# ---------------------------------------------------------------- 分组：一个游戏一项
def _root(path):
    """游戏文件所在文件夹往上找「游戏文件夹」：跳过「本体」「更新」「2.0.2」「历史版本」这种只是版本说明的文件夹。
    → (游戏文件夹, 中间那几层版本文件夹)"""
    if path == '网盘根目录': return path, ''
    parts = path.split('/'); below = []
    while len(parts) > 1 and _variant_only(parts[-1]): below.insert(0, parts.pop())
    return '/'.join(parts), '/'.join(below)


def group(games):
    """网盘里放游戏文件的文件夹 → 转换器里的游戏 [(记录用的网盘路径, 显示名, 文件…)]，一个游戏一项：
    1. 每个文件属于哪个游戏：文件头 / 文件名里的 title ID（本体 …000、更新 …800、DLC），没有就看「游戏文件夹」（往上跳过「本体」「更新 / 2.0.2」这种版本文件夹）；
    2. 一个游戏文件夹里有几个游戏（不同的 title ID，或名字不一样的几个本体）就拆开；
    3. 同一个游戏分在几个文件夹里（title ID 相同，或者同一层里去掉「本体 / 更新…」后同名）就合起来：更新、DLC 并进本体那一项（整合版本来就带着更新，不再加）；
       本体在几个不同的子文件夹里（nsp 一份、xci 一份）时各一项，都带上更新"""
    import collections, difflib
    last = lambda p: p.rsplit('/', 1)[-1]
    up = lambda p: p.rsplit('/', 1)[0] if '/' in p else ''
    sim = lambda a, b: difflib.SequenceMatcher(None, _stem(a).lower(), _stem(b).lower()).ratio()
    roots = collections.OrderedDict()
    for p, fs in games:
        r, below = _root(p)
        for f in fs:
            g, k = title_of(f.get('name', ''), (last(r) + '/' + below) if r != '网盘根目录' else below, f.get('tid'))   # 「塞尔达 更新」「nsp升级v1.0.1」：文件夹名说了是更新
            roots.setdefault(r, []).append([f, p, g, k])
    cl = []   # [记录用的路径, 显示名, 游戏ID或None, [[文件, 所在文件夹, ID, 种类]…], 合并用的名字]
    for r, recs in roots.items():
        nm = r if r == '网盘根目录' else _name_of(last(r))
        gids = list(dict.fromkeys(x[2] for x in recs if x[2] is not None))
        bases = [x for x in recs if x[2] is None and x[3] == 'base']
        stems = []   # 没有 ID 的本体按名字分成几个游戏（名字很像的算一个）
        for x in bases:
            if not any(sim(x[0]['name'], y[0]['name']) >= 0.6 for y in stems): stems.append(x)
        if len(gids) + (1 if stems else 0) <= 1 and len(stems) <= 1:   # 一个游戏
            cl.append([r, nm, gids[0] if gids else None, recs, _stem(last(r)).lower()]); continue
        parts = collections.OrderedDict((g, []) for g in gids)
        seeds = {g: [x for x in recs if x[2] == g] for g in gids}
        for y in stems: parts[('stem', y[0]['name'])] = []; seeds[('stem', y[0]['name'])] = [y]
        def score(x, g): return max((sim(x[0]['name'], z[0]['name']) for z in seeds[g]), default=0)
        for x in recs:
            if x[2] is not None: parts[x[2]].append(x); continue
            best = max(seeds, key=lambda g: score(x, g)) if seeds else None
            parts.setdefault(best if best is not None and score(x, best) >= 0.4 else ('rest',), []).append(x)
        for g, xs in parts.items():
            if not xs: continue
            b = next((x for x in xs if x[3] == 'base'), xs[0])
            tag = f'{g:016X}' if isinstance(g, int) else _stem(b[0]['name']) or 'other'
            cl.append([f'{r}#{tag}', _stem(b[0]['name']) or f'{nm} · {tag}', g if isinstance(g, int) else None, xs, _stem(b[0]['name']).lower()])
    # 3. 合起来：同一个 ID；没有 ID 的按 同一层 + 去掉版本说明后的名字
    by = collections.OrderedDict()
    for c in cl:
        ident = ('tid', c[2]) if c[2] is not None else (('name', up(c[0].split('#')[0]), c[4]) if len(c[4]) >= 2 else ('key', c[0]))
        by.setdefault(ident, []).append(c)
    out = []
    for ident, cs in by.items():
        recs = [x for c in cs for x in c[3]]
        basedirs = list(dict.fromkeys(x[1] for x in recs if x[3] == 'base'))
        extras = [x for x in recs if x[3] != 'base']
        if not basedirs:   # 只有更新 / DLC：一项
            out.append((cs[0][0], cs[0][1], [x[0] for x in recs])); continue
        home = list(next(c for c in cs if any(x[3] == 'base' for x in c[3])))   # 放着本体的那一项：用它的路径和名字
        if ident[0] == 'name' and len(cs) > 1: home[1] = _stem(last(home[0].split('#')[0])) or home[1]   # 「塞尔达 本体」+「塞尔达 更新」→「塞尔达」
        if len(basedirs) > 1:   # 本体在几个子文件夹里各有一份（xci整合版 / nsp非整合版…）：一个游戏只列一项，用不是整合版的那份（nsp 优先）加上更新、DLC
            whole = lambda d: '整合' in d.replace('非整合', '') or any('整合' in x[0].get('name', '').replace('非整合', '') for x in recs if x[1] == d and x[3] == 'base')
            fmt = lambda d: 0 if any(x[0].get('name', '').lower().endswith(('.nsp', '.nsz')) for x in recs if x[1] == d and x[3] == 'base') else 1
            pick = min(basedirs, key=lambda d: (whole(d), fmt(d), basedirs.index(d)))
            if whole(pick): out.append((home[0], home[1], [x[0] for x in recs if x[1] == pick and x[3] == 'base'])); continue   # 只有整合版：它本来就带着更新
            out.append((home[0], home[1], [x[0] for x in recs if x[1] == pick and x[3] == 'base'] + [x[0] for x in extras])); continue
        out.append((home[0], home[1], [x[0] for x in recs if x[3] == 'base'] + [x[0] for x in extras]))
    seen, uniq = set(), []
    for k, n, fs in out:   # 记录用的路径不重复，文件不重复
        while k in seen: k += '#'
        seen.add(k); ids = set(); keep = []
        for f in fs:
            if f.get('id') not in ids: ids.add(f.get('id')); keep.append(f)
        uniq.append((k, n, keep))
    return uniq


def adopt(docs, games):
    """以前分开列的同一个游戏（例如本体「… · nsp主体」一项、更新另一项）现在合成了一项：本机已经有的文件夹（转换过的缓存在里面）接着用，
    记录改成新的那一项，不当成网盘里没有了删掉。返回 {网盘路径: 本机文件夹名}"""
    keys = {k for k, _, _ in games}
    taken, old = set(), []
    for n in os.listdir(docs):
        d = os.path.join(docs, n); mk = _read_mark(os.path.join(d, MARK))
        if not (mk and mk.get('minatool_pan') == 'game' and mk.get('path')): continue
        if mk['path'] in keys: taken.add(mk['path'])
        else: old.append((n, mk))
    old.sort(key=lambda x: -sum(int(f.get('size') or 0) for f in x[1].get('files') or []))   # 放着本体的（最大的）先认领
    moved = {}
    for n, mk in old:
        ids = {f.get('id') for f in mk.get('files') or []} - {None}
        if not ids: continue
        cand = [k for k, _, files in games if k not in taken and ids <= {f.get('id') for f in files}]
        if len(cand) != 1: continue
        mk['path'] = cand[0]; taken.add(cand[0]); moved[cand[0]] = n
        try:
            with open(os.path.join(docs, n, MARK), 'w', encoding='utf-8') as f: json.dump(mk, f, ensure_ascii=False, indent=1)
        except OSError: pass
    return moved


def restore_asides(docs):
    """上次转换没收尾（转换器被关掉、旧版出错）：挪开的占位放回去、空壳删掉，不然这个游戏会从列表里消失"""
    for name in os.listdir(docs):
        d = os.path.join(docs, name); a = os.path.join(d, '.' + MARK + '.aside')
        if not os.path.isfile(a): continue
        _drop_shells(d, keep_cache=True)   # 已经从云盘读到的留着：再转换这个游戏不用重读
        m = os.path.join(d, MARK)
        try:
            if os.path.exists(m): os.remove(a)
            else: os.replace(a, m); say(f'  {name}：上次转换没收尾，已恢复')
        except OSError: pass


def mark_local(docs):
    """本机的 Switch 2 游戏（文件夹里只有 .nup、没有 .nsp）：转换器列表只认有 .nsp 的文件夹，放一个占位让它列出来（转换时挪开，引擎读 .nup，不用 prod.keys）"""
    n = 0
    for name in os.listdir(docs):
        d = os.path.join(docs, name)
        if name.startswith('.') or name == HOME or not os.path.isdir(d): continue
        try: fs = os.listdir(d)
        except OSError: continue
        low = [f.lower() for f in fs if not f.startswith('.')]
        m = os.path.join(d, MARK)
        if any(f.endswith('.nup') for f in low) and not any(f.endswith('.nsp') for f in low if f != MARK.lower()):
            if not os.path.exists(m):
                with open(m, 'w', encoding='utf-8') as f: json.dump({'minatool_pan': 'local', 'note': '这不是游戏：让转换器列出这个 Switch 2（.nup）游戏的占位，转换时会自动挪开'}, f, ensure_ascii=False)
                n += 1
        elif (_read_mark(m) or {}).get('minatool_pan') == 'local':   # .nup 拿走了：占位也删掉
            try: os.remove(m)
            except OSError: pass
    if n: say(f'找到 {n} 个本机的 Switch 2（.nup）游戏：回到转换器下拉刷新就能看到')
    return n


def _find_keys(docs):   # 转换器最上层的密钥（App 的找法：prod.keys，或名字里带 .keys 的文件）
    try: names = sorted(os.listdir(docs), key=lambda n: (n.lower() != 'prod.keys', 'prod' not in n.lower()))
    except OSError: return None
    for n in names:
        low = n.lower()
        if (low == 'prod.keys' or low.endswith(('.keys', '.keys.txt'))) and 'title' not in low and os.path.isfile(os.path.join(docs, n)): return os.path.join(docs, n)
    return None


def refresh(docs, keys=None):
    """对「网盘」点转换：登录、找游戏、在转换器文件夹里建占位"""
    home = ensure_home(docs)
    me = login(home)
    say(f'网盘已登录：{me.get("username") or me.get("name") or ""}'.rstrip('：'))
    found = find_games()
    where = {f.get('id'): p for p, fs in found for f in fs}   # 每个文件在网盘的哪个文件夹（一个游戏的文件可能分在几个文件夹里）
    try: probe(found, keys if keys and os.path.isfile(keys) else _find_keys(docs), home)   # 文件名里没有 title ID 的：读文件头认（NX2Apple 的做法）
    except PanError: raise
    except Exception as e: say(f'（读文件头认游戏没成功，这次按文件名和文件夹分：{e}）')
    games = group(found)
    try:
        with open(os.path.join(home, '网盘文件清单.txt'), 'w', encoding='utf-8') as f:
            f.write('网盘里的全部文件夹和文件（标「游戏」的是认得的游戏文件：' + ' '.join(GAME_EXTS) + '）\n\n' + '\n'.join(LISTING) + '\n')
            f.write('\n转换器里的游戏（一个游戏一项：本体、更新、DLC 合在一起）\n\n')
            for k, n, fs in games:
                f.write(f'[{n}]  （网盘：{k}）\n')
                for x in fs:
                    t, kind = title_of(x.get('name', ''), '', x.get('tid'))
                    f.write(f'  {dict(base="本体", upd="更新", dlc="DLC")[kind]}  {x.get("name")}' + (f'  [{x["tid"]}]' if x.get('tid') else '') + '\n')
    except OSError: pass
    keys = {k for k, _, _ in games}
    adopted = adopt(docs, games)   # 以前分开列的本体 / 更新：合成一项后接着用原来的文件夹
    gone = prune(docs, keys, {f.get('id') for _, _, fs in games for f in fs}) if COMPLETE else 0
    if not games: say('网盘里没有找到游戏文件（nsp / nsz / xci / xcz / nup）' + (f'；已去掉 {gone} 个网盘里没有了的游戏' if gone else '')); return 0
    local = {}   # 网盘路径 → 已有的本地文件夹（转换完文件夹可能被改成了游戏名）
    for n in os.listdir(docs):
        d = os.path.join(docs, n); mk = _read_mark(os.path.join(d, MARK))
        if mk and mk.get('minatool_pan') == 'game' and mk.get('path'): local[mk['path']] = n
    new_games = 0
    used = set()
    for key, name0, files in games:
        name = base = _safe(name0)
        k = 2
        while name.lower() in used or (name != local.get(key) and name in local.values()): name = f'{base} ({k})'; k += 1
        if key in local and local[key] != name:
            old = os.path.join(docs, local[key])
            fresh = not any(x.lower().endswith(KEEP_EXTS) for x in os.listdir(old))   # 还没做好 IPA：换成现在的名字（以前的版本起错的名字「档」「2」也改过来）
            if fresh and not os.path.exists(os.path.join(docs, name)):   # 换成现在的名字
                os.replace(old, os.path.join(docs, name)); say(f'  {local[key]} 改名为 {name}')
            else: name = local[key]   # 已经下载过 / 转换过（文件夹可能被改成了游戏名）：保留原来的文件夹，只更新要下载的文件
        used.add(name.lower())
        d = os.path.join(docs, name)
        total = sum(int(f.get('size') or 0) for f in files)
        if os.path.isdir(d):
            have = [n for n in os.listdir(d) if n.lower().endswith(GAME_EXTS) and n != MARK]
            if have and (_read_mark(os.path.join(d, MARK)) or {}).get('minatool_pan') != 'game':   # 自己放的游戏（含本机 .nup 的占位）
                say(f'  {name}：转换器里已经有这个文件夹和游戏文件，不动它'); continue
        new_games += key not in local
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, MARK), 'w', encoding='utf-8') as f:
            json.dump({'minatool_pan': 'game', 'path': key, 'files': [{'id': x['id'], 'name': x['name'], 'size': int(x.get('size') or 0), 'dir': where.get(x['id'], key)} for x in files]}, f, ensure_ascii=False, indent=1)
        say(f'  {name}：{len(files)} 个文件，{total / 2**30:.2f} GB（网盘：{key}）')
    say(f'网盘里共 {len(games)} 个游戏：新增 {new_games} 个，去掉 {gone} 个网盘里没有了的。对想要的游戏点「转换」：直接从云盘边读边转（不下载游戏文件）')
    return 0


KEEP_EXTS = ('.ipa',)            # 网盘里没有了的游戏：这些是做好的东西，留着
KEEP_DIRS = ('拷进游戏App的文件',)   # nxios.app.SEPARATE_DIR（外置游戏数据）


def prune(docs, keys, inside=frozenset()):
    """每次刷新网盘：网盘里已经没有的游戏，从转换器列表里去掉——删掉它的占位、从网盘下载 / 解出来的游戏文件、工作文件和缓存。
    文件夹里做好的 IPA、外置游戏数据、自己放进去的游戏文件不删（文件夹留着，只是不再当成网盘游戏列出来）；什么都没留下就整个文件夹删掉"""
    gone = 0
    for n in sorted(os.listdir(docs)):
        d = os.path.join(docs, n)
        if n == HOME or not os.path.isdir(d): continue
        mk = _read_mark(os.path.join(d, MARK)) or _read_mark(os.path.join(d, '.' + MARK + '.aside'))
        if not (mk and mk.get('minatool_pan') == 'game' and mk.get('path')) or mk['path'] in keys: continue
        ours = {g(f['name']) for f in mk.get('files') or [] for g in (_safe, _fname)}   # 以前的名字也算（截到 80 个字的）
        ours |= {x + '.part' for x in ours}
        try:
            for ps in json.load(open(os.path.join(d, UNPACKED), encoding='utf-8')).values(): ours |= {os.path.basename(p) for p in ps}
        except (OSError, ValueError): pass
        keep = []
        for x in os.listdir(d):
            low = x.lower()
            if low.endswith(KEEP_EXTS) or x in KEEP_DIRS or (low.endswith(GAME_EXTS) and x != MARK and x not in ours): keep.append(x)
        if not keep: shutil.rmtree(d, ignore_errors=True)
        else:
            _drop_shells(d)
            for x in os.listdir(d):
                if x in keep: continue
                p = os.path.join(d, x)
                if os.path.isdir(p) and not os.path.islink(p): shutil.rmtree(p, ignore_errors=True)
                else:
                    try: os.remove(p)
                    except OSError: pass
            say(f'  {n}：网盘里没有了，已从列表去掉（留下了 {"、".join(keep[:3])}{" 等" if len(keep) > 3 else ""}）')
        merged = bool(mk.get('files')) and all(f.get('id') in inside for f in mk['files'])
        if not keep: say(f'  {n}：并进了同一个游戏的那一项（本体、更新、DLC 现在列在一起）' if merged else f'  {n}：网盘里没有了，已删掉')
        gone += 1
    return gone


class Bar:
    """转换器 App 的进度区：一行就地更新的进度条（{"ev":"step"} 不会往日志里加行）：一长条，百分比、速度（最近 10 秒）、还剩多久"""
    def __init__(self, what): self.what, self.hist, self.last = what, [], 0.0

    def show(self, done, total, force=False):
        now = time.time()
        if not force and now - self.last < 1: return
        self.last = now
        self.hist.append((now, done)); self.hist = [h for h in self.hist if now - h[0] <= 10] or [(now, done)]
        t0, d0 = self.hist[0]; sp = (done - d0) / (now - t0) if now - t0 >= 2 else 0
        total = max(total, done, 1); frac = done / total
        n = 30; k = int(frac * n)
        txt = f'{self.what}  {"━" * k}{"─" * (n - k)}  {frac * 100:.0f}%  {done / 2**30:.2f} / {total / 2**30:.2f} GB'
        if sp > 0: txt += f'  {sp / 2**20:.1f} MB/s'
        if sp > 0 and done < total:
            left = (total - done) / sp
            txt += f'  还剩约 {int(left // 60)} 分钟' if left >= 90 else f'  还剩约 {int(left)} 秒'
        print(json.dumps({'ev': 'step', 'step': txt}, ensure_ascii=False), flush=True)


# ---------------------------------------------------------------- 下载
def download(game_dir, mark):
    files = mark.get('files') or []
    need = sum(f['size'] for f in files if not _done(game_dir, f))
    if need:
        st = os.statvfs(game_dir); free = st.f_bavail * st.f_frsize
        if free < need + (1 << 30): raise PanError(f'iPad 空间不够：要下载 {need / 2**30:.2f} GB，只剩 {free / 2**30:.2f} GB（还要留地方转换）')
    for i, f in enumerate(files):
        if _done(game_dir, f): say(f'网盘下载 {i + 1}/{len(files)}：{f["name"]} 已经下载过'); continue
        _get(game_dir, f, i, len(files))
    say('网盘下载完成')


def _done(d, f):
    _migrate(d, f)
    p = os.path.join(d, _fname(f['name']))
    return os.path.isfile(p) and (not f['size'] or os.path.getsize(p) == f['size'])


def _get(d, f, i, n):
    dst = os.path.join(d, _fname(f['name'])); part = dst + '.part'
    size = f['size']; have = os.path.getsize(part) if os.path.isfile(part) else 0
    if size and have > size: os.remove(part); have = 0
    url = f'{BASE}/cloud/api/files/{f["id"]}/download'
    t0, last, got0 = time.time(), 0.0, have; pb = Bar(f'网盘下载 {i + 1}/{n}')
    with open(part, 'ab') as out:
        while not size or have < size:
            end = have + CHUNK - 1
            if size: end = min(end, size - 1)
            for attempt in range(6):
                try:
                    st, body = http().request('GET', url, {'Range': f'bytes={have}-{end}'}, None, 300.0)
                    if st == 401: raise PanError('NOLOGIN')
                    if st not in (200, 206): raise PanError(f'下载 {f["name"]} 失败（HTTP {st}）')
                    break
                except PanError as e:
                    if str(e) == 'NOLOGIN': raise PanError(f'网盘登录过期了：给「{HOME}」文件夹一个新的登录码（见 网盘说明.txt），再点一次转换，会接着下载')
                    if attempt == 5: raise
                    say(f'  {e}，{2 ** attempt} 秒后重试'); time.sleep(2 ** attempt)
            if st == 200:   # 服务器没按范围给：整个文件
                if have: out.truncate(0); out.seek(0); have = 0
                out.write(body); have = len(body); size = size or have; break
            if not body: raise PanError(f'下载 {f["name"]} 时网盘没给数据（{have} 字节处）')
            out.write(body); have += len(body)
            now = time.time()
            if now - last > 2 or (size and have >= size):
                last = now; sp = (have - got0) / max(now - t0, 0.001)
                pb.show(have, size or have)
            if not size: break
    if size and os.path.getsize(part) != size: raise PanError(f'{f["name"]} 下载的大小不对（{os.path.getsize(part)} / {size}），再点一次转换重新下载')
    os.replace(part, dst)


# ---------------------------------------------------------------- 转换器的入口
# ---------------------------------------------------------------- 边读边转（不下载）
def _dur(sec):   # 「约 N 分钟」「约 N 小时 M 分钟」
    m = round(sec / 60)
    if m < 1: return f'{round(sec)} 秒'
    return f'{m} 分钟' if m < 60 else f'{m // 60} 小时' + (f' {m % 60} 分钟' if m % 60 else '')


SHELLS = '.网盘-空壳.json'   # 这次放的空壳文件（转换完、出错、或下次开始时删掉：空壳里全是 0，不能当成下载好的文件）
CACHE_DIR = '.网盘-缓存'      # 边读边转时的本机缓存（每块从云盘取到后写在这，再读同一段就读本机）：转换成功后删掉；没成功就留着，下次转换这个游戏接着用
CACHE_DAYS = 3               # 别的游戏留下的缓存，这么多天没用过就删掉（不转了的游戏别一直占着空间）


class Vfs:
    """给 nxvfs.dylib（nxvfs/nxvfs.c）读云盘文件：只在本机 127.0.0.1 上听，协议和安卓版（mina2 Cloud.Vfs）一样。
    请求一行 "<相对路径>\t<偏移>\t<长度>\n"，回答 8 字节小端 int64 n（>= 0 后跟 n 字节；< 0 是 -errno）。
    按 4 MB 的块从云盘取（HTTP Range），顺着往后预读 6 块（6 条连接同时下），最近用过的 48 块留在内存里。
    取到的块写进本机缓存文件（cache_dir），旁边的 .map 记着哪些块在、每块的 CRC32：转换没成功时缓存留着，下次转换同一个文件接着用，不用从头再读。
    iOS 暂停转换器（锁屏、切到别的 App）会收回它的 socket：监听坏了、或者两次 accept 之间隔了很久，就在同一个端口重新监听（拿不回来就换端口，告诉 nxvfs）"""
    B, KEEP, AHEAD, MAXREQ = 4 << 20, 40, 12, 16 << 20
    PAUSE = 20.0   # 监听每 2 秒醒一次：两次之间隔了这么久，就是转换器被 iOS 暂停过

    def __init__(self, cache_dir=None):
        import collections, concurrent.futures, socket, threading
        self.files = {}; self.vsize = {}; self.vpatch = {}; self.cache = collections.OrderedDict(); self.inflight = {}
        self.lock = threading.Lock(); self.closed = False; self.fetched = 0; self.err = None; self.last = 0.0; self.urls = {}; self.got = {}; self.bar = Bar('云盘读取')
        self.cache_dir = cache_dir; self.disk = {}; self.cfd = {}; self.dlock = threading.Lock()   # 每块取到后写进本机缓存文件，再读同一段就读磁盘，不再重复从云盘取
        self.crc = {}; self.mfd = {}; self.kept = 0; self.seen = set()   # 每块的 CRC32（.map 里记的）；上次转换留下、这次接着用的字节数；这次读到过的块
        self.nodisk = False   # drop_disk 以后：本机缓存删了，不再读写（还要读的直接从云盘取）
        if cache_dir: os.makedirs(cache_dir, exist_ok=True)
        self.pool = concurrent.futures.ThreadPoolExecutor(self.AHEAD, thread_name_prefix='vfs-ahead')
        self.paused = 0.0; self.on_port = None   # 被 iOS 暂停的总秒数；换了端口时告诉 nxvfs（stream 设）
        self.ss = self._listen(0)
        self.port = self.ss.getsockname()[1]
        threading.Thread(target=self._accept, name='vfs-accept', daemon=True).start()

    def add(self, rel, fid, size):
        self.files[rel] = (f'{BASE}/cloud/api/files/{fid}/download', size)
        if self.cache_dir:
            self.disk[rel] = bytearray((size + self.B - 1) // self.B)   # 每块一个标志：这块是不是已经在本机缓存文件里
            self.crc[rel] = {}
            self._load_map(rel)

    def _cache_path(self, rel):   # 名字里的中文都变成 _ 以后，[DLC]炎.nsp 和 [DLC]雷.nsp 会是同一个文件：加上原名的哈希
        return os.path.join(self.cache_dir, re.sub(r'[^A-Za-z0-9._-]', '_', rel)[-80:] + '-' + hashlib.sha1(rel.encode('utf-8')).hexdigest()[:12] + '.bin')

    def _map_head(self, rel):   # .map 的第一行：这是哪个网盘文件（文件 id 在下载地址里）、多大、块多大；对不上（重新上传过）就不用旧缓存
        api, size = self.files[rel]
        return json.dumps({'url': api, 'size': size, 'block': self.B}, ensure_ascii=False) + '\n'

    def _load_map(self, rel):
        """上次转换留下的缓存：.map 记着哪些块已经在缓存文件里、各自的 CRC32（读的时候核对，对不上就重新从云盘取）"""
        p = self._cache_path(rel); m = p + '.map'
        try:
            with open(m, encoding='utf-8') as f: lines = f.read().split('\n')
        except (OSError, UnicodeDecodeError): lines = []
        if not lines or lines[0] + '\n' != self._map_head(rel):
            for x in (p, m):
                try: os.remove(x)
                except OSError: pass
            return
        flags, crc, size = self.disk[rel], self.crc[rel], self.files[rel][1]
        for ln in lines[1:-1]:   # 只认写完了（带换行）的行：最后一段要么是空的，要么是上次只写了一半
            try: i, c = (int(x) for x in ln.split())
            except ValueError: continue
            if 0 <= i < len(flags) and not flags[i]: flags[i] = 1; crc[i] = c; self.kept += min(self.B, size - i * self.B)

    def _cache_fd(self, rel):   # 拿着 dlock 调用：读写缓存文件都在锁里，drop_disk 关掉的 fd 号不会被别的文件拿去以后又被这里写
        fd = self.cfd.get(rel)
        if fd is None:
            fd = os.open(self._cache_path(rel), os.O_RDWR | os.O_CREAT, 0o600); self.cfd[rel] = fd
        return fd

    def _disk_get(self, rel, src, i):   # 这块在本机缓存文件里就读出来，否则 None
        if not self.cache_dir or self.nodisk or not self.disk.get(rel) or not self.disk[rel][i]: return None
        n = min(self.B, src[1] - i * self.B)
        try:
            with self.dlock:
                if self.nodisk: return None
                b = os.pread(self._cache_fd(rel), n, i * self.B)
            if len(b) == n and (i not in self.crc[rel] or zlib.crc32(b) == self.crc[rel][i]): return b
        except OSError: pass
        self.disk[rel][i] = 0; return None   # 缓存坏了（上次写到一半）：重新从云盘取

    def _disk_put(self, rel, i, body):
        if not self.cache_dir or self.nodisk: return
        try:
            c = zlib.crc32(body)
            with self.dlock:
                if self.nodisk: return
                os.pwrite(self._cache_fd(rel), body, i * self.B)
                fd = self.mfd.get(rel)
                if fd is None:
                    m = self._cache_path(rel) + '.map'
                    fd = os.open(m, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600); self.mfd[rel] = fd
                    if os.fstat(fd).st_size == 0: os.write(fd, self._map_head(rel).encode('utf-8'))
                os.write(fd, f'{i} {c}\n'.encode())   # 块先写进缓存文件，再记进 .map
            self.crc[rel][i] = c; self.disk[rel][i] = 1
        except OSError: pass

    def drop_disk(self):
        """游戏解包好了（ipa.py 在引擎解包完以后调用）：删掉这些文件的本机缓存，给后面的步骤腾空间。再转换这个游戏时引擎直接用解包好的
        （空壳的修改时间每次一样：_shell_mtime），用不着缓存；以后还要读的零星几块直接从云盘取。返回删掉的缓存占的字节数"""
        if not self.cache_dir or self.nodisk: return 0
        with self.dlock:
            self.nodisk = True
            for fd in list(self.cfd.values()) + list(self.mfd.values()):
                try: os.close(fd)
                except OSError: pass
            self.cfd.clear(); self.mfd.clear()
        freed = 0
        for rel in self.files:
            for x in (self._cache_path(rel), self._cache_path(rel) + '.map'):
                try: st = os.stat(x); os.remove(x); freed += st.st_blocks * 512
                except OSError: pass
        try: os.rmdir(self.cache_dir)   # 解压用的（CloudFile）缓存还在就留着这个文件夹
        except OSError: pass
        return freed

    def cached_bytes(self):   # 本机缓存里有多少（这次取的加上次留下的）
        if self.nodisk: return 0
        return sum(min(self.B, self.files[r][1] - i * self.B) for r, fl in self.disk.items() for i, x in enumerate(fl) if x)

    def _count(self, rel, i, n):   # 进度：这次转换读到的块，从云盘取的和缓存里现成的都算
        with self.lock:
            if (rel, i) in self.seen: return
            self.seen.add((rel, i)); self.got[rel] = self.got.get(rel, 0) + n

    def progress(self, force=False):   # 只算转换程序真的在读的文件（例如更新包已经解压过、这次不读，就不算进去）
        if self.closed: return   # 转换已经结束：还在路上的预读不再画进度
        with self.lock: done = sum(self.got.values()); total = sum(self.files[r][1] for r in self.got)
        if total: self.bar.show(min(done, total), total, force)

    def _url(self, rel, api_url, stale=None):
        """文件真正的下载地址（云盘服务器重定向到的腾讯云 COS 地址）：问一次记下来，以后每块直接找 COS，不再绕云盘服务器"""
        with self.lock:
            u = self.urls.get(rel)
            if u and u != stale: return u
        st, _ = http().request('GET', api_url, {'Range': 'bytes=0-0'}, None, 60.0)
        if st == 401: raise PanError('网盘登录过期了：重新登录后再点转换')
        u = final_url() if st in (200, 206) else ''
        if not u or u.startswith(BASE): u = api_url
        with self.lock: self.urls[rel] = u
        return u

    def close(self):
        self.closed = True
        try: self.ss.close()
        except OSError: pass
        self.pool.shutdown(wait=False, cancel_futures=True)
        with self.lock: self.cache.clear()
        with self.dlock:
            for fd in list(self.cfd.values()) + list(self.mfd.values()):
                try: os.close(fd)
                except OSError: pass
            self.cfd.clear(); self.mfd.clear()

    @staticmethod
    def _listen(port):
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(('127.0.0.1', port)); s.listen(64); s.settimeout(2.0)
        return s

    def _relisten(self):
        """重新监听：iOS 暂停转换器时收回了它的 socket（回到前台后 accept 出错，nxvfs 的连接也断了）。先试同一个端口，拿不回来就换一个告诉 nxvfs"""
        try: self.ss.close()
        except OSError: pass
        for _ in range(25):
            if self.closed: return
            try: self.ss = self._listen(self.port); return
            except OSError: time.sleep(0.2)
        self.ss = self._listen(0); self.port = self.ss.getsockname()[1]
        if self.on_port: self.on_port(self.port)

    def _accept(self):
        import threading
        tick = time.time()
        while not self.closed:
            c, broken = None, False
            try: c, _ = self.ss.accept()
            except TimeoutError: pass
            except OSError: broken = True
            now = time.time(); gap, tick = now - tick, now
            if self.closed: break
            if gap > self.PAUSE:
                self.paused += gap
                say(f'nxios: 转换器被 iOS 暂停了约 {_dur(gap)}（锁屏、按了电源键或切到了别的 App），回到前台后重新接上网盘读取')
            if broken or gap > self.PAUSE:
                try: self._relisten()
                except OSError as e: say(f'nxios: 网盘读取没能重新监听：{e}'); time.sleep(1.0)
                if broken: time.sleep(0.2)
            if c:
                c.settimeout(None)
                threading.Thread(target=self._serve, args=(c,), name='vfs-conn', daemon=True).start()

    def _serve(self, c):
        import socket, struct
        c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        f = c.makefile('rb')
        try:
            while not self.closed:
                line = f.readline()
                if not line: return
                parts = line.decode('utf-8', 'replace').rstrip('\n').split('\t')
                src = self.files.get(parts[0]) if len(parts) == 3 else None
                data = b''
                if not src: r = -2   # ENOENT
                else:
                    off = int(parts[1]); n = max(0, min(int(parts[2]), self.MAXREQ, self.vsize.get(parts[0], src[1]) - off))
                    real = max(0, min(n, src[1] - off))   # 补齐的部分（_pfs_pad：缺的证书）读成 0
                    try:
                        data = (self._read(parts[0], src, off, real) if real else b'') + bytes(n - real); r = len(data)
                        if parts[0] in self.vpatch: data = self._patched(parts[0], off, data)
                    except Exception as e:
                        self.err = self.err or str(e); say(f'[RED] 从云盘读取失败（{parts[0]}）：{e}'); r = -5   # EIO
                c.sendall(struct.pack('<q', r) + data)
        except OSError: pass
        finally:
            try: c.close()
            except OSError: pass

    def _patched(self, rel, off, data):   # xci_fix 重算过的校验值：转换程序读到的那几段换成新的（缓存和网盘里的不变）
        b = None
        for o, v in self.vpatch[rel]:
            lo, hi = max(o, off), min(o + len(v), off + len(data))
            if lo < hi:
                if b is None: b = bytearray(data)
                b[lo - off:hi - off] = v[lo - o:hi - o]
        return data if b is None else bytes(b)

    def _read(self, rel, src, off, n):
        out = bytearray()
        while len(out) < n:
            p = off + len(out); bi = p // self.B; b = self._block(rel, src, bi, True)
            frm = p - bi * self.B; k = min(n - len(out), len(b) - frm)
            if k <= 0: raise PanError('块大小不对')
            out += b[frm:frm + k]
        return bytes(out)

    def _block(self, rel, src, i, demand):
        import concurrent.futures
        key = (rel, i)
        with self.lock:
            b = self.cache.get(key)
            if b is not None: self.cache.move_to_end(key)
        if b is None:   # 不在内存里，看本机缓存文件里有没有（取过一次就不再从云盘取）
            b = self._disk_get(rel, src, i)
            if b is not None:
                with self.lock:
                    self.cache[key] = b
                    while len(self.cache) > self.KEEP: self.cache.popitem(last=False)
                if demand: self._count(rel, i, len(b)); self.progress()
        if demand:
            for j in range(i + 1, i + 1 + self.AHEAD):
                if j * self.B < src[1]: self._ahead(rel, src, j)
        if b is not None: return b
        with self.lock:
            fut = self.inflight.get(key)
            mine = fut is None
            if mine: fut = concurrent.futures.Future(); self.inflight[key] = fut
        if mine: self._fetch(rel, src, i, fut)
        return fut.result()

    def _ahead(self, rel, src, j):
        import concurrent.futures
        key = (rel, j)
        if self.cache_dir and not self.nodisk and self.disk.get(rel) and self.disk[rel][j]: return   # 已经在本机缓存文件里，不用预读
        with self.lock:
            if key in self.cache or key in self.inflight: return
            fut = concurrent.futures.Future(); self.inflight[key] = fut
        try: self.pool.submit(self._fetch, rel, src, j, fut)
        except RuntimeError:
            with self.lock: self.inflight.pop(key, None)
            fut.set_exception(PanError('已停止'))

    def _fetch(self, rel, src, i, fut):
        key = (rel, i)
        try:
            api_url, size = src; frm = i * self.B; n = min(self.B, size - frm); url = None
            for attempt in range(12):   # 网络断了（转换器刚从暂停回来、Wi-Fi 还没连上）多等一会儿：间隔 0.5、1、2、4、8 秒，以后每 15 秒，一共两分钟左右
                if self.closed: raise PanError('已停止')
                try:
                    url = self._url(rel, api_url, stale=url if attempt else None)
                    st, body = http().request('GET', url, {'Range': f'bytes={frm}-{frm + n - 1}'}, None, 120.0)
                    if st in (401, 403) and url != api_url: raise PanError(f'下载地址过期（HTTP {st}），换新的')
                    if st == 401: raise PanError('网盘登录过期了：重新登录后再点转换')
                    if st == 200 and frm == 0 and len(body) == size: body = body[:n]
                    elif st == 404: raise PanError('网盘里找不到这个文件了（HTTP 404：删掉、移走或者重新上传过）：对「网盘」点一下「转换」刷新游戏列表，再转换这个游戏')
                    elif st != 206: raise PanError(f'网盘读取出错（HTTP {st}）')
                    if len(body) != n: raise PanError(f'这一块没读完（{len(body)} / {n}）')
                    break
                except PanError as e:
                    if '登录' in str(e) or '找不到' in str(e) or attempt == 11: raise
                    time.sleep(min(0.5 * 2 ** attempt, 15.0))
            if self.closed: raise PanError('已停止')   # 转换结束后才到的预读：不写缓存（缓存文件夹已经删了）、不画进度
            self._disk_put(rel, i, body)   # 写进本机缓存文件：再读到这块就不从云盘取了
            with self.lock:
                self.cache[key] = body; self.fetched += n
                while len(self.cache) > self.KEEP: self.cache.popitem(last=False)
            self._count(rel, i, n)
            self.progress()
            fut.set_result(body)
        except BaseException as e:
            fut.set_exception(e)
        finally:
            with self.lock: self.inflight.pop(key, None)


_lib = None
def _nxvfs(bundle):
    global _lib
    if _lib is None:
        import ctypes
        p = os.path.join(bundle, 'Frameworks', 'nxvfs.dylib')
        if not os.path.isfile(p): return None
        _lib = ctypes.CDLL(p)
        _lib.nxvfs_start.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]; _lib.nxvfs_start.restype = ctypes.c_int
        _lib.nxvfs_stop.argtypes = []; _lib.nxvfs_stop.restype = None
        _lib.nxvfs_stat.argtypes = [ctypes.c_int]; _lib.nxvfs_stat.restype = ctypes.c_long
        try: _lib.nxvfs_port.argtypes = [ctypes.c_int]; _lib.nxvfs_port.restype = None
        except AttributeError: pass   # 旧的 nxvfs.dylib：没有换端口
    return _lib


def _drop_shells(nsp_dir, keep_cache=False):
    if not keep_cache: shutil.rmtree(os.path.join(nsp_dir, CACHE_DIR), ignore_errors=True)   # 本机缓存（keep_cache：没转换成功，留给下次接着用）
    p = os.path.join(nsp_dir, SHELLS)
    try: names = json.load(open(p, encoding='utf-8'))
    except (OSError, ValueError): return
    for n in names:
        try: os.remove(os.path.join(nsp_dir, n))
        except OSError: pass
    try: os.remove(p)
    except OSError: pass


VFS = None   # 这次边读边转的 Vfs（ipa.py 在引擎说某个包太短时补齐它：pad_package）


def pad_package(p):
    """引擎说 p 太短（PFS0 entry … lies outside the package payload）时调用：对引擎读的这个文件本身再看一次文件头，
    缺的只是解包用不到的部分就补齐（边读边转的空壳：放大空壳、多出来的读成 0；本机 64 MB 以内的文件：末尾补 0），返回 True；补不了就在日志里写清楚文件头里是什么"""
    import struct
    name = os.path.basename(p)
    vfs = VFS if VFS is not None and not VFS.closed and name in VFS.files else None
    try:
        size = os.path.getsize(p)
        if vfs: src = vfs.files[name]; head = vfs._read(name, src, 0, min(src[1], 0x8000))   # 边读边转的空壳：文件头直接从云盘读（本 App 自己读空壳不一定经过 nxvfs）
        else:
            with open(p, 'rb') as o: head = o.read(0x8000)
    except Exception as e: say(f'  {name}：读不了（{type(e).__name__}: {e}）'); return False
    v, why = _pfs_check(head, size)
    if not v:
        info = ''
        if len(head) >= 16 and head[:4] == b'PFS0':
            count, strings = struct.unpack_from('<II', head, 4); hs = 16 + 24 * count + strings
            ends = [hs + sum(struct.unpack_from('<QQ', head, 16 + 24 * i)) for i in range(min(count, 64)) if 16 + 24 * i + 16 <= len(head)]
            info = f'PFS0 {count} 项、文件表 {hs} 字节、最后一项到 {max(ends, default=0)}'
        else: info = f'开头是 {head[:16].hex()}'
        say(f'  {name}：补不了（{why or "文件头里看不出少了什么"}；文件 {size} 字节，{info}，' + (f'边读边转，网盘里 {vfs.files[name][1]} 字节' if vfs else '本机文件') + '）')
        return False
    if vfs: vfs.vsize[name] = v
    elif v > 64 << 20: say(f'  {name}：缺的只是解包用不到的部分，但文件太大（{v / 2**20:.0f} MB），没在本机补'); return False
    with open(p, 'r+b') as o: o.truncate(v)
    say(f'  {name}：末尾缺的只是解包用不到的部分（证书等），补齐 {v - size} 字节后重读')
    return True


def _xci_reader(p, direct=True):
    """读 XCI 的几段：(名字, vfs, 大小, rd(偏移, 长度), 关闭)。边读边转的文件 direct 时直接从网盘读（不经过转换时的缓存），否则和转换程序读到的一样（经过缓存）"""
    name = os.path.basename(p)
    vfs = VFS if VFS is not None and not VFS.closed and name in VFS.files else None
    if vfs:
        src = vfs.files[name]; size = src[1]
        if not direct: return name, vfs, size, lambda off, n: vfs._read(name, src, off, max(0, min(n, size - off))) if off < size else b'', lambda: None
        url = vfs._url(name, src[0])
        def rd(off, n):
            n = max(0, min(n, size - off))
            if n <= 0: return b''
            for attempt in range(4):
                st, body = http().request('GET', url, {'Range': f'bytes={off}-{off + n - 1}'}, None, 60.0)
                if st == 206 and len(body) == n: return bytes(body)
                time.sleep(0.5 * 2 ** attempt)
            raise PanError(f'网盘读取出错（HTTP {st}）')
        return name, vfs, size, rd, lambda: None
    size = os.path.getsize(p); fo = open(p, 'rb')
    def rd(off, n): fo.seek(off); return fo.read(max(0, n))
    return name, None, size, rd, fo.close


def _hfs0(rd, at):
    """XCI 里的一张 HFS0 文件表：(表头的字节, [(名字, 内容位置, 大小, 校验的那段的位置, 校验的那段多长, 记着的 SHA-256, 这个 SHA-256 在文件里的位置)])；不是 HFS0 时 (None, None)"""
    import struct
    head = rd(at, 0x10)
    if len(head) < 0x10 or head[:4] != b'HFS0': return None, None
    n, sb = struct.unpack_from('<II', head, 4)
    if not 0 <= n <= 4096 or sb > 1 << 20: return None, None   # 0 项：卡带上空的 normal 分区
    hdr = rd(at, 0x10 + n * 0x40 + sb); start = at + 0x10 + n * 0x40 + sb; out = []
    if len(hdr) < 0x10 + n * 0x40 + sb: return None, None
    for k in range(n):
        e = 0x10 + k * 0x40
        off, sz, no, hts, hto = struct.unpack_from('<QQIIQ', hdr, e)
        nm = hdr[0x10 + n * 0x40 + no:].split(b'\0', 1)[0].decode('utf-8', 'replace')
        out.append((nm, start + off, sz, start + off + hto, hts, bytes(hdr[e + 0x20:e + 0x40]), at + e + 0x20))
    return hdr, out


def _xci_head(rd):   # (卡头在哪：0 或 0x1000（带 key area 的）, 卡头 0x200 字节, 根分区表位置, 根分区表大小, 卡头说的文件大小)；不是 XCI 时 None
    import struct
    base = next((b for b in (0, 0x1000) if rd(b + 0x100, 4) == b'HEAD'), None)
    if base is None: return None
    card = rd(base, 0x200)
    root_at, root_sz = struct.unpack_from('<QQ', card, 0x130)
    want = base + (struct.unpack_from('<I', card, 0x118)[0] + 1) * 0x200   # 卡头的 ValidDataEndAddress：修剪过的 XCI 正好这么大，没修剪的更大
    return base, card, base + root_at, root_sz, want


def xci_check(p):
    """nx_extract 说 XCI 的分区校验不对（ResultFsSha256PartitionHashVerificationFailed）、xci_fix 又改不了时调用：自己把卡头、根分区表和每个分区里每一项开头的 SHA-256 核对一遍，
    只读文件表和每项开头的几百字节（边读边转的文件直接从网盘读这几段，不经过转换时的缓存，读到的再和缓存里的比一比）。
    在日志里写清楚是文件比内容表说的短（上传 / 下载没完整）、从哪里开始的内容不对，还是这里核对都对（那就是转换器读错了）；返回一句给失败原因用的说明"""
    import hashlib
    close = None
    try:
        name, vfs, size, rd, close = _xci_reader(p)
        head = _xci_head(rd)
        if head is None: return f'{name} 不是 XCI（0x100 处没有 HEAD）'
        base, card, root_at, root_sz, want = head
        rh, root = _hfs0(rd, root_at)
        if not root: return f'{name}：根分区表读不出来（{root_at:#x} 处没有 HFS0）'
        notes, bad, good, end, last_good = [], [], 0, 0, 0
        if hashlib.sha256(rh[:root_sz] if root_sz <= len(rh) else rd(root_at, root_sz)).digest() != card[0x140:0x160]: notes.append('根分区表的校验不对')
        parts = []
        for nm, at, sz, ht, hts, h, _ in root:
            end = max(end, at + sz)
            ok = hashlib.sha256(rd(ht, hts)).digest() == h
            if not ok: bad.append((f'{nm} 分区表', ht))
            else: good += 1; last_good = max(last_good, ht)
            parts.append((nm, at, sz))
        for pn, at, psz in parts:
            _, ents = _hfs0(rd, at) if psz >= 0x10 else (None, [])   # 大小是 0 的分区（空的 normal）没有表
            for nm, eat, sz, ht, hts, h, _ in ents or []:
                end = max(end, eat + sz)
                if ht + hts > size: bad.append((f'{pn}/{nm}', ht)); continue
                if hashlib.sha256(rd(ht, hts)).digest() == h: good += 1; last_good = max(last_good, ht)
                else: bad.append((f'{pn}/{nm}', ht))
        gb = lambda x: f'{x / 1e9:.2f} GB'
        if size < end: notes.append(f'文件比它的内容表说的短了 {end - size} 字节（内容到 {end} 字节，文件只有 {size} 字节；卡头说 {want} 字节）：上传或下载没完整')
        elif size < want: notes.append(f'文件比卡头说的短了 {want - size} 字节（卡头说 {want} 字节，文件 {size} 字节）：可能中间少了一段')
        if bad:
            first = min(o for _, o in bad)
            notes.append(f'{len(bad)} 处校验不对、{good} 处对；不对的从 {gb(first)} 处开始：' + '、'.join(f'{n}（{gb(o)}）' for n, o in sorted(bad, key=lambda x: x[1])[:6])
                         + ('…' if len(bad) > 6 else '') + (f'；{gb(first)} 之前的都对' if last_good < first else ''))
        if vfs and bad:   # 直接从网盘读的和转换时（经过缓存）读的比一比：不一样就是转换器读错了
            n0, o0 = sorted(bad, key=lambda x: x[1])[0]
            try:
                mine = vfs._read(name, vfs.files[name], o0, 0x200)
                if mine != rd(o0, 0x200): notes.append(f'[RED] {n0} 开头：直接从网盘读的和转换时读到的不一样，是转换器读网盘出了错，不是文件的问题')
                else: notes.append('直接从网盘读和转换时读到的一样：网盘里的这个文件本身就是这样')
            except Exception as e: notes.append(f'没能再从缓存读一遍（{e}）')
        if not notes: notes.append('这里核对卡头、分区表和每一项开头的校验都对：nx_extract 读到的和文件里的不一样（转换器的问题）')
        say(f'  {name}：核对了一遍 XCI（{"边读边转，网盘里" if vfs else "本机文件"} {size} 字节）：' + '；'.join(notes))
        bad_file = bool(bad) or size < max(end, want) or '根分区表的校验不对' in notes
        return (f'{name} 坏了：' if bad_file else f'{name}：') + '；'.join(notes)
    except Exception as e:
        say(f'  {os.path.basename(p)}：核对 XCI 时出错（{type(e).__name__}: {e}）')
        return ''
    finally:
        if close: close()


def xci_fix(p):
    """nx_extract 说 XCI 的分区校验不对时先调用这个。工具改过的 XCI 会这样：哆啦A梦牧场物语的本体去掉了升级分区（比卡头说的小 368 MB），
    根分区表只剩 secure，文件表里的 SHA-256 一处都没跟着更新，内容却都在、文件表前后一致。
    这时按文件里实际的内容重算这些校验值：先算每个分区里每一项的，再算根分区表里每个分区的（它校验的是分区表头，里面有刚改的值），最后是卡头里根分区表的。
    只改文件表里的校验值、不动内容：边读边转的文件在读取服务里替换那几段（网盘里的文件不变），本机文件直接改在文件里。
    游戏内容引擎解包时还会逐块校验（NCA 里的哈希树），真坏了照样会报。改了返回 True（再读一次）；文件表本身对不上（有的项超出了文件、表读不出来）返回 False"""
    import hashlib
    close = None
    try:
        name, vfs, size, rd, close = _xci_reader(p, direct=False)   # 和转换程序读到的一样
        head = _xci_head(rd)
        if head is None: return False
        base, card, root_at, root_sz, want = head
        _, root = _hfs0(rd, root_at)
        if not root or root_sz > 1 << 20: return False
        LIMIT = 1 << 20   # 每项只校验开头一段（NCA 是 0x200 字节、分区表是表头）：大得离谱就不是正常的文件表
        parts = []
        for nm, at, sz, ht, hts, h, _ in root:
            _, ents = _hfs0(rd, at) if sz >= 0x10 else (None, [])   # 大小是 0 的分区（空的 normal）没有表
            if ents is None or hts > LIMIT or not at <= ht <= ht + hts <= at + sz <= size: return False
            for x in ents:
                if x[4] > LIMIT or not x[1] <= x[3] <= x[3] + x[4] <= x[1] + x[2] <= size: return False   # 有一项超出了文件：少了内容，不是只有校验值不对
            parts.append(ents)
        patch = {}   # 文件里的位置 → 新的 32 字节
        def rdp(off, n):   # 读一段，叠上已经算好的新校验值
            b = bytearray(rd(off, n))
            for o, v in patch.items():
                lo, hi = max(o, off), min(o + len(v), off + len(b))
                if lo < hi: b[lo - off:hi - off] = v[lo - o:hi - o]
            return bytes(b)
        for ents in parts:
            for nm, at, sz, ht, hts, h, h_at in ents:
                d = hashlib.sha256(rd(ht, hts)).digest()
                if d != h: patch[h_at] = d
        n_items = len(patch)
        for nm, at, sz, ht, hts, h, h_at in root:
            d = hashlib.sha256(rdp(ht, hts)).digest()
            if d != h: patch[h_at] = d
        d = hashlib.sha256(rdp(root_at, root_sz)).digest()
        if d != card[0x140:0x160]: patch[base + 0x140] = d
        if not patch: return False   # 校验值都对：不是这个问题
        if vfs: vfs.vpatch[name] = sorted(patch.items())
        else:
            with open(p, 'r+b') as o:
                for off, v in sorted(patch.items()): o.seek(off); o.write(v)
        names = [e[0] for e in root]
        how = ([] if 'update' in names else ['没有升级分区']) + ([f'比卡头说的小 {(want - size) / 2**20:.0f} MB'] if size < want else []) + [f'根分区表里只有 {"、".join(names)}']
        say(f'  {name}：文件表里有 {len(patch)} 处校验值和内容对不上（{n_items} 项游戏文件的开头、{len(patch) - n_items} 处分区表），但文件表前后一致、每一项都在文件里'
            f'（{"，".join(how)}）：像是被工具改过（例如去掉了升级分区），校验值没跟着更新。按文件里实际的内容重算了这些校验值再读'
            f'（只改校验值、不动内容；{"网盘里的文件不变" if vfs else "改在了这个文件里"}）；游戏内容解包时引擎还会逐块校验')
        return True
    except Exception as e:
        say(f'  {os.path.basename(p)}：重算 XCI 校验值时出错（{type(e).__name__}: {e}）')
        return False
    finally:
        if close: close()


class Stream:
    def __init__(self, vfs, lib): self.vfs, self.lib = vfs, lib


NEEDED = ('.nca', '.ncz', '.tik')   # 解包要用的项：游戏内容、content meta、ticket（title key）；其余（.cert 证书、.xml、.jpg）解包用不到


def _pfs_check(head, size):
    """PFS0（.nsp / .nsz）比文件表说的短：(补齐后的大小, '') 当超出去的都是解包用不到的项（.cert：ticket 的签名链；.xml、.jpg），
    否则 (0, 说明)；不短或不是 PFS0：(0, '')。太鼓达人的 DLC 是这样，各少几字节到一千多字节：nx_extract 遇到超出范围的项就整个跳过（PFS0 entry … lies outside the package payload）"""
    import struct
    if len(head) < 16 or head[:4] != b'PFS0': return 0, ''
    count, strings = struct.unpack_from('<II', head, 4)
    hs = 16 + 24 * count + strings
    if not 0 < count <= 4096: return 0, ''
    if hs > len(head): return 0, f'文件表有 {hs} 字节，没读全'
    table = head[16 + 24 * count:hs]
    end, over = 0, []
    for i in range(count):
        off, sz, no = struct.unpack_from('<QQI', head, 16 + 24 * i)
        name = table[no:].split(b'\0', 1)[0].decode('utf-8', 'replace')
        e = hs + off + sz; end = max(end, e)
        if e > size: over.append(name)
    if not over: return 0, ''
    if end - size > 1 << 20: return 0, f'少了 {end - size} 字节（{"、".join(over)}）'
    bad = [n for n in over if n.lower().endswith(NEEDED)]
    return (0, f'少了 {end - size} 字节，缺到了解包要用的 {"、".join(bad)}') if bad else (end, '')


def _pfs_pad(head, size): return _pfs_check(head, size)[0]


def _pfs_pads(files):
    """每个 .nsp / .nsz 读一次文件头（几个一起读）→ ({文件 id: 补齐后的大小}, [(文件名, 补不了的原因)])"""
    import concurrent.futures
    def one(f):
        try:
            size = int(f.get('size') or 0)
            return f, *_pfs_check(_Ranged(f).read(0, min(size, 0x8000)), size)
        except Exception as e: return f, 0, f'文件头没读到（{type(e).__name__}: {e}）'
    todo = [f for f in files if f.get('name', '').lower().endswith(('.nsp', '.nsz')) and f.get('size')]
    if not todo: return {}, []
    with concurrent.futures.ThreadPoolExecutor(8) as ex:   # 同 probe
        got = list(ex.map(one, todo))
    return {f['id']: v for f, v, _ in got if v}, [(f['name'], why) for f, v, why in got if why]


def _pad_local(nsp_dir, mark):
    """已经在本机的网盘文件（下载过的）同样检查：只缺解包用不到的部分就在末尾补 0（只补 64 MB 以内的小文件：补过的文件下次会当成没下载完，重新从云盘读），缺到了要用的就在日志里说"""
    for f in mark.get('files') or []:
        if not f.get('name', '').lower().endswith(('.nsp', '.nsz')) or not _done(nsp_dir, f): continue
        p = os.path.join(nsp_dir, _fname(f['name']))
        try:
            with open(p, 'rb') as o: head = o.read(0x8000)
            v, why = _pfs_check(head, os.path.getsize(p))
            if why: say(f'  {f["name"]}（本机）：{why}')
            elif v and v - os.path.getsize(p) <= 1 << 20 and v <= 64 << 20:
                with open(p, 'r+b') as o: o.truncate(v)
                say(f'  {f["name"]}（本机）：末尾缺的只是解包用不到的部分，补齐了 {v - f["size"]} 字节')
        except OSError: pass


def _shell_mtime(f):
    """空壳的修改时间（纳秒），由网盘文件的编号和大小定下来，每次转换都一样。引擎按包的名字、大小、修改时间认「上次解包好的还能不能用」
    （extraction_key）：以前每次转换重新建空壳，时间每次都变，上次解包好的就不认，又从头解包、再从云盘读一遍整个游戏。重新上传过的文件编号不同，时间也就不同"""
    h = int(hashlib.sha1(f'{f["id"]}:{f["size"]}'.encode()).hexdigest()[:8], 16)
    return (1_500_000_000 + h % 100_000_000) * 1_000_000_000


def stream(nsp_dir, mark, bundle):
    """不下载：每个还没在本机的云盘文件放一个同样大小的空壳，转换程序读它时从云盘取。做不到时返回 None（改成先下载）"""
    lib = _nxvfs(bundle) if bundle and sys.platform == 'ios' else None
    if lib is None: return None
    todo = [f for f in mark.get('files') or [] if not _done(nsp_dir, f)]
    if not todo: return None   # 都已经在本机了
    global VFS
    vfs = VFS = Vfs(os.path.join(nsp_dir, CACHE_DIR)); names = []
    pads, notes = _pfs_pads(todo)
    try:
        for f in todo:
            n = _fname(f['name']); p = os.path.join(nsp_dir, n)
            for q in (p, p + '.part'):
                try: os.remove(q)
                except OSError: pass
            with open(p, 'wb') as o: o.truncate(pads.get(f['id'], f['size']))   # 稀疏文件：不占空间
            t = _shell_mtime(f); os.utime(p, ns=(t, t))
            names.append(n); vfs.add(n, f['id'], f['size'])
            if f['id'] in pads: vfs.vsize[n] = pads[f['id']]
            with open(os.path.join(nsp_dir, SHELLS), 'w', encoding='utf-8') as o: json.dump(names, o, ensure_ascii=False)
        slots = lib.nxvfs_start(bundle.encode(), nsp_dir.encode(), vfs.port)
        if slots <= 0: raise PanError('没能接管文件读取')
        if hasattr(lib, 'nxvfs_port'): vfs.on_port = lambda port: lib.nxvfs_port(port)
        f0 = todo[0]; k = min(f0['size'], 65536)   # 自检：从空壳读一段，和直接从云盘取的比一比（对不上就别转换，免得读到一堆 0）
        if k:
            with open(os.path.join(nsp_dir, names[0]), 'rb') as o: o.seek(f0['size'] - k); got = o.read(k)
            st_, want = http().request('GET', f'{BASE}/cloud/api/files/{f0["id"]}/download', {'Range': f'bytes={f0["size"] - k}-{f0["size"] - 1}'}, None, 120.0)
            if st_ not in (200, 206) or (want[-k:] if st_ == 200 else want) != got: raise PanError('自检没通过：读到的内容和云盘里的不一样')
        from nxios import nupmap   # 空壳不能 mmap：.nup 改成按需读
        for n in names:
            st_ = os.stat(os.path.join(nsp_dir, n)); nupmap.SHELLS.add((st_.st_dev, st_.st_ino))
        for nm, why in notes[:8]: say(f'  {nm}：{why}')
        if len(notes) > 8: say(f'  …还有 {len(notes) - 8} 个文件同样')
        if pads: say(f'  {len(pads)} 个文件末尾少了一点：缺的只是解包用不到的部分（最后的证书 .cert 等），按补齐了算，不再跳过（{"、".join([f["name"] for f in todo if f["id"] in pads][:3])}{" 等" if len(pads) > 3 else ""}）')
        say(f'边读边转：{len(todo)} 个文件（{sum(f["size"] for f in todo) / 2**30:.2f} GB）不下载，转换时直接从云盘读'
            f'（接管了 {lib.nxvfs_stat(0)} 个程序的 {slots} 处文件读取）')
        if vfs.kept: say(f'边读边转：上次转换已经从云盘读到 {vfs.kept / 2**30:.2f} GB，留在本机，这部分不用再读')
        return Stream(vfs, lib)
    except Exception as e:
        try: lib.nxvfs_stop()
        except Exception: pass
        vfs.close(); _drop_shells(nsp_dir)
        say(f'边读边转用不了（{e}），改成先下载'); return None


UNPACKED = '.网盘-解压.json'   # {网盘文件 id: [解出来的文件]}


def _walk(path):
    """网盘里 path 这个文件夹（刷新时记下的路径，一层层按名字找）的 id；找不到时 None"""
    fid = ''
    if path and path != '网盘根目录':
        for part in path.split('/'):
            folders, _, _ = browse(fid)
            fid = next((x['id'] for x in folders if x.get('name') == part and x.get('id')), None)
            if fid is None: return None
    return fid


def recheck(nsp_dir, mark):
    """转换前对一下网盘：刷新时记下的文件还在不在。重新上传过的文件编号会变（再按旧编号读，网盘回 404）：
    按编号找不到就按名字找，找到了改记录接着用；都找不到就说清楚是哪个文件"""
    path, files = mark.get('path') or '', mark.get('files') or []
    if not files: return mark
    now, lost = [], []
    try:
        for d in dict.fromkeys(f.get('dir') or path for f in files):   # 刷新时记下的每个文件所在的文件夹（旧记录没有：都按游戏的文件夹找）
            fid = _walk(d)
            if fid is None: lost.append(d); continue
            folders, got, _ = browse(fid); now += got
            mine = [f for f in files if (f.get('dir') or path) == d]
            if not all(any(x.get('id') == f['id'] for x in got) for f in mine):   # 一个游戏分几个子文件夹放时，文件在下一层
                for sub in folders:
                    if sub.get('id'): now += browse(sub['id'])[1]
    except Exception as e:   # 列不出来（网不好之类）就照旧按记下的编号读，不在这里卡住
        say(f'（转换前核对网盘文件没成功，照旧接着转：{e}）')
        return mark
    if lost and not now:
        raise PanError(f'网盘里找不到这个游戏的文件夹「{lost[0]}」了（改名、移走或者删掉了）：对「{HOME}」点一下「转换」刷新游戏列表，再转换这个游戏')
    by_id = {x.get('id'): x for x in now}
    out, changed = [], []
    for f in files:
        x = by_id.get(f['id'])
        if x is None:
            same = [y for y in now if y.get('name') == f['name']]
            if len(same) > 1: same = [y for y in same if int(y.get('size') or 0) == int(f['size'] or 0)]
            if len(same) != 1:
                raise PanError(f'网盘里找不到「{f["name"]}」了（删掉、改名或者移到别的文件夹了）：对「{HOME}」点一下「转换」刷新游戏列表，再转换这个游戏')
            x = same[0]; changed.append(f['name'])
        out.append({'id': x['id'], 'name': x.get('name') or f['name'], 'size': int(x.get('size') or f['size']), **({'dir': f['dir']} if f.get('dir') else {})})
    if changed:
        say('网盘里这些文件重新上传过（网盘给了新编号），改用新的：' + '、'.join(changed))
        mark = dict(mark, files=out)
        with open(os.path.join(nsp_dir, MARK), 'w', encoding='utf-8') as o: json.dump(mark, o, ensure_ascii=False, indent=1)
    return mark


def folder_files(path, file_id=None):
    """网盘里 path 这个文件夹（刷新时记下的路径）里的文件。file_id 不在里面时，再看下一层的子文件夹（一个游戏分几个子文件夹放时）"""
    fid = _walk(path)
    if fid is None: return []
    folders, files, _ = browse(fid)
    if file_id is None or any(x.get('id') == file_id for x in files): return files
    for sub in folders:
        if sub.get('id'):
            got = browse(sub['id'])[1]
            if any(x.get('id') == file_id for x in got): return got
    return files


class CloudFile:
    """网盘里的一个文件，按需读（4 MB 一块，往后预读）：给解压用，不下载整个文件"""
    def __init__(self, f, cache_dir=None):
        self.vfs = Vfs(cache_dir); self.vfs.progress = lambda *a, **k: None
        self.rel = str(f['id']); self.vfs.add(self.rel, f['id'], int(f['size'])); self.src = self.vfs.files[self.rel]
    def read_at(self, off, n):
        n = max(0, min(n, self.src[1] - off))
        return self.vfs._read(self.rel, self.src, off, n) if n else b''
    def close(self): self.vfs.close()


def unpack_sfx(nsp_dir, f, docs, home, bundle=None, path=''):
    from nxios import unpack
    rec_p = os.path.join(nsp_dir, UNPACKED)
    try: rec = json.load(open(rec_p, encoding='utf-8'))
    except (OSError, ValueError): rec = {}
    have = rec.get(str(f['id'])) or []
    if have and all(os.path.isfile(p) for p in have):
        say(f'{f["name"]}：已经解开过'); return have
    say(f'解开自解压包 {f["name"]}（{int(f["size"]) / 2**30:.2f} GB）：直接从网盘边读边解，不下载这个 .exe')
    cf = CloudFile(f, os.path.join(nsp_dir, CACHE_DIR))
    try:
        unrar = os.path.join(bundle, 'Frameworks', 'unrar.dylib') if bundle else os.environ.get('NXIOS_UNRAR')
        from nxios import rar
        vols = rar.Volumes(f['name'], lambda: folder_files(path, f['id']), lambda x: CloudFile(x, os.path.join(nsp_dir, CACHE_DIR)), say)
        out = unpack.unpack(cf, int(f['size']), nsp_dir, unpack.passwords_for(nsp_dir, home, docs), Bar('解压'), unrar, vols)
    except unpack.NeedPassword:
        raise PanError(f'{f["name"]} 有解压密码，常见的密码都不对：在这个游戏的文件夹（或「{HOME}」文件夹）里放一个「解压密码.txt」，'
                       '里面写下载站给的密码，再点一次转换')
    except unpack.UnpackError as e: raise PanError(f'{f["name"]}：{e}')
    finally: cf.close()
    rec[str(f['id'])] = out
    with open(rec_p, 'w', encoding='utf-8') as o: json.dump(rec, o, ensure_ascii=False)
    games = [os.path.basename(p) for p in out if p.lower().endswith(GAME_EXTS)]
    say(f'解开了 {len(out)} 个文件' + (f'，游戏文件：{"、".join(games)}' if games else '，里面没有认得的游戏文件（nsp / nsz / xci / xcz / nup）'))
    return out


class _Local(Exception): pass


def before_build(nsp_dir, bundle=None, keys=None):
    """app.py 在转换前调用。返回：('home', rc) = 这是「网盘」入口，已处理，不打包；('game', 占位文件挪走后的路径, 边读边转或 None) = 照常转换；None = 普通游戏"""
    docs = os.path.dirname(os.path.normpath(nsp_dir))
    try: ensure_home(docs)
    except OSError as e: say(f'nxios: 没能建「{HOME}」入口: {e}')
    try: restore_asides(docs)
    except OSError as e: say(f'nxios: 没能恢复上次没收尾的游戏: {e}')
    try: mark_local(docs)
    except OSError as e: say(f'nxios: 没能列出本机的 .nup 游戏: {e}')
    _drop_shells(nsp_dir, keep_cache=True)   # 上次没清掉的空壳（缓存留着接着用）
    try: _prune_caches(docs, nsp_dir)
    except OSError: pass
    mark_p = os.path.join(nsp_dir, MARK)
    mark = _read_mark(mark_p)
    if not mark: return None
    st = None
    kind = mark['minatool_pan']
    try:
        if kind == 'home': return 'home', refresh(docs, keys)
        if kind == 'local': raise _Local
        home = ensure_home(docs)
        login(home)   # 登录过期时用账号密码重新登录
        mark = recheck(nsp_dir, mark)
        for f in [x for x in mark.get('files') or [] if is_sfx(x)]: unpack_sfx(nsp_dir, f, docs, home, bundle, f.get('dir') or mark.get('path') or '')
        rest = dict(mark, files=[x for x in mark.get('files') or [] if not is_sfx(x)])
        _pad_local(nsp_dir, rest)
        st = stream(nsp_dir, rest, bundle) if rest['files'] else None
        if st is None and rest['files']: download(nsp_dir, rest)
    except _Local: pass
    except PanError as e:
        say(f'[RED] {e}'); return 'home', 1
    # 转换时把占位挪开（引擎会把它当成坏掉的 NSP）；转换完 app.py 再放回来，让转换器继续列出这个文件夹（它只认 .nsp）
    aside = os.path.join(nsp_dir, '.' + MARK + '.aside')
    os.replace(mark_p, aside)
    return 'game', aside, st, kind


def _prune_caches(docs, here):
    """别的游戏文件夹里留下的边读边转缓存（那次没转换成功），CACHE_DAYS 天没用过就删掉"""
    now = time.time()
    for name in os.listdir(docs):
        c = os.path.join(docs, name, CACHE_DIR)
        if os.path.normpath(os.path.join(docs, name)) == os.path.normpath(here) or not os.path.isdir(c): continue
        try: last = max([os.path.getmtime(os.path.join(c, f)) for f in os.listdir(c)] or [os.path.getmtime(c)])
        except OSError: continue
        if now - last > CACHE_DAYS * 86400: shutil.rmtree(c, ignore_errors=True)


def after_build(nsp_dir, aside, st=None, ok=True):
    if st:
        st.lib.nxvfs_stop(); st.vfs.close()
        say(f'边读边转：从云盘读了 {st.vfs.fetched / 2**30:.2f} GB（转换程序读了 {st.lib.nxvfs_stat(2)} 次）')
        kept = st.vfs.cached_bytes() if not ok and st.vfs.cache_dir else 0
        if kept: say(f'边读边转：已经从云盘读到的 {kept / 2**30:.2f} GB 留在本机，下次转换这个游戏接着用、不用重读（转换成功后自动删掉）')
        if not ok and st.vfs.paused >= Vfs.PAUSE:
            say(f'[RED] 转换器被 iOS 暂停了约 {_dur(st.vfs.paused)}（锁屏、按了电源键或切到了别的 App）：回来以后从网盘读文件可能断了')
    try:
        from nxios import nupmap; nupmap.SHELLS.clear()
    except ImportError: pass
    _drop_shells(nsp_dir, keep_cache=not ok)
    try: os.replace(aside, os.path.join(nsp_dir, MARK))
    except OSError: pass


def cleanup(nsp_dir, result_file=None):
    """网盘的游戏转换成功后：删掉从网盘下载的文件和 <id>_build 工作文件夹（解包、缓存），省 iPad 空间；
    IPA、外置数据（「拷进游戏App的文件」里是硬链接，删工作文件夹不影响它）和占位留着（以后再转换会重新下载）。
    转换器 App 收尾时要拷游戏图标：先把图标挪出工作文件夹，改写 result.json 里的路径"""
    mark = _read_mark(os.path.join(nsp_dir, MARK)) or {}
    if result_file and os.path.isfile(result_file):
        try:
            r = json.load(open(result_file, encoding='utf-8'))
            icon = r.get('icon') or ''
            if icon and os.path.isfile(icon) and os.path.abspath(icon).startswith(os.path.abspath(nsp_dir) + os.sep):
                keep = os.path.join(nsp_dir, '.icon-from-pan.jpg'); shutil.copy2(icon, keep); r['icon'] = keep
                with open(result_file, 'w', encoding='utf-8') as f: json.dump(r, f, ensure_ascii=False)
        except (OSError, ValueError): pass
    freed = 0
    def rm(p):
        nonlocal freed
        if os.path.isdir(p) and not os.path.islink(p):
            for r_, _, fs in os.walk(p):
                for f in fs:
                    try: st = os.lstat(os.path.join(r_, f)); freed += st.st_size if st.st_nlink == 1 else 0
                    except OSError: pass
            shutil.rmtree(p, ignore_errors=True)
        elif os.path.lexists(p):
            try: freed += os.path.getsize(p); os.remove(p)
            except OSError: pass
    for f in mark.get('files') or []:
        for g in (_safe, _fname): rm(os.path.join(nsp_dir, g(f['name']))); rm(os.path.join(nsp_dir, g(f['name']) + '.part'))
    try:
        for ps in json.load(open(os.path.join(nsp_dir, UNPACKED), encoding='utf-8')).values():
            for p in ps:
                if os.path.abspath(p).startswith(os.path.abspath(nsp_dir) + os.sep): rm(p)
        rm(os.path.join(nsp_dir, UNPACKED))
    except (OSError, ValueError): pass
    for n in os.listdir(nsp_dir):
        if n.endswith('_build') or n.endswith('-work') or n.endswith('.unpacking'): rm(os.path.join(nsp_dir, n))
    say(f'已删掉从网盘下载的游戏文件和工作文件，腾出 {freed / 2**30:.2f} GB（再转换这个游戏会重新下载）')
