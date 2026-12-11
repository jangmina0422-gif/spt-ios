# 实验功能：转换器文件夹最上层的「实验功能.txt」（所有游戏），或游戏文件夹里的「实验功能.txt」（只管这个游戏，盖过上层的）。
# 手机界面里没有这些选项（改界面要在 Mac 上重新编译 App），所以用文本文件打开。
# 对应 nx2android 的 Experimental（没有适配配置的游戏也试着转）和 NX2Apple 电脑端的高级选项。
import os

NAME = '实验功能.txt'
ON = {'开', '是', '1', 'on', 'yes', 'true', '打开', '启用'}

TEMPLATE = '''实验功能（改成「开」就打开，改完回转换器直接点转换，不用重启）
这个文件管所有游戏；某个游戏文件夹里也放一个「实验功能.txt」，就只对那个游戏生效，并且盖过这里的设置。
实验功能可能让游戏打不开，出问题就改回「关」。

# —— 转换 ——
# 没有适配配置的游戏：转换器本来就会自动扫描游戏文件、猜一份配置再打包（同 nx2android 的 Experimental），不用打开什么。
# 强制猜配置：已经有适配配置的游戏，也不用它，改用自动猜的配置（试验用）
强制猜配置=关
# 只扫描：不打包，只把游戏的扫描报告写到 <游戏ID>_survey/survey.md（看看这个游戏有没有希望）
只扫描=关
# 放行着色器回退：上一版能转、这一版转不过的着色器，不报错继续打包
放行着色器回退=关
# 程序编号：一个游戏里有多个游戏时（例如 超级马力欧 3D 收藏辑）打包第几个，从 0 开始；空着 = 默认
程序编号=
# 游戏ID：一个文件夹里有好几个游戏时，要打包哪一个（16 位游戏 ID）；空着 = 默认
游戏ID=

# —— 游戏里（写进游戏 App 的 env.txt）——
# 帧率：60 = 打开 60 帧补丁（游戏配置里有这个补丁才有用），30 = 原来的帧率；空着 = 用游戏配置的
帧率=
# 跟随屏幕刷新：画面按 iPad 屏幕的刷新节奏送出（有的游戏更顺，有的会变快）
跟随屏幕刷新=关
# 性能浮窗：游戏里显示 Metal 的帧率、GPU 占用浮窗
性能浮窗=关

# —— 自动 ——
# 游戏文件夹里有「金手指」文件夹（Atmosphère 格式的 <BID>.txt）就打进游戏；有「exefs补丁」文件夹（IPS 补丁）也打进游戏。
# 虚拟amiibo：转换完把这个游戏能用的 amiibo 生成到「拷进游戏App的文件/amiibo」（同电脑版的虚拟 Amiibo 库；要联网，资料缓存 7 天）
虚拟amiibo=开
'''


def _read(path):
    out = {}
    try:
        with open(path, encoding='utf-8-sig', errors='replace') as f:
            for line in f:
                line = line.strip()
                line = line.replace('＝', '=')
                if not line or line.startswith('#') or '=' not in line: continue
                k, v = line.split('=', 1)
                out[k.strip()] = v.strip()
    except OSError: pass
    return out


def settings(nsp_dir):
    docs = os.path.dirname(os.path.normpath(nsp_dir))
    top = os.path.join(docs, NAME)
    if not os.path.exists(top):
        try:
            with open(top, 'w', encoding='utf-8') as f: f.write(TEMPLATE)
        except OSError: pass
    s = _read(top)
    s.update(_read(os.path.join(nsp_dir, NAME)))
    return s


def _on(s, k): return s.get(k, '').strip().lower() in ON


def amiibo_on(nsp_dir):   # 默认开：以前生成的实验功能.txt 里没有这一行
    v = settings(nsp_dir).get('虚拟amiibo', '').strip().lower()
    return not v or v in ON


def apply(nsp_dir, args, tmpdir):
    """args: the app's build options. Returns them with the experimental ones added; says which are on"""
    s = settings(nsp_dir)
    args = list(args); on = []
    if _on(s, '强制猜配置'): args.append('--provisional'); on.append('强制猜配置')
    if _on(s, '只扫描'): args.append('--survey-only'); on.append('只扫描')
    if _on(s, '放行着色器回退'): args.append('--allow-shader-regressions'); on.append('放行着色器回退')
    p = ''.join(c for c in s.get('程序编号', '') if c.isdigit())
    if p.isdigit(): args += ['--program', p]; on.append(f'程序编号 {p}')
    t = s.get('游戏ID', '').strip()
    if len(t) == 16 and all(c in '0123456789abcdefABCDEF' for c in t): args += ['--title-id', t]; on.append(f'游戏ID {t}')
    for folder, opt in (('金手指', '--cheat-dir'), ('exefs补丁', '--exefs-patches')):
        d = os.path.join(nsp_dir, folder)
        if os.path.isdir(d) and os.listdir(d): args += [opt, d]; on.append(folder)
    env = []
    fps = ''.join(c for c in s.get('帧率', '') if c.isdigit())
    if fps in ('0', '30', '60'): env.append(f'DM_FPS_TARGET={fps}'); on.append(f'帧率 {fps}')
    if _on(s, '跟随屏幕刷新'): env.append('DM_PRESENT_INTERVAL=display'); on.append('跟随屏幕刷新')
    if _on(s, '性能浮窗'): env.append('DM_METAL_HUD=1'); on.append('性能浮窗')
    if env:   # 和界面里「环境开关」的文件合在一起（界面里写的在前，这里的在后）
        old = ''
        if '--env-file' in args:
            i = args.index('--env-file')
            try:
                with open(args[i + 1], encoding='utf-8') as f: old = f.read()
            except (OSError, IndexError): pass
            del args[i:i + 2]
        os.makedirs(tmpdir, exist_ok=True)
        ef = os.path.join(tmpdir, 'expt-env.txt')
        with open(ef, 'w', encoding='utf-8') as f: f.write(old.rstrip('\n') + ('\n' if old.strip() else '') + '\n'.join(env) + '\n')
        args += ['--env-file', ef]
    if on: print('实验功能：' + '、'.join(on), flush=True)
    return args
