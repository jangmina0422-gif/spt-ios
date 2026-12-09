# The standard shared font for an iPhone build (dm/font/standard.ttf; the Mac build copies macOS's Arial Unicode, which iOS does not have).
# The host serves this one TTF for every shared-font type except the Nintendo extension, so it needs Latin and CJK: on the iPhone it is taken from the system's own
# fonts (PingFang / Hiragino / Apple SD Gothic Neo, mostly TrueType collections), one face cut out of the collection into a plain TTF, on the device, at pack time.
# pick(lang, out): writes the font, returns a description, or None when no system font was found (the host then logs a [RED] line and draws no text).
import os, struct

ROOTS = ['/System/Library/Fonts']
# (file name prefix, PostScript name) by language: the face whose script the game's language uses first, then broad CJK faces
WANT = {'zh-Hant': ['PingFangTC-Regular', 'PingFangHK-Regular'], 'zh-HK': ['PingFangHK-Regular', 'PingFangTC-Regular'], 'zh-TW': ['PingFangTC-Regular'],
        'zh-Hans': ['PingFangSC-Regular'], 'zh-CN': ['PingFangSC-Regular'], 'ja': ['HiraginoSans-W3', 'HiraKakuProN-W3'], 'ko': ['AppleSDGothicNeo-Regular']}
FALLBACK = ['PingFangSC-Regular', 'PingFangTC-Regular', 'HiraginoSans-W3', 'AppleSDGothicNeo-Regular', 'ArialUnicodeMS', 'Helvetica']


def _faces(path):   # [(PostScript name, offset of the face's table directory)]
    with open(path, 'rb') as f: d = f.read(12)
    offs = [0]
    if d[:4] == b'ttcf':
        n = struct.unpack('>I', d[8:12])[0]
        with open(path, 'rb') as f: f.seek(12); offs = list(struct.unpack(f'>{n}I', f.read(4 * n)))
    return [(_psname(path, o), o) for o in offs]


def _tables(f, off):
    f.seek(off); ver, n = struct.unpack('>4sH', f.read(6)); f.seek(off + 12)
    return ver, [struct.unpack('>4sIII', f.read(16)) for _ in range(n)]


def _psname(path, off):
    with open(path, 'rb') as f:
        _, tabs = _tables(f, off)
        name = [t for t in tabs if t[0] == b'name']
        if not name: return ''
        f.seek(name[0][2]); data = f.read(name[0][3])
    _, count, so = struct.unpack('>HHH', data[:6])
    for i in range(count):
        pid, eid, lid, nid, ln, o = struct.unpack('>HHHHHH', data[6 + 12 * i: 18 + 12 * i])
        if nid == 6:
            raw = data[so + o: so + o + ln]
            return raw.decode('utf-16-be', 'replace') if pid in (0, 3) else raw.decode('latin-1')
    return ''


def extract(path, off, out):   # one face of a collection (or a whole TTF) → a plain TTF
    with open(path, 'rb') as f:
        ver, tabs = _tables(f, off)
        n = len(tabs); sr = 1 << (n.bit_length() - 1); hdr = struct.pack('>4sHHHH', ver, n, sr * 16, sr.bit_length() - 1, n * 16 - sr * 16)
        pos = 12 + 16 * n; recs, blobs = [], []
        for tag, ck, o, ln in sorted(tabs):
            f.seek(o); b = f.read(ln); recs.append(struct.pack('>4sIII', tag, ck, pos, ln))
            pad = (-ln) % 4; blobs.append(b + b'\0' * pad); pos += ln + pad
    with open(out, 'wb') as w: w.write(hdr + b''.join(recs) + b''.join(blobs))


def pick(lang, out, roots=ROOTS):
    found = {}
    for r in roots:
        for d, _, fs in os.walk(r):
            for fn in fs:
                if fn.lower().endswith(('.ttc', '.ttf')):
                    p = os.path.join(d, fn)
                    try:
                        for ps, o in _faces(p): found.setdefault(ps, (p, o))
                    except (OSError, struct.error): pass
    base = lang.split('-')[0] if lang else ''
    for ps in WANT.get(lang, []) + WANT.get(base, []) + FALLBACK:
        if ps in found:
            p, o = found[ps]; extract(p, o, out)
            return f'{ps} from {p} ({os.path.getsize(out) >> 20} MB)'
    return None
