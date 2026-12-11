# 下载站的 Windows 自解压包（.exe = 一段 Windows 程序 + 后面接着的 7z / ZIP 压缩包）：在 iPad 上直接解开，不用电脑。
# 压缩包从网盘边读边解（pan.CloudFile），解出来的游戏文件放进游戏文件夹，然后照常转换。
# 7z：自己读格式（App 里没有 py7zr），解码用 Python 自带的 lzma / zlib；加密（7zAES）用系统的 CommonCrypto（测试时用 OpenSSL）。
#   支持：Copy、LZMA、LZMA2、BCJ(x86)、Deflate、7zAES，固实 / 非固实，加密的文件列表。不支持：BCJ2、PPMd、BZip2 等不常见的。
# ZIP：Python 自带的 zipfile。RAR：RARLAB 的 UnRAR（Frameworks/unrar.dylib，nxios/rar.py）。
import hashlib, os, struct, sys, time, zlib

SIG7Z = b'7z\xbc\xaf\x27\x1c'
SIGS = ((b'Rar!\x1a\x07', 'RAR'), (b'PK\x03\x04', 'ZIP'), (b'Inno Setup', 'Inno Setup 安装程序'), (b'Nullsoft', 'NSIS 安装程序'))
PASSWORDS = ('', 'ns.nsyxck.com', 'nsyxck.com', 'www.nsyxck.com', 'NS游戏仓库', 'nsyxck', '123', '1234', '123456')   # 下载站常见的（也读 解压密码.txt）
CHUNK = 4 << 20


class UnpackError(Exception): pass


class NeedPassword(UnpackError): pass


def say(msg): print(msg, flush=True)


# ---------------------------------------------------------------- 找压缩包
def find_archive(f, size):
    """在自解压包里找压缩包：('7z', 开始位置) / ('zip', 0) / (别的名字, None)"""
    head = f.read_at(0, min(size, 16 << 20))
    i = head.find(SIG7Z)
    while i >= 0:
        sh = head[i:i + 32]
        if len(sh) == 32 and zlib.crc32(sh[12:32]) == struct.unpack_from('<I', sh, 8)[0]: return '7z', i
        i = head.find(SIG7Z, i + 1)
    i = head.find(b'Rar!\x1a\x07')
    if i >= 0: return 'RAR', i
    tail = f.read_at(max(0, size - (64 << 10)), min(size, 64 << 10))
    if b'PK\x05\x06' in tail: return 'zip', 0
    for sig, name in SIGS:
        if sig in head: return name, None
    return '不认识的格式', None


# ---------------------------------------------------------------- AES（7zAES）
class _AES:
    def __init__(self, key, iv):
        import ctypes
        self.C = ctypes
        if sys.platform in ('ios', 'darwin'):
            lib = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
            self.ref = ctypes.c_void_p()
            # CCCryptorCreate(kCCDecrypt=1, kCCAlgorithmAES=0, options=0 (CBC, no padding), key, keylen, iv, &ref)
            lib.CCCryptorCreate.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
            lib.CCCryptorUpdate.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
            lib.CCCryptorRelease.argtypes = [ctypes.c_void_p]
            if lib.CCCryptorCreate(1, 0, 0, key, len(key), iv, ctypes.byref(self.ref)): raise UnpackError('AES 初始化失败')
            self.lib, self.kind = lib, 'cc'
        else:
            lib = ctypes.CDLL('libcrypto.so.3')
            lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
            lib.EVP_aes_256_cbc.restype = ctypes.c_void_p
            lib.EVP_DecryptInit_ex.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
            lib.EVP_CIPHER_CTX_set_padding.argtypes = [ctypes.c_void_p, ctypes.c_int]
            lib.EVP_DecryptUpdate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.c_char_p, ctypes.c_int]
            lib.EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]
            self.ctx = lib.EVP_CIPHER_CTX_new()
            lib.EVP_DecryptInit_ex(self.ctx, lib.EVP_aes_256_cbc(), None, key, iv)
            lib.EVP_CIPHER_CTX_set_padding(self.ctx, 0)
            self.lib, self.kind = lib, 'ossl'

    def update(self, data):
        C = self.C
        out = C.create_string_buffer(len(data) + 32)
        if self.kind == 'cc':
            n = C.c_size_t()
            if self.lib.CCCryptorUpdate(self.ref, data, len(data), out, len(data) + 32, C.byref(n)): raise UnpackError('AES 解密失败')
            return out.raw[:n.value]
        n = C.c_int()
        self.lib.EVP_DecryptUpdate(self.ctx, out, C.byref(n), data, len(data))
        return out.raw[:n.value]

    def close(self):
        if self.kind == 'cc': self.lib.CCCryptorRelease(self.ref)
        else: self.lib.EVP_CIPHER_CTX_free(self.ctx)


_keys = {}
def _aes_key(props, pw):
    b0 = props[0]; power = b0 & 0x3F
    salt = iv = b''
    if b0 & 0xC0:
        b1 = props[1]
        ss = ((b0 >> 7) & 1) + (b1 >> 4); ivs = ((b0 >> 6) & 1) + (b1 & 0x0F)
        salt = props[2:2 + ss]; iv = props[2 + ss:2 + ss + ivs]
    iv = iv.ljust(16, b'\0')
    p = pw.encode('utf-16-le')
    k = (bytes(props), pw)
    if k not in _keys:
        if power == 0x3F: key = (salt + p)[:32].ljust(32, b'\0')
        else:   # sha256(salt+pw+计数器 重复 2^power 次)：拼成大块再算，比一次次 update 快很多
            h = hashlib.sha256(); sp = salt + p; n = 1 << power; step = 1 << 14
            for a in range(0, n, step):
                h.update(b''.join([sp + i.to_bytes(8, 'little') for i in range(a, min(n, a + step))]))
            key = h.digest()
        _keys[k] = key
    return _keys[k], iv


# ---------------------------------------------------------------- 7z 格式
class _R:
    def __init__(self, b): self.b, self.p = b, 0
    def byte(self): v = self.b[self.p]; self.p += 1; return v
    def bytes(self, n): v = self.b[self.p:self.p + n]; self.p += n; return v
    def u32(self): v, = struct.unpack_from('<I', self.b, self.p); self.p += 4; return v
    def u64(self): v, = struct.unpack_from('<Q', self.b, self.p); self.p += 8; return v
    def num(self):
        first = self.byte(); mask = 0x80; val = 0
        for i in range(8):
            if not first & mask:
                return val | ((first & (mask - 1)) << (8 * i))
            val |= self.byte() << (8 * i); mask >>= 1
        return val
    def bits(self, n):
        out, cur, mask = [], 0, 0
        for _ in range(n):
            if not mask: cur = self.byte(); mask = 0x80
            out.append(bool(cur & mask)); mask >>= 1
        return out
    def defined(self, n):
        alld = self.byte()
        return [True] * n if alld else self.bits(n)


class Folder:
    def __init__(self): self.coders, self.bind, self.packed, self.unpack_sizes, self.crc = [], [], [], [], None
    def out_size(self):   # the folder's final output: the out stream no bind pair uses
        used = {o for _, o in self.bind}
        n = 0
        for i, c in enumerate(self.coders):
            for _ in range(c['nout']):
                if n not in used: return self.unpack_sizes[n]
                n += 1
        return self.unpack_sizes[-1]


def _streams_info(r):
    pack_pos, pack_sizes, folders, sub = 0, [], [], None
    while True:
        t = r.byte()
        if t == 0: break
        if t == 6:   # PackInfo
            pack_pos = r.num(); n = r.num()
            while True:
                t2 = r.byte()
                if t2 == 0: break
                if t2 == 9: pack_sizes = [r.num() for _ in range(n)]
                elif t2 == 10:
                    d = r.defined(n); [r.u32() for x in d if x]
                else: raise UnpackError(f'7z: PackInfo 里不认识的 {t2}')
        elif t == 7:   # UnPackInfo
            if r.byte() != 11: raise UnpackError('7z: 没有 Folder')
            nf = r.num()
            if r.byte() != 0: raise UnpackError('7z: 外部 Folder 不支持')
            for _ in range(nf):
                fo = Folder(); nc = r.num(); tin = tout = 0
                for _ in range(nc):
                    flag = r.byte(); mid = r.bytes(flag & 0x0F)
                    nin = nout = 1
                    if flag & 0x10: nin = r.num(); nout = r.num()
                    props = r.bytes(r.num()) if flag & 0x20 else b''
                    if flag & 0x80: raise UnpackError('7z: 备用编码不支持')
                    fo.coders.append({'id': bytes(mid), 'nin': nin, 'nout': nout, 'props': bytes(props)}); tin += nin; tout += nout
                fo.bind = [(r.num(), r.num()) for _ in range(tout - 1)]
                npk = tin - len(fo.bind)
                if npk == 1:
                    bound = {i for i, _ in fo.bind}
                    fo.packed = [next(i for i in range(tin) if i not in bound)]
                else: fo.packed = [r.num() for _ in range(npk)]
                folders.append(fo)
            if r.byte() != 12: raise UnpackError('7z: 没有解压大小')
            for fo in folders: fo.unpack_sizes = [r.num() for _ in range(sum(c['nout'] for c in fo.coders))]
            while True:
                t2 = r.byte()
                if t2 == 0: break
                if t2 == 10:
                    d = r.defined(len(folders))
                    for fo, x in zip(folders, d):
                        if x: fo.crc = r.u32()
                else: raise UnpackError(f'7z: UnPackInfo 里不认识的 {t2}')
        elif t == 8:   # SubStreamsInfo
            nums = [1] * len(folders); sizes = []; crcs = []
            t2 = r.byte()
            if t2 == 13: nums = [r.num() for _ in folders]; t2 = r.byte()
            if t2 == 9:
                for fo, k in zip(folders, nums):
                    if not k: continue
                    s = 0
                    for _ in range(k - 1): x = r.num(); sizes.append(x); s += x
                    sizes.append(fo.out_size() - s)
                t2 = r.byte()
            else:
                for fo, k in zip(folders, nums):
                    if k == 1: sizes.append(fo.out_size())
                    elif k: raise UnpackError('7z: 子流大小缺失')
            nd = sum(k for fo, k in zip(folders, nums) if not (k == 1 and fo.crc is not None))
            if t2 == 10:
                d = r.defined(nd); dc = [r.u32() if x else None for x in d]
                it = iter(dc)
                for fo, k in zip(folders, nums):
                    if k == 1 and fo.crc is not None: crcs.append(fo.crc)
                    else: crcs += [next(it) for _ in range(k)]
                t2 = r.byte()
            while t2 != 0: raise UnpackError(f'7z: SubStreamsInfo 里不认识的 {t2}')
            sub = (nums, sizes, crcs)
        else: raise UnpackError(f'7z: StreamsInfo 里不认识的 {t}')
    if sub is None and folders:
        sub = ([1] * len(folders), [fo.out_size() for fo in folders], [fo.crc for fo in folders])
    return pack_pos, pack_sizes, folders, sub


def _files_info(r, nstreams):
    n = r.num(); empty = [False] * n; empty_file = None; names = [''] * n; attrs = [None] * n
    while True:
        t = r.byte()
        if t == 0: break
        size = r.num(); end = r.p + size
        if t == 14: empty = r.bits(n)
        elif t == 15: empty_file = r.bits(sum(empty))
        elif t == 17:
            if r.byte(): raise UnpackError('7z: 外部文件名不支持')
            raw = r.b[r.p:end]; parts = bytes(raw).decode('utf-16-le').split('\0')
            names = parts[:n]
        elif t == 21:
            d = r.defined(n)
            if r.byte(): raise UnpackError('7z: 外部属性不支持')
            attrs = [r.u32() if x else None for x in d]
        r.p = end
    ef = iter(empty_file or [False] * sum(empty))
    out = []
    for i in range(n):
        is_dir = False
        if empty[i]:
            is_file = next(ef)
            is_dir = not is_file
            if attrs[i] is not None and attrs[i] & 0x10: is_dir = True
        out.append({'name': names[i], 'empty': empty[i], 'dir': is_dir})
    return out


class SevenZip:
    def __init__(self, f, base, passwords=()):
        self.f, self.base, self.passwords, self.pw = f, base, list(passwords), None
        sh = f.read_at(base, 32)
        off, size, crc = struct.unpack_from('<QQI', sh, 12)
        hdr = f.read_at(base + 32 + off, size)
        if zlib.crc32(hdr) != crc: raise UnpackError('7z: 文件列表校验不对（压缩包坏了，或者没下完整）')
        self._parse(hdr)

    def _parse(self, hdr):
        r = _R(hdr); t = r.byte()
        if t == 23:   # EncodedHeader：文件列表本身是压缩 / 加密过的（加密时一个个试密码，解出来能读通才算对）
            pp, ps, fos, _ = _streams_info(r)
            fo = fos[0]; enc = self._encrypted(fo); last = None
            for pw in (self.passwords if enc else [None]):
                try:
                    out = b''.join(self._decode(fo, self.base + 32 + pp, ps[0], pw, fo.out_size()))
                    if fo.crc is not None and zlib.crc32(out) != fo.crc: raise UnpackError('密码不对')
                    if out[:1] not in (b'\x01', b'\x17'): raise UnpackError('密码不对')
                    self._parse(out)
                    if pw is not None: self.pw = pw
                    return
                except NeedPassword: raise
                except Exception as e: last = e
            if enc: raise NeedPassword('压缩包有密码，试过的密码都不对')
            raise UnpackError(f'7z: 文件列表解不开：{last}')
        if t != 1: raise UnpackError('7z: 文件列表格式不对')
        self.pack_pos, self.pack_sizes, self.folders, self.sub = 0, [], [], ([], [], [])
        while True:
            t = r.byte()
            if t == 0: break
            if t == 2:
                while r.byte(): r.bytes(r.num())
            elif t == 3: _streams_info(r)
            elif t == 4: self.pack_pos, self.pack_sizes, self.folders, self.sub = _streams_info(r)
            elif t == 5: self.files = _files_info(r, 0)
            else: raise UnpackError(f'7z: 文件列表里不认识的 {t}')
        if not hasattr(self, 'files'): self.files = []

    @staticmethod
    def _encrypted(fo): return any(c['id'] == b'\x06\xf1\x07\x01' for c in fo.coders)

    def encrypted(self): return any(self._encrypted(fo) for fo in self.folders)

    def _packed(self, start, size):
        p, end = start, start + size
        while p < end:
            n = min(CHUNK, end - p); b = self.f.read_at(p, n)
            if len(b) != n: raise UnpackError('压缩包没读完整')
            yield b; p += n

    def _decode(self, fo, start, size, pw, need):
        """一个 Folder 解出来的数据（一块块）。编码链：从放压缩数据的那个编码器开始，顺着 bind 一直到最后输出"""
        if len(fo.packed) != 1: raise UnpackError('7z: 这个压缩方式（BCJ2 等多输入）还不支持')
        # 输入流编号 → 编码器；输出流编号 → 编码器
        ins, outs = [], []
        for i, c in enumerate(fo.coders): ins += [i] * c['nin']; outs += [i] * c['nout']
        out_of = {}; k = 0
        for i, c in enumerate(fo.coders):
            out_of[i] = k; k += c['nout']
        bind_in = {o: i for i, o in fo.bind}   # 输出流 → 接到哪个输入流
        chain = []; ci = ins[fo.packed[0]]
        while True:
            c = fo.coders[ci]
            if c['nin'] != 1 or c['nout'] != 1: raise UnpackError('7z: 多输入 / 多输出的编码不支持')
            chain.append((c, fo.unpack_sizes[out_of[ci]]))
            o = out_of[ci]
            if o not in bind_in: break
            ci = ins[bind_in[o]]
        g = self._packed(start, size)
        i = 0
        while i < len(chain):
            c, osz = chain[i]; cid = c['id']
            if cid == b'\x00': pass
            elif cid == b'\x06\xf1\x07\x01':
                if pw is None: raise NeedPassword('压缩包有密码')
                g = _aes_stage(g, c['props'], pw, osz)
            elif cid in (b'\x03\x01\x01', b'\x21'):
                filt = [_lzma_filter(cid, c['props'])]
                if i + 1 < len(chain) and chain[i + 1][0]['id'] == b'\x03\x03\x01\x03':   # LZMA 后面跟着 BCJ：合在一个 lzma 解码器里
                    filt = [{'id': __import__('lzma').FILTER_X86}] + filt; i += 1; osz = chain[i][1]
                g = _lzma_stage(g, filt, osz)
            elif cid == b'\x03\x03\x01\x03': raise UnpackError('7z: 单独的 BCJ 不支持')
            elif cid == b'\x04\x01\x08': g = _zlib_stage(g, osz)
            else: raise UnpackError(f'7z: 不支持的压缩方式 {cid.hex()}')
            i += 1
        n = 0
        for b in g:
            if n + len(b) > need: b = b[:need - n]
            n += len(b)
            if b: yield b
            if n >= need: return
        if n < need: raise UnpackError('7z: 解出来的数据不够（压缩包坏了，或者密码不对）')

    def entries(self):
        """[(名字, 大小, crc, 是目录)]，按压缩包里的顺序；空文件大小 0"""
        nums, sizes, crcs = self.sub
        it = iter(zip(sizes, crcs + [None] * (len(sizes) - len(crcs))))
        out = []
        for f in self.files:
            if f['empty']: out.append((f['name'], 0, None, f['dir']))
            else: s, c = next(it); out.append((f['name'], s, c, False))
        return out

    def extract(self, dest, on_bytes=None):
        nums, sizes, crcs = self.sub
        files = [f for f in self.files if not f['empty']]
        pos = self.base + 32 + self.pack_pos
        pack_off = []
        for s in self.pack_sizes: pack_off.append(pos); pos += s
        written, fi, si = [], 0, 0
        for f in self.files:
            if f['empty']:
                p = _safe_join(dest, f['name'])
                if f['dir']: os.makedirs(p, exist_ok=True)
                else: os.makedirs(os.path.dirname(p), exist_ok=True); open(p, 'wb').close(); written.append(p)
        pk = 0
        for fo, k in zip(self.folders, nums):
            start, size = pack_off[pk], self.pack_sizes[pk]; pk += len(fo.packed)
            if not k: continue
            g = self._decode(fo, start, size, self.pw, fo.out_size())
            buf = b''
            for _ in range(k):
                f = files[fi]; want = sizes[si]; crc_want = crcs[si] if si < len(crcs) else None; fi += 1; si += 1
                p = _safe_join(dest, f['name']); os.makedirs(os.path.dirname(p), exist_ok=True)
                crc = 0; left = want
                with open(p + '.unpacking', 'wb') as o:
                    while left:
                        if not buf:
                            try: buf = next(g)
                            except StopIteration: raise UnpackError(f'{f["name"]}：数据不够')
                        b, buf = buf[:left], buf[left:]
                        o.write(b); crc = zlib.crc32(b, crc); left -= len(b)
                        if on_bytes: on_bytes(len(b))
                if crc_want is not None and crc != crc_want: raise UnpackError(f'{f["name"]}：校验不对（压缩包坏了，或者密码不对）')
                os.replace(p + '.unpacking', p); written.append(p)
        return written


def _safe_join(dest, name):
    parts = [x for x in name.replace('\\', '/').split('/') if x not in ('', '.', '..')]
    return os.path.join(dest, *parts) if parts else os.path.join(dest, '未命名')


def _lzma_filter(cid, props):
    import lzma
    if cid == b'\x21':
        return {'id': lzma.FILTER_LZMA2, 'dict_size': _lzma2_dict(props[0])}
    d = props[0]; lc = d % 9; d //= 9; lp = d % 5; pb = d // 5
    return {'id': lzma.FILTER_LZMA1, 'lc': lc, 'lp': lp, 'pb': pb, 'dict_size': struct.unpack_from('<I', props, 1)[0]}


def _lzma2_dict(p):
    if p >= 40: return 0xFFFFFFFF
    return (2 | (p & 1)) << (p // 2 + 11)


def _lzma_stage(g, filters, osz):
    import lzma
    d = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=filters); n = 0
    for b in g:
        while b or (not d.needs_input and not d.eof):
            out = d.decompress(b, max_length=CHUNK); b = b''
            if out: n += len(out); yield out
            if d.eof or n >= osz: return
            if d.needs_input: break
    while n < osz and not d.eof:
        out = d.decompress(b'', max_length=CHUNK)
        if not out: break
        n += len(out); yield out


def _zlib_stage(g, osz):
    d = zlib.decompressobj(-15)
    for b in g:
        out = d.decompress(b)
        if out: yield out
        if d.eof: return
    out = d.flush()
    if out: yield out


def _aes_stage(g, props, pw, osz):
    key, iv = _aes_key(props, pw)
    a = _AES(key, iv); rest = b''; n = 0
    try:
        for b in g:
            b = rest + b; k = len(b) & ~15; rest = b[k:]
            if k:
                out = a.update(b[:k])
                if n + len(out) > osz: out = out[:osz - n]
                n += len(out)
                if out: yield out
    finally: a.close()


# ---------------------------------------------------------------- 入口
def passwords_for(*folders):
    pws = []
    for d in folders:
        for n in ('解压密码.txt', '密码.txt'):
            try:
                with open(os.path.join(d, n), encoding='utf-8-sig', errors='replace') as f:
                    for line in f:
                        line = line.strip()
                        if '=' in line or '＝' in line: line = line.replace('＝', '=').split('=', 1)[1].strip()
                        if line and line not in pws: pws.append(line)
            except OSError: pass
    for p in PASSWORDS:
        if p not in pws: pws.append(p)
    return pws


GAME_EXTS = ('.nsp', '.nsz', '.xci', '.xcz', '.nup')
import re as _re
_ASCII = _re.compile(rb'[\x21-\x7e]{3,64}')
_U16 = _re.compile(rb'(?:[\x21-\x7e]\x00|[\x00-\xff][\x4e-\x9f]){3,64}')
_KEY = _re.compile(r'pass|pwd|密码|解压|-p', _re.I)
_JUNK = _re.compile(r'\.(dll|exe|sys|pdb|ocx)$|^(Get|Set|Create|Reg|Load|Free|Virtual|Close|Open|Write|Read|Find|Is|Lstr|Wide|Multi|Local|Global|Heap|Init|Delete|Enter|Leave|Interlocked|Query|Sleep|Exit|Terminate|Unhandled|Rtl|Nt|Zw|Co|Ole|Sys|Shell|Message|Dialog|Window|Send|Post|Dispatch|Translate|Def|Begin|End|Draw|Fill|Select|Bitmap|Font|Text|Show|Update|Invalidate|Copy|Move|Search|Compare|Flush|Lock|Unlock|Wait|Tls|Fls|Encode|Decode|Raise)[A-Z]|^[A-Z_]+$|^[\W\d_]+$|^(\.text|\.data|\.rdata|\.rsrc|\.reloc|\.pdata|\.idata)')


def stub_passwords(f, end):
    """自解压包把密码放在前面那段 Windows 程序里：取出里面的字符串当候选密码。
    先 7z 自解压的配置（-p密码），再 password / 密码 字样旁边的，再按离压缩包远近排的其余字符串"""
    end = max(0, min(end, 48 << 20))
    stub = f.read_at(0, end) if end else b''
    strs = []   # (位置, 文本)
    for m in _ASCII.finditer(stub): strs.append((m.start(), m.group().decode('ascii')))
    for m in _U16.finditer(stub):
        try: t = m.group().decode('utf-16-le')
        except UnicodeDecodeError: continue
        if t.isprintable(): strs.append((m.start(), t))
    first, near, rest, seen = [], [], [], set()
    def add(lst, t):
        t = t.strip().strip('"').strip("'")
        if 1 <= len(t) <= 64 and t not in seen: seen.add(t); lst.append(t)
    for pos, t in strs:   # 7z SFX 配置 / 命令行里的 -p密码、password=…
        for m in _re.finditer(r'(?:^|[\s"])-p([^\s"]+)', t): add(first, m.group(1))
        for m in _re.finditer(r'(?:password|pwd|密码)\s*[=:：]\s*"?([^\s"]+)', t, _re.I): add(first, m.group(1))
    keys = [pos for pos, t in strs if _KEY.search(t)]
    for pos, t in strs:
        if any(abs(pos - k) <= 512 for k in keys) and not _JUNK.search(t): add(near, t)
    for pos, t in sorted(strs, key=lambda x: -x[0]):
        if not _JUNK.search(t) and ' ' not in t.strip(): add(rest, t)
    return (first + near + rest)[:4000]   # 封顶：最坏情况也别试太久


def unpack(f, size, dest, passwords, bar=None, unrar=None, volumes=None):
    """f: 有 read_at(偏移, 长度) 的对象（网盘文件）。解到 dest，返回解出来的文件；游戏文件在子文件夹里的挪到 dest 最上层。
    unrar：unrar.dylib 的路径（App 的 Frameworks 里），解 RAR 要用；volumes：分卷 RAR 的其余各卷（rar.Volumes）"""
    kind, base = find_archive(f, size)
    if kind in ('7z', 'zip', 'RAR'):
        cands = stub_passwords(f, _zip_start(f) if kind == 'zip' else base)
        passwords = _Tries(list(passwords) + [p for p in cands if p not in passwords])
    if kind == '7z':
        z = SevenZip(f, base, passwords)
        if z.encrypted() and z.pw is None:   # 文件列表没加密、内容加密：拿第一个 Folder 的开头试密码
            z.pw = _try_content(z, passwords)
        ents = z.entries()
        total = sum(s for _, s, _, d in ents if not d)
        say(f'自解压包里是 7z 压缩包：{len([e for e in ents if not e[3]])} 个文件，解开后 {total / 2**30:.2f} GB' + (f'（有密码，找到了：{z.pw}）' if z.pw else ''))
        for n, s, _, d in ents:
            if not d and s >= 64 << 20: say(f'  {n}  {s / 2**30:.2f} GB')
        _space(dest, total)
        done = [0]
        def on_bytes(k):
            done[0] += k
            if bar: bar.show(done[0], total)
        out = z.extract(dest, on_bytes)
        if bar: bar.show(total, total, True)
    elif kind == 'zip':
        out = _unzip(f, size, dest, passwords, bar)
    elif kind == 'RAR' and unrar and os.path.isfile(unrar):
        from nxios import rar
        try: out = rar.extract(unrar, f, size, dest, passwords, bar, say, _space, _safe_join, volumes)
        except rar.NeedPassword as e: raise NeedPassword(str(e))
        except rar.MissingVolume as e: raise UnpackError(str(e))
        except rar.RarError as e: raise UnpackError(f'RAR 压缩包解不开：{e}')
    else:
        raise UnpackError(f'自解压包里是 {kind}，转换器解不开：请在电脑上解开（7-Zip / WinRAR），把游戏文件传回网盘')
    # 游戏文件在子文件夹里：挪到最上层（转换程序只看游戏文件夹这一层）
    moved = []
    for p in out:
        if os.path.dirname(p) != os.path.normpath(dest) and p.lower().endswith(GAME_EXTS):
            q = os.path.join(dest, os.path.basename(p))
            if not os.path.exists(q): os.replace(p, q); moved.append(q); continue
        moved.append(p)
    return moved


class _Tries(list):   # 一个个试密码时报进度（试很多个时要几分钟）
    def __iter__(self):
        t0 = time.time(); last = 0
        for i, p in enumerate(list.__iter__(self)):
            now = time.time()
            if i and now - last > 3:
                last = now
                print('{"ev": "step", "step": "找解压密码：试了 %d / %d 个"}' % (i, len(self)), flush=True)
            yield p


def _zip_start(f):
    head = f.read_at(0, 48 << 20); i = head.find(b'PK\x03\x04')
    return i if i > 0 else 0


def _try_content(z, passwords):
    """文件列表没加密、内容加密：用第一个 Folder 开头 1 MB 试密码。开头里完整的文件对校验，游戏文件看文件头（只加密不压缩时，密码不对也不会报错）"""
    pos = z.base + 32 + z.pack_pos
    fo = z.folders[0]; want = min(fo.out_size(), 1 << 20)
    nums, sizes, crcs = z.sub
    names = [f['name'].lower() for f in z.files if not f['empty']]
    k = nums[0] if nums else 0
    for pw in passwords:
        try:
            got = b''.join(z._decode(fo, pos, z.pack_sizes[0], pw, want))
            if len(got) != want: continue
            ok, off = True, 0
            for i in range(k):
                sz = sizes[i]; c = crcs[i] if i < len(crcs) else None
                if off >= len(got): break
                if sz and not _magic_ok(names[i] if i < len(names) else '', got[off:off + 0x104]): ok = False; break
                if off + sz <= len(got) and c is not None and zlib.crc32(got[off:off + sz]) != c: ok = False; break
                off += sz
            if ok: return pw
        except Exception: continue
    raise NeedPassword('压缩包有密码，试过的密码都不对')


def _magic_ok(name, b):
    if name.endswith(('.nsp', '.nsz')): return b[:4] == b'PFS0'
    if name.endswith(('.xci', '.xcz')): return len(b) < 0x104 or b[0x100:0x104] == b'HEAD'
    if name.endswith('.nup'): return b[:3] == b'NUP'
    return True


def _space(dest, total):
    st = os.statvfs(dest); free = st.f_bavail * st.f_frsize
    if free < total + (1 << 30):
        raise UnpackError(f'iPad 空间不够：解开要 {total / 2**30:.2f} GB，只剩 {free / 2**30:.2f} GB（还要留地方转换）')


class _ZipFile:   # zipfile 要的文件接口（seek / tell / read），底下是 read_at
    def __init__(self, f, size): self.f, self.size, self.pos = f, size, 0
    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos
    def tell(self): return self.pos
    def seekable(self): return True
    def read(self, n=-1):
        if n is None or n < 0: n = self.size - self.pos
        b = self.f.read_at(self.pos, max(0, min(n, self.size - self.pos))); self.pos += len(b); return b


def _unzip(f, size, dest, passwords, bar):
    import zipfile
    z = zipfile.ZipFile(_ZipFile(f, size))
    infos = [i for i in z.infolist() if not i.is_dir()]
    total = sum(i.file_size for i in infos)
    say(f'自解压包里是 ZIP 压缩包：{len(infos)} 个文件，解开后 {total / 2**30:.2f} GB')
    _space(dest, total)
    pw = None
    if any(i.flag_bits & 1 for i in infos):
        for p in passwords:
            try:
                with z.open(infos[0], pwd=p.encode()) as s: s.read(1 << 16)
                pw = p.encode(); break
            except (RuntimeError, zipfile.BadZipFile, NotImplementedError): continue
        else: raise NeedPassword('压缩包有密码，试过的密码都不对')
    out, done = [], 0
    for i in infos:
        p = _safe_join(dest, i.filename); os.makedirs(os.path.dirname(p), exist_ok=True)
        with z.open(i, pwd=pw) as s, open(p + '.unpacking', 'wb') as o:
            while True:
                b = s.read(CHUNK)
                if not b: break
                o.write(b); done += len(b)
                if bar: bar.show(done, total)
        os.replace(p + '.unpacking', p); out.append(p)
    return out
