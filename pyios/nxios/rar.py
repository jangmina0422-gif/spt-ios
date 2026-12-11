# RAR（下载站自解压包 .exe 里装的是 RAR 时）：用 RARLAB 的 UnRAR（App 的 Frameworks/unrar.dylib，unrar/build.sh 编的）解。
# 压缩包从网盘边读边解：unrar 读压缩包时回调这里的 read_at（unrar/spt_unrar.cpp），不下载整个 .exe。
# 支持 RAR4 / RAR5、固实、加密（只加密内容，或连文件名一起加密）、自解压、分卷（其余各卷在网盘同一个文件夹里：xxx.part2.rar … 或 xxx.r00 …）。
import ctypes as C, os, re

RAR_OM_LIST, RAR_OM_EXTRACT = 0, 1
RAR_SKIP, RAR_TEST, RAR_EXTRACT = 0, 1, 2
UCM_CHANGEVOLUME, UCM_PROCESSDATA, UCM_CHANGEVOLUMEW, UCM_NEEDPASSWORDW = 0, 1, 3, 4
RAR_VOL_ASK, RAR_VOL_NOTIFY = 0, 1
RHDF_SPLITBEFORE, RHDF_SPLITAFTER, RHDF_ENCRYPTED, RHDF_DIRECTORY = 0x01, 0x02, 0x04, 0x20
ROADF_VOLUME, ROADF_SOLID, ROADF_ENCHEADERS = 0x0001, 0x0008, 0x0080
ERAR_END_ARCHIVE, ERAR_BAD_DATA, ERAR_MISSING_PASSWORD, ERAR_BAD_PASSWORD = 10, 12, 22, 24
ERRORS = {11: '内存不够', 12: '数据校验不对（压缩包坏了，或者密码不对）', 13: '压缩包坏了', 14: '压缩包格式不认识', 15: '打不开压缩包（或者缺分卷）',
          16: '建不了文件', 17: '关不了文件', 18: '读压缩包出错', 19: '写文件出错（iPad 空间满了？）', 21: '解压出错', 22: '要密码',
          24: '密码不对', 25: '压缩包的字典太大，iPad 内存不够', 26: '超出限制'}

CALLBACK = C.CFUNCTYPE(C.c_int, C.c_uint, C.c_long, C.c_long, C.c_long)   # UNRARCALLBACK(msg, UserData, P1, P2)
READ = C.CFUNCTYPE(C.c_longlong, C.c_void_p, C.c_longlong, C.c_void_p, C.c_longlong)   # spt_read_cb(ctx, off, buf, n)


class OpenData(C.Structure):   # RAROpenArchiveDataEx（dll.hpp，#pragma pack(1)）
    _pack_ = 1
    _layout_ = 'ms'   # dll.hpp 的 #pragma pack(1)；Python 3.14 起不写这个会警告
    _fields_ = [('ArcName', C.c_char_p), ('ArcNameW', C.c_wchar_p), ('OpenMode', C.c_uint), ('OpenResult', C.c_uint),
                ('CmtBuf', C.c_char_p), ('CmtBufSize', C.c_uint), ('CmtSize', C.c_uint), ('CmtState', C.c_uint), ('Flags', C.c_uint),
                ('Callback', CALLBACK), ('UserData', C.c_long), ('OpFlags', C.c_uint), ('CmtBufW', C.c_void_p), ('MarkOfTheWeb', C.c_wchar_p),
                ('MaxDiskWrite', C.c_uint), ('MaxAllocate', C.c_uint), ('MaxRuntime', C.c_uint), ('Reserved', C.c_uint * 20)]


class Header(C.Structure):   # RARHeaderDataEx
    _pack_ = 1
    _layout_ = 'ms'   # dll.hpp 的 #pragma pack(1)；Python 3.14 起不写这个会警告
    _fields_ = [('ArcName', C.c_char * 1024), ('ArcNameW', C.c_wchar * 1024), ('FileName', C.c_char * 1024), ('FileNameW', C.c_wchar * 1024),
                ('Flags', C.c_uint), ('PackSize', C.c_uint), ('PackSizeHigh', C.c_uint), ('UnpSize', C.c_uint), ('UnpSizeHigh', C.c_uint),
                ('HostOS', C.c_uint), ('FileCRC', C.c_uint), ('FileTime', C.c_uint), ('UnpVer', C.c_uint), ('Method', C.c_uint), ('FileAttr', C.c_uint),
                ('CmtBuf', C.c_char_p), ('CmtBufSize', C.c_uint), ('CmtSize', C.c_uint), ('CmtState', C.c_uint), ('DictSize', C.c_uint),
                ('HashType', C.c_uint), ('Hash', C.c_char * 32), ('RedirType', C.c_uint), ('RedirName', C.c_void_p), ('RedirNameSize', C.c_uint),
                ('DirTarget', C.c_uint), ('MtimeLow', C.c_uint), ('MtimeHigh', C.c_uint), ('CtimeLow', C.c_uint), ('CtimeHigh', C.c_uint),
                ('AtimeLow', C.c_uint), ('AtimeHigh', C.c_uint), ('ArcNameEx', C.c_void_p), ('ArcNameExSize', C.c_uint),
                ('FileNameEx', C.c_void_p), ('FileNameExSize', C.c_uint), ('Reserved', C.c_uint * 982)]


class RarError(Exception):
    def __init__(self, code, what=''):
        self.code = code
        super().__init__((what + '：' if what else '') + ERRORS.get(code, f'unrar 错误 {code}'))


_libs = {}


def load(path):
    if path not in _libs:
        lib = C.CDLL(path)
        lib.RAROpenArchiveEx.argtypes = [C.POINTER(OpenData)]; lib.RAROpenArchiveEx.restype = C.c_void_p
        lib.RARReadHeaderEx.argtypes = [C.c_void_p, C.POINTER(Header)]; lib.RARReadHeaderEx.restype = C.c_int
        lib.RARProcessFileW.argtypes = [C.c_void_p, C.c_int, C.c_wchar_p, C.c_wchar_p]; lib.RARProcessFileW.restype = C.c_int
        lib.RARCloseArchive.argtypes = [C.c_void_p]; lib.RARCloseArchive.restype = C.c_int
        lib.spt_rar_vfile.argtypes = [C.c_char_p, C.c_longlong, C.c_void_p, C.c_void_p]; lib.spt_rar_vfile.restype = C.c_int
        _libs[path] = lib
    return _libs[path]


class Entry:
    def __init__(self, h):
        self.name = (h.FileNameW or h.FileName.decode('utf-8', 'replace')).replace('\\', '/')
        self.size = h.UnpSize | h.UnpSizeHigh << 32
        self.flags = h.Flags
        self.dir = bool(h.Flags & RHDF_DIRECTORY)
        self.encrypted = bool(h.Flags & RHDF_ENCRYPTED)


class _Open:   # 一次打开（RAROpenArchiveEx 的句柄和它要一直留着的回调、缓冲区）
    def __init__(self, arc, mode, pw, on_data):
        self.arc, self.pw, self.on_data, self.asked, self.cur = arc, pw, on_data, 0, 1   # cur：正在读第几卷
        self.cb = CALLBACK(self._cb)
        self.cmt = C.create_unicode_buffer(32 << 10)
        d = self.d = OpenData()
        d.ArcName = arc.name; d.OpenMode = mode; d.Callback = self.cb
        d.CmtBufW = C.cast(self.cmt, C.c_void_p); d.CmtBufSize = len(self.cmt)
        self.h = arc.lib.RAROpenArchiveEx(C.byref(d))
        arc.check()
        if not self.h: raise RarError(d.OpenResult or 13, '打开压缩包')
        self.flags = d.Flags
        self.comment = self.cmt.value if d.CmtState == 1 else ''

    def _cb(self, msg, user, p1, p2):
        try:
            if msg == UCM_NEEDPASSWORDW:
                self.asked += 1
                if not self.pw or len(self.pw) >= p2: return -1
                b = C.create_unicode_buffer(self.pw); C.memmove(p1, b, C.sizeof(b)); return 1
            if msg == UCM_PROCESSDATA:
                return 1 if self.on_data is None or self.on_data(p1, p2) is not False else -1
            if msg in (UCM_CHANGEVOLUMEW, UCM_CHANGEVOLUME):   # 分卷：unrar 换到了下一卷（NOTIFY），或者打不开它想要的下一卷（ASK）
                wide = msg == UCM_CHANGEVOLUMEW
                cur = C.wstring_at(p1) if wide else C.string_at(p1).decode('utf-8', 'replace')
                if p2 == RAR_VOL_NOTIFY: self.cur = self.arc.byname.get(cur, self.cur + 1); return 1
                name = self.arc.volume(self.cur + 1)
                if name is None:
                    if self.arc.missing is None: self.arc.missing = self.cur + 1
                    return -1
                if wide: b = C.create_unicode_buffer(name.decode()); C.memmove(p1, b, C.sizeof(b))
                else: C.memmove(p1, name + b'\0', len(name) + 1)
                return 1
            return -1   # 超大字典（iPad 内存不够）、ANSI 密码（上面已经回答过）
        except BaseException as e:   # 回调里不能把异常抛回 C：记下来，让 unrar 停下，回到 Python 再抛
            self.arc.err = self.arc.err or e
            return -1

    def headers(self):
        """一个个文件头：(Entry, 处理函数)；处理函数(op, 目的路径) 必须调一次（RAR_SKIP 跳过）"""
        lib = self.arc.lib
        while True:
            h = Header()
            rc = lib.RARReadHeaderEx(self.h, C.byref(h))
            self.arc.check()
            if rc == ERAR_END_ARCHIVE: return
            if rc: raise RarError(rc, '读文件列表')
            yield Entry(h)

    def process(self, op, dest=None):
        rc = self.arc.lib.RARProcessFileW(self.h, op, None, dest)
        self.arc.check()
        return rc

    def close(self):
        if self.h: self.arc.lib.RARCloseArchive(self.h); self.h = None


class Archive:
    """网盘里（或本机）的 RAR：f 有 read_at(偏移, 长度)"""
    def __init__(self, lib_path, f, size, volumes=None):
        self.lib, self.err, self.missing, self.volumes = load(lib_path), None, None, volumes
        self.key = f'{os.getpid()}-{id(self)}'
        self.vols, self.byname = {}, {}   # 第几卷 → (登记的名字, 读的回调)；名字 → 第几卷
        self.name = self._register(1, f, size)

    def _register(self, k, f, size):   # unrar 打开这个名字时，读的是 f（spt_rar_vfile）
        name = f'/spt-rar/{self.key}/v.part{k}.rar'.encode()
        cb = READ(lambda ctx, off, buf, n: self._read(f, off, buf, n))
        if self.lib.spt_rar_vfile(name, size, C.cast(cb, C.c_void_p), None): raise RarError(21, '登记压缩包')
        self.vols[k] = (name, cb); self.byname[name.decode()] = k
        return name

    def volume(self, k):
        """第 k 卷登记的名字；没有这一卷时 None"""
        if k not in self.vols:
            got = self.volumes.get(k) if self.volumes else None
            if not got: return None
            self._register(k, *got)
        return self.vols[k][0]

    def _read(self, f, off, buf, n):
        try:
            b = f.read_at(off, n)
            C.memmove(buf, b, len(b))
            return len(b)
        except BaseException as e:
            self.err = self.err or e
            return -1

    def check(self):   # 回调里出过错（网盘读不了、用户停止、缺分卷…）：抛出来
        if self.err is not None:
            e, self.err = self.err, None
            raise e
        if self.missing is not None:
            k, self.missing = self.missing, None
            raise MissingVolume(k, self.volumes.hint(k) if self.volumes else '')

    def open(self, mode=RAR_OM_LIST, pw=None, on_data=None): return _Open(self, mode, pw, on_data)

    def close(self):
        for name, _ in self.vols.values(): self.lib.spt_rar_vfile(name, 0, None, None)
        if self.volumes: self.volumes.close()

    def listing(self, pw=None):
        """(压缩包标志, 注释, [Entry])。分卷的话会一卷卷读过去（只读文件头），缺哪一卷这里就知道了"""
        o = self.open(RAR_OM_LIST, pw)
        try:
            ents = []
            for e in o.headers():
                ents.append(e)
                rc = o.process(RAR_SKIP)
                if rc: raise RarError(rc, e.name)
            return o.flags, o.comment, ents
        finally: o.close()


# ---------------------------------------------------------------- 密码
def comment_passwords(text):
    """注释里的候选密码：先「密码：xxx」这种，再注释里每个词（自解压的设置行 Path= / Setup= 等跳过）"""
    first, rest, seen = [], [], set()
    def add(lst, t):
        t = t.strip().strip('"\'“”「」【】[]()（）')
        if 1 <= len(t) <= 64 and t not in seen: seen.add(t); lst.append(t)
    for m in re.finditer(r'(?:解压密码|密码|password|pwd|pass)\s*(?:是|为)?\s*[=:：]?\s*([^\s"，,。;；]+)', text, re.I): add(first, m.group(1))
    for line in text.splitlines():
        if re.match(r'\s*(Path|SavePath|Setup|Presetup|Silent|Overwrite|Title|Text|License|Icon|Shortcut|Delete|TempMode|Update)\b', line, re.I): continue
        for w in re.split(r'[\s，,。;；]+', line): add(rest, w)
    return first + rest


GAME_EXTS = ('.nsp', '.nsz', '.xci', '.xcz', '.nup')


def _magic_ok(name, b):
    n = name.lower()
    if n.endswith(('.nsp', '.nsz')): return b[:4] == b'PFS0'
    if n.endswith(('.xci', '.xcz')): return b[0x100:0x104] == b'HEAD'
    if n.endswith('.nup'): return b[:3] == b'NUP'
    return None   # 看不出来


def _data_password_ok(arc, pw, ents):
    """只加密内容（文件名没加密）：这个密码能不能解开第一个加密的文件。
    RAR5 有密码校验值，密码不对 unrar 马上就说；RAR4 没有：大的游戏文件看解出来的开头对不对，小文件整个解一遍看校验"""
    hook = [None]
    o = arc.open(RAR_OM_EXTRACT, pw, lambda p, n: hook[0](p, n) if hook[0] else True)
    try:
        for e in o.headers():
            if e.dir or not e.encrypted:
                rc = o.process(RAR_SKIP)
                if rc: return False
                continue
            head, verdict = bytearray(), [None]
            need = 0x104 if e.name.lower().endswith(('.xci', '.xcz')) else 0x10
            def on_data(p, n):
                if verdict[0] is not None: return False
                head.extend(C.string_at(p, min(n, need - len(head))))
                if len(head) >= need or len(head) >= e.size:
                    v = _magic_ok(e.name, bytes(head))
                    if v is not None: verdict[0] = v; return False   # 看出来了：不用再解下去
                return True
            hook[0] = on_data
            rc = o.process(RAR_TEST)
            if verdict[0] is not None: return verdict[0]
            if rc in (ERAR_BAD_PASSWORD, ERAR_MISSING_PASSWORD, ERAR_BAD_DATA): return False
            return rc == 0   # 不是游戏文件：整个校验过了才算
        return True
    except RarError: return False
    finally: o.close()


def find_password(arc, passwords, say=print):
    """返回 (密码或 None, 标志, 注释, 文件列表)。passwords：候选（会在前面加上注释里的）"""
    try:
        flags, comment, ents = arc.listing()
    except RarError as e:
        if e.code not in (ERAR_MISSING_PASSWORD, ERAR_BAD_PASSWORD, ERAR_BAD_DATA, 13): raise
        flags, comment, ents = ROADF_ENCHEADERS, '', None   # 文件名也加密了：先要密码才看得到文件列表
    cands = comment_passwords(comment) if comment else []
    if comment: say('压缩包的注释：' + ' '.join(comment.split())[:300])
    tried = set()
    def all_cands():
        for p in cands + [p for p in passwords if p not in cands]:
            if p and p not in tried: tried.add(p); yield p
    if ents is None:
        for pw in all_cands():
            try: flags, comment, ents = arc.listing(pw)
            except RarError: continue
            if ents: return pw, flags, comment, ents
        raise NeedPassword('压缩包有密码（文件名也加密了），试过的密码都不对')
    if not any(e.encrypted for e in ents): return None, flags, comment, ents
    for pw in all_cands():
        if _data_password_ok(arc, pw, ents): return pw, flags, comment, ents
    raise NeedPassword('压缩包有密码，试过的密码都不对')


class MissingVolume(RarError):
    def __init__(self, k, hint=''):
        Exception.__init__(self, f'这是分卷压缩包（游戏分成了好几个文件），缺第 {k} 卷' + (f'（文件名一般是「{hint}」）' if hint else '')
                           + '：把其余的分卷都传到网盘里这个游戏的同一个文件夹，再点一次转换')
        self.code, self.k = 15, k


class Volumes:
    """分卷压缩包的其余各卷，按编号：xxx.part2.rar、xxx.part3.rar …（新的命名），或 xxx.r00、xxx.r01 …（旧的，r00 是第 2 卷）。
    first：第一卷的文件名（自解压包是 .exe）；list_files()：同一个文件夹里的文件 [{'name', 'size', …}]，要第 2 卷时才去列；
    open_file(文件)：有 read_at 的对象（网盘文件）"""
    def __init__(self, first, list_files, open_file, say=print):
        self.first, self.list_files, self.open_file, self.say = first, list_files, open_file, say
        self.stem = re.sub(r'(\.part0*1)?\.(exe|rar)$', '', first, flags=re.I)
        self.by_k, self.opened = None, []

    @staticmethod
    def number(name):   # (第几卷, 去掉卷号的名字) 或 None
        m = re.search(r'\.part0*(\d+)\.(rar|exe)$', name, re.I)
        if m: return int(m.group(1)), name[:m.start()]
        m = re.search(r'\.r(\d\d)$', name, re.I)
        if m: return int(m.group(1)) + 2, name[:m.start()]
        return None

    def _scan(self):
        found, other = {}, {}
        for f in self.list_files() or []:
            n = f.get('name', '')
            got = self.number(n)
            if not got or n == self.first or got[0] < 2: continue
            k, stem = got
            (found if stem.lower() == self.stem.lower() else other).setdefault(k, f)
        self.by_k = found or other   # 名字对不上（改过名）：就用这个文件夹里的分卷

    def get(self, k):
        if self.by_k is None: self._scan()
        f = self.by_k.get(k)
        if not f: return None
        self.say(f'  分卷第 {k} 卷：{f.get("name")}（{int(f.get("size") or 0) / 2**30:.2f} GB）')
        o = self.open_file(f); self.opened.append(o)
        return o, int(f.get('size') or 0)

    def hint(self, k): return f'{self.stem}.part{k}.rar'

    def close(self):
        for o in self.opened:
            try: o.close()
            except Exception: pass
        self.opened = []


class NeedPassword(RarError):
    def __init__(self, msg): Exception.__init__(self, msg); self.code = ERAR_MISSING_PASSWORD


# ---------------------------------------------------------------- 解压
def extract(lib_path, f, size, dest, passwords, bar=None, say=print, space=None, safe_join=None, volumes=None):
    """把 RAR 解到 dest，返回解出来的文件（路径）。space(dest, 总大小)：空间不够时抛错"""
    arc = Archive(lib_path, f, size, volumes)
    try:
        pw, flags, comment, ents = find_password(arc, passwords, say)
        files = [e for e in ents if not e.dir]
        total = sum(e.size for e in files)
        say(f'自解压包里是 RAR 压缩包：{len(files)} 个文件，解开后 {total / 2**30:.2f} GB' + (f'（有密码，找到了：{pw}）' if pw else '')
            + ('，固实' if flags & ROADF_SOLID else '') + (f'，分卷（{len(arc.vols)} 卷）' if flags & ROADF_VOLUME else ''))
        for e in files:
            if e.size >= 64 << 20: say(f'  {e.name}  {e.size / 2**30:.2f} GB')
        if space: space(dest, total)
        done = [0]
        def on_data(p, n):
            done[0] += n
            if bar: bar.show(done[0], total)
            return True
        out = []
        o = arc.open(RAR_OM_EXTRACT, pw, on_data)
        try:
            for e in o.headers():
                p = safe_join(dest, e.name) if safe_join else os.path.join(dest, e.name)
                if e.dir:
                    os.makedirs(p, exist_ok=True); rc = o.process(RAR_SKIP)
                else:
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    rc = o.process(RAR_EXTRACT, p + '.unpacking')
                    if not rc: os.replace(p + '.unpacking', p); out.append(p)
                if rc:
                    try: os.remove(p + '.unpacking')
                    except OSError: pass
                    raise RarError(rc, e.name)
        finally: o.close()
        if bar: bar.show(total, total, True)
        return out
    finally: arc.close()
