# nxios.ipa: the NSP script (nxnative scripts/build_ipa_from_nsp.py) on an iPhone, inside the app.
#   setup(rt): the process emulation (nxios.proc), the tool handlers (nxios.tools), the native tools, and what the chain's checks need on a device
#   build(nsp_dir, keys, out_ipa, language): the script's own steps; its build_ipa.sh (xcodegen + xcodebuild) is replaced by nxios.pack
# rt: the runtime folder: s2/ (porter and nxnative), bin/ (placeholders), tmp/
#   NXIOS_EXEC_<TOOL>=path (nx_extract, dmsh_xlate, spirv_cross): a test bed runs those executables instead of the dylibs' entry points
import os, sys
from pathlib import Path
from . import proc, tools

RT = None
REPO = None


def setup(rt, dylibs=None, kit=None, nxcc=None):
    """dylibs: {'nx_extract': fn, 'dmsh_xlate': fn, 'spirv-cross': fn}, each fn(argc, argv, out_fd, err_fd) (ctypes); without one, NXIOS_EXEC_<TOOL> names an executable.
    kit: the host kit folder (default rt/hostkit); nxcc: the path of nxcc.dylib (the compiler the host is built with on the device)"""
    global RT, REPO
    RT = Path(rt); REPO = RT / 's2' / 'nxnative'
    proc.install(bin_dir=str(RT / 'bin'))
    xlate = REPO / 'dm/gfx/tools/dmsh_xlate_bin/dmsh_xlate'
    tools.register_native(str(xlate))
    for name in ('nx_extract', 'dmsh_xlate', 'spirv-cross'):
        fn = (dylibs or {}).get(name)
        exe = os.environ.get('NXIOS_EXEC_' + name.upper().replace('-', '_'))
        if fn: tools.configure(name, 'dylib', fn, serial=name == 'nx_extract')
        elif exe: tools.configure(name, 'exec', exe)
    from . import pack; proc.tool('bash')(pack.bash)
    pack.KIT = str(kit or RT / 'hostkit')
    if nxcc:
        from .cc import Nxcc
        pack.NXCC = Nxcc(str(nxcc))
    proc.placeholders()
    # the chain's tool fingerprints read the translator's files (dmsh_chain.py tools_now): placeholders where the Mac build keeps them
    xlate.parent.mkdir(parents=True, exist_ok=True)
    for n in ('dmsh_xlate', 'dmsh_xlate.dll', 'Ryujinx.Graphics.Shader.dll', 'Ryujinx.Common.dll'):
        f = xlate.parent / n
        if not f.exists(): f.write_text(f'nxios: {n} is part of nxtools.dylib (built from dm/gfx/tools/dmsh_xlate)\n')
    # the chain lock records the Mac's prebuilt translator and Apple's compilers: here the translator is built from the in-repo source (dmsh_xlate --source-sha checks that) and
    # the libraries hold MSL source; as own_compilers.py does for a Mac's own compilers, the differences are noted, not fatal
    sys.path.insert(0, str(REPO / 'dm/gfx/tools')); import dmsh_chain
    strict = dmsh_chain.check_tools
    def check_tools():
        bad = strict()
        keep = [b for b in bad if b.startswith('the translator was not built') or b.endswith('/ actual missing')]
        note = [b for b in bad if b not in keep]
        if note: print('note: iPhone build: translator from the in-repo source, MSL kept as source (compiled on the device); not the lock\'s tools: ' + '; '.join(note), flush=True)
        return keep
    dmsh_chain.check_tools = check_tools
    os.environ.setdefault('TMPDIR', str(RT / 'tmp')); (RT / 'tmp').mkdir(exist_ok=True)
    if os.name == 'nt':   # a Windows test bed: the tools look up Apple's clonefile in the process (ctypes.CDLL(None)), which Windows cannot open; they fall back to a copy without it
        import ctypes
        real = ctypes.CDLL
        class _NoSymbols:
            def __getattr__(self, n): raise AttributeError(n)
        ctypes.CDLL = lambda name, *a, **k: _NoSymbols() if name is None else real(name, *a, **k)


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
    b._nxios_fallback = lang_fallback
    b.TOOL_PATHS = [str(RT / 'bin')]
    if os.name == 'nt': b.can_clone = lambda d: False   # a Windows test bed: clonefile is Apple's (the iPhone has it)
    argv = [str(nsp_dir), '-k', str(keys), '-o', str(out_ipa), '--progress', 'json', '--no-heap-check', *extra]
    if language: argv += ['-l', language]
    return b.cli(argv)


if __name__ == '__main__':   # test bed: python3 -m nxios.ipa <rt> <nsp_dir> <keys> <out.ipa> [language]
    setup(sys.argv[1])
    sys.exit(build(*sys.argv[2:5], *(sys.argv[5:6] or [None])))
