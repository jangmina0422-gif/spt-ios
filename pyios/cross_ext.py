# 交叉编译 Python 的 C 扩展（iPhone）：pycryptodome（从它的 setup.py 读模块表）、lz4
#   cross_ext.py crypto|lz4 <源码目录> <site-packages 输出> <扩展后缀> -- <编译器命令...> -- <链接参数...>
import os, re, shutil, subprocess, sys, types
from concurrent.futures import ThreadPoolExecutor

kind, src, out, suffix = sys.argv[1:5]
src, out = os.path.abspath(src), os.path.abspath(out)
rest = sys.argv[5:]; i = rest.index('--'); j = rest.index('--', i + 1)
CC, LD = rest[i + 1:j], rest[j + 1:]
os.makedirs(out, exist_ok=True)
exts = []   # (模块名, 源文件, 头文件目录, 宏)

if kind == 'crypto':
    class Ext:
        def __init__(self, name, sources=(), include_dirs=(), define_macros=(), **kw): exts.append((name, list(sources), list(include_dirs), list(define_macros)))
    st = types.ModuleType('setuptools'); st.Extension = Ext; st.setup = lambda **k: None; st.Command = object; st.find_packages = lambda *a, **k: []
    st.__getattr__ = lambda n: (lambda *a, **k: None)
    sys.modules['setuptools'] = st
    for m in ('setuptools.command', 'setuptools.command.build_ext', 'setuptools.command.build_py', 'setuptools.command.sdist', 'distutils', 'distutils.ccompiler',
              'distutils.errors', 'compiler_opt'):
        mod = types.ModuleType(m); mod.__getattr__ = lambda n: type(n, (object,), {'__init__': lambda s, *a, **k: None, '__call__': lambda s, *a, **k: None}); sys.modules[m] = mod
    os.chdir(src)
    try: exec(compile(open('setup.py', encoding='utf-8').read(), 'setup.py', 'exec'), {'__name__': 'x', '__file__': os.path.join(src, 'setup.py')})
    except BaseException as e: print('setup.py stopped:', type(e).__name__, e)
    shutil.rmtree(os.path.join(out, 'Crypto'), ignore_errors=True)
    shutil.copytree(os.path.join(src, 'lib', 'Crypto'), os.path.join(out, 'Crypto'), ignore=shutil.ignore_patterns('*.pyi', 'SelfTest'))
    FLAGS = ['-DHAVE_STDINT_H', '-DHAVE_POSIX_MEMALIGN', '-DPYCRYPTO_LITTLE_ENDIAN', '-DSYS_BITS=64', '-DLTC_NO_ASM', '-DHAVE_UINT128', '-Isrc/']
elif kind == 'lz4':
    os.chdir(src)
    libs = [os.path.join('lz4libs', f) for f in os.listdir('lz4libs') if f.endswith('.c')]
    for m in ('lz4/_version', 'lz4/block/_block', 'lz4/frame/_frame', 'lz4/stream/_stream'):
        exts.append((m.replace('/', '.'), [m + '.c'] + libs, ['lz4libs'], []))
    shutil.rmtree(os.path.join(out, 'lz4'), ignore_errors=True)
    shutil.copytree('lz4', os.path.join(out, 'lz4'), ignore=shutil.ignore_patterns('*.c', '*.h'))
    open(os.path.join(out, 'lz4', 'version.py'), 'w').write("version = '4.4.5'\n__version__ = version\n")
    FLAGS = []
else: sys.exit('kind?')

def build(e):
    name, srcs, incs, macros = e
    low = ' '.join(srcs + [name]).lower()
    if re.search(r'shani|aesni|clmul|_x86|avx|bmi2', low): return name, 'skip'
    arm = ['-march=armv8.2-a+crypto+sha3'] if re.search(r'armv8|pmull', low) else []
    dst = os.path.join(out, *name.split('.')) + suffix
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    defs = ['-D%s=%s' % (k, v if v is not None else '1') for k, v in macros]
    r = subprocess.run(CC + arm + ['-O2', '-fPIC', '-dynamiclib'] + FLAGS + [f'-I{x}' for x in incs] + defs + srcs + ['-o', dst] + LD, capture_output=True, text=True)
    return name, 'ok' if r.returncode == 0 else 'FAIL ' + r.stderr[-600:]

with ThreadPoolExecutor(os.cpu_count() or 4) as ex: res = list(ex.map(build, exts))
for n, s in res:
    if s not in ('ok', 'skip'): print(n, s)
ok = sum(s == 'ok' for _, s in res)
print(f'{kind}: {ok} 个模块编好，{sum(s == "skip" for _, s in res)} 个是 x86 专用跳过')
if ok == 0 or any(s.startswith('FAIL') for _, s in res): sys.exit(1)
