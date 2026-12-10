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
    extract = REPO / 'dm/tools/nx_extract_bin/nx_extract'
    spvc = REPO / 'dm/gfx/tools/spirv_cross_bin/spirv-cross'
    tools.register_native(str(xlate), str(extract), str(spvc))
    for name in ('nx_extract', 'dmsh_xlate', 'spirv-cross'):
        fn = (dylibs or {}).get(name)
        exe = os.environ.get('NXIOS_EXEC_' + name.upper().replace('-', '_'))
        if fn: tools.configure(name, 'dylib', fn, serial=name == 'nx_extract')
        elif exe: tools.configure(name, 'exec', exe)
    from . import pack; proc.tool('bash')(pack.bash)
    pack.KIT = str(kit or RT / 'hostkit')
    tools.SDK_PATH = os.path.join(pack.KIT, 'sdk')   # xcrun --show-sdk-path: the kit's copy of the iOS SDK
    if nxcc:
        from .cc import Nxcc
        pack.NXCC = Nxcc(str(nxcc))
    proc.placeholders()
    # the engine's Mac executables: placeholders where it keeps them (the scripts stat them and run them by path; nxios.proc runs the dylibs' entry points instead)
    for f, what in ((xlate, 'nxtools.dylib (built from dm/gfx/tools/dmsh_xlate)'), (extract, 'nxtools.dylib (built from dm/tools/nx_extract)'), (spvc, 'nxspirv.dylib (SPIRV-Cross)')):
        f.parent.mkdir(parents=True, exist_ok=True)
        if not f.exists(): f.write_text(f'nxios: {f.name} is part of {what}\n')
        os.chmod(f, 0o755)   # tool_lock finds SPIRV-Cross with shutil.which
    # the chain lock records the Mac's prebuilt translator and Apple's compilers: here the translator is built from the in-repo source (dmsh_xlate --source-sha checks that) and
    # the libraries hold MSL source; as own_compilers.py does for a Mac's own compilers, the differences are noted, not fatal
    # dmsh_build.py runs (through own_compilers.py, in this process: nxios.proc shares the modules) tool_lock.check_tools first. Here the translator is nxtools.dylib built from the
    # in-repo source (dmsh_xlate --source-sha checks that), SPIRV-Cross is nxspirv.dylib and the libraries hold MSL source: as own_compilers.py does for a Mac's own compilers, those
    # differences from the lock are noted, not fatal; a translator from other source, or one that does not run, still stops the build
    sys.path.insert(0, str(REPO / 'dm/gfx/tools')); import tool_lock
    strict = tool_lock.check_tools
    def check_tools(check_metal=True):
        bad = strict(check_metal)
        keep = [b for b in bad if b.startswith('the translator') or (b.endswith('/ actual missing') and not b.startswith('metal_'))]
        note = [b for b in bad if b not in keep]
        if note: print('note: iPhone build: translator and SPIRV-Cross from the in-repo source in the app, MSL kept as source (compiled on the device); not the lock\'s tools: ' + '; '.join(note), flush=True)
        return keep
    tool_lock.check_tools = check_tools
    os.environ['DMSH_PCH'] = '0'   # dmsh_pch.py: no precompiled Metal header (the "compile" keeps source; nothing to precompile)
    os.environ['DMSH_PROCS'] = '0'   # dmsh_build.py: finish shaders in threads of its own process (its forked workers and their store pipes need processes)
    os.environ['DM_ALLOW_OTHER_METAL'] = '1'   # own_compilers.py --check-metal: the "compiler" keeps MSL source (nxios.tools xcrun)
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
    import pack_nup
    from nxios import nupmap
    nupmap.install(pack_nup)   # .nup read straight from the cloud: no mmap of the shell
    b._nxios_fallback = lang_fallback
    b.TOOL_PATHS = [str(RT / 'bin')]
    if os.name == 'nt': b.can_clone = lambda d: False   # a Windows test bed: clonefile is Apple's (the iPhone has it)
    argv = [str(nsp_dir), '-k', str(keys), '-o', str(out_ipa), '--progress', 'json', '--no-heap-check', '--gpu', 'none', '--allow-other-metal', *extra]   # --gpu none: the pipeline archive needs metal-tt (a Mac tool)
    if language: argv += ['-l', language]
    return b.cli(argv)


if __name__ == '__main__':   # test bed: python3 -m nxios.ipa <rt> <nsp_dir> <keys> <out.ipa> [language]
    setup(sys.argv[1])
    sys.exit(build(*sys.argv[2:5], *(sys.argv[5:6] or [None])))
