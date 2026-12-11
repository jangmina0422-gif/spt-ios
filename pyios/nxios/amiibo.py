# nxios.amiibo: 电脑版（NX2Apple v1.5.4）的「虚拟 Amiibo 库」搬到 iPad 转换器。
# 电脑版：AmiiboAPI（github.com/N3evin/AmiiboAPI）的公开资料，缓存 7 天，按游戏 ID 挑出这个游戏能用的 amiibo，
# 生成 540 字节的虚拟 NTAG215 .bin（和电脑版 AmiiboNTAG215.generate 一样：同一个 amiibo 每次生成的文件一样），同步到 iPhone 上游戏的 amiibo/ 文件夹。
# iPad 上不能直接往别的 App 里放文件：生成到游戏文件夹里的「拷进游戏App的文件/amiibo/」，用户和外置游戏数据一起拷进游戏 App 的文件夹
# （游戏读 Documents/amiibo/*.bin：引擎 dm/ios/Sources/front_ios.m amiibo_resolve_dir_path、GameMenu.swift discoverLocalAmiiboFiles）。
import hashlib, json, os, re, time

AMIIBO_URL = 'https://raw.githubusercontent.com/N3evin/AmiiboAPI/master/database/amiibo.json'
GAMES_URL = 'https://raw.githubusercontent.com/N3evin/AmiiboAPI/master/database/games_info.json'
CACHE_TTL = 7 * 24 * 3600
CACHE_NAME = 'amiibo-catalog-v1.json'
DIR = 'amiibo'
BYTES = 540
GAME_KEYS = ('gamesSwitch', 'gamesSwitch2')   # 电脑版只看 gamesSwitch；iPad 上也转 Switch 2 游戏，一起看
HEX16 = re.compile(r'^[0-9a-fA-F]{16}$')


def say(msg): print(msg, flush=True)


def norm_id(raw):
    """amiibo 的 16 位编号：去掉 0x、小写，最后一个字节必须是 02（同电脑版 normalizeIDHex）"""
    t = (raw or '').strip()
    if t[:2].lower() == '0x': t = t[2:]
    t = t.lower()
    return t if HEX16.match(t) and t.endswith('02') else None


def norm_tid(raw):
    t = (raw or '').strip()
    if t[:2].lower() == '0x': t = t[2:]
    return t.upper() if HEX16.match(t) else None


def generate(id_hex):
    """540 字节的虚拟 NTAG215（同电脑版 AmiiboNTAG215.generate；电脑版的对照：0181010100b40502 → UID 040cc18cf3d524）"""
    idh = norm_id(id_hex)
    if not idh: raise ValueError(f'不是 amiibo 编号: {id_hex}')
    d = hashlib.sha256(('NX2Apple-NTAG215:' + idh).encode()).digest()
    uid = [0x04, *d[:6]]
    b = bytearray(BYTES)
    b[0:3] = bytes(uid[:3]); b[3] = 0x88 ^ uid[0] ^ uid[1] ^ uid[2]
    b[4:8] = bytes(uid[3:]); b[8] = uid[3] ^ uid[4] ^ uid[5] ^ uid[6]
    b[0x09:0x13] = bytes([0x48, 0x0F, 0xE0, 0xF1, 0x10, 0xFF, 0xEE, 0xA5, 0x01, 0x02])
    b[0x54:0x5C] = bytes.fromhex(idh)
    return bytes(b)


def file_name(name, id_hex):
    """同电脑版 sanitizedFileName：英文字母数字，空格和 - 变成 _，最多 48 个字，再加编号的第 8–13 位，例如 Isabelle_Winter_00b405.bin"""
    stem, last_us = '', False
    for ch in name:
        if ch.isascii() and ch.isalnum(): stem += ch; last_us = False
        elif ch in ' -_' and stem and not last_us: stem += '_'; last_us = True
    stem = stem.rstrip('_')
    if len(stem) > 48: stem = stem[:48].rstrip('_')
    idh = norm_id(id_hex) or re.sub(r'[^0-9a-f]', '', id_hex.lower()).ljust(16, '0')
    return f'{stem or "amiibo"}_{idh[8:14]}.bin'


def parse(amiibo_json, games_json):
    """→ [{'id', 'name', 'series', 'uses': {游戏ID: [用途…]}}]"""
    root = json.loads(amiibo_json)
    series = {k.lower(): v for k, v in (root.get('amiibo_series') or {}).items()}
    uses = {}
    try: info = json.loads(games_json).get('amiibos') or {}
    except (ValueError, AttributeError, TypeError): info = {}
    for k, v in info.items():
        idh = norm_id(k)
        if not idh or not isinstance(v, dict): continue
        per = {}
        for key in GAME_KEYS:
            for g in v.get(key) or []:
                ids = g.get('gameID'); ids = [ids] if isinstance(ids, str) else ids or []
                texts = []
                for u in g.get('amiiboUsage') or []:
                    t = (u.get('Usage') or '').strip()
                    if t and t not in texts: texts.append(t)
                for tid in filter(None, map(norm_tid, ids)):
                    have = per.setdefault(tid, [])
                    have += [t for t in texts if t not in have]
        if per: uses[idh] = per
    out = []
    for k, v in (root.get('amiibos') or {}).items():
        idh = norm_id(k)
        name = (v.get('name') or '').strip() if isinstance(v, dict) else ''
        if not idh or not name: continue
        out.append({'id': idh, 'name': name, 'series': series.get('0x' + idh[12:14], ''), 'uses': uses.get(idh, {})})
    if not out: raise ValueError('AmiiboAPI 的资料里没有 amiibo')
    out.sort(key=lambda e: (e['name'].lower(), e['id']))
    return out


def load(cache_dir, fetch):
    """资料：缓存 7 天（同电脑版）；过期了重新下载，下载不了就用旧的缓存。fetch(url) → bytes"""
    p = os.path.join(cache_dir, CACHE_NAME)
    old = None
    try:
        with open(p, encoding='utf-8') as f: old = json.load(f)
        if old.get('entries') and time.time() - old.get('fetched', 0) < CACHE_TTL: return old['entries']
    except (OSError, ValueError, AttributeError): old = None
    try:
        a = fetch(AMIIBO_URL)
        try: g = fetch(GAMES_URL)
        except Exception: g = b'{}'
        entries = parse(a, g)
    except Exception as e:
        if old and old.get('entries'):
            say(f'nxios: 没能更新 amiibo 资料（{e}），用 {time.strftime("%m-%d", time.localtime(old.get("fetched", 0)))} 的缓存'); return old['entries']
        raise
    try:
        os.makedirs(cache_dir, exist_ok=True)
        tmp = p + '.part'
        with open(tmp, 'w', encoding='utf-8') as f: json.dump({'fetched': time.time(), 'entries': entries}, f, ensure_ascii=False)
        os.replace(tmp, p)
    except OSError: pass
    return entries


def compatible(entries, title_id):
    tid = norm_tid(title_id)
    return [e for e in entries if tid and tid in e['uses']] if tid else []


def _fetch(url):
    from nxios import pan
    st, body = pan.http().request('GET', url, {'User-Agent': 'NX2Apple'}, None, 30.0)
    if st != 200 or not body: raise OSError(f'HTTP {st}')
    return body


def write_for_game(dest, title_ids, cache_dir, fetch=_fetch):
    """这个游戏（本体的游戏 ID；Switch 2 版本可能有两个 ID）能用的 amiibo 生成到 dest/amiibo/。返回生成的个数"""
    entries = load(cache_dir, fetch)
    seen, picks = set(), []
    for tid in title_ids:
        for e in compatible(entries, tid):
            if e['id'] not in seen: seen.add(e['id']); picks.append(e)
    if not picks: return 0
    d = os.path.join(dest, DIR)
    os.makedirs(d, exist_ok=True)
    keep = set()
    for e in picks:
        n = file_name(e['name'], e['id']); keep.add(n)
        p = os.path.join(d, n)
        data = generate(e['id'])
        try:
            with open(p, 'rb') as f:
                if f.read() == data: continue
        except OSError: pass
        with open(p, 'wb') as f: f.write(data)
    with open(os.path.join(d, '说明.txt'), 'w', encoding='utf-8') as f:
        f.write(f'这个游戏能用的 {len(picks)} 个虚拟 amiibo（资料来自 AmiiboAPI，和电脑版 NX2Apple 生成的一样）。\n'
                '把这个 amiibo 文件夹拷进游戏 App 的文件夹（和 env.txt 同一层）。游戏里需要 amiibo 时，打开游戏内菜单 → Amiibo，点一个就是扫描。\n\n')
        for e in picks:
            use = ' · '.join(next((e['uses'][t] for t in map(norm_tid, title_ids) if t in e['uses']), []))
            f.write(f'{file_name(e["name"], e["id"])}  {e["name"]}' + (f'（{e["series"]}）' if e['series'] else '') + (f'：{use}' if use else '') + '\n')
    return len(picks)
