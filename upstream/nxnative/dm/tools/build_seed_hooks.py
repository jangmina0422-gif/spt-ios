"""Decoupled --from-seed helpers and build pipeline hooks for scripts/build_ipa_from_nsp.py.

All references to symbols on build_ipa_from_nsp go through late-bound `_nsp.<attr>`
lookups established by `bind(...)`, never via `import build_ipa_from_nsp` or early
name bindings, so `unittest.mock.patch.object(nsp, ...)` and multiple importlib
module instances remain 100% isolated and compatible.
"""

import getpass
import inspect
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

_nsp = None


class _NamespaceProxy:
    """Late-binding proxy over either a module object or its globals() dict."""

    __slots__ = ('_target', '_is_dict')

    def __init__(self, target):
        object.__setattr__(self, '_target', target)
        object.__setattr__(self, '_is_dict', isinstance(target, dict))

    def __getattr__(self, name):
        target = object.__getattribute__(self, '_target')
        if object.__getattribute__(self, '_is_dict'):
            try:
                return target[name]
            except KeyError as exc:
                raise AttributeError(name) from exc
        return getattr(target, name)

    def __setattr__(self, name, value):
        target = object.__getattribute__(self, '_target')
        if object.__getattribute__(self, '_is_dict'):
            target[name] = value
        else:
            setattr(target, name, value)


class _BoundHooks:
    """Per-module view over build_seed_hooks that scopes `_nsp` around each call."""

    def __init__(self, proxy):
        self._proxy = proxy

    def __getattr__(self, name):
        try:
            fn = globals()[name]
        except KeyError as exc:
            raise AttributeError(name) from exc
        if not callable(fn):
            return fn
        proxy = self._proxy

        def _bound(*args, **kwargs):
            global _nsp
            prev = _nsp
            _nsp = proxy
            try:
                return fn(*args, **kwargs)
            finally:
                _nsp = prev

        _bound.__name__ = getattr(fn, '__name__', name)
        _bound.__qualname__ = getattr(fn, '__qualname__', name)
        _bound.__doc__ = getattr(fn, '__doc__', None)
        _bound.__wrapped__ = fn
        return _bound


def bind(target):
    """Bind build_seed_hooks to a build_ipa_from_nsp module or its globals() dict."""
    global _nsp
    proxy = target if isinstance(target, _NamespaceProxy) else _NamespaceProxy(target)
    _nsp = proxy
    return _BoundHooks(proxy)


_HELPER_NAMES = (
    '_table_head_matches',
    '_tables_agree_on_head',
    '_clone_or_link_file',
    '_dedupe_paths',
    '_restore_seeded_split_tables',
    '_add_games_dir',
    '_romfs_image_identity',
    '_seed_romfs_candidate_matches',
    '_persist_build_seed',
    '_prepare_from_seed',
    '_seed_pkg_resplit_reason',
    '_seed_resplit_messages',
)


def helpers():
    """Return the 12 bound helper callables in canonical export order."""
    bound = _BoundHooks(_nsp)
    return tuple(getattr(bound, name) for name in _HELPER_NAMES)


# ---------------------------------------------------------------------------
# 12 helpers moved verbatim from scripts/build_ipa_from_nsp.py (late-bound)
# ---------------------------------------------------------------------------


def _table_head_matches(line, want):
    h = (line or '').rstrip('\r\n')
    return bool(want) and (h == want or h.startswith(want + ' '))


def _tables_agree_on_head(g, sh, seed_dir, want):
    if not want: return False
    cand_roots = [sh / 'tables']
    if seed_dir is not None: cand_roots.append(Path(seed_dir) / 'shader/tables')
    for name, _, _ in _nsp.CHAIN_TABLES:
        cands = [g.table(name), *(r / name for r in cand_roots)]
        matched = False
        for c in cands:
            try: head = c.read_text(encoding='utf-8', errors='replace').partition('\n')[0]
            except OSError: continue
            if _nsp._table_head_matches(head, want):
                matched = True
                break
        if not matched: return False
    return True


def _clone_or_link_file(src, dst):
    """Materialize src at dst atomically via APFS clone, hardlink fallback, or copy."""
    src_p, dst_p = Path(src), Path(dst)
    if dst_p.is_file() or not src_p.is_file():
        return dst_p.is_file()
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = dst_p.with_name(f'.{dst_p.name}.partial.{os.getpid()}')
    _nsp.rmtree(tmp_p)
    try:
        if sys.platform == 'darwin' and _nsp.subprocess.run(['cp', '-c', str(src_p), str(tmp_p)], capture_output=True).returncode == 0:
            tmp_p.replace(dst_p)
            return True
        _nsp.rmtree(tmp_p)
        try:
            os.link(src_p, tmp_p)
        except OSError:
            shutil.copy2(src_p, tmp_p)
        tmp_p.replace(dst_p)
        return True
    except OSError:
        _nsp.rmtree(tmp_p)
        return False


def _dedupe_paths(paths):
    """Deduplicate Path objects by (st_dev, st_ino) when existing on disk, falling back to normalized realpath."""
    out = []
    seen = set()
    for raw in paths or ():
        p = Path(os.path.expanduser(str(raw)))
        try:
            key = _nsp.build_seed._path_identity_key(p) if p.exists() else ('missing', os.path.normcase(str(p.resolve())))
        except OSError:
            key = ('missing', os.path.normcase(str(p)))
        if key not in seen:
            seen.add(key)
            out.append(p.resolve() if p.exists() else p)
    return out


def _restore_seeded_split_tables(tables_dirs, g):
    """Ensure a provisional or derived profile reused via --from-seed receives populated split tables from shader/tables."""
    for name in (
        'shader_map.tsv',
        'shader_map.tsv.conflicts.tsv',
        'shader_facts.tsv',
        'shader_pairs.tsv',
        'pso_pairs.tsv',
        'geo_pairs.tsv',
        'c1_full.tsv',
        'cb_extent.tsv',
        'bf_want.tsv',
    ):
        dst = g.table(name)
        if _nsp.build_seed._tsv_is_populated(dst, name):
            continue
        for tdir in tables_dirs:
            if not tdir:
                continue
            cand = Path(tdir) / name
            if not cand.is_file() or cand.is_symlink() or _nsp.build_seed._is_empty_table_placeholder(cand):
                continue
            if _nsp.build_seed._tsv_is_populated(cand, name) or not dst.exists() or _nsp.build_seed._is_empty_table_placeholder(dst):
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp_dst = dst.with_name(f'.{dst.name}.restore.{os.getpid()}')
                _nsp.rmtree(tmp_dst)
                shutil.copy2(cand, tmp_dst)
                tmp_dst.replace(dst)
                break


def _add_games_dir(env, games_parent, prioritize=False):
    """Prepend games_parent to DM_GAMES_DIR and optionally set DM_GAMES_FIRST."""
    p_str = str(games_parent)
    cur = [d for d in os.environ.get('DM_GAMES_DIR', '').split(os.pathsep) if d and d != p_str]
    joined = os.pathsep.join([p_str] + cur)
    os.environ['DM_GAMES_DIR'] = env['DM_GAMES_DIR'] = joined
    if prioritize:
        os.environ['DM_GAMES_FIRST'] = env['DM_GAMES_FIRST'] = '1'


def _romfs_image_identity(img_path, title='', version='', build=''):
    """Computes the DMROMFSID1 identity of a RomFS.img, ignoring any valid DMMSLTR1 shader trailer."""
    return _nsp.romfs_image.identity(str(img_path), title, version, build)


def _seed_romfs_candidate_matches(src_img, seed_romfs_id):
    """Verifies src_img is a valid RomFS.img (with or without a DMMSLTR1 trailer) and matches seed_romfs_id when set."""
    try:
        cand_id = _nsp._romfs_image_identity(src_img)
    except (OSError, ValueError) as exc:
        _nsp.say(f'[RED] not reusing RomFS image from {src_img}: invalid or incomplete RomFS image ({exc})')
        return False
    if not seed_romfs_id:
        return True
    try:
        if _nsp.romfs_image.same_identity(cand_id, seed_romfs_id):
            return True
        want = _nsp.romfs_image.parse_identity(seed_romfs_id)
        got = _nsp.romfs_image.parse_identity(cand_id)
        _nsp.say(
            f'[RED] not reusing RomFS image from {src_img}: RomFS identity mismatch '
            f'(seed expects size={want["size"]} index={want["index"]}, '
            f'candidate has size={got["size"]} index={got["index"]})'
        )
    except ValueError as exc:
        _nsp.say(f'[RED] not reusing RomFS image from {src_img}: invalid RomFS identity ({exc})')
    return False


def _persist_build_seed(seed_root, app, g, provisional, derived, pkg_ver, app_name, app_version, bundle_id, lang,
                        have_langs, gfx, repo, work, game, sh, aoc, jit, programs, control, icon,
                        fallback_romfs_id=None, gl_fixed=False, romfs=None, from_seed=False):
    """Best-effort update of the Schema v1 persistent build seed after a successful build."""
    try:
        tid_hex = f'{app:016X}'
        rom_src = Path(str(romfs if romfs is not None else _nsp.rfs.source(game)))
        romfs_id = None
        if rom_src.is_file():
            cand_romfs_id = _nsp._romfs_image_identity(rom_src, g.id, app_version or '', pkg_ver)
            if fallback_romfs_id and not _nsp.romfs_image.same_identity(cand_romfs_id, fallback_romfs_id):
                _nsp.say(f'[RED] keeping existing build seed romfs_identity: {rom_src} does not match {fallback_romfs_id}')
                romfs_id = fallback_romfs_id
            else:
                romfs_id = cand_romfs_id
        elif fallback_romfs_id:
            romfs_id = fallback_romfs_id
        ctrl_p = control if control and Path(control).is_file() else None
        icon_p = icon if icon and Path(icon).is_file() else None
        meta = {
            'title_id': tid_hex,
            'base_title_id': f'{(app - (_nsp.PROGRAM_INDEX or 0)):016X}',
            'pkg_ver': pkg_ver,
            'app_name': app_name or '',
            'app_version': app_version or '',
            'bundle_id': bundle_id or '',
            'lang': lang or 'en-US',
            'langs_available': list(have_langs or ()),
            'gfx_api': gfx,
            'chain': (_nsp.chain_of(repo) or '') if gfx == 'nvn' else '',
            'profile_id': g.id,
            'profile_kind': 'provisional' if provisional else 'derived' if derived else 'registered',
            'is_multi_program': bool(programs),
            'uses_jit': bool(jit),
            'has_aoc': bool(aoc),
            'from_seed': bool(from_seed),
        }
        if gfx == 'gl' and gl_fixed:
            meta['gl_fixed'] = True
        if romfs_id:
            meta['romfs_identity'] = romfs_id
        _nsp.build_seed.save_seed(
            seed_root,
            tid_hex,
            meta,
            work,
            mac_shader_dir=sh / 'cache',
            profile_dir=g.dir,
            exefs_dir=game / 'ExeFS',
            control_path=ctrl_p,
            icon_path=icon_p,
            from_seed=bool(from_seed),
        )
        if not provisional and not derived:
            for cand_id in dict.fromkeys((g.id, tid_hex, tid_hex.lower())):
                if not cand_id:
                    continue
                stale_prof = Path(work) / 'profile' / cand_id
                if stale_prof.exists() and not stale_prof.is_symlink():
                    try:
                        if stale_prof.resolve() != Path(g.dir).resolve():
                            _nsp.rmtree(stale_prof)
                            _nsp.rmtree(_nsp.derived_key(stale_prof))
                            _nsp.rmtree(_nsp.derived_split_key(stale_prof))
                    except OSError:
                        pass
    except (OSError, ValueError, TypeError) as e:
        _nsp.say(f'[RED] build seed cache skipped: {e}')


def _prepare_from_seed(args, from_seed_arg, seed_root, prefill_msl, gamemod, env, mac_pack):
    """Resolve, optionally adopt, and stage a Schema v1 build seed for refresh without NSPs."""
    want = (args.title_id or _nsp.TITLE_ID or '').strip()
    prog_idx = _nsp.PROGRAM_INDEX or 0
    explicit_seed = None
    base_tid_hex = ''
    if from_seed_arg != 'auto':
        explicit_seed = Path(os.path.expanduser(from_seed_arg)).resolve()
        if want:
            base_tid_hex = want.upper()
        elif re.fullmatch(r'[0-9A-Fa-f]{16}', explicit_seed.name):
            base_tid_hex = explicit_seed.name.upper()
        else:
            raw_info = _nsp.build_seed.inspect_seed(explicit_seed)
            base_tid_hex = (raw_info.get('seed') or {}).get('base_title_id') or (raw_info.get('seed') or {}).get('title_id') or ''
    else:
        if not want:
            raise _nsp.BuildError('--from-seed requires --title-id (or pass a build seed folder path)')
        base_tid_hex = want.upper()

    if prog_idx and base_tid_hex:
        want_tid = f'{(int(base_tid_hex, 16) + prog_idx):016X}'
    else:
        want_tid = base_tid_hex

    if explicit_seed is not None:
        if prog_idx and want_tid:
            sibling = explicit_seed.parent / want_tid
            cand_seed = sibling if sibling.is_dir() else (seed_root / want_tid)
        else:
            cand_seed = explicit_seed
    else:
        cand_seed = seed_root / want_tid

    seed_info = _nsp.build_seed.inspect_seed(cand_seed, title_id=want_tid or None)
    if not seed_info['valid']:
        in_sub_prog = getattr(args, 'in_programs', None) is not None or prog_idx > 0
        w_root = _nsp.work_dir(args)
        legacy_cands = []
        if want_tid:
            nsp_hint = Path(os.path.expanduser(args.nsp_dir or _nsp.NSP_DIR)).resolve() if (args.nsp_dir or _nsp.NSP_DIR) else None
            if nsp_hint and nsp_hint.is_file():
                nsp_hint = nsp_hint.parent
            if not nsp_hint and args.out:
                nsp_hint = Path(os.path.expanduser(args.out)).resolve().parent
            own = _nsp.own_profile_folders(args, nsp_hint or w_root or seed_root, int(want_tid, 16))
            sub_g = gamemod.by_title(int(want_tid, 16), own)
            sub_gid = sub_g.id if sub_g else None
            if in_sub_prog and w_root:
                for key in (sub_gid, want_tid, want_tid.lower()):
                    if key:
                        legacy_cands.append(w_root / 'programs' / f'{key}_build')
            elif w_root:
                legacy_cands.append(w_root)
            if nsp_hint:
                for key in (sub_gid, want_tid, want_tid.lower()):
                    if key:
                        legacy_cands.append(nsp_hint / f'{key}_build')
        legacy_work = next((d for d in legacy_cands if d and d.is_dir()), None)
        if legacy_work and want_tid:
            out_hint = Path(os.path.expanduser(args.out or _nsp.OUT_IPA)).resolve() if (args.out or _nsp.OUT_IPA) else None
            app_cand = None
            if not in_sub_prog:
                app_cand = out_hint if (out_hint and out_hint.suffix == '.app' and out_hint.is_dir()) else next(
                    (p for p in prefill_msl if p.suffix == '.app' and p.is_dir()),
                    None,
                )
            img_cand = None if in_sub_prog else next(
                (p for p in list(_nsp.ROMFS_FROM) + list(prefill_msl) if p.is_file() and p.suffix == '.img'),
                None,
            )
            try:
                _nsp.say(f'no valid build seed at {cand_seed}: adopting legacy work folder {legacy_work}')
                adopted = _nsp.build_seed.adopt_legacy_work(
                    seed_root,
                    want_tid,
                    legacy_work,
                    app_path=app_cand,
                    img_path=img_cand,
                )
                seed_info = adopted
            except (OSError, ValueError) as e:
                raise _nsp.BuildError(f'cannot refresh from build seed ({cand_seed}): {e}') from e

    if not seed_info['valid']:
        if prog_idx:
            raise _nsp.BuildError(
                f'multi-program fast refresh requires build seed for program {prog_idx} ({want_tid or cand_seed}): {seed_info["reason"]}'
            )
        raise _nsp.BuildError(f'cannot refresh from build seed ({cand_seed}): {seed_info["reason"]}')

    seed = seed_info['seed']
    seed_dir = Path(seed_info['path'])
    tid_hex = seed['title_id']
    app = int(tid_hex, 16)
    pkg_ver = args.package or _nsp.PACKAGE or seed.get('pkg_ver') or 'v0'

    out_hint = Path(os.path.expanduser(args.out or _nsp.OUT_IPA)).resolve() if (args.out or _nsp.OUT_IPA) else None
    if args.nsp_dir or _nsp.NSP_DIR:
        nsp_dir = Path(os.path.expanduser(args.nsp_dir or _nsp.NSP_DIR)).resolve()
    elif _nsp.work_dir(args):
        nsp_dir = _nsp.work_dir(args).parent
    elif out_hint:
        nsp_dir = out_hint.parent
    else:
        nsp_dir = seed_dir.parent
    if nsp_dir.is_file():
        nsp_dir = nsp_dir.parent

    profile_id = seed.get('profile_id') or f'{app:016x}'
    work = _nsp.build_folder(args, nsp_dir, profile_id)

    staged = _nsp.build_seed.stage_seed_to_work(seed_dir, work, pkg_ver=pkg_ver)
    _nsp.say(f'fast refresh from build seed: {seed_dir} ({staged["staged_files"]} file(s), chain {seed.get("chain") or "none"})')

    provisional = False
    shadowed = False
    derived = False
    upgraded_from_provisional = False
    force_provisional = bool(getattr(args, 'provisional', False) or _nsp.PROVISIONAL)
    profile_kind = seed.get('profile_kind') or 'registered'
    own = _nsp.own_profile_folders(args, nsp_dir, app)
    repo_g = gamemod.by_title(app, own)
    staged_prof = staged.get('profile_dir')
    staged_prof_path = Path(staged_prof) if staged_prof else None
    if staged_prof_path and (staged_prof_path / 'game.tsv').is_file():
        staged_g = gamemod.Game(staged_prof_path)
        staged_builds = staged_g.builds()
        staged_hdr = '\n'.join((staged_prof_path / 'game.tsv').read_text(encoding='utf-8', errors='replace').splitlines()[:5])
        is_provisional_copy = profile_kind == 'provisional' or 'Provisional game profile' in staged_hdr
        if is_provisional_copy and not force_provisional and repo_g and pkg_ver in repo_g.builds():
            _nsp.rmtree(staged_prof_path)
            _nsp.rmtree(_nsp.derived_key(staged_prof_path))
            _nsp.rmtree(_nsp.derived_split_key(staged_prof_path))
            _nsp.say(
                f'seeded provisional profile ({staged_prof_path}) is superseded by registered profile {repo_g.id} ({pkg_ver}): '
                f'dropped stale provisional copy and using {repo_g.id}'
            )
            g = repo_g
            reg = repo_g
            derived = False
            provisional = False
            upgraded_from_provisional = True
        elif (staged_builds or profile_kind == 'derived') and pkg_ver not in staged_builds:
            _nsp.rmtree(staged_prof_path)
            _nsp.rmtree(_nsp.derived_key(staged_prof_path))
            _nsp.rmtree(_nsp.derived_split_key(staged_prof_path))
            staged_desc = ', '.join(
                sorted(staged_builds, key=lambda v: (0, int(v[1:])) if v.startswith('v') and v[1:].isdigit() else (1, v))
            ) or 'no builds'
            if repo_g and pkg_ver in repo_g.builds():
                _nsp.say(
                    f'seeded profile copy ({staged_prof_path}) describes {staged_desc}, '
                    f'but seed package is {pkg_ver}: dropped stale copy and falling back to registered profile {repo_g.id}'
                )
                g = repo_g
                reg = repo_g
                derived = False
                provisional = False
            else:
                raise _nsp.BuildError(
                    f'build seed profile describes {staged_desc}, but seed package is {pkg_ver}. '
                    'Rebuild the game from game packages to update the profile cache'
                )
        else:
            _nsp._add_games_dir(env, staged_prof_path.parent, prioritize=True)
            g = gamemod.load(staged_prof_path.name)
            reg = repo_g or g
            if is_provisional_copy:
                provisional = True
                shadowed = bool(repo_g)
            elif profile_kind == 'derived':
                derived = 'seeded derived profile'
    else:
        if staged_prof_path and staged_prof_path.exists():
            _nsp.rmtree(staged_prof_path)
        g = repo_g or gamemod.load(profile_id)
        reg = g
        if profile_kind == 'provisional' and not force_provisional and repo_g and pkg_ver in repo_g.builds():
            upgraded_from_provisional = True

    if mac_pack and not out_hint:
        app_hint = args.app_name or _nsp.APP_NAME or seed.get('app_name') or g.get('name') or ''
        if app_hint:
            out_hint = work.parent / f'{_nsp.mac_app_name(app_hint)}{"-provisional" if shadowed else ""}.app'

    if out_hint and out_hint.suffix == '.app' and out_hint.is_dir():
        deduped = _nsp._dedupe_paths([*prefill_msl, out_hint])
        prefill_msl[:] = deduped

    seed_gfx = (seed.get('gfx_api') or '').strip().lower()
    if seed_gfx not in ('vulkan', 'gl'):
        healed_gfx = _nsp.build_seed._infer_gfx_api(
            explicit_api=seed_gfx,
            exefs_dir=Path(staged['extract_dir']) / 'ExeFS',
            shader_dirs=(work / 'shader', seed_dir / 'shader'),
            ios_dirs=(work / 'shader/ios', seed_dir / 'shader/ios'),
            capture_roots=(Path(staged['extract_dir']), seed_dir / 'captures'),
            profile_dirs=tuple(p for p in (g.dir if g else None, reg.dir if reg else None) if p),
        )
        if healed_gfx in ('vulkan', 'gl'):
            seed_gfx = healed_gfx
    if seed_gfx not in ('nvn', 'vulkan', 'gl'):
        seed_gfx = 'nvn'

    return {
        'app': app,
        'nsp_dir': nsp_dir,
        'work': work,
        'g': g,
        'reg': reg,
        'provisional': provisional,
        'shadowed': shadowed,
        'derived': derived,
        'pkg_ver': pkg_ver,
        'game': Path(staged['extract_dir']),
        'seed_dir': seed_dir,
        'seed': seed,
        'seed_romfs_id': seed.get('romfs_identity'),
        'gfx': seed_gfx,
        'kept_work_shader_pkg': bool(staged.get('kept_work_shader_pkg')),
        'shader_pkg_unkeyed': bool(staged.get('shader_pkg_unkeyed')),
        'upgraded_from_provisional': upgraded_from_provisional,
    }


_REQUIRED_SPLIT_TABLES = ('shader_map.tsv', 'shader_facts.tsv', 'shader_pairs.tsv')


def _table_present(path):
    """Returns True when path is an existing regular file rather than a symlink or synthetic empty placeholder."""
    if path is None:
        return False
    p = Path(path)
    return p.is_file() and not p.is_symlink() and not _nsp.build_seed._is_empty_table_placeholder(p)


def _seed_pkg_resplit_reason(work, g, seed_dir, seed_meta, prep):
    """Returns (reason_code, detail) if a seeded NVN shader/pkg must be re-split, else None."""
    pkg_dir = work / 'shader/pkg'
    if _nsp.build_seed.shader_pkg_has_unkeyed_records(pkg_dir):
        return 'unkeyed', ''
    if prep.get('upgraded_from_provisional') or (
        (seed_meta or {}).get('profile_kind') == 'provisional'
        and not prep.get('provisional')
        and not prep.get('derived')
    ):
        return 'upgraded', g.id
    g_map = g.table('shader_map.tsv')
    g_map_pop = g_map.is_file() and _nsp.build_seed._tsv_is_populated(g_map, 'shader_map.tsv')
    seed_map = next(
        (p for p in (work / 'shader/tables/shader_map.tsv', (seed_dir / 'shader/tables/shader_map.tsv') if seed_dir else None)
         if p is not None and p.is_file() and not p.is_symlink() and _nsp.build_seed._tsv_is_populated(p, 'shader_map.tsv')),
        None,
    )
    if g_map_pop and seed_map is not None and not _nsp.build_seed.shader_maps_match(seed_map, g_map):
        return 'map_mismatch', g.id
    active_map = g_map if g_map_pop else seed_map
    pkg_check = _nsp.build_seed.inspect_shader_pkg_files(pkg_dir, active_map)
    if not pkg_check['has_bins']:
        return 'empty_pkg', '0 .bin files'
    if active_map is None:
        return 'missing_shader_map', g.id
    if pkg_check['missing_bins']:
        missing = ', '.join(pkg_check['missing_bins'][:3])
        if len(pkg_check['missing_bins']) > 3:
            missing += f', ... ({len(pkg_check["missing_bins"])} total)'
        return 'missing_bins', missing
    pkg_keys = _nsp.build_seed.shader_pkg_keys(pkg_dir)
    if pkg_keys:
        non_rt_k, rt_k = _nsp.build_seed.shader_map_keys_split(active_map)
        map_keys = non_rt_k | rt_k
        missing_in_map = pkg_keys - map_keys
        if missing_in_map:
            return 'stale_shader_map', f'{len(missing_in_map)} pkg key(s) missing from shader_map.tsv'
    for req_name, reason_code in (('shader_facts.tsv', 'missing_shader_facts'), ('shader_pairs.tsv', 'missing_shader_pairs')):
        cands = (
            g.table(req_name),
            work / 'shader/tables' / req_name,
            (seed_dir / 'shader/tables' / req_name) if seed_dir else None,
        )
        if not any(_table_present(p) for p in cands):
            return reason_code, g.id
    return None


def _seed_resplit_messages(pkg_dir, g, reason, detail):
    """Returns (no_romfs_error, glslc_error, resplit_notice) for a seed resplit reason."""
    if reason == 'unkeyed':
        return (
            f'build seed shader package ({pkg_dir}) was split before records carried keys and cannot be read by this engine, '
            'and no matching RomFS image is available to re-split it. '
            'Rebuild the game from game packages to regenerate the build seed',
            f'build seed shader package ({pkg_dir}) was split before records carried keys and needs a full GLSLC capture. '
            'Rebuild the game from game packages to regenerate the build seed',
            'build seed shader package uses legacy unkeyed records: will re-split from available RomFS and refresh the seed',
        )
    if reason == 'upgraded':
        return (
            f'build seed for {g.id} was saved with a provisional profile and is now using registered profile {g.id}, '
            'so its shader package must be re-split, and no matching RomFS image is available. '
            'Rebuild the game from game packages to regenerate the build seed',
            f'build seed for {g.id} upgraded from provisional to registered profile {g.id} and needs a full GLSLC capture. '
            'Rebuild the game from game packages to regenerate the build seed',
            f'build seed upgraded from provisional to registered profile {g.id}: will re-split shader package from available RomFS and refresh the seed',
        )
    if reason == 'map_mismatch':
        return (
            f'build seed shader package ({pkg_dir}) does not match {g.table("shader_map.tsv")}, '
            'and no matching RomFS image is available to re-split it. '
            'Rebuild the game from game packages to regenerate the build seed',
            f'build seed shader package ({pkg_dir}) does not match {g.table("shader_map.tsv")} and needs a full GLSLC capture. '
            'Rebuild the game from game packages to regenerate the build seed',
            f'build seed shader_map.tsv differs from {g.id}: will re-split shader package from available RomFS and refresh the seed',
        )
    if reason == 'stale_shader_map':
        return (
            f'build seed shader_map.tsv for {g.id} is missing shader key(s) present in {pkg_dir} ({detail}), '
            'and no matching RomFS image is available to re-split it. '
            'Pass --romfs-from with the game RomFS image or rebuild from game packages to refresh the build seed',
            f'build seed shader_map.tsv for {g.id} is missing shader key(s) present in {pkg_dir} ({detail}) and needs a full GLSLC capture. '
            'Rebuild the game from game packages to regenerate the build seed',
            f'build seed shader_map.tsv for {g.id} is stale ({detail}): will re-split shader package from available RomFS and refresh the seed',
        )
    if reason in ('missing_shader_map', 'missing_shader_facts', 'missing_shader_pairs'):
        table_name = {
            'missing_shader_map': 'shader_map.tsv',
            'missing_shader_facts': 'shader_facts.tsv',
            'missing_shader_pairs': 'shader_pairs.tsv',
        }[reason]
        return (
            f'build seed for {g.id} has no {table_name} for this engine version, '
            'and no matching RomFS image is available to re-split its shaders. '
            'Pass --romfs-from with the game RomFS image or rebuild from game packages to refresh the build seed',
            f'build seed for {g.id} has no {table_name} for this engine version and needs a full GLSLC capture. '
            'Rebuild the game from game packages to regenerate the build seed',
            f'build seed for {g.id} has no {table_name}: will re-split shaders from available RomFS and refresh the seed',
        )
    return (
        f'build seed shader package ({pkg_dir}) is empty or missing required shader data ({detail}), '
        'and no matching RomFS image is available to re-split it. '
        'Rebuild the game from game packages to regenerate the build seed',
        f'build seed shader package ({pkg_dir}) is empty or missing required shader data ({detail}) and needs a full GLSLC capture. '
        'Rebuild the game from game packages to regenerate the build seed',
        f'build seed shader package is empty or incomplete ({detail}): will re-split from available RomFS and refresh the seed',
    )


# ---------------------------------------------------------------------------
# Thin pipeline hooks used by scripts/build_ipa_from_nsp.py
# ---------------------------------------------------------------------------


def collect_nros_without_romfs(dst):
    """Reuse already collected NRO manifests when --from-seed has no local RomFS."""
    if (dst / 'nro.tsv').is_file():
        return {
            l.split('\t')[0]: dst / (l.split('\t')[0] + '.nro')
            for l in (dst / 'nro.tsv').read_text().splitlines()
            if l and not l.startswith('#') and not l.startswith('refused\t') and (dst / (l.split('\t')[0] + '.nro')).is_file()
        }
    return {}


def stage_chain_table(sh, p):
    """Mirror a generated or matched chain table into sh/tables for seed persistence."""
    staged = sh / 'tables'
    try:
        staged.mkdir(parents=True, exist_ok=True)
        dst_t = staged / p.name
        if p.is_file() and (not dst_t.is_file() or p.resolve() != dst_t.resolve()):
            shutil.copyfile(p, dst_t)
    except OSError:
        pass


def restore_chain_tables_from_ios(g, sh, chain, seed_dir):
    """Fallback for chain_tables when only an iOS library stamp and staged/seed tables exist."""
    want = _nsp.lib_head(sh / 'ios' / f'b-{chain}')
    if not want:
        return False
    staged = sh / 'tables'
    cand_dirs = [staged]
    if seed_dir is not None:
        cand_dirs.append(Path(seed_dir) / 'shader/tables')
    for name, _, _ in _nsp.CHAIN_TABLES:
        p = g.table(name)
        try:
            head = p.read_text(encoding='utf-8', errors='replace').partition('\n')[0]
        except OSError:
            head = ''
        if _nsp._table_head_matches(head, want):
            stage_chain_table(sh, p)
            continue
        chosen_src = None
        for cdir in cand_dirs:
            src = cdir / name
            try:
                shead = src.read_text(encoding='utf-8', errors='replace').partition('\n')[0]
            except OSError:
                shead = ''
            if _nsp._table_head_matches(shead, want):
                chosen_src = src
                break
        if chosen_src is None:
            return False
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(chosen_src, p)
        try:
            staged.mkdir(parents=True, exist_ok=True)
            dst_t = staged / name
            if not dst_t.is_file() or chosen_src.resolve() != dst_t.resolve():
                shutil.copyfile(chosen_src, dst_t)
        except OSError:
            pass
    return True


def sync_ios_library_stamp(sh, chain, mac_stamp):
    """Propagate Mac library stamp onto an unstamped iOS library before packing."""
    mac_lib = sh / 'cache' / f'b-{chain}'
    ios_lib = sh / 'ios' / f'b-{chain}'
    if not mac_stamp:
        mac_stamp = _nsp.shader_lib.read_stamp(mac_lib)
    if mac_stamp.get('game') and mac_stamp.get('inputs') and _nsp.shader_lib.has_library(ios_lib) and not _nsp.shader_lib.read_stamp(ios_lib):
        _nsp.shader_lib.ensure_stamp(ios_lib, mac_stamp['game'], mac_stamp['inputs'])


def seed_shader_reuse_note(py, repo, sh, env, g, chain, libs, mac, note, seed_dir, from_seed):
    """Heal unstamped same-chain shader libraries and resolve seeded reuse note."""
    stamp = _nsp.shader_lib.read_stamp(libs)
    if not stamp or (note is None and from_seed):
        r = _nsp.subprocess.run([str(py), str(repo / 'dm/gfx/tools/dmsh_chain.py'), '--inputs'], env=dict(env, DM_GAME=g.id), capture_output=True, text=True)
        cur_in = r.stdout.split()[-1] if r.returncode == 0 and r.stdout.split() else None
        if cur_in:
            if not stamp and (note is not None or from_seed):
                want_head = f'# chain b-{chain} inputs {cur_in}'
                tables_ok = _nsp._tables_agree_on_head(g, sh, seed_dir, want_head) or (mac and note is not None)
                non_rt_keys, rt_keys = _nsp.build_seed.shader_map_keys_split(g.table('shader_map.tsv'))
                keys_ok = _nsp.build_seed.verify_unstamped_shader_image(
                    libs,
                    non_rt_keys,
                    target_plat='mac' if mac else 'ios',
                    rt_keys=rt_keys,
                )
                if tables_ok and keys_ok:
                    _nsp.shader_lib.ensure_stamp(libs, g.id, cur_in)
                    stamp = _nsp.shader_lib.read_stamp(libs)
            if note is None and from_seed and stamp.get('game') == g.id and stamp.get('inputs') == cur_in:
                note = 'seeded'
    return note


def prepare_shader_prefill(sh, ios, env, benv, g, chain, mac, keep_mac, seen, from_seed, seed_dir, prefill_sources):
    """Validate non-empty shader_map.tsv and stage DMSH_PREFILL sources before shader build."""
    if not seen and (from_seed or seed_dir or prefill_sources or g.table('shader_map.tsv').is_file()) and not _nsp.shader_keys(g):
        gid = getattr(g, 'id', None) or Path(g.dir).name
        has_pkg_bins = (sh / 'pkg').is_dir() and any(f.endswith('.bin') for f, _ in _nsp.files_under(sh / 'pkg'))
        if has_pkg_bins:
            raise _nsp.BuildError(
                f'game profile {gid} lists no shaders in {g.table("shader_map.tsv")} while {sh / "pkg"} holds split shader data. '
                'Rebuild the game from game packages to regenerate the shader tables'
            )
        raise _nsp.BuildError(
            f'game profile {gid} lists no shaders in {g.table("shader_map.tsv")}. '
            'Rebuild the game from game packages to split the shaders again'
        )
    prefill_tmp = None
    if not seen and (seed_dir or prefill_sources):
        _nsp.PROG.set(step='preparing shader prefill')
        tmp_base = Path(env.get('WORK') or (sh.parent / 'tmp'))
        tmp_base.mkdir(parents=True, exist_ok=True)
        prefill_tmp = Path(tempfile.mkdtemp(prefix='prefill_', dir=tmp_base))
        try:
            prefill_targets = {'mac'} if mac else ({'mac', 'ios'} if keep_mac else {'ios'})
            overwrite_libs = (sh / 'cache' / f'b-{chain}', *([ios / f'b-{chain}'] if not mac else ()))
            p_env, _ = _nsp.build_seed.prepare_prefill(
                seed_dir or prefill_tmp,
                list(prefill_sources or ()),
                prefill_tmp,
                gfx_api='nvn',
                target_chain=None,
                target_targets=prefill_targets,
                expected_compilers=_nsp.build_seed.current_metal_compilers(tuple(sorted(prefill_targets))),
                overwrite_libs=overwrite_libs,
                log=_nsp.say,
            )
            if p_env:
                merged = [x for x in (benv.get('DMSH_PREFILL', ''), p_env) if x]
                benv['DMSH_PREFILL'] = os.pathsep.join(merged)
                _nsp.say('shader compile prefill ready from cached MSL sources')
        except (OSError, ValueError, TypeError) as e:
            _nsp.say(f'[RED] shader prefill skipped: {e}')
        _nsp.PROG.set(step='starting shader build')
    return prefill_tmp


def validate_seed_args(args, prepare_xcode):
    """Validate --from-seed option conflicts and resolve seed root plus prefill sources."""
    from_seed_arg = getattr(args, 'from_seed', None)
    if from_seed_arg is not None and (args.survey_only or _nsp.SURVEY_ONLY):
        raise _nsp.BuildError('--from-seed cannot be combined with --survey-only')
    if from_seed_arg is not None and prepare_xcode:
        raise _nsp.BuildError('--from-seed cannot be combined with --prepare-xcode')
    seed_root = Path(os.path.expanduser(args.seed_cache_dir)).resolve() if getattr(args, 'seed_cache_dir', None) else Path(_nsp.build_seed.default_seed_root())
    prefill_msl = _nsp._dedupe_paths(getattr(args, 'prefill_msl', None) or ())
    return from_seed_arg, seed_root, prefill_msl


def prepare_seed_context(args, from_seed_arg, seed_root, prefill_msl, repo, platform, mac, mac_pack, seen_shaders, romfs_mode):
    """Prepare the complete build pipeline context for a --from-seed fast refresh."""
    user_icon = _nsp.icon_file(args.icon or _nsp.ICON, '--icon / ICON')
    spare_icon = _nsp.icon_file(args.fallback_icon or _nsp.FALLBACK_ICON, '--fallback-icon / FALLBACK_ICON')
    sys.path.insert(0, str(repo / 'dm/games'))
    import game as gamemod
    import profile_guess as pg
    _nsp.pg = pg
    sys.path.insert(0, str(repo / 'dm/tools'))
    import nacp
    _nsp.nacp = nacp
    lang_in = args.language or _nsp.LANGUAGE
    want_lang = _nsp.language_code(lang_in) if lang_in else 'en-US'
    if not want_lang:
        raise _nsp.BuildError(f'unknown game language {lang_in!r}; give one of {_nsp.language_list([c for c, _ in nacp.LANGUAGES])}, by code or by name')
    env = _nsp.tool_env()
    env.setdefault('USER', getpass.getuser())
    env.setdefault('J', str(os.cpu_count() or 8))
    py = sys.executable
    env['DM_PYTHON'] = py
    want = args.title_id or _nsp.TITLE_ID
    if want and not re.fullmatch(r'[0-9A-Fa-f]{16}', want):
        raise _nsp.BuildError(f'--title-id / TITLE_ID takes a title ID, 16 hex digits: {want}')

    aoc_dir_arg = getattr(args, 'aoc_dir', None)
    aoc_dir = None
    if aoc_dir_arg is not None:
        aoc_dir = Path(os.path.expanduser(str(aoc_dir_arg))).resolve()
        if not aoc_dir.is_dir():
            raise _nsp.BuildError(f'no such DLC image directory (--aoc-dir): {aoc_dir}')

    _nsp.NSP_FOLDER = None
    prep = _nsp._prepare_from_seed(args, from_seed_arg, seed_root, prefill_msl, gamemod, env, mac_pack)
    app = prep['app']
    nsp_dir = prep['nsp_dir']
    work = prep['work']
    _nsp.BUILD_FOLDERS.add(work)
    g = prep['g']
    reg = prep['reg']
    provisional = prep['provisional']
    shadowed = prep['shadowed']
    derived = prep['derived']
    pkg_ver = prep['pkg_ver']
    game = prep['game']
    base = game
    versions = [pkg_ver]
    sv = [pkg_ver]
    dirs = {pkg_ver: game}
    picks = {pkg_ver: (None, None)}
    seed_dir = prep['seed_dir']
    seed_meta = prep['seed']
    seed_romfs_id = prep['seed_romfs_id']
    if prep.get('kept_work_shader_pkg'):
        _nsp.say('build seed shader package uses legacy unkeyed records: kept existing keyed shader/pkg in work folder')
    _nsp.say(f'game profile: {g.id}{" (provisional: " + str(g.dir) + ")" if provisional else ""}')
    if seen_shaders:
        check_seen = getattr(_nsp, 'check_seen_shaders_allowed', None)
        if check_seen is not None:
            check_seen(g, mac)
        elif not g.table('shader_seen.tsv').is_file():
            raise _nsp.BuildError(f'--seen-shaders: game profile {g.id} has no list of the shaders its playtests used ({g.table("shader_seen.tsv")}): build the whole map, without this option')
    out_file, out_dir = _nsp.out_target(args)
    out_home = out_dir or work.parent
    out_ipa = out_file or out_home / g.get('ipa')
    if shadowed and not out_file:
        out_ipa = out_ipa.with_name(out_ipa.stem + '-provisional.ipa')
    if mac_pack and out_file and out_ipa.suffix != '.app':
        raise _nsp.BuildError(f'the Mac app (-o / OUT_IPA) must end in .app: {out_ipa}')
    project = work / 'xcode/DmIOS.xcodeproj'
    workspace = Path(os.path.expanduser(args.xcode_workspace or _nsp.XCODE_WORKSPACE)).resolve() if (args.xcode_workspace or _nsp.XCODE_WORKSPACE) else nsp_dir.parent / 'NxNative.xcworkspace'
    saved_signing = {}
    _nsp.say('Mac app: the Mac shaders and the Mac host, packed into a Mac app, with no iOS shaders, Xcode project or IPA' if mac_pack else 'Mac-only build for development: the Mac shaders and the Mac host, with no iOS shaders, Xcode project or IPA' if mac else f'building from build seed → {out_ipa}')
    _nsp.say(f'work folder (staged from build seed): {work}')
    xlate = repo / 'dm/gfx/tools/dmsh_xlate_bin/dmsh_xlate'
    env.update(DM_GAME=g.id, DM_ROOT=str(work), WORK=str(work / 'tmp'))
    logs = work / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    (work / 'tmp').mkdir(parents=True, exist_ok=True)
    ex = work / 'extract'
    _nsp.check_prereqs(env, xlate, mac)
    heapck = False
    _nsp.PROG.plan(3 - (mac and not mac_pack))
    app_name = args.app_name or _nsp.APP_NAME or nacp.name(base / 'control.nacp') or seed_meta.get('app_name') or g.get('name') or f'{app:016X}'
    if mac_pack and not out_file:
        out_ipa = out_home / f'{_nsp.mac_app_name(app_name)}{"-provisional" if shadowed else ""}.app'
    in_sub_prog = getattr(args, 'in_programs', None) is not None
    rejected_romfs = False
    existing_work_rom = game / 'RomFS.img'
    if existing_work_rom.is_file() and not _nsp._seed_romfs_candidate_matches(existing_work_rom, seed_romfs_id):
        _nsp.rmtree(existing_work_rom)
        _nsp.rmtree(game / 'RomFS.img.id')
        rejected_romfs = True
    def _mac_app_romfs_rels():
        if in_sub_prog:
            idx = _nsp.PROGRAM_INDEX
            return (
                Path('Contents/PlugIns') / f'GameData{idx}.bundle' / 'Contents/Resources' / f'p{idx}' / 'romfs.img',
                Path('Contents/Resources') / f'p{idx}' / 'romfs.img',
            )
        return (
            Path('Contents/PlugIns/GameData.bundle/Contents/Resources/romfs.img'),
            Path('Contents/Resources/romfs.img'),
        )

    def _romfs_id_sidecar(src_img):
        if in_sub_prog:
            side = Path(f'{src_img}.id')
            return side if side.is_file() and not side.is_symlink() else None
        found = _nsp.build_seed._mac_app_romfs_id_path(str(src_img))
        return Path(found) if found else None

    if not Path(str(_nsp.rfs.source(game))).exists() and (mac or romfs_mode == 'bundle' or (not in_sub_prog and _nsp.ROMFS_FROM)):
        rom_cands = [] if in_sub_prog else list(_nsp.ROMFS_FROM)
        rom_rels = _mac_app_romfs_rels()
        if mac_pack:
            for rel_cand in rom_rels:
                if (out_ipa / rel_cand).is_file():
                    rom_cands.append(out_ipa / rel_cand)
        for cand_p in prefill_msl:
            if cand_p.suffix == '.app':
                for rel_cand in rom_rels:
                    app_rom = cand_p / rel_cand
                    if app_rom.is_file():
                        rom_cands.append(app_rom)
        seen_cands = set()
        for src_img in rom_cands:
            if not src_img.is_file():
                continue
            real_src = src_img.resolve()
            if real_src in seen_cands:
                continue
            seen_cands.add(real_src)
            if not _nsp._seed_romfs_candidate_matches(src_img, seed_romfs_id):
                rejected_romfs = True
                continue
            if _nsp._clone_or_link_file(src_img, game / 'RomFS.img'):
                id_side = _romfs_id_sidecar(src_img)
                if id_side and id_side.is_file() and not (game / 'RomFS.img.id').is_file():
                    _nsp._clone_or_link_file(id_side, game / 'RomFS.img.id')
                _nsp.say(f'reusing the RomFS image from {src_img}')
                break
    if mac and not Path(str(_nsp.rfs.source(game))).exists():
        if rejected_romfs:
            raise _nsp.BuildError('Mac fast refresh refused candidate RomFS image(s) due to RomFS identity mismatch against build seed; pass a matching --romfs-from image or rebuild from NSPs')
        raise _nsp.BuildError('Mac fast refresh requires an existing .app bundle or --romfs-from RomFS image')
    if not mac and romfs_mode == 'bundle' and not Path(str(_nsp.rfs.source(game))).exists():
        if rejected_romfs:
            raise _nsp.BuildError('--from-seed with --romfs bundle refused candidate RomFS image(s) due to RomFS identity mismatch against build seed; pass a matching --romfs-from image')
        raise _nsp.BuildError('--from-seed with --romfs bundle requires --romfs-from (or use --romfs separate / --shell-framework)')
    if mac and prep['gfx'] == 'nvn':
        cur_chain = _nsp.chain_of(repo)
        if cur_chain and not _nsp.shader_lib.has_library(work / 'shader/cache' / f'b-{cur_chain}'):
            reused_mac_lib = False
            for app_cand in [out_ipa] + list(prefill_msl):
                if app_cand.suffix != '.app' or not app_cand.is_dir():
                    continue
                msl_rel = Path(f'p{_nsp.PROGRAM_INDEX}') / f'b-{cur_chain}.img' if in_sub_prog else Path(f'b-{cur_chain}.img')
                for msl_base in (
                    app_cand / 'Contents/PlugIns/ShaderLibraries.bundle/Contents/Resources/msl',
                    app_cand / 'Contents/Resources/msl',
                ):
                    cand_lib = msl_base / msl_rel
                    if cand_lib.is_file() and _nsp.shader_lib.has_library(cand_lib):
                        if _nsp._clone_or_link_file(cand_lib, work / 'shader/cache' / f'b-{cur_chain}.img'):
                            _nsp.say(f'reusing Mac shader library from {app_cand.name}')
                            reused_mac_lib = True
                            break
                if reused_mac_lib:
                    break
    gfx = prep['gfx']
    glslc = False
    vkcap = False
    glcap = False
    uedec = False
    src = {
        'graphics': (gfx, 'build seed'),
        'glslc_capture': (False, ''),
        'vk_capture': (False, ''),
        'gl_capture': (False, ''),
        'gl_fixed': (bool(seed_meta.get('gl_fixed')), ''),
        'ue_decode': (False, ''),
        'oodle_packs': (False, ''),
        'ue_legacy': (False, ''),
    }
    play = getattr(args, 'glslc_play', None) or ()
    if play and gfx != 'nvn':
        raise _nsp.BuildError('--glslc-play requires an NVN game')
    use_nvn_runtime = getattr(args, 'nvn_runtime', False)
    if use_nvn_runtime and (platform != 'mac' or gfx != 'nvn'):
        raise _nsp.BuildError('--nvn-runtime requires --platform mac and an NVN game')
    runtime_python = getattr(args, 'nvn_runtime_python', None)
    if runtime_python and (platform != 'mac-app' or gfx != 'nvn'):
        raise _nsp.BuildError('--nvn-runtime-python requires --platform mac-app and an NVN game')
    if seen_shaders and gfx != 'nvn':
        raise _nsp.BuildError(f'--seen-shaders is for NVN games: this one is {gfx}, whose shaders build whole in minutes')
    if gfx == 'nvn':
        _nsp.check_metal(py, repo, env)
    resplit_unkeyed_seed_pkg = False
    resplit_reason = _nsp._seed_pkg_resplit_reason(work, g, seed_dir, seed_meta, prep) if gfx == 'nvn' else None
    if resplit_reason is not None:
        no_rom_msg, glslc_msg, resplit_msg = _nsp._seed_resplit_messages(work / 'shader/pkg', g, *resplit_reason)
        if not Path(str(_nsp.rfs.source(game))).exists():
            resplit_cands = [] if in_sub_prog else list(_nsp.ROMFS_FROM)
            rom_rels = _mac_app_romfs_rels()
            for cand_p in prefill_msl:
                if cand_p.suffix == '.app' and cand_p.is_dir():
                    for rel_cand in rom_rels:
                        app_rom = cand_p / rel_cand
                        if app_rom.is_file():
                            resplit_cands.append(app_rom)
                elif not in_sub_prog and cand_p.is_file() and cand_p.suffix == '.img' and not cand_p.name.startswith('b-'):
                    resplit_cands.append(cand_p)
            seen_resplit = set()
            for src_img in resplit_cands:
                if not src_img.is_file():
                    continue
                real_src = src_img.resolve()
                if real_src in seen_resplit:
                    continue
                seen_resplit.add(real_src)
                if not _nsp._seed_romfs_candidate_matches(src_img, seed_romfs_id):
                    continue
                if _nsp._clone_or_link_file(src_img, game / 'RomFS.img'):
                    id_side = _romfs_id_sidecar(src_img)
                    if id_side and id_side.is_file() and not (game / 'RomFS.img.id').is_file():
                        _nsp._clone_or_link_file(id_side, game / 'RomFS.img.id')
                    _nsp.say(f'reusing the RomFS image from {src_img}')
                    break
        if not Path(str(_nsp.rfs.source(game))).exists():
            raise _nsp.BuildError(no_rom_msg)
        resplit_src = _nsp.build_sources(repo, game, g.modules_in(game / 'ExeFS'))
        if resplit_src.get('glslc_capture', (False,))[0]:
            raise _nsp.BuildError(glslc_msg)
        for k in ('ue_decode', 'oodle_packs', 'ue_legacy'):
            if k in resplit_src:
                src[k] = resplit_src[k]
        uedec = bool(src['ue_decode'][0])
        if uedec:
            _nsp.PROG.add(1)
        resplit_unkeyed_seed_pkg = True
        _nsp.say(resplit_msg)
    nvn_gl = gfx == 'nvn' and bool(_nsp.capture_wanted(g, 'gl')) and Path(str(_nsp.rfs.source(game))).exists()

    def _is_valid_aoc_img(img_path):
        p = Path(img_path)
        if p.is_symlink() or not p.is_file() or p.suffix.lower() != '.img':
            return False
        stem = p.stem
        if not re.fullmatch(r'[1-9][0-9]{0,3}', stem) or int(stem) > 2000:
            return False
        try:
            _nsp.rfs.Image(p)
        except Exception:
            return False
        return True

    def _valid_aoc_images(aoc_path):
        if not aoc_path or not Path(aoc_path).is_dir() or Path(aoc_path).is_symlink():
            return []
        return sorted(
            (p for p in Path(aoc_path).iterdir() if not p.name.startswith('._') and _is_valid_aoc_img(p)),
            key=lambda p: (int(p.stem), p.name),
        )

    aoc = None
    if aoc_dir is not None:
        _nsp.PROG.add(1)
        aoc = _nsp.stage_external_dlc(work, aoc_dir)
    dlc_roms = _valid_aoc_images(aoc)

    work_aoc = work / 'aoc'
    if not dlc_roms:
        dlc_roms = _valid_aoc_images(work_aoc)
        if dlc_roms:
            aoc = work_aoc
        else:
            app_cands = []
            if out_ipa and Path(out_ipa).suffix == '.app' and Path(out_ipa).is_dir():
                app_cands.append(Path(out_ipa))
            for cand_p in prefill_msl:
                if Path(cand_p).suffix == '.app' and Path(cand_p).is_dir():
                    app_cands.append(Path(cand_p))
            for app_cand in _nsp._dedupe_paths(app_cands):
                for rel_aoc in (
                    'Contents/PlugIns/AddOnContent.bundle/Contents/Resources/aoc',
                    'Contents/Resources/aoc',
                ):
                    app_aoc = app_cand / rel_aoc
                    if not app_aoc.is_dir() or app_aoc.is_symlink():
                        continue
                    valid_app_imgs = _valid_aoc_images(app_aoc)
                    if not valid_app_imgs:
                        continue
                    if work_aoc.exists():
                        _nsp.rmtree(work_aoc)
                    work_aoc.mkdir(parents=True, exist_ok=True)
                    for src_img in valid_app_imgs:
                        _nsp._clone_or_link_file(src_img, work_aoc / src_img.name)
                    dlc_roms = _valid_aoc_images(work_aoc)
                    if dlc_roms:
                        aoc = work_aoc
                        _nsp.say(f'reusing add-on content from {app_cand.name} ({len(dlc_roms)} DLC)')
                        break
                if dlc_roms:
                    break

    if seed_meta.get('has_aoc') and not dlc_roms and not getattr(args, 'allow_missing_aoc', False):
        raise _nsp.BuildError(
            'build seed expects DLC (has_aoc=true), but no valid <index>.img was found in --aoc-dir, work/aoc, '
            'or existing .app AddOnContent.bundle/Contents/Resources/aoc. '
            'Pass --aoc-dir with the DLC images, pass --allow-missing-aoc to build without DLC, or rebuild from game packages'
        )

    return {
        'nsp_dir': nsp_dir, 'nup': None, 'aoc_dir': aoc_dir, 'dump': None, 'existing': False, 'keys': None,
        'user_icon': user_icon, 'spare_icon': spare_icon, 'gamemod': gamemod, 'lang_in': lang_in,
        'want_lang': want_lang, 'env': env, 'py': py, 'app': app, 'fam': {}, 'g': g, 'reg': reg,
        'provisional': provisional, 'shadowed': shadowed, 'derived': derived, 'pkg_ver': pkg_ver,
        'versions': versions, 'work': work, 'out_ipa': out_ipa, 'out_file': out_file, 'out_home': out_home, 'project': project, 'workspace': workspace,
        'saved_signing': saved_signing, 'xlate': xlate, 'logs': logs, 'picks': picks, 'nup_label': '',
        'ex': ex, 'heapck': heapck, 'nx': None, 'dirs': dirs, 'sv': sv, 'game': game, 'src': src, 'gfx': gfx,
        'play': play, 'use_nvn_runtime': use_nvn_runtime, 'runtime_python': runtime_python, 'glslc': glslc,
        'vkcap': vkcap, 'glcap': glcap, 'nvn_gl': nvn_gl, 'uedec': uedec, 'aoc': aoc, 'dlc_roms': dlc_roms,
        'base': base, 'app_name': app_name, 'xcode_projects': None,
        'seed_dir': seed_dir, 'seed_meta': seed_meta, 'seed_romfs_id': seed_romfs_id,
        'resplit_unkeyed_seed_pkg': resplit_unkeyed_seed_pkg,
    }


def call_pipeline(fn, scope, extra=None):
    """Forward prepared inputs from _main into _run_build_pipeline using its signature."""
    merged = dict(scope)
    if extra:
        merged.update(extra)
    if 'gamemod' not in merged and hasattr(_nsp, 'gamemod'):
        merged['gamemod'] = _nsp.gamemod
    sig = inspect.signature(fn)
    kwargs = {}
    missing = []
    for name, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        if name in merged:
            val = merged[name]
            if name == 'seed_meta' and val is None:
                val = {}
            kwargs[name] = val
        elif param.default is inspect.Parameter.empty:
            missing.append(name)
        elif name == 'seed_meta' and not param.default:
            kwargs[name] = {}
    if missing:
        raise KeyError(
            f'{getattr(fn, "__name__", "pipeline")} missing required pipeline argument(s): '
            f'{", ".join(missing)}'
        )
    sig.bind(**kwargs)
    return fn(**kwargs)


def seed_nvn_split(args, repo, work, game, sh, env, gamemod, app, g, pkg_ver, provisional, derived, seed_dir):
    """Reuse seeded NVN shader/pkg and restore split tables when no re-split is required."""
    _nsp.PROG.stage('shader split', step='using build seed')
    missing_req = any(not g.table(n).is_file() for n in _REQUIRED_SPLIT_TABLES)
    if (
        not provisional
        and not derived
        and missing_req
        and g.dir.resolve() == (repo / 'dm/games' / g.id).resolve()
    ):
        pdir = Path(os.path.expanduser(args.profile_out or _nsp.PROFILE_OUT)).resolve() if (args.profile_out or _nsp.PROFILE_OUT) else work / 'profile'
        _nsp.derive_profile(g, pdir / g.id, pkg_ver, game, g.words('modules'), app, shader_only=True)
        _nsp._add_games_dir(env, pdir, prioritize=True)
        g = gamemod.load(g.id)
    if provisional or derived or any(not g.table(n).is_file() for n in _REQUIRED_SPLIT_TABLES):
        _nsp._restore_seeded_split_tables((sh / 'tables', seed_dir / 'shader/tables' if seed_dir else None), g)
    if not _nsp.shader_keys(g):
        has_pkg_bins = (sh / 'pkg').is_dir() and any(f.endswith('.bin') for f, _ in _nsp.files_under(sh / 'pkg'))
        _nsp.PROG.end(ok=False)
        if has_pkg_bins:
            raise _nsp.BuildError(
                f'game profile {g.id} lists no shaders in {g.table("shader_map.tsv")} while {sh / "pkg"} holds split shader data. '
                'Rebuild the game from game packages to regenerate the shader tables'
            )
        raise _nsp.BuildError(
            f'game profile {g.id} lists no shaders in {g.table("shader_map.tsv")}. '
            'Rebuild the game from game packages to split the shaders again'
        )
    if not g.table('shader_facts.tsv').is_file():
        _nsp.PROG.end(ok=False)
        raise _nsp.BuildError(
            f'game profile {g.id} is missing {g.table("shader_facts.tsv")}. '
            'Rebuild the game from game packages to regenerate the shader tables'
        )
    pkey = _nsp.package_key(sh / 'pkg')
    _nsp.PROG.end('seeded, reused (from build seed)')
    return g, pkey


def seed_nvn_shaders(args, py, repo, xlate, work, game, patched, sh, env, logs, gamemod, app, g, pkg_ver, provisional, derived,
                     seed_dir, prefill_msl, mac, seen_shaders, prepare_xcode, nvn_gl, aoc):
    """Run the seeded NVN shader reuse path without re-indenting the regular split block."""
    g, pkey = seed_nvn_split(args, repo, work, game, sh, env, gamemod, app, g, pkg_ver, provisional, derived, seed_dir)
    seen = _nsp.seen_keys(g, sh, _nsp.seen_logs(work, app), _nsp.seen_lists(work, app)) if seen_shaders else None
    pull = None if mac else _nsp.ios_wants_pulling(g, _nsp.ios_gpus((args.gpu or _nsp.PSO_GPUS).strip(), g), prepare_xcode, env)
    ios = _nsp.build_shaders(py, repo, sh, xlate, env, logs, g, pkey, mac, seen, pull,
                             seed_dir=seed_dir, prefill_sources=prefill_msl, from_seed=True)
    if nvn_gl:
        mac_out = ios if mac else sh / 'cache'
        cap = _nsp.capture_shaders(repo, game, patched, work, env, logs, g, 'gl', msl=mac_out, aoc=aoc)
        _nsp.build_gl_shaders(py, repo, [cap], sh, env, logs, g, mac=mac, mac_out=mac_out)
    return g, ios


def layer_seed_reuse(roots, out, api, name, stamp, key, note, mac, from_seed, complete):
    """Resolve seeded reuse or missing-RomFS error for Vulkan/GL layer_shaders."""
    has_romfs = bool(roots) and Path(roots[0]).exists()
    if note is None and from_seed and complete(out) and (not mac or not has_romfs):
        note = 'seeded'
    if note is not None and complete(out):
        if key and not stamp.is_file():
            try:
                stamp.write_text(f'{key}\n{note}\n')
            except OSError:
                pass
        return note
    if from_seed and not has_romfs:
        raise _nsp.BuildError(f'--from-seed has no {"Mac" if mac else "iOS"} {name} shader library in {out / api} and no local RomFS image to translate from (pass --romfs-from or an existing .app)')
    return None


_STALE_PROFILE_TABLES = (
    'shader_map.tsv',
    'shader_map.tsv.conflicts.tsv',
    'shader_facts.tsv',
    'shader_pairs.tsv',
    'pso_pairs.tsv',
    'geo_pairs.tsv',
    'c1_full.tsv',
    'cb_extent.tsv',
)


def clear_resplit_shader_pkg(sh, g=None, work=None):
    """Drop stale seeded shader/pkg artifacts and work/profile/<id> generated tables before re-splitting from RomFS."""
    for rel in ('pkg', 'pkg.key', 'pkg.outputs.key', 'tables', 'pso_pairs.tsv', 'geo_pairs.tsv'):
        _nsp.rmtree(sh / rel)
    work_dir = Path(work) if work is not None else Path(sh).parent
    prof_root = work_dir / 'profile'
    if not prof_root.is_dir() or prof_root.is_symlink():
        return
    try:
        prof_root_resolved = prof_root.resolve()
    except OSError:
        return
    target_dirs = []
    if g is not None and getattr(g, 'dir', None):
        try:
            g_dir = Path(g.dir).resolve()
            if g_dir.is_relative_to(prof_root_resolved) and g_dir != prof_root_resolved:
                target_dirs.append(g_dir)
        except OSError:
            pass
    if not target_dirs:
        try:
            for entry in sorted(prof_root.iterdir()):
                if entry.is_dir() and not entry.is_symlink() and not entry.name.startswith('.'):
                    target_dirs.append(entry)
        except OSError:
            pass
    for pdir in target_dirs:
        for tname in _STALE_PROFILE_TABLES:
            _nsp.rmtree(pdir / tname)
        try:
            for key_file in pdir.glob('*.key'):
                _nsp.rmtree(key_file)
        except OSError:
            pass
        _nsp.rmtree(pdir.with_name(pdir.name + '.derived.key'))
        _nsp.rmtree(pdir.with_name(pdir.name + '.derived.split.key'))


def require_seed_jit(game):
    """Ensure a seeded JIT build without local RomFS carries jit/jit.img."""
    if not (game / 'jit/jit.img').is_file():
        raise _nsp.BuildError('--from-seed for a JIT game requires jit/jit.img in the build seed or --romfs-from')
    _nsp.say(f'JIT capture: reused from build seed ({game / "jit/jit.img"})')


def apply_seed_romfs_env(ipa_env, romfs, separate, shell_fw, seed_romfs_id):
    """Configure DM_ROMFS_IDENTITY and DM_COPY_ROMFS for iOS builds with or without local RomFS."""
    has_local_romfs = Path(str(romfs)).exists()
    if (separate or shell_fw) and not has_local_romfs:
        if not seed_romfs_id:
            raise _nsp.BuildError('--from-seed without a local RomFS requires romfs_identity in the build seed (or pass --romfs-from)')
        ipa_env['DM_ROMFS_IDENTITY'] = seed_romfs_id
    if separate:
        ipa_env['DM_COPY_ROMFS'] = 'NO'
        if has_local_romfs:
            _nsp.say('game files: separate (DM_COPY_ROMFS=NO), left out of the app; the image stays at ' + str(romfs))
        else:
            _nsp.say('game files: separate (DM_COPY_ROMFS=NO), using cached RomFS identity from build seed')
    return has_local_romfs


def say_no_icon(target, from_seed, nup, existing, dump):
    """Report a missing icon using the seed-specific or source-specific phrasing."""
    if from_seed:
        _nsp.say(f'no game icon in the build seed, so the {target} will be blank (--icon / ICON or --fallback-icon / FALLBACK_ICON gives it one)')
    else:
        _nsp.say(
            f'no game icon: the {"NUP" if nup else "existing build" if existing else "dump"} carries none; the {target} will be blank; --icon / ICON or --fallback-icon / FALLBACK_ICON gives it one'
            if (dump or existing)
            else f'[RED] no game icon in the extraction (an older extraction did not save it: delete extract/ and run again); the {target} will be blank'
        )


def say_push_romfs_cached():
    """Explain that --romfs separate fast refresh skipped rebuilding RomFS.img."""
    _nsp.say('the game files were not rebuilt (fast refresh kept the cached RomFS identity matching the copy already on the phone)')
