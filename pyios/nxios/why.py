# 转换失败时，日志最后用一句话写清楚原因：是缺游戏本体，还是别的（缺更新、密钥、文件坏了、空间、网盘、解压、转换器自己出错……）。
# 原因从这次转换的日志里找：先看最后一条红字（引擎停下时说的），对不上再看整段日志。app.py 在 app_done 之前调用 explain()，
# 结果写成日志的最后一行红字，也放进 app_done 事件的 why（转换器界面的「结果」显示它）。
import json, re

BASE = '缺游戏本体'

# (日志里找的, 短原因, 详细说明)：详细说明里的 {0} {1} 是匹配到的内容
UNREAD = (r'游戏文件读不出来，找不到本体：(.*)', '游戏文件读不出来', '{0}。读不出来的文件要换一份好的：重新上传或重新下载它；有 NSP 版的本体也可以换成 NSP')
PAUSED = (r'转换器被 iOS 暂停了约 (.+?)（', '转换中途被 iOS 暂停了',
          '转换器在后台被暂停了约 {0}（锁屏、按了电源键或切到了别的 App），回来以后从网盘读文件断了。再点一次转换：已经从网盘读到的部分留在本机，不用重读；转换时请一直留在转换器里（它会让屏幕不自动锁），别按电源键')
IO = r'Input/output error|\[Errno 5\]|从云盘读取失败|网盘读取出错|连不上网盘'   # 暂停以后读文件真的出了错，才算是暂停害的
RULES = [
    UNREAD,
    PAUSED,
    (r'没有「本体」|no base game NSP found', BASE,
     '这个文件夹里只有更新或 DLC，没有游戏本体（上面列出了每个文件是什么）。把本体放进同一个文件夹；网盘里的游戏放进同一个网盘文件夹，再点一次「网盘」刷新'),
    (r'no NSP for update (\S+) \(the game profile needs these versions: ([^)]*)\)', '缺某个版本的更新',
     '这个游戏的适配配置要用更新 {0}（需要的版本：{1}），文件夹里没有这个版本的更新文件。把这个版本的更新放进同一个文件夹'),
    (r'more than one game in the folder', '一个文件夹里放了几个游戏', '每个游戏要单独放一个文件夹'),
    (r'prod\.keys has no (\S+)', '密钥太旧', 'prod.keys 里没有 {0}：游戏比你的密钥新。用系统更新过的主机重新导出 prod.keys'),
    (r'no title key for rights ID|not a common ticket', '缺这个游戏的 title key', '游戏文件里没有通用票据（ticket），要从主机导出这个游戏时一起导出 title.keys'),
    (r'the NSP is damaged|hash check failed|fail the NCA\'s hash check|Pack again from a good copy|files are damaged', '游戏文件损坏',
     '文件没下载完整或者坏了：重新下载这个游戏文件；或者在「移植设置」里打开「允许损坏文件」再试'),
    (r'iPad 空间不够|No space left on device|Errno 28|ENOSPC|less than \d+ GB free on the volume', 'iPad 空间不够',
     '删掉一些东西腾出空间（照片、视频、不玩的 App），再点一次转换会接着做：已经做好的步骤（解包、着色器）接着用'),
    (r'no such file: \S*keys|prod\.keys', '密钥（prod.keys）有问题', '{line}'),
    (r'缺第 \d+ 卷', '缺分卷', '{line}'),
    (r'网盘里找不到|HTTP 404', '网盘里找不到这个文件了', '{line}'),
    (r'有解压密码|压缩包有密码', '解压密码不对', '{line}'),
    (r'自解压包|压缩包|解不开', '压缩包解不开', '{line}'),
    (r'登录|登录码', '网盘登录有问题', '{line}'),
    (r'网盘|云盘|下载 .* 失败|HTTP \d{3}', '网盘读取出错', '{line}'),
    (r'the game has no (\S+)', '游戏里没有你选的语言', '游戏没有 {0} 这种语言：在设置里换一种语言，或者打开「不支持时自动换语言」'),
    (r'no game package with a readable content meta|not a folder or a NUP file|里面没有认得的游戏文件', '没有认得的游戏文件',
     '文件夹里没有能转换的 nsp / nsz / xci / xcz / nup，或者文件读不出来'),
    (r'MemoryError|Cannot allocate memory|ENOMEM|内存不够', '内存不够', '关掉其他 App 再试'),
    (r'^\[RED\] (?:interrupted|stopped \(SIG)|已停止', '转换被停止了', '再点一次转换会接着做'),
]


def _lines(text):
    """日志里的文字行：JSON 事件取它的 msg / summary"""
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith('{'):
            try: o = json.loads(s)
            except ValueError: o = None
            if isinstance(o, dict):
                if o.get('ev') == 'stage_end' and not o.get('ok', True): s = f'[RED] {o.get("name", "")} {o.get("summary", "")}'.strip()
                elif isinstance(o.get('msg'), str): s = o['msg']
                else: continue
        if s: out.append(s)
    return out


STRONG = 9   # 前 9 条说得很具体，在整段日志里找也不会认错；后面的只在红字里找（「网盘」「压缩包」这些字普通的行里也有）


def _match(lines, rules=RULES):
    for pat, title, detail in rules:
        for ln in lines:
            m = re.search(pat, ln)
            if m: return title, detail.format(*m.groups(), line=re.sub(r'^\[RED\]\s*', '', ln))
    return None


def explain(text, rc):
    """(短原因, 一行说明)：说明以「失败原因」开头，不是缺本体时写明「不是缺本体」"""
    lines = _lines(text)
    red = [ln for ln in lines if ln.startswith('[RED]') or 'Error' in ln and ln.split(':')[0].endswith('Error')]
    tb = [ln for ln in lines if re.match(r'(Traceback|\w+(Error|Exception)\b.*:)', ln)]
    if not any(re.search(IO, ln) for ln in lines):   # 暂停过，但没有读文件出错：失败是别的原因，暂停那行不算
        red = [ln for ln in red if not re.search(PAUSED[0], ln)]; rules = [r for r in RULES if r is not PAUSED]
    else: rules = RULES
    last = red[-1] if red else ''
    got = (_match([last], rules) if last else None) or _match(red, rules) or _match(lines, [r for r in RULES[:STRONG] if r in rules])
    if got and got[0] == BASE: got = _match(red, [UNREAD]) or got   # 引擎最后说 no base game，但本体其实在，只是读不出来
    if not got and (rc == 99 or tb):
        got = ('转换器自己出错了', f'程序出错（{(tb or red or ["?"])[-1]}），不是你的游戏文件的问题：把这份日志发给我')
    if not got:
        got = ('转换时出错', (re.sub(r'^\[RED\]\s*', '', last) or f'退出码 {rc}') + '（详细见上面的红字；看不懂就把这份日志发给我）')
    title, detail = got
    head = f'失败原因：{title}' if title == BASE else f'失败原因（不是缺本体）：{title}'
    return title, f'{head}。{detail}'
