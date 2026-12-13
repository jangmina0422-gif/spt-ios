# This repository's changes to the engine (upstream/nxnative), applied by tools/sync_upstream.py after each copy. Each edit must match exactly once, or the sync stops,
# so an engine update that moves the code is noticed instead of silently losing a change.
#   On-device MSL: an IPA converted on an iPhone carries MSL source where a .metallib would be (no Apple Metal compiler on the phone, see pyios/nxios/tools.py);
#   the host compiles it when it loads the library (tools/local/mtl_srclib.m, added as dm/gfx/nvn/mtl_srclib.*).
# Usage: python tools/local_patches.py <upstream/nxnative>
import os, shutil, sys
DST = sys.argv[1]
HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'local')

def edit(rel, old, new, count=1):
    p = os.path.join(DST, rel)
    with open(p, encoding='utf-8') as f: s = f.read()
    n = s.count(old)
    if n != count: sys.exit(f'local_patches: {rel}: expected {count} match(es), found {n}: {old[:80]!r}')
    with open(p, 'w', encoding='utf-8') as f: f.write(s.replace(old, new))

for f in ('mtl_srclib.h', 'mtl_srclib.m'): shutil.copy2(os.path.join(HERE, f), os.path.join(DST, 'dm/gfx/nvn', f))
edit('dm/gfx/nvn/nvn_mtl.m', '#include "host_msl.h"', '#include "host_msl.h"\n#include "mtl_srclib.h"   // spt-ios: MSL source libraries from an IPA converted on an iPhone')
edit('dm/gfx/nvn/nvn_mtl.m', 'id<MTLLibrary> lib = lib_tag_bytes([g_dev newLibraryWithData:d error:err], bytes, sz);',
     'id<MTLLibrary> lib = lib_tag_bytes(dm_mtl_library_data(g_dev, d, err), bytes, sz);   // spt-ios: a metallib or MSL source')
edit('dm/gfx/nvn/nvn_mtl.m', '''        return nil;
    }
    id<MTLLibrary> lib = [g_dev newLibraryWithData:d error:err];''', '''        return nil;
    }
    id<MTLLibrary> lib = dm_mtl_library_data(g_dev, d, err);   // spt-ios: a metallib or MSL source''')
# spt-ios: the converter's default for which touch controls show (DM_TOUCH_HIDE in the game's dm/env.txt: lstick,dpad,rstick,l3r3);
# the player's own choice in the in-game menu (NSUserDefaults DmPadShow) still wins, and Reset goes back to the converter's default
edit('dm/ios/Sources/DmGamepad.m', '''- (void)loadCustomPrefs {
    if (_ignoreSaved) return;''', '''static void dm_touch_hide_env(BOOL *h) {   // spt-ios: DM_TOUCH_HIDE=dpad,rstick,... (the converter's default for the touch controls)
    const char *v = getenv("DM_TOUCH_HIDE");
    if (!v || !*v) return;
    static const char *const names[P_N] = {"lstick", "dpad", "rstick", "l3r3"};
    for (int c = 0; c < P_N; c++) {
        size_t n = strlen(names[c]);
        for (const char *p = v; (p = strstr(p, names[c])); p += n)
            if ((p == v || p[-1] == ',' || p[-1] == ' ') && (p[n] == 0 || p[n] == ',' || p[n] == ' ')) { h[c] = YES; break; }
    }
}
- (void)loadCustomPrefs {
    dm_touch_hide_env(_hidden);
    if (_ignoreSaved) return;''')
edit('dm/ios/Sources/DmGamepad.m', '''    if (any) [d setObject:a forKey:k_show_key]; else [d removeObjectForKey:k_show_key];''',
     '''    if (any || getenv("DM_TOUCH_HIDE")) [d setObject:a forKey:k_show_key]; else [d removeObjectForKey:k_show_key];   // spt-ios: with a converter default, "all shown" is a choice to keep''')
edit('dm/ios/Sources/DmGamepad.m', '''    _swapFace = NO;
    memset(_hidden, 0, sizeof _hidden);''', '''    _swapFace = NO;
    memset(_hidden, 0, sizeof _hidden);
    dm_touch_hide_env(_hidden);   // spt-ios: Reset goes back to the converter's default''')
# spt-ios: RGB9E5Float colour attachments take only an all-or-nothing write mask
edit('dm/gfx/nvn/nvn_mtl.m', '''static id<MTLRenderPipelineState> dev_rps(MTLRenderPipelineDescriptor *d, NSError **out) {
    if (!d.vertexFunction) return missing_pipeline_function(@"vertex", out);''', '''// spt-ios: an RGB9E5Float colour attachment takes only an all-or-nothing write mask: Metal asserts on any other ("the pixelformat MTLPixelFormatRGB9E5Float for this render target
// requires MTLColorWriteMaskAll or MTLColorWriteMaskNone", an A14's pipeline prewarm of 04008E001F098000 with a red-only mask, the R32_UI view's mask on the base format).
// The format has no alpha: a mask with any colour channel becomes All, one without becomes None. Every classic compile goes through here (dev_rps, dev_mps), and pso_desc's own masks too
static MTLColorWriteMask wmask_fit(MTLPixelFormat pf, MTLColorWriteMask m) {
    if (pf != MTLPixelFormatRGB9E5Float || m == MTLColorWriteMaskAll || m == MTLColorWriteMaskNone || m == MTLColorWriteMaskUnspecialized) return m;
    return (m & (MTLColorWriteMaskRed | MTLColorWriteMaskGreen | MTLColorWriteMaskBlue)) ? MTLColorWriteMaskAll : MTLColorWriteMaskNone;
}
static void wmask_fit_all(MTLRenderPipelineColorAttachmentDescriptorArray *a) {
    for (NSUInteger i = 0; i < 8; i++) { MTLRenderPipelineColorAttachmentDescriptor *c = a[i]; MTLColorWriteMask m = wmask_fit(c.pixelFormat, c.writeMask); if (m != c.writeMask) c.writeMask = m; }
}
static id<MTLRenderPipelineState> dev_rps(MTLRenderPipelineDescriptor *d, NSError **out) {
    if (!d.vertexFunction) return missing_pipeline_function(@"vertex", out);
    wmask_fit_all(d.colorAttachments);''')
edit('dm/gfx/nvn/nvn_mtl.m', '''    if (!d.fragmentFunction) return missing_pipeline_function(@"mesh fragment", out);
    plain_compile_begin();''', '''    if (!d.fragmentFunction) return missing_pipeline_function(@"mesh fragment", out);
    wmask_fit_all(d.colorAttachments);   // spt-ios
    plain_compile_begin();''')
edit('dm/gfx/nvn/nvn_mtl.m', '''        c.writeMask = (m & 1 ? MTLColorWriteMaskRed : 0) | (m & 2 ? MTLColorWriteMaskGreen : 0) | (m & 4 ? MTLColorWriteMaskBlue : 0) | (m & 8 ? MTLColorWriteMaskAlpha : 0);
        // Integer targets''', '''        c.writeMask = (m & 1 ? MTLColorWriteMaskRed : 0) | (m & 2 ? MTLColorWriteMaskGreen : 0) | (m & 4 ? MTLColorWriteMaskBlue : 0) | (m & 8 ? MTLColorWriteMaskAlpha : 0);
        c.writeMask = wmask_fit(c.pixelFormat, c.writeMask);   // spt-ios: RGB9E5 takes All or None (wmask_fit); the Metal 4 descriptors copy this
        // Integer targets''')
# spt-ios: Unity games whose stripped serialized files have a Shader type hash no bundle lends a tree to and KNOWN_TREES does not list (Crayon Shin-chan The Storm Called!
# Flaming Kasukabe Runner!): the split's second pass reads them with the type tree of the Unity version in the file (tools/local/unity_trees.json, written by
# tools/gen_unity_trees.py from UnityPy's type tree package; each of the 14 layouts in KNOWN_TREES is the same node for node), each object read to its exact end.
# Only unityfs.py changes: shader_split.py is one of the shader chain version's files (dmsh_chain.py FILES), and a new chain version no longer matches the host kit
for f in ('unity_trees.json', 'unity_trees.LICENSE'): shutil.copy2(os.path.join(HERE, f), os.path.join(DST, 'dm/gfx/tools', f))
edit('dm/gfx/tools/unityfs.py', '''import lzma, os, struct, sys
''',
     '''import json, lzma, os, re, struct, sys
''')
edit('dm/gfx/tools/unityfs.py', '''    def __init__(s, d, le): s.d, s.p, s.e = d, 0, '<' if le else '>'
''',
     '''    def __init__(s, d, le): s.d, s.p, s.e, s.strict = d, 0, '<' if le else '>', False   # strict: a length past the object's end is an error (version_tree layouts)
''')
edit('dm/gfx/tools/unityfs.py', '''        ln = r.u('i'); v = r.d[r.p:r.p + ln]; r.p += ln
''',
     r'''        ln = r.u('i')
        if r.strict and not 0 <= ln <= len(r.d) - r.p: raise NoTree(f'a string of {ln} bytes past the object\'s end')
        v = r.d[r.p:r.p + ln]; r.p += ln
''')
edit('dm/gfx/tools/unityfs.py', '''        arr = n.kids[0]; cnt = r.u('i'); el = arr.kids[1]
        if el.type in ('UInt8', 'char', 'SInt8') and not el.kids: v = r.d[r.p:r.p + cnt]; r.p += cnt
''',
     r'''        arr = n.kids[0]; cnt = r.u('i'); el = arr.kids[1]
        if r.strict and not 0 <= cnt <= len(r.d) - r.p: raise NoTree(f'an array of {cnt} elements past the object\'s end')
        if el.type in ('UInt8', 'char', 'SInt8') and not el.kids: v = r.d[r.p:r.p + cnt]; r.p += cnt
''')
edit('dm/gfx/tools/unityfs.py', '''
_KNOWN = {}
''',
     r'''
# spt-ios: the release type trees of Shader and ComputeShader for every Unity version from 3.4 to 6000.7 (unity_trees.json, written by the spt-ios repository's
# tools/gen_unity_trees.py from UnityPy's lzma.tpk, MIT). In the split's second pass a stripped file whose type hash neither a bundle nor KNOWN_TREES has takes the tree
# of the Unity version written in the file; every object must then read to its exact end, or the file is left to the old red line (Crayon Shin-chan
# The Storm Called! Flaming Kasukabe Runner!: only the built-in shaders in Data/Resources, no bundle, a hash KNOWN_TREES did not have).
# shader_split.py is left as it is: it is one of the files the shader chain version is made of (dmsh_chain.py FILES), which the iPhone's prebuilt host kit is compiled
# with, so a change there stops every build ("宿主工具包和 dm 源码不是同一版本: gfx/nvn/dmsh_chain.h"). The second pass is told by its trees instead: only there does
# trees hold every KNOWN_TREES hash (shader_split.py gives them all before it scans the deferred files again), which no single game's files do
_VT, _VNODES, _VROOTS, _VSAID = None, {}, set(), set()
def _version_key(ver):
    m = re.match(r'(\d+)\.(\d+)\.(\d+)([abcfpx])(\d+)', ver or '')
    return m and (int(m[1]), int(m[2]), int(m[3]), 'abcfpx'.index(m[4]), int(m[5]))

def version_tree(cid, ver):
    """→ (the Unity version its layout starts at, root Node) of class cid's release type tree for the Unity version string ver ("2021.3.21f1"), or None"""
    global _VT
    k = _version_key(ver)
    if not k: return None
    if _VT is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'unity_trees.json'), encoding='utf-8') as f: _VT = json.load(f)
        except OSError: _VT = {'classes': {}}
    best = None
    for v, root in _VT['classes'].get(str(cid), []):
        if tuple(v) <= k: best = (v, root)
        else: break
    if best is None or best[1] is None: return None
    v, root = best
    strings, nodes = _VT['strings'], _VT['nodes']
    def build(i):
        if i not in _VNODES:
            t, n, flags, kids = nodes[i]
            nd = Node(strings[t], strings[n], -1, flags); nd.kids = [build(c) for c in kids]
            _VNODES[i] = nd
        return _VNODES[i]
    node = build(root); _VROOTS.add(id(node))
    return f'{v[0]}.{v[1]}.{v[2]}{"abcfpx"[v[3]]}{v[4]}', node

_KNOWN = {}
''')
edit('dm/gfx/tools/unityfs.py', '''def serialized_objects(d, common, want=None, trees=None):
''',
     '''def serialized_objects(d, common, want=None, trees=None, by_version=None):
''')
edit('dm/gfx/tools/unityfs.py', '''    trees = {(class ID, type hash): type tree}: files with type trees record theirs, files without (the game's own data.unity3d and so on) borrow one of the same class and hash -- the same hash means the same layout"""
    le, doff, tlist, objs = _tables(d, common, want, trees)
''',
     '''    trees = {(class ID, type hash): type tree}: files with type trees record theirs, files without (the game's own data.unity3d and so on) borrow one of the same class and hash -- the same hash means the same layout.
    by_version (spt-ios): a class of a file without type trees that trees has no tree for takes the one of the file's Unity version (version_tree), each object read to its exact end;
    None: in the split's second pass (trees holds every KNOWN_TREES hash)"""
    if by_version is None: by_version = trees is not None and all(k in trees for k in KNOWN_TREES)
    le, doff, tlist, objs, ver = _tables(d, common, want, trees, by_version)
''')
edit('dm/gfx/tools/unityfs.py', '''        if root is None: raise NoTree(f'class {cid} (type hash {h.hex()}) has no type tree available')
''',
     '''        if root is None: raise NoTree(f'class {cid} (type hash {h.hex()}, Unity {ver}) has no type tree available')
''')
edit('dm/gfx/tools/unityfs.py', '''        yield cid, pid, _read(o, root)
''',
     '''        if id(root) not in _VROOTS:
            yield cid, pid, _read(o, root)
            continue
        o.strict = True
        try: v = _read(o, root)
        except (struct.error, IndexError, ValueError, MemoryError) as e: v, why = None, f'{type(e).__name__}: {e}'
        else: why = None if o.p == len(o.d) else f'read {o.p:,} of its {len(o.d):,} bytes'
        if why: raise NoTree(f'class {cid} (type hash {h.hex()}): the type tree of Unity {ver} (unity_trees.json) does not fit object {pid}: {why}')
        yield cid, pid, v
''')
edit('dm/gfx/tools/unityfs.py', '''    le, doff, tlist, objs = _tables(d, common, {CLASS_TEXT_ASSET}, None)
''',
     '''    le, doff, tlist, objs, _ = _tables(d, common, {CLASS_TEXT_ASSET}, None)
''')
edit('dm/gfx/tools/unityfs.py', '''def _tables(d, common, want, trees):
    """serialized file → (little-endian, data offset, [(class ID, type hash, type tree or None)], [(path ID, start, size, type index)]): its type table and object table"""
''',
     '''def _tables(d, common, want, trees, by_version=False):
    """serialized file → (little-endian, data offset, [(class ID, type hash, type tree or None)], [(path ID, start, size, type index)], Unity version): its type table and object table"""
''')
edit('dm/gfx/tools/unityfs.py', '''    _, r.p = _cstr(d, r.p); r.u('i'); tt = r.u('?')
''',
     '''    uver, r.p = _cstr(d, r.p); r.u('i'); tt = r.u('?')
''')
edit('dm/gfx/tools/unityfs.py', '''        elif trees is not None: root = trees.get((cid, h))
''',
     '''        elif trees is not None:
            root = trees.get((cid, h))
            if root is None and by_version and (want is None or cid in want) and (vt := version_tree(cid, uver)):
                root = vt[1]
                if (cid, h) not in _VSAID:
                    _VSAID.add((cid, h))
                    print(f'unity type tree by version: class {cid} (type hash {h.hex()}) of Unity {uver}: the layout from Unity {vt[0]} (unity_trees.json)', flush=True)
''')
edit('dm/gfx/tools/unityfs.py', '''    return le, doff, tlist, objs
''',
     '''    return le, doff, tlist, objs, uver
''')

# spt-ios: Unity bundles in the shader split without the memory. bundle_files decoded every block of a bundle into one buffer and copied every node out of it,
# about three times the bundle: Data/data.unity3d of Taiko no Tatsujin Rhythm Festival (gigabytes) ended the converter on a 4 GB iPad Air 4 at the end of the split,
# with no error in the log. Now it yields one node at a time, by default only the serialized files the split reads (not the .resS / .resource textures, audio and video,
# whose blocks are not even decoded), a large LZMA block decoded as a stream stopped at the last one, and it reads an mmap of the file as it reads bytes (the iPad
# converter maps a large bundle: pyios/nxios/splitmem.py). shader_split.py is left as it is (one of the shader chain version's files, dmsh_chain.py FILES)
edit('dm/gfx/tools/unityfs.py', '''def _bundle_header(d):
    fmt = struct.unpack_from('>I', d, 8)[0]
''',
     '''def _bundle_header(d):
    d = bytes(d[:1024])   # the header is small; d may be a whole bundle or an mmap of one (no index())
    fmt = struct.unpack_from('>I', d, 8)[0]
''')
edit('dm/gfx/tools/unityfs.py', '''def bundle_files(d):
    """UnityFS bundle → [(path, bytes)]"""
    if d[:8] != UNITYFS: raise ValueError('not UnityFS')
    _, _, csz, usz, flags, p = _bundle_header(d)
    if flags & 0x80: info_raw = d[len(d) - csz:]
    else: info_raw = d[p:p + csz]; p += csz
    info = _decomp(info_raw, usz, flags & 0x3f)
    q = 16; nb = struct.unpack_from('>i', info, q)[0]; q += 4
    blocks = []
    for _ in range(nb):
        u, c, f = struct.unpack_from('>IIH', info, q); q += 10; blocks.append((u, c, f))
    nn = struct.unpack_from('>i', info, q)[0]; q += 4
    nodes = []
    for _ in range(nn):
        off, sz, f = struct.unpack_from('>qqI', info, q); q += 20
        name, q = _cstr(info, q); nodes.append((off, sz, name))
    if flags & 0x200: p = (p + 15) & ~15   # BlockInfoNeedPaddingAtStart
    out = bytearray()
    for u, c, f in blocks:
        out += _decomp(d[p:p + c], u, f & 0x3f); p += c
    return [(name, bytes(out[off:off + sz])) for off, sz, name in nodes]

''',
     '''class _Blocks:
    """The data blocks of a bundle, read by uncompressed range: a block is decompressed only when a range needs it, the last one is kept for the next range,
    and a large LZMA block (one stream for the whole bundle) is decoded as a stream from its start and stopped at the range's end, so the gigabytes of
    texture, audio and video in .resS / .resource nodes after the serialized files are never decoded"""
    BIG = 64 << 20

    def __init__(s, d, p, blocks):
        s.d, s.at, s.starts, s.kept, s.lz = d, [], [], (None, None), None
        u0 = 0
        for u, c, f in blocks:
            s.starts.append(u0); s.at.append((u0, u, p, c, f & 0x3f)); u0 += u; p += c
        s.end = u0

    def _lzma_range(s, i, a, b):   # bytes a..b of LZMA block i, decoded as a stream (restarted when a range goes back)
        u0, u, cp, c, k = s.at[i]
        if s.lz is None or s.lz[0] != i or s.lz[3] > a:
            props = s.d[cp]; dict_size = struct.unpack_from('<I', bytes(s.d[cp + 1:cp + 5]))[0]
            lc, lp, pb = props % 9, (props // 9) % 5, props // 45
            dec = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[{'id': lzma.FILTER_LZMA1, 'dict_size': dict_size, 'lc': lc, 'lp': lp, 'pb': pb}])
            s.lz = [i, dec, cp + 5, 0]   # block, decoder, next compressed byte, uncompressed position
        _, dec, q, pos = s.lz; end = s.at[i][2] + c; out = []
        while pos < b:
            if dec.eof: break
            feed = b''
            if dec.needs_input:
                if q >= end: break
                feed = s.d[q:min(q + (1 << 20), end)]; q += len(feed)
            got = dec.decompress(feed, max_length=min(b - pos, 4 << 20))
            if pos + len(got) > a: out.append(got[max(a - pos, 0):])
            pos += len(got)
        s.lz[2:] = [q, pos]
        r = b''.join(out)
        if len(r) != b - a: raise ValueError('UnityFS: truncated LZMA block')
        return r

    def _piece(s, i, lo, hi):   # bytes lo..hi of block i (a memoryview into a kept block, or bytes)
        u0, u, cp, c, k = s.at[i]
        if k == 0: return s.d[cp + lo:cp + hi]
        if k == 1 and u > s.BIG: return s._lzma_range(i, lo, hi)
        if s.kept[0] != i: s.kept = (i, None); s.kept = (i, _decomp(bytes(s.d[cp:cp + c]), u, k))
        return memoryview(s.kept[1])[lo:hi]

    def read(s, a, n):
        """uncompressed bytes a..a+n → bytes: a range inside one block is copied once; across blocks it is built in one buffer"""
        import bisect
        if a < 0 or n < 0 or a + n > s.end: raise ValueError('UnityFS: a node past the data blocks')
        if n == 0: return b''
        i = bisect.bisect_right(s.starts, a) - 1
        if a + n <= s.starts[i] + s.at[i][1]:
            piece = s._piece(i, a - s.starts[i], a + n - s.starts[i])
            return piece if isinstance(piece, bytes) else bytes(piece)
        out, pos = bytearray(n), a
        while pos < a + n:
            i = bisect.bisect_right(s.starts, pos) - 1
            u0 = s.starts[i]
            piece = s._piece(i, pos - u0, min(s.at[i][1], a + n - u0))
            out[pos - a:pos - a + len(piece)] = piece; pos += len(piece); piece = None
        return bytes(out)

def _serialized_head(h, size):
    """is_serialized on a node's first 48 bytes and its size"""
    if size < 48 or len(h) < 48: return False
    ver = struct.unpack_from('>I', h, 8)[0]
    if not 17 <= ver <= 22 or h[16] not in (0, 1): return False
    if ver >= 22: msz, fsz, doff = struct.unpack_from('>Iqq', h, 20)
    else: msz, fsz, _, doff = struct.unpack_from('>IIII', h, 0)
    return fsz == size and 0 < msz < fsz and doff <= fsz

def bundle_files(d, serialized_only=True):
    """UnityFS bundle → yields (path, bytes) for its file nodes, in node order: with serialized_only (the split reads nothing else), only the serialized files
    (is_serialized); the others (.resS / .resource: textures, audio, video) are neither copied nor decoded. d may be an mmap of the file: only the blocks the nodes need are read.
    A node is built in one buffer and copied out once, so a bundle costs about twice its largest node, not twice the whole bundle (Data/data.unity3d of a large
    Unity game is gigabytes: building every node at once ended the converter on a 4 GB iPad)"""
    if d[:8] != UNITYFS: raise ValueError('not UnityFS')
    _, _, csz, usz, flags, p = _bundle_header(d)
    if flags & 0x80: info_raw = d[len(d) - csz:]
    else: info_raw = d[p:p + csz]; p += csz
    info = _decomp(bytes(info_raw), usz, flags & 0x3f)
    q = 16; nb = struct.unpack_from('>i', info, q)[0]; q += 4
    blocks = []
    for _ in range(nb):
        u, c, f = struct.unpack_from('>IIH', info, q); q += 10; blocks.append((u, c, f))
    nn = struct.unpack_from('>i', info, q)[0]; q += 4
    nodes = []
    for _ in range(nn):
        off, sz, f = struct.unpack_from('>qqI', info, q); q += 20
        name, q = _cstr(info, q); nodes.append((off, sz, name))
    if flags & 0x200: p = (p + 15) & ~15   # BlockInfoNeedPaddingAtStart
    data = _Blocks(d, p, blocks)
    for off, sz, name in nodes:
        if not serialized_only: yield name, data.read(off, sz); continue
        if sz < 48 or not 0 <= off <= data.end - 48: continue
        h = data.read(off, 48)   # the header decides; the rest is read on from it (an LZMA stream only goes forward)
        if _serialized_head(h, sz): yield name, h + data.read(off + 48, sz - 48)

''')
edit('dm/gfx/tools/unityfs.py', '''def is_serialized(d):
    """does it look like a serialized file (big-endian header: format 17..22; from 22 the sizes follow +0x14)"""
    if len(d) < 48: return False
    ver = struct.unpack_from('>I', d, 8)[0]
    if not 17 <= ver <= 22 or d[16] not in (0, 1): return False
    if ver >= 22: msz, fsz, doff = struct.unpack_from('>Iqq', d, 20)
    else: msz, fsz, _, doff = struct.unpack_from('>IIII', d, 0)
    return fsz == len(d) and 0 < msz < fsz and doff <= fsz

''',
     '''def is_serialized(d):
    """does it look like a serialized file (big-endian header: format 17..22; from 22 the sizes follow +0x14)"""
    return _serialized_head(d[:48], len(d))

''')

print('local patches applied')
