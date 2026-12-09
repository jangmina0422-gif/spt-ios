#!/usr/bin/env python3
"""Persistent build seed cache (Schema v1) for fast launcher/engine refreshes without NSPs or prod.keys."""

import argparse
import contextlib
import datetime
import errno
import hashlib
import importlib
import io
import json
import os
import plistlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.abspath(os.path.join(_TOOLS_DIR, '..', '..'))
for _sys_p in (_TOOLS_DIR, _REPO_ROOT):
    if _sys_p not in sys.path:
        sys.path.insert(0, _sys_p)

from dm.tools import nacp, romfs, romfs_image, shader_lib  # noqa: E402
sys.modules['romfs'] = sys.modules['dm.tools.romfs'] = romfs
sys.modules['shader_lib'] = sys.modules['dm.tools.shader_lib'] = shader_lib

SEED_SCHEMA_VERSION = 1
SEED_MAX_ENTRIES = 2_000_000
SEED_MAX_BYTES = 128 << 30
COPY_CHUNK = 8 << 20
_ZSTD_CHUNK = 2 << 20
_ZSTD_MAGIC = b'\x28\xb5\x2f\xfd'
_ZSTD_RESERVE_MIN_BYTES = 64 << 20
_ZSTD_RESERVE_RATIO = 0.25
_ZSTD_ESTIMATE_RATIO = 0.08

_TID_RE = re.compile(r'^[0-9A-F]{16}$')
_PROG_RE = re.compile(r'^p(\d+)$')
_VER_RE = re.compile(r'^v(\d+)$')
_STALE_TMP_RE = re.compile(r'^\.([0-9A-F]{16})\.(staging|old)\.(\d+)$')

SEED_FIELDS = (
    'schema',
    'title_id',
    'base_title_id',
    'pkg_ver',
    'app_name',
    'app_version',
    'bundle_id',
    'lang',
    'langs_available',
    'gfx_api',
    'chain',
    'profile_id',
    'profile_kind',
    'is_multi_program',
    'uses_jit',
    'has_aoc',
    'has_html',
    'has_icon',
    'inputs_digest',
    'romfs_identity',
    'updated_at',
    'programs',
)

_OPTIONAL_CAPTURE_DIRS = ('vk_capture', 'gl_capture', 'glslc_capture', 'ue_shaders')
_EMPTY_TABLE_HEADERS = {
    'c1_full.tsv': '# empty table placeholder\n',
    'cb_extent.tsv': '# empty table placeholder\n',
}
_REPARSE_ATTR = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x0400)


def _is_symlink_or_reparse(path, st=None):
    """Returns True for symlinks and Windows directory reparse points (e.g. NTFS junctions)."""
    if os.path.islink(path):
        return True
    if st is None:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if stat.S_ISDIR(st.st_mode) and bool(int(getattr(st, 'st_file_attributes', 0) or 0) & _REPARSE_ATTR):
        return True
    return False


def _dir_loop_key(path, st):
    """Returns a stable directory identity key, falling back to realpath when st_ino == 0."""
    if getattr(st, 'st_ino', 0):
        return ('ino', getattr(st, 'st_dev', 0), st.st_ino)
    return ('path', os.path.normcase(os.path.realpath(path)))


def _path_identity_key(path, st=None):
    """Returns a stable file or directory identity key using (st_dev, st_ino) when non-zero, else realpath."""
    p = os.fspath(path)
    if st is None:
        st = os.stat(p)
    if getattr(st, 'st_ino', 0):
        return ('ino', getattr(st, 'st_dev', 0), st.st_ino)
    return ('path', os.path.normcase(os.path.realpath(p)))


_TSV_HEADER_PREFIXES = ('package\tindex\tstage\t', 'dm_ctl_sha16\tchosen_pc\t')


def _is_empty_table_placeholder(path):
    """Returns True when path matches one of build_seed's synthetic _EMPTY_TABLE_HEADERS."""
    p = os.fspath(path)
    if not p or not os.path.isfile(p) or os.path.islink(p):
        return False
    try:
        st = os.lstat(p)
        if st.st_size > 128:
            return False
        with open(p, 'r', encoding='utf-8', errors='replace') as f:
            text = f.read(128)
        return text in _EMPTY_TABLE_HEADERS.values()
    except OSError:
        return False


def _tsv_is_populated(path, name=''):
    """Returns True when a shader TSV holds real split rows or a valid chain-table stamp rather than a survey placeholder."""
    p = os.fspath(path)
    if not p or not os.path.isfile(p) or os.path.islink(p):
        return False
    tname = name or os.path.basename(p)
    try:
        with open(p, 'r', encoding='utf-8', errors='replace') as f:
            first_line = f.readline()
            if not first_line:
                return False
            if tname in ('c1_full.tsv', 'cb_extent.tsv'):
                if first_line.startswith('# chain '):
                    return True
                if first_line == _EMPTY_TABLE_HEADERS.get(tname):
                    return False
            for line in [first_line, *f]:
                s = line.strip()
                if not s or s.startswith('#'):
                    continue
                if line.startswith(_TSV_HEADER_PREFIXES):
                    continue
                if tname == 'shader_map.tsv':
                    cols = line.rstrip('\r\n').split('\t')
                    if len(cols) > 4 and cols[0].endswith('.bin'):
                        return True
                    continue
                return True
    except OSError:
        return False
    return False


class _Quota:
    """Unified entry and byte budget across file staging, hardlinking and shader archive packing."""

    def __init__(self, max_entries=SEED_MAX_ENTRIES, max_bytes=SEED_MAX_BYTES):
        self.max_entries = int(max_entries)
        self.max_bytes = int(max_bytes)
        self.used_entries = 0
        self.used_bytes = 0

    def charge(self, entries, nbytes, label=''):
        if entries < 0 or nbytes < 0:
            raise ValueError(f'negative quota charge for {label}')
        if entries > self.max_entries - self.used_entries:
            raise ValueError(f'seed entry quota exceeded ({self.max_entries} max) at {label}')
        if nbytes > self.max_bytes - self.used_bytes:
            raise ValueError(f'seed byte quota exceeded ({self.max_bytes} bytes max) at {label}')
        self.used_entries += entries
        self.used_bytes += nbytes


def default_seed_root():
    """Returns the persistent build seed cache root, honoring DM_SEED_CACHE_DIR when set."""
    override = os.environ.get('DM_SEED_CACHE_DIR', '').strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    home = os.path.expanduser('~')
    if sys.platform == 'darwin':
        return os.path.join(home, 'Library', 'Application Support', 'nxnative', 'build-seeds')
    if sys.platform in ('win32', 'cygwin') or os.name == 'nt':
        local_app_data = os.environ.get('LOCALAPPDATA', '').strip()
        if local_app_data:
            return os.path.join(local_app_data, 'nxnative', 'build-seeds')
        return os.path.join(home, '.local', 'share', 'nxnative', 'build-seeds')
    xdg = os.environ.get('XDG_DATA_HOME', '').strip()
    if xdg:
        return os.path.join(xdg, 'nxnative', 'build-seeds')
    return os.path.join(home, '.local', 'share', 'nxnative', 'build-seeds')


def _validate_title_id(title_id):
    if not isinstance(title_id, str):
        raise ValueError(f'invalid title_id: {title_id!r}')
    tid = title_id.strip().upper()
    if not _TID_RE.fullmatch(tid):
        raise ValueError(f'invalid 16-hex title_id: {title_id!r}')
    return tid


def _default_base_title_id(tid):
    return tid[:13] + '000'


def _norm_chain(chain_val):
    """Normalizes 'b-<hex>' or '<hex>' to raw '<hex>' (empty string when absent)."""
    if not chain_val:
        return ''
    s = str(chain_val).strip()
    if s.startswith('b-'):
        s = s[2:]
    return s


def _chain_tag(chain_val):
    """Formats a chain value as 'b-<hex>' (empty string when absent)."""
    raw = _norm_chain(chain_val)
    return f'b-{raw}' if raw else ''


def _validate_rel_path(rel_path, label='path'):
    if not isinstance(rel_path, str) or not rel_path:
        raise ValueError(f'empty relative path in {label}')
    if rel_path.startswith(('/', '\\')) or '\\' in rel_path or ':' in rel_path or '\0' in rel_path:
        raise ValueError(f'unsafe relative path {rel_path!r} in {label}')
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in rel_path):
        raise ValueError(f'non-UTF-8 surrogate in path {rel_path!r} in {label}')
    parts = rel_path.split('/')
    if any(part in ('', '.', '..') for part in parts):
        raise ValueError(f'unsafe path segment in {rel_path!r} in {label}')
    return parts


def _pid_alive(pid):
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return False
        return True


def _sweep_stale_temp_dirs(seed_root, tid=None):
    if not os.path.isdir(seed_root) or os.path.islink(seed_root):
        return
    try:
        entries = list(os.scandir(seed_root))
    except OSError:
        return
    for entry in entries:
        m = _STALE_TMP_RE.fullmatch(entry.name)
        if not m:
            continue
        entry_tid, _kind, pid_str = m.group(1), m.group(2), m.group(3)
        if tid and entry_tid != tid:
            continue
        try:
            pid = int(pid_str)
        except ValueError:
            continue
        if not _pid_alive(pid):
            if entry.is_symlink():
                try:
                    os.unlink(entry.path)
                except OSError:
                    pass
            else:
                shutil.rmtree(entry.path, ignore_errors=True)


def _assert_not_overlapping_dirs(src_dir, dst_dir):
    src_real = os.path.realpath(src_dir)
    dst_parent_real = os.path.realpath(os.path.dirname(os.path.abspath(dst_dir)))
    dst_real = os.path.join(dst_parent_real, os.path.basename(os.path.abspath(dst_dir)))
    if os.path.exists(dst_dir):
        dst_real = os.path.realpath(dst_dir)
    try:
        common = os.path.commonpath([src_real, dst_real])
    except ValueError:
        return
    if common == src_real or common == dst_real:
        raise ValueError(f'refusing recursive directory copy between {src_dir} and {dst_dir}')


def _link_or_copy_file(src, dst, quota):
    src_path = os.fspath(src)
    dst_path = os.fspath(dst)
    st = os.lstat(src_path)
    if _is_symlink_or_reparse(src_path, st):
        raise ValueError(f'symlink forbidden in build seed input: {src_path}')
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f'non-regular file forbidden in build seed input: {src_path}')
    quota.charge(1, st.st_size, src_path)

    parent = os.path.dirname(dst_path)
    if os.path.islink(parent):
        raise ValueError(f'symlink parent forbidden: {parent}')
    os.makedirs(parent, exist_ok=True)

    if os.path.lexists(dst_path):
        if os.path.islink(dst_path) or os.path.isdir(dst_path):
            raise ValueError(f'refusing to overwrite directory or symlink: {dst_path}')
        os.unlink(dst_path)

    try:
        os.link(src_path, dst_path)
        return
    except OSError:
        pass

    tmp_dst = f'{dst_path}.part.{os.getpid()}'
    if os.path.islink(tmp_dst):
        raise ValueError(f'symlink temporary path forbidden: {tmp_dst}')
    try:
        with open(src_path, 'rb') as fin, open(tmp_dst, 'wb') as fout:
            while True:
                buf = fin.read(COPY_CHUNK)
                if not buf:
                    break
                fout.write(buf)
        try:
            os.chmod(tmp_dst, stat.S_IMODE(st.st_mode))
        except OSError:
            pass
        os.replace(tmp_dst, dst_path)
    except BaseException:
        try:
            os.unlink(tmp_dst)
        except OSError:
            pass
        raise


def _stage_tree(src_dir, dst_dir, quota, allow_subdirs=True, skip_names=(), skip_symlinks=(), _ancestors=None):
    src_path = os.fspath(src_dir)
    dst_path = os.fspath(dst_dir)
    st = os.lstat(src_path)
    if _is_symlink_or_reparse(src_path, st):
        raise ValueError(f'symlink directory forbidden: {src_path}')
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError(f'expected directory: {src_path}')
    if _ancestors is None:
        _assert_not_overlapping_dirs(src_path, dst_path)
        _ancestors = set()
    dev_ino = _dir_loop_key(src_path, st)
    if dev_ino in _ancestors:
        raise ValueError(f'recursive directory cycle detected at {src_path}')
    next_ancestors = _ancestors | {dev_ino}

    if os.path.islink(dst_path):
        raise ValueError(f'symlink destination forbidden: {dst_path}')
    os.makedirs(dst_path, exist_ok=True)
    quota.charge(1, 0, src_path)

    with os.scandir(src_path) as it:
        entries = sorted(it, key=lambda e: e.name)

    for entry in entries:
        name = entry.name
        if entry.is_symlink() or _is_symlink_or_reparse(entry.path):
            if name in skip_symlinks:
                continue
            raise ValueError(f'symlink forbidden inside tree: {entry.path}')
        if name in ('.DS_Store',) or '.tmp' in name or name in skip_names:
            continue
        _validate_rel_path(name, src_path)
        target = os.path.join(dst_path, name)
        if entry.is_dir(follow_symlinks=False):
            if not allow_subdirs:
                raise ValueError(f'unexpected subdirectory inside flat folder: {entry.path}')
            _stage_tree(entry.path, target, quota, allow_subdirs=True, skip_names=skip_names, _ancestors=next_ancestors)
        elif entry.is_file(follow_symlinks=False):
            _link_or_copy_file(entry.path, target, quota)
        else:
            raise ValueError(f'unsupported special file in tree: {entry.path}')


def _verify_no_symlinks_or_unsafe_names(root_dir):
    """Walks root_dir without following symlinks and returns (ok, reason, total_bytes)."""
    st = os.lstat(root_dir)
    if _is_symlink_or_reparse(root_dir, st):
        return False, f'seed path is a symlink: {root_dir}', 0
    if not stat.S_ISDIR(st.st_mode):
        return False, f'seed path is not a directory: {root_dir}', 0
    total_bytes = 0
    total_entries = 0
    stack = [root_dir]
    visited = {_dir_loop_key(root_dir, st)}
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError as exc:
            return False, f'cannot scan {cur}: {exc}', total_bytes
        for entry in entries:
            total_entries += 1
            if total_entries > SEED_MAX_ENTRIES:
                return False, f'seed exceeds entry quota ({SEED_MAX_ENTRIES})', total_bytes
            try:
                _validate_rel_path(entry.name, cur)
            except ValueError as exc:
                return False, str(exc), total_bytes
            try:
                est = entry.stat(follow_symlinks=False)
            except OSError as exc:
                return False, f'cannot stat {entry.path}: {exc}', total_bytes
            if entry.is_symlink() or _is_symlink_or_reparse(entry.path, est):
                return False, f'symlink forbidden inside seed: {entry.path}', total_bytes
            if stat.S_ISDIR(est.st_mode):
                # Re-stat directories via os.lstat: Windows DirEntry.stat(follow_symlinks=False)
                # returns (0, 0) for st_dev/st_ino from WIN32_FIND_DATA.
                try:
                    lst = os.lstat(entry.path)
                except OSError as exc:
                    return False, f'cannot stat {entry.path}: {exc}', total_bytes
                if _is_symlink_or_reparse(entry.path, lst):
                    return False, f'symlink forbidden inside seed: {entry.path}', total_bytes
                if not stat.S_ISDIR(lst.st_mode):
                    return False, f'special file forbidden inside seed: {entry.path}', total_bytes
                key = _dir_loop_key(entry.path, lst)
                if key in visited:
                    return False, f'directory loop inside seed: {entry.path}', total_bytes
                visited.add(key)
                stack.append(entry.path)
            elif stat.S_ISREG(est.st_mode):
                if est.st_size > SEED_MAX_BYTES - total_bytes:
                    return False, f'seed exceeds byte quota ({SEED_MAX_BYTES})', total_bytes
                total_bytes += est.st_size
            else:
                return False, f'special file forbidden inside seed: {entry.path}', total_bytes
    return True, None, total_bytes


def _dir_has_visible_files(path):
    if not os.path.isdir(path) or os.path.islink(path):
        return False
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if entry.name.startswith('.') or '.tmp' in entry.name:
                        continue
                    if entry.is_symlink():
                        return False
                    if entry.is_file(follow_symlinks=False):
                        return True
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
        except OSError:
            return False
    return False


_SHADER_PKG_MAGIC = b'BTCDBTCD'
_SHADER_PKG_ZERO_KEY = b'\x00' * 8
_SHADER_PKG_SCAN_CHUNK = 1024 * 1024
_SHADER_PKG_UNKEYED_SAMPLE = 64


def _inspect_shader_pkg_bin_file(bin_path):
    """Returns 'keyed', 'unkeyed', or 'empty' for one split shader .bin package."""
    try:
        st = os.lstat(bin_path)
    except OSError:
        return 'empty'
    if not stat.S_ISREG(st.st_mode) or st.st_size < 16:
        return 'empty'
    zero_records = 0
    tail = b''
    try:
        f, fst = _open_regular_nofollow(bin_path)
    except (OSError, ValueError):
        return 'empty'
    if fst.st_size < 16:
        f.close()
        return 'empty'
    try:
        with f:
            while True:
                chunk = f.read(_SHADER_PKG_SCAN_CHUNK)
                if not chunk:
                    break
                buf = tail + chunk
                start = 0
                tail = b''
                while True:
                    pos = buf.find(_SHADER_PKG_MAGIC, start)
                    if pos == -1:
                        tail = buf[-15:] if len(buf) > 15 else buf
                        break
                    if pos + 16 > len(buf):
                        tail = buf[pos:]
                        break
                    if buf[pos + 8:pos + 16] != _SHADER_PKG_ZERO_KEY:
                        return 'keyed'
                    zero_records += 1
                    if zero_records >= _SHADER_PKG_UNKEYED_SAMPLE:
                        return 'unkeyed'
                    start = pos + 8
    except OSError:
        return 'empty'
    return 'unkeyed' if zero_records > 0 else 'empty'


def inspect_shader_pkg_keys(pkg_dir):
    """Classifies shader/pkg/*.bin records as 'keyed', 'unkeyed', or 'empty'."""
    if not pkg_dir or not os.path.isdir(pkg_dir) or os.path.islink(pkg_dir):
        return 'empty'
    saw_keyed = False
    stack = [pkg_dir]
    visited = set()
    while stack:
        cur = stack.pop()
        try:
            cur_st = os.lstat(cur)
        except OSError:
            continue
        if _is_symlink_or_reparse(cur, cur_st):
            continue
        loop_key = _dir_loop_key(cur, cur_st)
        if loop_key in visited:
            continue
        visited.add(loop_key)
        try:
            with os.scandir(cur) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        sub_dirs = []
        for entry in entries:
            name = entry.name
            if name.startswith('.') or '.tmp' in name:
                continue
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                sub_dirs.append(entry.path)
            elif entry.is_file(follow_symlinks=False) and name.endswith('.bin'):
                state = _inspect_shader_pkg_bin_file(entry.path)
                if state == 'unkeyed':
                    return 'unkeyed'
                if state == 'keyed':
                    saw_keyed = True
        for sd in reversed(sub_dirs):
            stack.append(sd)
    return 'keyed' if saw_keyed else 'empty'


def shader_pkg_has_unkeyed_records(pkg_dir):
    """Returns True if any split shader .bin under pkg_dir holds legacy zero-keyed records."""
    return inspect_shader_pkg_keys(pkg_dir) == 'unkeyed'


def _extract_shader_pkg_bin_keys(bin_path):
    """Returns set of 16-hex lowercase non-zero keys found in BTCDBTCD headers of one .bin file."""
    keys = set()
    try:
        st = os.lstat(bin_path)
    except OSError:
        return keys
    if not stat.S_ISREG(st.st_mode) or st.st_size < 16:
        return keys
    try:
        f, fst = _open_regular_nofollow(bin_path)
    except (OSError, ValueError):
        return keys
    if fst.st_size < 16:
        f.close()
        return keys
    tail = b''
    try:
        with f:
            while True:
                chunk = f.read(_SHADER_PKG_SCAN_CHUNK)
                if not chunk:
                    break
                buf = tail + chunk
                start = 0
                tail = b''
                while True:
                    pos = buf.find(_SHADER_PKG_MAGIC, start)
                    if pos == -1:
                        tail = buf[-15:] if len(buf) > 15 else buf
                        break
                    if pos + 16 > len(buf):
                        tail = buf[pos:]
                        break
                    raw_key = buf[pos + 8:pos + 16]
                    if raw_key != _SHADER_PKG_ZERO_KEY:
                        keys.add(raw_key.hex())
                    start = pos + 16
    except OSError:
        return keys
    return keys


def shader_pkg_keys(pkg_dir):
    """Returns set of 16-hex lowercase non-zero shader keys across all regular .bin files in pkg_dir."""
    out = set()
    if not pkg_dir or not os.path.isdir(pkg_dir) or os.path.islink(pkg_dir):
        return out
    stack = [pkg_dir]
    visited = set()
    while stack:
        cur = stack.pop()
        try:
            cur_st = os.lstat(cur)
        except OSError:
            continue
        if _is_symlink_or_reparse(cur, cur_st):
            continue
        loop_key = _dir_loop_key(cur, cur_st)
        if loop_key in visited:
            continue
        visited.add(loop_key)
        try:
            with os.scandir(cur) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        sub_dirs = []
        for entry in entries:
            name = entry.name
            if name.startswith('.') or '.tmp' in name or entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                sub_dirs.append(entry.path)
            elif entry.is_file(follow_symlinks=False) and name.endswith('.bin'):
                out.update(_extract_shader_pkg_bin_keys(entry.path))
        for sd in reversed(sub_dirs):
            stack.append(sd)
    return out


def _collect_shader_pkg_bins(pkg_dir):
    """Safely collects normalized relative paths of regular .bin files under pkg_dir."""
    out = set()
    if not pkg_dir or not os.path.isdir(pkg_dir) or os.path.islink(pkg_dir):
        return out
    base_abs = os.path.abspath(pkg_dir)
    stack = [pkg_dir]
    visited = set()
    while stack:
        cur = stack.pop()
        try:
            cur_st = os.lstat(cur)
        except OSError:
            continue
        if _is_symlink_or_reparse(cur, cur_st):
            continue
        loop_key = _dir_loop_key(cur, cur_st)
        if loop_key in visited:
            continue
        visited.add(loop_key)
        try:
            with os.scandir(cur) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        sub_dirs = []
        for entry in entries:
            name = entry.name
            if name.startswith('.') or '.tmp' in name or entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                sub_dirs.append(entry.path)
            elif entry.is_file(follow_symlinks=False) and name.endswith('.bin'):
                rel = os.path.relpath(os.path.abspath(entry.path), base_abs).replace('\\', '/')
                out.add(rel)
        for sd in reversed(sub_dirs):
            stack.append(sd)
    return out


def _referenced_shader_bins(map_path):
    """Returns sorted unique .bin paths referenced by a shader_map.tsv file."""
    refs = set()
    if not map_path:
        return []
    mp = os.fspath(map_path)
    if not os.path.isfile(mp) or os.path.islink(mp):
        return []
    try:
        with open(mp, 'r', encoding='utf-8', errors='replace') as f:
            for ln in f:
                s = ln.strip()
                if not s or s.startswith('#'):
                    continue
                cols = ln.rstrip('\r\n').split('\t')
                if len(cols) > 4 and cols[0].endswith('.bin'):
                    refs.add(cols[0])
    except OSError:
        return []
    return sorted(refs)


def inspect_shader_pkg_files(pkg_dir, map_path=None):
    """Checks whether shader/pkg contains .bin files and all .bin names referenced by map_path."""
    bins = _collect_shader_pkg_bins(pkg_dir)
    missing = []
    for raw_ref in _referenced_shader_bins(map_path):
        norm = raw_ref.replace('\\', '/')
        if not norm or norm.startswith('/') or ':' in norm or '..' in norm.split('/'):
            missing.append(raw_ref)
            continue
        if norm not in bins:
            missing.append(raw_ref)
    return {
        'has_bins': bool(bins),
        'bin_files': sorted(bins),
        'missing_bins': missing,
    }


def _shader_map_digest(map_path):
    """Computes a normalized digest over data rows of a shader_map.tsv file."""
    mp = os.fspath(map_path)
    if not mp or not os.path.isfile(mp) or os.path.islink(mp):
        return None
    h = hashlib.sha256()
    try:
        with open(mp, 'r', encoding='utf-8', errors='replace') as f:
            for ln in f:
                s = ln.strip()
                if not s or s.startswith('#'):
                    continue
                cols = ln.rstrip('\r\n').split('\t')
                if len(cols) > 4 and cols[0].endswith('.bin'):
                    h.update(('\t'.join(cols) + '\n').encode('utf-8'))
    except OSError:
        return None
    return h.hexdigest()


def shader_maps_match(map_a, map_b):
    """Returns True when two shader_map.tsv files hold identical split data rows."""
    da = _shader_map_digest(map_a)
    db = _shader_map_digest(map_b)
    return da is not None and db is not None and da == db


def shader_map_keys_split(map_path):
    """Returns (non_rt_keys, rt_keys) of 16-hex shader keys listed in a shader_map.tsv file, matching dmsh_build.py RT_KEYS."""
    mp = os.fspath(map_path) if map_path else ''
    if not mp or not os.path.isfile(mp) or os.path.islink(mp):
        return set(), set()
    all_keys = set()
    rt_keys = set()
    try:
        with open(mp, 'r', encoding='utf-8', errors='replace') as f:
            for ln in f:
                s = ln.strip()
                if not s or s.startswith('#'):
                    continue
                cols = ln.rstrip('\r\n').split('\t')
                if len(cols) > 4 and cols[0].endswith('.bin') and re.fullmatch(r'[0-9a-f]{16}', cols[3]):
                    all_keys.add(cols[3])
                    if cols[2] in ('rt', 'raytracing'):
                        rt_keys.add(cols[3])
    except OSError:
        return set(), set()
    return all_keys - rt_keys, rt_keys


def verify_unstamped_shader_image(lib_path, known_keys, target_plat=None, rt_keys=()):
    """Verifies an unstamped shader library is a sealed .img (no sibling loose folder),
    belongs strictly to non-empty shader_map keys with full-build compiled coverage, and matches target_plat."""
    rt_set = set(rt_keys or ())
    non_rt_keys = set(known_keys or ()) - rt_set
    if not non_rt_keys and not rt_set:
        return False
    folder = shader_lib.folder_of(lib_path)
    img = shader_lib.image_of(lib_path)
    if not os.path.isfile(img) or os.path.islink(img) or os.path.lexists(folder):
        return False
    lib_v = shader_lib.view(lib_path)
    try:
        names = [n for n in romfs.os.listdir(lib_v) if not n.startswith('.') and '.tmp' not in n]
    except OSError:
        return False
    names_set = set(names)
    has_rt_lib = 'rt_library_b.metallib' in names_set
    if bool(rt_set) != has_rt_lib:
        return False

    base_keys = set()
    metallib_keys = set()
    json_keys = set()
    for fn in names:
        if len(fn) == 27 and fn.endswith('_b.metallib') and re.fullmatch(r'[0-9a-f]{16}', fn[:-11]):
            k = fn[:-11]
            base_keys.add(k)
            metallib_keys.add(k)
        elif (
            len(fn) == 28
            and fn[16:18] == '_b'
            and fn[18] in 'xfpv'
            and fn.endswith('.metallib')
            and re.fullmatch(r'[0-9a-f]{16}', fn[:16])
        ):
            metallib_keys.add(fn[:16])
        elif len(fn) == 23 and fn.endswith('_b.json') and re.fullmatch(r'[0-9a-f]{16}', fn[:-7]):
            json_keys.add(fn[:-7])

    all_16_keys = metallib_keys | json_keys
    if not (all_16_keys <= non_rt_keys):
        return False

    if non_rt_keys:
        max_missing = 0 if len(non_rt_keys) <= 4 else (len(non_rt_keys) // 20)
        min_required = len(non_rt_keys) - max_missing
        json_only = sorted(json_keys - metallib_keys)
        if len(metallib_keys) + len(json_only) < min_required:
            return False
        compiled_keys = set(metallib_keys)
        remaining = len(json_only)
        for k in json_only:
            remaining -= 1
            try:
                meta = json.loads((lib_v / f'{k}_b.json').read_text(encoding='utf-8', errors='replace'))
            except Exception:
                return False
            if isinstance(meta, dict) and (meta.get('gs_slice') or meta.get('chain_metal_cut')):
                compiled_keys.add(k)
            if len(compiled_keys) + remaining < min_required:
                return False
        if not compiled_keys:
            return False
        if len(non_rt_keys) <= 4:
            if len(compiled_keys) < len(non_rt_keys):
                return False
        elif len(compiled_keys) * 20 < len(non_rt_keys) * 19:
            return False

    expected_rep_len = len(non_rt_keys) + (1 if rt_set else 0)
    if '_b_build.json' in names_set:
        try:
            rep = json.loads((lib_v / '_b_build.json').read_text(encoding='utf-8', errors='replace'))
            if not isinstance(rep, list) or len(rep) != expected_rep_len:
                return False
        except Exception:
            return False

    plat_jsons = [f'{k}_b.json' for k in sorted(json_keys & metallib_keys)]
    if 'rt_library_b.json' in names_set:
        plat_jsons.append('rt_library_b.json')
    for k in sorted(json_keys - metallib_keys):
        plat_jsons.append(f'{k}_b.json')
    if target_plat in ('ios', 'mac') and plat_jsons:
        checked_plat = False
        saw_cut_only = False
        for jn in plat_jsons:
            try:
                meta = json.loads((lib_v / jn).read_text(encoding='utf-8', errors='replace'))
            except Exception:
                return False
            if not isinstance(meta, dict):
                return False
            if meta.get('chain_metal_cut') or meta.get('gs_slice'):
                saw_cut_only = True
                continue
            cm = str(meta.get('chain_metal') or '').lower()
            if not cm:
                continue
            is_ios = ('iphoneos' in cm) or ('ios' in cm)
            is_mac = ('macosx' in cm) or ('macos' in cm)
            if target_plat == 'ios' and (is_mac or not is_ios):
                return False
            if target_plat == 'mac' and (is_ios or not is_mac):
                return False
            checked_plat = True
            break
        if saw_cut_only and not checked_plat:
            return False
    return True


def _normalize_romfs_identity(val):
    if val is None:
        return None
    if isinstance(val, dict):
        if 'size' not in val or 'index' not in val:
            return None
        title = str(val.get('title', '')).strip()
        ver = str(val.get('version', '')).strip()
        build = str(val.get('build', '')).strip()
        return f"{romfs_image.ID_MAGIC} title={title} version={ver} build={build} size={int(val['size'])} index={val['index']}"
    s = str(val).strip()
    if not s:
        return None
    romfs_image.parse_identity(s)
    return s


def _utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _highest_version_dir(extract_root, allow_patched=False):
    if not extract_root or not os.path.isdir(extract_root) or os.path.islink(extract_root):
        return None, None
    best = None
    try:
        with os.scandir(extract_root) as it:
            for entry in it:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
                m = _VER_RE.fullmatch(entry.name)
                if m and os.path.isdir(os.path.join(entry.path, 'ExeFS')):
                    ver_num = int(m.group(1))
                    if best is None or ver_num > best[0]:
                        best = (ver_num, entry.name, entry.path)
    except OSError:
        return None, None
    if best is not None:
        return best[1], best[2]
    if allow_patched:
        try:
            with os.scandir(extract_root) as it:
                for entry in it:
                    if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                        continue
                    if entry.name.startswith('patched_v'):
                        m = _VER_RE.fullmatch(entry.name[len('patched_'):])
                        if m:
                            ver_num = int(m.group(1))
                            if best is None or ver_num > best[0]:
                                best = (ver_num, entry.name[len('patched_'):], entry.path)
        except OSError:
            return None, None
        if best is not None:
            return best[1], best[2]
    return None, None


class _CompressStopped(Exception):
    """Internal control-flow signal raised when SIGTERM/SIGINT interrupts seed compression."""


class _CompressStopController:
    """Tracks cooperative stop state, active subprocess, and temporary file cleanup on signals."""

    def __init__(self):
        self.stopped = False
        self._lock = threading.Lock()
        self._proc = None
        self._tmp_paths = set()

    def request_stop(self):
        with self._lock:
            self.stopped = True
            proc = self._proc
        if proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass

    def check(self):
        if self.stopped:
            raise _CompressStopped('seed compression interrupted')

    def set_proc(self, proc):
        with self._lock:
            self._proc = proc
            stopped = self.stopped
        if stopped and proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass

    def add_tmp(self, path):
        with self._lock:
            self._tmp_paths.add(path)

    def discard_tmp(self, path):
        with self._lock:
            self._tmp_paths.discard(path)

    def cleanup_tmps(self):
        with self._lock:
            paths = list(self._tmp_paths)
            self._tmp_paths.clear()
        for p in paths:
            try:
                if os.path.lexists(p) and not os.path.islink(p):
                    os.unlink(p)
            except OSError:
                pass


def _find_zstd_cli():
    return shutil.which('zstd')


def _zstd_backend():
    """Returns ('pep784'|'zstandard'|'cli', handle) in priority order, or None."""
    for mod_name in ('compression.zstd', 'backports.zstd'):
        try:
            mod = importlib.import_module(mod_name)
            if hasattr(mod, 'ZstdFile') or hasattr(mod, 'open'):
                return ('pep784', mod)
        except ImportError:
            continue
    try:
        mod = importlib.import_module('zstandard')
        if hasattr(mod, 'ZstdCompressor') and hasattr(mod, 'ZstdDecompressor'):
            return ('zstandard', mod)
    except ImportError:
        pass
    cli = _find_zstd_cli()
    if cli:
        return ('cli', cli)
    return None


def zstd_available():
    """Returns True if any streaming zstd compressor/decompressor backend is available."""
    return _zstd_backend() is not None


def _open_regular_nofollow(path):
    """Opens a regular file without following symlinks, verifying non-reparse regular file."""
    p = os.fspath(path)
    st = os.lstat(p)
    if _is_symlink_or_reparse(p, st):
        raise ValueError(f'symlink forbidden: {p}')
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f'non-regular file forbidden: {p}')
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(p, flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise ValueError(f'non-regular file forbidden: {p}')
        return os.fdopen(fd, 'rb'), fst
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def _zstd_prepare_output_path(dst_tmp_path, level):
    if isinstance(level, bool) or not isinstance(level, int) or not (1 <= level <= 22):
        raise ValueError(f'invalid zstd compression level: {level!r}')
    backend = _zstd_backend()
    if backend is None:
        raise RuntimeError('zstd compression is unavailable')
    dst_p = os.fspath(dst_tmp_path)
    if os.path.lexists(dst_p):
        if os.path.islink(dst_p) or os.path.isdir(dst_p):
            raise ValueError(f'unsafe temporary output path: {dst_p}')
        os.unlink(dst_p)
    return backend, dst_p


_ZSTD_STOP_SLICE = 256 << 10


def _iter_stop_slices(chunk_iter, stop_ctrl):
    for chunk in chunk_iter:
        if stop_ctrl is not None:
            stop_ctrl.check()
        if not chunk:
            continue
        if stop_ctrl is not None and len(chunk) > _ZSTD_STOP_SLICE:
            mv = memoryview(chunk)
            for off in range(0, len(mv), _ZSTD_STOP_SLICE):
                stop_ctrl.check()
                yield mv[off:off + _ZSTD_STOP_SLICE]
        else:
            yield chunk


def _zstd_write_python_chunks(kind, handle, dst_p, chunk_iter, level, stop_ctrl=None):
    with open(dst_p, 'wb') as raw_out:
        if kind == 'pep784':
            zfile_cls = getattr(handle, 'ZstdFile', None) or handle.open
            with zfile_cls(raw_out, 'wb', level=level) as zout:
                for sub in _iter_stop_slices(chunk_iter, stop_ctrl):
                    zout.write(sub)
        else:
            cctx = handle.ZstdCompressor(level=level)
            with cctx.stream_writer(raw_out, closefd=False) as writer:
                for sub in _iter_stop_slices(chunk_iter, stop_ctrl):
                    writer.write(sub)
        if stop_ctrl is not None:
            stop_ctrl.check()
        raw_out.flush()
        os.fsync(raw_out.fileno())


def _zstd_compress_chunks(chunk_iter, dst_tmp_path, level=3, stop_ctrl=None):
    """Streams chunks from chunk_iter directly through zstd compression into dst_tmp_path."""
    backend, dst_p = _zstd_prepare_output_path(dst_tmp_path, level)
    kind, handle = backend
    if stop_ctrl is not None:
        stop_ctrl.add_tmp(dst_p)
    try:
        if kind == 'cli':
            if stop_ctrl is not None:
                stop_ctrl.check()
            cmd = [handle, f'-{level}', '-q', '-f', '-o', dst_p, '-']
            popen_kw = {}
            if os.name == 'nt':
                popen_kw['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                **popen_kw,
            )
            if stop_ctrl is not None:
                stop_ctrl.set_proc(proc)
            try:
                try:
                    for chunk in chunk_iter:
                        if stop_ctrl is not None:
                            stop_ctrl.check()
                        if chunk:
                            proc.stdin.write(chunk)
                    proc.stdin.close()
                    proc.stdin = None
                except BrokenPipeError:
                    pass
                while True:
                    if stop_ctrl is not None and stop_ctrl.stopped:
                        proc.terminate()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=2)
                        raise _CompressStopped('seed compression interrupted')
                    try:
                        rc = proc.wait(timeout=0.05)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                err = proc.stderr.read() if proc.stderr else b''
                if stop_ctrl is not None:
                    stop_ctrl.check()
                if rc != 0:
                    raise OSError(f'zstd CLI compression failed (rc={rc}): {err.decode("utf-8", "replace").strip()}')
            except BaseException:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
                raise
            finally:
                if proc.stdin:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
                if proc.stderr:
                    proc.stderr.close()
                if stop_ctrl is not None:
                    stop_ctrl.set_proc(None)
        else:
            _zstd_write_python_chunks(kind, handle, dst_p, chunk_iter, level, stop_ctrl=stop_ctrl)
    except BaseException:
        try:
            if os.path.lexists(dst_p) and not os.path.islink(dst_p):
                os.unlink(dst_p)
        except OSError:
            pass
        if stop_ctrl is not None:
            stop_ctrl.discard_tmp(dst_p)
        raise


def _zstd_compress_stream(src_path, dst_tmp_path, level=3, stop_ctrl=None):
    """Streams src_path through zstd compression into dst_tmp_path using bounded chunks."""
    backend, dst_p = _zstd_prepare_output_path(dst_tmp_path, level)
    kind, handle = backend
    if stop_ctrl is not None:
        stop_ctrl.add_tmp(dst_p)
    try:
        fin, _ = _open_regular_nofollow(src_path)
        if kind == 'cli':
            fin.close()
            if stop_ctrl is not None:
                stop_ctrl.check()
            cmd = [handle, f'-{level}', '-q', '-f', '-o', dst_p, '--', os.fspath(src_path)]
            popen_kw = {}
            if os.name == 'nt':
                popen_kw['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **popen_kw)
            if stop_ctrl is not None:
                stop_ctrl.set_proc(proc)
            try:
                while True:
                    if stop_ctrl is not None and stop_ctrl.stopped:
                        proc.terminate()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=2)
                        raise _CompressStopped('seed compression interrupted')
                    try:
                        rc = proc.wait(timeout=0.05)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                err = proc.stderr.read() if proc.stderr else b''
                if stop_ctrl is not None:
                    stop_ctrl.check()
                if rc != 0:
                    raise OSError(f'zstd CLI compression failed (rc={rc}): {err.decode("utf-8", "replace").strip()}')
            finally:
                if proc.stderr:
                    proc.stderr.close()
                if stop_ctrl is not None:
                    stop_ctrl.set_proc(None)
        else:
            with fin:
                _zstd_write_python_chunks(
                    kind,
                    handle,
                    dst_p,
                    iter(lambda: fin.read(_ZSTD_CHUNK), b''),
                    level,
                    stop_ctrl=stop_ctrl,
                )
    except BaseException:
        try:
            if os.path.lexists(dst_p) and not os.path.islink(dst_p):
                os.unlink(dst_p)
        except OSError:
            pass
        if stop_ctrl is not None:
            stop_ctrl.discard_tmp(dst_p)
        raise


def _zstd_verify_and_decompress_stream(
    src_zst_path,
    dst_path=None,
    expected_size=None,
    expected_magic=None,
    max_bytes=SEED_MAX_BYTES,
    stop_ctrl=None,
    allow_trailer=False,
):
    """Streams and verifies a zstd archive, optionally writing the decompressed output atomically."""
    backend = _zstd_backend()
    if backend is None:
        raise RuntimeError('zstd decompression is unavailable')
    kind, handle = backend

    fin, fst = _open_regular_nofollow(src_zst_path)
    if fst.st_size == 0:
        fin.close()
        raise ValueError(f'empty zstd archive: {src_zst_path}')

    dst_p = os.fspath(dst_path) if dst_path is not None else None
    tmp_dst = None
    out_f = None
    if dst_p is not None:
        parent = os.path.dirname(os.path.abspath(dst_p))
        if os.path.islink(parent):
            fin.close()
            raise ValueError(f'symlink parent forbidden: {parent}')
        os.makedirs(parent, exist_ok=True)
        tmp_dst = f'{dst_p}.part.{os.getpid()}'
        if os.path.islink(tmp_dst):
            fin.close()
            raise ValueError(f'symlink temporary path forbidden: {tmp_dst}')
        out_f = open(tmp_dst, 'wb')

    total = 0
    head_buf = bytearray()
    magic_len = len(expected_magic) if expected_magic else 0
    check_romfs_head = (expected_magic == romfs_image.MAGIC)
    capture_len = romfs.HEAD.size if check_romfs_head else magic_len
    romfs_head = None
    try:
        def _consume(chunk):
            nonlocal total, romfs_head
            if stop_ctrl is not None:
                stop_ctrl.check()
            if max_bytes is not None and len(chunk) > max_bytes - total:
                raise ValueError(f'decompressed zstd payload exceeds byte quota ({max_bytes} bytes): {src_zst_path}')
            if capture_len and len(head_buf) < capture_len:
                need = capture_len - len(head_buf)
                prev_len = len(head_buf)
                head_buf.extend(chunk[:need])
                if magic_len and prev_len < magic_len <= len(head_buf) and bytes(head_buf[:magic_len]) != expected_magic:
                    raise ValueError(f'invalid decompressed magic in {src_zst_path}: expected {expected_magic!r}')
                if check_romfs_head and romfs_head is None and len(head_buf) == romfs.HEAD.size:
                    magic, off, size, count = romfs.HEAD.unpack(bytes(head_buf[:romfs.HEAD.size]))
                    if (
                        magic != romfs_image.MAGIC
                        or not (0 < count <= 0xffffffff)
                        or count > SEED_MAX_ENTRIES + 1
                        or off < romfs.HEAD.size
                        or size < count * romfs.ENT.size
                    ):
                        raise ValueError(f'truncated or invalid RomFS header bounds in decompressed {src_zst_path}')
                    if max_bytes is not None and (off > max_bytes or size > max_bytes - off):
                        raise ValueError(
                            f'decompressed zstd payload exceeds byte quota ({max_bytes} bytes): {src_zst_path}'
                        )
                    declared_end = off + size
                    if dst_p is not None:
                        try:
                            free_b = shutil.disk_usage(os.path.dirname(os.path.abspath(dst_p))).free
                        except OSError:
                            free_b = None
                        if free_b is not None and declared_end > free_b:
                            raise OSError(
                                errno.ENOSPC,
                                f'insufficient disk space for {src_zst_path}: {free_b} bytes free, need {declared_end} bytes',
                            )
                    romfs_head = (off, size, count, declared_end)
            if romfs_head is not None and not allow_trailer:
                declared_end = romfs_head[3]
                if len(chunk) > declared_end - total:
                    raise ValueError(
                        f'decompressed zstd payload exceeds declared RomFS bounds ({declared_end} bytes): {src_zst_path}'
                    )
            total += len(chunk)
            if out_f is not None:
                out_f.write(chunk)

        if kind == 'cli':
            fin.close()
            if stop_ctrl is not None:
                stop_ctrl.check()
            popen_kw = {}
            if os.name == 'nt':
                popen_kw['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
            proc = subprocess.Popen(
                [handle, '-d', '-q', '-c', '--', os.fspath(src_zst_path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                **popen_kw,
            )
            if stop_ctrl is not None:
                stop_ctrl.set_proc(proc)
            try:
                while True:
                    if stop_ctrl is not None and stop_ctrl.stopped:
                        proc.terminate()
                        raise _CompressStopped('seed decompression interrupted')
                    chunk = proc.stdout.read(_ZSTD_CHUNK)
                    if not chunk:
                        break
                    _consume(chunk)
                err = proc.stderr.read() if proc.stderr else b''
                rc = proc.wait()
                if stop_ctrl is not None:
                    stop_ctrl.check()
                if rc != 0:
                    raise ValueError(
                        f'corrupt or truncated zstd stream {src_zst_path} (rc={rc}): '
                        f'{err.decode("utf-8", "replace").strip()}'
                    )
            except BaseException:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
                raise
            finally:
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                if stop_ctrl is not None:
                    stop_ctrl.set_proc(None)
        elif kind == 'pep784':
            with fin:
                zfile_cls = getattr(handle, 'ZstdFile', None) or handle.open
                with zfile_cls(fin, 'rb') as zin:
                    while True:
                        chunk = zin.read(_ZSTD_CHUNK)
                        if not chunk:
                            break
                        _consume(chunk)
        else:
            with fin:
                dctx = handle.ZstdDecompressor()
                with dctx.stream_reader(fin, read_across_frames=True, closefd=False) as reader:
                    while True:
                        chunk = reader.read(_ZSTD_CHUNK)
                        if not chunk:
                            break
                        _consume(chunk)

        if magic_len and bytes(head_buf[:magic_len]) != expected_magic:
            raise ValueError(f'truncated header in decompressed {src_zst_path}')
        if check_romfs_head:
            if len(head_buf) < romfs.HEAD.size or romfs_head is None:
                raise ValueError(f'truncated RomFS header in decompressed {src_zst_path}')
            off, size, count, declared_end = romfs_head
            if (
                off > total
                or size > total - off
                or count > size // romfs.ENT.size
                or (not allow_trailer and total != declared_end)
            ):
                raise ValueError(f'truncated or invalid RomFS header bounds in decompressed {src_zst_path}')
        if expected_size is not None and total != expected_size:
            raise ValueError(
                f'decompressed size mismatch for {src_zst_path}: got {total} bytes, expected {expected_size}'
            )

        if out_f is not None:
            out_f.flush()
            out_f.close()
            out_f = None
            os.replace(tmp_dst, dst_p)
            tmp_dst = None
        return total
    except BaseException:
        if out_f is not None:
            try:
                out_f.close()
            except OSError:
                pass
        if tmp_dst and os.path.lexists(tmp_dst):
            try:
                os.unlink(tmp_dst)
            except OSError:
                pass
        raise


def _lib_folder_of(lib):
    s = os.fspath(lib)
    if s.endswith('.img.zst'):
        return s[:-8]
    if s.endswith('.img'):
        return s[:-4]
    return s


def _resolve_lib_for_read(lib_path, tmp_dir, quota):
    """Resolves a shader library path preferring valid .img.zst over .img over folder.
    Decompresses .img.zst into tmp_dir enforcing quota and DMROMFS1 + RomFS index validation."""
    raw_p = os.fspath(lib_path)
    folder = _lib_folder_of(raw_p)
    zst_p = folder + '.img.zst'
    img_p = folder + '.img'

    for cand in (folder, img_p, zst_p):
        if os.path.islink(cand) or _is_symlink_or_reparse(cand, os.lstat(cand) if os.path.lexists(cand) else None):
            raise ValueError(f'symlink forbidden in shader library: {cand}')

    if raw_p.endswith('.img.zst') or os.path.isfile(zst_p):
        target_zst = raw_p if raw_p.endswith('.img.zst') else zst_p
        if os.path.isfile(target_zst):
            os.makedirs(tmp_dir, exist_ok=True)
            fd, dec_img = tempfile.mkstemp(prefix='dec_', suffix='.img', dir=tmp_dir)
            os.close(fd)
            try:
                budget = max(0, quota.max_bytes - quota.used_bytes)
                _zstd_verify_and_decompress_stream(
                    target_zst,
                    dst_path=dec_img,
                    expected_magic=romfs_image.MAGIC,
                    max_bytes=budget,
                )
                romfs.Image(dec_img)
                return dec_img
            except BaseException:
                try:
                    if os.path.lexists(dec_img):
                        os.unlink(dec_img)
                except OSError:
                    pass
                if not raw_p.endswith('.img.zst') and os.path.isfile(img_p):
                    return img_p
                raise

    if os.path.isfile(img_p):
        return img_p
    return raw_p


@contextlib.contextmanager
def _open_shader_lib_view(lib_path, quota):
    """Context manager yielding a shader_lib.view(...) supporting .img.zst, .img, and folder."""
    raw_p = os.fspath(lib_path)
    folder = _lib_folder_of(raw_p)
    zst_p = folder + '.img.zst'
    if raw_p.endswith('.img.zst') or os.path.isfile(zst_p):
        with tempfile.TemporaryDirectory(prefix='msl_zst_view_') as td:
            resolved = _resolve_lib_for_read(raw_p, td, quota)
            yield shader_lib.view(resolved)
    else:
        yield shader_lib.view(raw_p)


def _stream_pack_shader_lib_to_zst(files_spec, zst_tmp_path, level=3):
    """Streams a DMROMFS1 shader library directly into zstd without writing an uncompressed .img to disk."""
    names = sorted(n.encode('utf-8') for n in files_spec)
    ents = []
    items = []
    off = romfs.HEAD.size
    for name_b in names:
        name_s = name_b.decode('utf-8')
        src_spec, expected_size = files_spec[name_s]
        pad = -off % shader_lib.ALIGN
        off += pad
        ents.append((name_b, off, expected_size))
        items.append((name_s, pad, src_spec, expected_size))
        off += expected_size

    pool = bytearray()
    idx = bytearray(romfs.ENT.pack(1, len(names), 0, 0, 0, 0))
    for name_b, a, b in ents:
        idx += romfs.ENT.pack(a, b, len(pool), len(name_b), 1, 0)
        pool += name_b

    head_bytes = romfs.HEAD.pack(romfs.MAGIC, off, len(idx) + len(pool), len(names) + 1)
    total_raw_size = off + len(idx) + len(pool)
    img_paths = sorted({src._image.path for _, _, src, _ in items if isinstance(src, romfs._Entry)})

    def _iter_chunks():
        with romfs.reuse_descriptors(img_paths) if img_paths else contextlib.nullcontext():
            yield head_bytes
            for name_s, pad, src_spec, expected_size in items:
                if pad:
                    yield b'\0' * pad
                if isinstance(src_spec, bytes):
                    if len(src_spec) != expected_size:
                        raise ValueError(f'size mismatch for {name_s}: expected {expected_size}, got {len(src_spec)}')
                    if src_spec:
                        yield src_spec
                    continue
                if isinstance(src_spec, romfs._Entry):
                    fin = io.BufferedReader(romfs._File(src_spec._image, src_spec._k), _ZSTD_CHUNK)
                else:
                    fin, fst = _open_regular_nofollow(src_spec)
                    if fst.st_size != expected_size:
                        fin.close()
                        raise ValueError(
                            f'file changed while archiving {name_s}: expected {expected_size}, got {fst.st_size}'
                        )
                read_n = 0
                with fin:
                    while True:
                        chunk = fin.read(_ZSTD_CHUNK)
                        if not chunk:
                            break
                        read_n += len(chunk)
                        if read_n > expected_size:
                            raise ValueError(f'file grew while archiving {name_s}: expected {expected_size}')
                        yield chunk
                if read_n != expected_size:
                    raise ValueError(
                        f'file truncated while archiving {name_s}: expected {expected_size}, got {read_n}'
                    )
            yield bytes(idx)
            if pool:
                yield bytes(pool)

    _zstd_compress_chunks(_iter_chunks(), zst_tmp_path, level=level)
    return total_raw_size


def _pack_metal_sources_one(src_lib_path, dst_img_path, quota, extra_lib_path=None):
    """Packs a single b-<chain> folder, .img, or .img.zst into dst_img_path (.img.zst when zstd is
    available, else .img), keeping *.metal/*.json/*.tsv and 0-byte *_bx/*_bf placeholders."""
    sources = [src_lib_path]
    if extra_lib_path:
        sources.append(extra_lib_path)

    files_spec = {}
    with contextlib.ExitStack() as stack:
        for cur_src in sources:
            folder = _lib_folder_of(os.fspath(cur_src))
            img_file = folder + '.img'
            zst_file = folder + '.img.zst'
            for cand in (folder, img_file, zst_file):
                if os.path.islink(cand) or _is_symlink_or_reparse(cand, os.lstat(cand) if os.path.lexists(cand) else None):
                    raise ValueError(f'symlink forbidden in Mac shader cache: {cur_src}')
            if os.path.isdir(folder):
                with os.scandir(folder) as it:
                    for entry in it:
                        if entry.is_symlink() or _is_symlink_or_reparse(entry.path):
                            raise ValueError(f'symlink forbidden in Mac shader folder: {entry.path}')
                        if not entry.name.startswith('.') and '.tmp' not in entry.name:
                            _validate_rel_path(entry.name, folder)

            lib = stack.enter_context(_open_shader_lib_view(cur_src, quota))
            if not lib.is_dir():
                continue
            with romfs.os.scandir(lib) as it:
                dir_entries = sorted(it, key=lambda e: e.name)
            for entry in dir_entries:
                name = entry.name
                if name.startswith('.') or '.tmp' in name or name in files_spec:
                    continue
                _validate_rel_path(name, str(cur_src))
                if '/' in name:
                    raise ValueError(f'nested path forbidden inside shader library: {name}')
                if not isinstance(entry, romfs._Entry):
                    if entry.is_symlink() or _is_symlink_or_reparse(entry.path):
                        raise ValueError(f'symlink forbidden in Mac shader folder: {entry.path}')
                est = entry.stat(follow_symlinks=False)
                if not isinstance(entry, romfs._Entry) and _is_symlink_or_reparse(entry.path, est):
                    raise ValueError(f'symlink forbidden in Mac shader folder: {entry.path}')
                if not stat.S_ISREG(est.st_mode):
                    raise ValueError(f'non-regular file forbidden in shader library: {entry.path}')
                if name.endswith(('.metal', '.json', '.tsv')):
                    fsize = est.st_size
                    quota.charge(1, fsize, name)
                    src_ref = entry if isinstance(entry, romfs._Entry) else entry.path
                    files_spec[name] = (src_ref, fsize)
                elif name.endswith(('_bx.metallib', '_bf.metallib')):
                    quota.charge(1, 0, name)
                    files_spec[name] = (b'', 0)
        if not files_spec:
            return False

        dst_raw = os.fspath(dst_img_path)
        if dst_raw.endswith('.img.zst'):
            raw_target = dst_raw[:-4]
            zst_target = dst_raw
        else:
            raw_target = dst_raw
            zst_target = dst_raw + '.zst'

        os.makedirs(os.path.dirname(raw_target), exist_ok=True)
        if _zstd_backend() is not None:
            zst_tmp = f'{zst_target}.tmp'
            try:
                raw_size = _stream_pack_shader_lib_to_zst(files_spec, zst_tmp, level=3)
                _zstd_verify_and_decompress_stream(
                    zst_tmp,
                    dst_path=None,
                    expected_size=raw_size,
                    expected_magic=romfs_image.MAGIC,
                    max_bytes=max(quota.max_bytes, raw_size),
                )
                os.replace(zst_tmp, zst_target)
            finally:
                try:
                    if os.path.lexists(zst_tmp) and not os.path.islink(zst_tmp):
                        os.unlink(zst_tmp)
                except OSError:
                    pass
        else:
            write_map = {
                n: (src.path if isinstance(src, romfs._Entry) else src)
                for n, (src, _sz) in files_spec.items()
            }
            shader_lib.write(write_map, raw_target)
    return True


def _discover_b_libs_in_dir(parent_dir, include_zst=False):
    """Returns sorted unique b-<chain> base names present as folders, .img, or (optionally) .img.zst."""
    if not parent_dir or not os.path.isdir(parent_dir) or os.path.islink(parent_dir):
        return []
    found = set()
    with os.scandir(parent_dir) as it:
        for entry in it:
            if entry.is_symlink():
                raise ValueError(f'symlink forbidden inside shader directory: {entry.path}')
            if entry.name.startswith('.') or '.tmp' in entry.name:
                continue
            if entry.is_dir(follow_symlinks=False) and entry.name.startswith('b-'):
                found.add(entry.name)
            elif entry.is_file(follow_symlinks=False) and entry.name.startswith('b-'):
                if entry.name.endswith('.img'):
                    found.add(entry.name[:-4])
                elif include_zst and entry.name.endswith('.img.zst'):
                    found.add(entry.name[:-8])
    return sorted(found)


def _stage_metal_sources(mac_shader_dir, work_dir, chain, staging_dir, quota, extra_msl_dir=None, gfx_api='nvn'):
    """Builds metal-sources/b-<chain>.img.zst (falling back to .img without zstd) inside staging_dir.
    Returns inferred raw chain string if discovered."""
    src = os.fspath(mac_shader_dir) if mac_shader_dir else os.path.join(work_dir, 'shader', 'cache')
    if not src:
        return _norm_chain(chain)
    if os.path.islink(src):
        raise ValueError(f'symlink forbidden for mac_shader_dir: {src}')

    if gfx_api != 'nvn':
        return ''

    target_tag = _chain_tag(chain)
    metal_out_root = os.path.join(staging_dir, 'metal-sources')
    inferred_chain = _norm_chain(chain)

    def _extra_for(b_tag):
        if not extra_msl_dir or not os.path.isdir(extra_msl_dir) or os.path.islink(extra_msl_dir):
            return None
        cand = os.path.join(extra_msl_dir, b_tag)
        if os.path.isdir(cand) or os.path.isfile(cand + '.img') or os.path.isfile(cand + '.img.zst'):
            return cand
        return None

    # Case 1: src directly names a shader library (.img / .img.zst file, folder_of+.img, or flat library folder)
    src_folder = _lib_folder_of(src)
    src_base = os.path.basename(os.path.normpath(src_folder))
    if (
        os.path.isfile(src)
        or os.path.isfile(src_folder + '.img')
        or os.path.isfile(src_folder + '.img.zst')
        or src_base.startswith('b-')
    ):
        out_tag = src_base if src_base.startswith('b-') else (target_tag or 'b-unknown')
        if not inferred_chain and out_tag.startswith('b-'):
            inferred_chain = _norm_chain(out_tag)
        _pack_metal_sources_one(src, os.path.join(metal_out_root, f'{out_tag}.img'), quota, _extra_for(out_tag))
        return inferred_chain

    if not os.path.isdir(src):
        return inferred_chain

    # Check if src itself is a flat directory directly holding *.metal files (custom test fixture)
    with os.scandir(src) as it:
        entries = sorted(it, key=lambda e: e.name)
    for entry in entries:
        if entry.is_symlink():
            raise ValueError(f'symlink forbidden in {src}: {entry.path}')
    if any(e.is_file(follow_symlinks=False) and e.name.endswith('.metal') for e in entries):
        out_tag = target_tag or 'b-default'
        _pack_metal_sources_one(src, os.path.join(metal_out_root, f'{out_tag}.img'), quota, _extra_for(out_tag))
        return inferred_chain

    # Case 2: multi-program p<N>/ directories under src
    prog_dirs = [e for e in entries if e.is_dir(follow_symlinks=False) and _PROG_RE.fullmatch(e.name)]
    if prog_dirs:
        for pe in prog_dirs:
            b_names = _discover_b_libs_in_dir(pe.path, include_zst=True)
            chosen = [target_tag] if (target_tag and target_tag in b_names) else b_names
            for b_name in chosen:
                if not inferred_chain:
                    inferred_chain = _norm_chain(b_name)
                _pack_metal_sources_one(
                    os.path.join(pe.path, b_name),
                    os.path.join(metal_out_root, pe.name, f'{b_name}.img'),
                    quota,
                )
        return inferred_chain

    # Case 3: parent cache directory containing b-<chain> folders and/or b-<chain>.img[.zst] files
    b_names = set(_discover_b_libs_in_dir(src, include_zst=True))
    if extra_msl_dir and os.path.isdir(extra_msl_dir) and not os.path.islink(extra_msl_dir):
        b_names.update(_discover_b_libs_in_dir(extra_msl_dir, include_zst=True))
    sorted_b = sorted(b_names)
    chosen = [target_tag] if (target_tag and target_tag in sorted_b) else sorted_b
    for b_name in chosen:
        if not inferred_chain:
            inferred_chain = _norm_chain(b_name)
        _pack_metal_sources_one(
            os.path.join(src, b_name),
            os.path.join(metal_out_root, f'{b_name}.img'),
            quota,
            _extra_for(b_name),
        )
    return inferred_chain


def _stage_shader_ios(ios_src_dir, chain, staging_dir, quota, gfx_api='nvn'):
    """Stages shader/ios/ into staging_dir (packing loose b-<chain> folders into b-<chain>.img if needed)."""
    dst_ios = os.path.join(staging_dir, 'shader', 'ios')
    os.makedirs(dst_ios, exist_ok=True)
    inferred_chain = _norm_chain(chain)
    if not ios_src_dir or not os.path.exists(ios_src_dir):
        return inferred_chain
    if os.path.islink(ios_src_dir):
        raise ValueError(f'symlink forbidden for shader/ios source: {ios_src_dir}')

    if os.path.isfile(ios_src_dir):
        base = os.path.basename(ios_src_dir)
        _validate_rel_path(base, ios_src_dir)
        if base.startswith('b-') and base.endswith('.img') and not inferred_chain:
            inferred_chain = _norm_chain(base[:-4])
        _link_or_copy_file(ios_src_dir, os.path.join(dst_ios, base), quota)
        return inferred_chain

    with os.scandir(ios_src_dir) as it:
        entries = sorted(it, key=lambda e: e.name)

    b_dirs = {}
    b_imgs = {}
    for entry in entries:
        if entry.is_symlink():
            raise ValueError(f'symlink forbidden inside shader/ios: {entry.path}')
        name = entry.name
        if name in ('.DS_Store',) or '.tmp' in name:
            continue
        _validate_rel_path(name, ios_src_dir)
        if entry.is_dir(follow_symlinks=False) and name.startswith('b-'):
            b_dirs[name] = entry.path
        elif entry.is_file(follow_symlinks=False) and name.startswith('b-') and name.endswith('.img'):
            b_imgs[name[:-4]] = entry.path
        elif entry.is_dir(follow_symlinks=False):
            if _PROG_RE.fullmatch(name) and not inferred_chain:
                sub_b = _discover_b_libs_in_dir(entry.path)
                if sub_b:
                    inferred_chain = _norm_chain(sub_b[0])
            _stage_tree(entry.path, os.path.join(dst_ios, name), quota, allow_subdirs=True)
        elif entry.is_file(follow_symlinks=False):
            _link_or_copy_file(entry.path, os.path.join(dst_ios, name), quota)

    if gfx_api != 'nvn':
        return ''

    target_tag = _chain_tag(chain)
    all_b = sorted(set(b_dirs) | set(b_imgs))
    chosen_b = [target_tag] if (target_tag and target_tag in all_b) else all_b
    for b_name in chosen_b:
        if not inferred_chain:
            inferred_chain = _norm_chain(b_name)
        if b_name in b_imgs and b_name not in b_dirs:
            _link_or_copy_file(b_imgs[b_name], os.path.join(dst_ios, f'{b_name}.img'), quota)
        else:
            # Merge folder + optional sibling .img into compact b-<chain>.img inside seed
            lib = shader_lib.view(os.path.join(ios_src_dir, b_name))
            files_map = {}
            if b_name in b_dirs:
                with os.scandir(b_dirs[b_name]) as sub_it:
                    for sub_e in sub_it:
                        if sub_e.is_symlink():
                            raise ValueError(f'symlink forbidden in {b_dirs[b_name]}: {sub_e.path}')
                        if not sub_e.name.startswith('.') and '.tmp' not in sub_e.name:
                            _validate_rel_path(sub_e.name, b_dirs[b_name])
            with romfs.os.scandir(lib) as sub_it:
                ios_entries = sorted(sub_it, key=lambda e: e.name)
            for entry in ios_entries:
                fname = entry.name
                if fname.startswith('.') or '.tmp' in fname:
                    continue
                _validate_rel_path(fname, b_name)
                if not isinstance(entry, romfs._Entry) and (entry.is_symlink() or _is_symlink_or_reparse(entry.path)):
                    raise ValueError(f'symlink forbidden in {b_name}: {entry.path}')
                est = entry.stat(follow_symlinks=False)
                if not isinstance(entry, romfs._Entry) and _is_symlink_or_reparse(entry.path, est):
                    raise ValueError(f'symlink forbidden in {b_name}: {entry.path}')
                if not stat.S_ISREG(est.st_mode):
                    raise ValueError(f'non-regular file forbidden in {b_name}: {entry.path}')
                quota.charge(1, est.st_size, fname)
                files_map[fname] = entry.path
            if files_map:
                shader_lib.write(files_map, os.path.join(dst_ios, f'{b_name}.img'))
    return inferred_chain


def _read_game_tsv_kv(tsv_path):
    kv = {}
    if not tsv_path or not os.path.isfile(tsv_path) or os.path.islink(tsv_path):
        return kv
    try:
        with open(tsv_path, 'r', encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()
    except OSError:
        return kv
    kv['_header'] = '\n'.join(lines[:5])
    for line in lines:
        if not line or line.startswith('#'):
            continue
        parts = line.split('\t', 1)
        if len(parts) == 2:
            k, v = parts[0].strip(), parts[1].strip()
            if k not in kv:
                kv[k] = v
    return kv


def _read_game_tsv_build_versions(tsv_path):
    """Extracts all build version keys (e.g. {'v0', 'v851968'}) from a game.tsv file."""
    versions = set()
    if not tsv_path or not os.path.isfile(tsv_path) or os.path.islink(tsv_path):
        return versions
    try:
        with open(tsv_path, 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                if not line.strip() or line.lstrip().startswith('#'):
                    continue
                parts = line.split('\t')
                if len(parts) >= 2 and parts[0].strip() == 'build':
                    ver = parts[1].strip()
                    if ver:
                        versions.add(ver)
    except OSError:
        pass
    return versions


def _find_registered_profile_dir(tid, profile_id=''):
    games_dir = os.path.join(_REPO_ROOT, 'dm', 'games')
    if not os.path.isdir(games_dir):
        return None, None
    if profile_id:
        cand = os.path.join(games_dir, profile_id)
        if os.path.isdir(cand) and os.path.isfile(os.path.join(cand, 'game.tsv')):
            return profile_id, cand
    try:
        with os.scandir(games_dir) as it:
            for entry in sorted(it, key=lambda e: e.name):
                if not entry.is_dir(follow_symlinks=False) or entry.name.startswith('.'):
                    continue
                tsv = os.path.join(entry.path, 'game.tsv')
                kv = _read_game_tsv_kv(tsv)
                if kv.get('title_id', '').strip().upper() == tid:
                    return entry.name, entry.path
    except OSError:
        pass
    return None, None


def _has_valid_nvn_lib(dir_path):
    if not dir_path or not os.path.isdir(dir_path) or os.path.islink(dir_path):
        return False
    for b_tag in _discover_b_libs_in_dir(dir_path):
        if shader_lib.has_library(os.path.join(dir_path, b_tag)):
            return True
    return False


def _infer_gfx_api(
    explicit_api='',
    prof_kv=None,
    exefs_dir=None,
    shader_dirs=(),
    ios_dirs=(),
    capture_roots=(),
    profile_dirs=(),
):
    """Infers 'nvn', 'vulkan', or 'gl' from build artifacts, profile capture tables, or ExeFS symbols."""
    raw = str(explicit_api or (prof_kv or {}).get('gfx_api') or '').strip().lower()
    if raw in ('vulkan', 'gl'):
        return raw

    for d in ios_dirs:
        if d and os.path.isfile(os.path.join(d, 'vk', 'vk_shaders.metallib')):
            return 'vulkan'
        if d and os.path.isfile(os.path.join(d, 'gl', 'gl_shaders.metallib')):
            return 'gl'

    for d in shader_dirs:
        if d and os.path.isfile(os.path.join(d, 'vk', 'vk_shaders.metallib')):
            return 'vulkan'
        if d and os.path.isfile(os.path.join(d, 'gl', 'gl_shaders.metallib')):
            return 'gl'

    for c_root in capture_roots:
        if c_root and _dir_has_visible_files(os.path.join(c_root, 'vk_capture')):
            return 'vulkan'
        if c_root and _dir_has_visible_files(os.path.join(c_root, 'gl_capture')):
            return 'gl'

    for p_dir in profile_dirs:
        if p_dir and os.path.isfile(os.path.join(p_dir, 'vk_capture.tsv')):
            return 'vulkan'
        if p_dir and os.path.isfile(os.path.join(p_dir, 'gl_capture.tsv')):
            return 'gl'

    if any(_has_valid_nvn_lib(d) for d in list(ios_dirs) + list(shader_dirs)):
        return 'nvn'

    for d in shader_dirs:
        if d and _dir_has_visible_files(os.path.join(d, 'pkg')):
            return 'nvn'

    main_path = os.path.join(exefs_dir, 'main') if exefs_dir else None
    if main_path and os.path.isfile(main_path) and not os.path.islink(main_path):
        try:
            from dm.tools import nso as _nso_mod, nso_syms as _nso_syms
            with open(main_path, 'rb') as mf:
                raw_nso = mf.read()
            if raw_nso[:4] == b'NSO0':
                img = bytes(_nso_mod.load(raw_nso, main_path).image)
                imports = {s for s, defined, _ in _nso_syms.dynsyms(img) if not defined}
                vk = sum(1 for s in imports if re.match(r'vk[A-Z]', s) and s != 'vkGetInstanceProcAddr')
                named_vk = (
                    '_ZN2nn2ro12LookupSymbolEPmPKc' in imports
                    and not any(re.match(r'vk[A-Z]', s) for s in imports)
                    and all(m in img for m in (b'\0vkGetInstanceProcAddr\0', b'\0vkCreateInstance\0', b'\0vkCreateDevice\0'))
                )
                if (vk > 0 or named_vk) and 'nvnBootstrapLoader' not in imports:
                    return 'vulkan'
                own_glslc = (
                    'nvnBootstrapLoader' in imports
                    and 'glslcCompile' in imports
                    and bool(re.search(rb'#version [^\0]*\bvoid\s+main\s*\(', img))
                )
                has_gl_src = b'glShaderSource' in img or 'glShaderSource'.encode('utf-16-le') in img
                has_gl_fixed = any(
                    fn in imports or fn.encode() + b'\0' in img or (fn + '\0').encode('utf-16-le') in img
                    for fn in ('glVertexPointer', 'glMatrixMode', 'glEnableClientState')
                )
                if (
                    'nvnBootstrapLoader' not in imports
                    and 'eglCreateWindowSurface' in imports
                    and (has_gl_src or has_gl_fixed)
                    and not own_glslc
                ):
                    return 'gl'
        except Exception:
            pass

    return raw if raw in ('nvn', 'vulkan', 'gl') else 'nvn'


def _compute_inputs_digest(staging_dir, tid, pkg_ver, gfx_api, chain):
    h = hashlib.sha256()
    h.update(f'{tid}\0{pkg_ver}\0{gfx_api}\0{chain}\0'.encode('utf-8'))
    exefs_dir = os.path.join(staging_dir, 'ExeFS')
    if os.path.isdir(exefs_dir):
        for name in sorted(os.listdir(exefs_dir)):
            p = os.path.join(exefs_dir, name)
            if os.path.isfile(p) and not os.path.islink(p):
                st = os.stat(p)
                h.update(f'exefs:{name}:{st.st_size}\0'.encode('utf-8'))
                with open(p, 'rb') as f:
                    h.update(f.read(65536))
    return h.hexdigest()


def inspect_seed(seed_dir_or_root, title_id=None):
    """Validates a build seed directory and returns a structured status dict."""
    base_arg = os.fspath(seed_dir_or_root)
    expect_tid = None
    if title_id is not None:
        try:
            expect_tid = _validate_title_id(title_id)
        except ValueError as exc:
            return {
                'valid': False,
                'reason': str(exc),
                'seed': None,
                'path': base_arg,
                'size_bytes': 0,
                'has_exefs': False,
                'has_shader_pkg': False,
                'has_shader_ios': False,
                'has_metal_sources': False,
                'has_tables': False,
                'has_split_tables': False,
                'needs_chain_tables': False,
                'has_aoc': False,
            }
        cand_sub = os.path.join(base_arg, expect_tid)
        if os.path.lexists(os.path.join(base_arg, 'seed.json')) and not os.path.lexists(cand_sub):
            seed_dir = base_arg
        else:
            seed_dir = cand_sub
    else:
        seed_dir = base_arg

    abs_path = os.path.abspath(seed_dir)
    empty = {
        'valid': False,
        'reason': None,
        'seed': None,
        'path': abs_path,
        'size_bytes': 0,
        'has_exefs': False,
        'has_shader_pkg': False,
        'has_shader_ios': False,
        'has_metal_sources': False,
        'has_tables': False,
        'has_split_tables': False,
        'needs_chain_tables': False,
        'has_aoc': False,
    }

    if not os.path.lexists(seed_dir):
        empty['reason'] = f'seed directory does not exist: {abs_path}'
        return empty

    tree_ok, tree_reason, total_bytes = _verify_no_symlinks_or_unsafe_names(seed_dir)
    empty['size_bytes'] = total_bytes
    if not tree_ok:
        empty['reason'] = tree_reason
        return empty

    seed_json_path = os.path.join(seed_dir, 'seed.json')
    if not os.path.isfile(seed_json_path):
        empty['reason'] = f'missing seed.json in {abs_path}'
        return empty

    try:
        with open(seed_json_path, 'r', encoding='utf-8') as f:
            seed = json.load(f)
    except (OSError, ValueError) as exc:
        empty['reason'] = f'invalid seed.json: {exc}'
        return empty

    if not isinstance(seed, dict):
        empty['reason'] = 'seed.json root must be a JSON object'
        return empty
    if seed.get('schema') != SEED_SCHEMA_VERSION:
        empty['reason'] = f'unsupported seed schema: {seed.get("schema")!r}'
        return empty

    try:
        rec_tid = _validate_title_id(seed.get('title_id', ''))
    except ValueError as exc:
        empty['reason'] = str(exc)
        empty['seed'] = seed
        return empty

    if expect_tid and rec_tid != expect_tid:
        empty['reason'] = f'seed title_id {rec_tid} does not match expected {expect_tid}'
        empty['seed'] = seed
        return empty

    dir_base = os.path.basename(abs_path)
    if expect_tid is None and _TID_RE.fullmatch(dir_base.upper()) and dir_base.upper() != rec_tid:
        empty['reason'] = f'seed directory {dir_base} does not match seed title_id {rec_tid}'
        empty['seed'] = seed
        return empty

    exefs_dir = os.path.join(seed_dir, 'ExeFS')
    pkg_dir = os.path.join(seed_dir, 'shader', 'pkg')
    ios_dir = os.path.join(seed_dir, 'shader', 'ios')
    metal_dir = os.path.join(seed_dir, 'metal-sources')
    tables_dir = os.path.join(seed_dir, 'shader', 'tables')

    has_exefs = _dir_has_visible_files(exefs_dir)
    has_shader_pkg = _dir_has_visible_files(pkg_dir)
    shader_pkg_unkeyed = shader_pkg_has_unkeyed_records(pkg_dir) if has_shader_pkg else False
    has_shader_ios = _dir_has_visible_files(ios_dir)
    has_metal_sources = _dir_has_visible_files(metal_dir)
    c1_path = os.path.join(tables_dir, 'c1_full.tsv')
    cb_path = os.path.join(tables_dir, 'cb_extent.tsv')
    has_tables = (
        os.path.isfile(c1_path)
        and not os.path.islink(c1_path)
        and not _is_empty_table_placeholder(c1_path)
        and os.path.isfile(cb_path)
        and not os.path.islink(cb_path)
        and not _is_empty_table_placeholder(cb_path)
    )

    gfx_api = str(seed.get('gfx_api') or 'nvn').strip().lower()
    if gfx_api not in ('vulkan', 'gl'):
        healed_api = _infer_gfx_api(
            explicit_api=gfx_api,
            exefs_dir=exefs_dir,
            shader_dirs=(os.path.join(seed_dir, 'shader'),),
            ios_dirs=(ios_dir,),
            capture_roots=(os.path.join(seed_dir, 'captures'),),
        )
        if healed_api in ('vulkan', 'gl'):
            gfx_api = healed_api
            seed = dict(seed)
            seed['gfx_api'] = healed_api
            seed['chain'] = ''

    split_search_dirs = [tables_dir]
    seed_prof_root = os.path.join(seed_dir, 'profile')
    if os.path.isdir(seed_prof_root) and not os.path.islink(seed_prof_root):
        pid = str(seed.get('profile_id') or '').strip()
        if pid and os.path.isdir(os.path.join(seed_prof_root, pid)) and not os.path.islink(os.path.join(seed_prof_root, pid)):
            split_search_dirs.append(os.path.join(seed_prof_root, pid))
        else:
            try:
                with os.scandir(seed_prof_root) as it:
                    for pe in sorted(it, key=lambda e: e.name):
                        if pe.is_dir(follow_symlinks=False) and not pe.name.startswith('.'):
                            split_search_dirs.append(pe.path)
                            break
            except OSError:
                pass

    def _has_split_table(tname):
        for sdir in split_search_dirs:
            tp = os.path.join(sdir, tname)
            if not os.path.isfile(tp) or os.path.islink(tp) or _is_empty_table_placeholder(tp):
                continue
            if tname == 'shader_map.tsv':
                if _tsv_is_populated(tp, tname):
                    return True
            else:
                return True
        return False

    has_split_tables = (
        gfx_api == 'nvn'
        and _has_split_table('shader_map.tsv')
        and _has_split_table('shader_facts.tsv')
        and _has_split_table('shader_pairs.tsv')
    )
    needs_chain_tables = (gfx_api == 'nvn' and not has_tables)
    has_aoc = bool(seed.get('has_aoc', False))

    reason = None
    if not has_exefs:
        reason = 'missing or empty ExeFS directory'
    elif not os.path.isdir(pkg_dir):
        reason = 'missing shader/pkg directory'
    elif not os.path.isdir(ios_dir):
        reason = 'missing shader/ios directory'
    elif gfx_api == 'nvn' and not has_shader_ios and not has_metal_sources:
        reason = 'seed has neither shader/ios outputs nor metal-sources'

    return {
        'valid': reason is None,
        'reason': reason,
        'seed': seed,
        'path': abs_path,
        'size_bytes': total_bytes,
        'has_exefs': has_exefs,
        'has_shader_pkg': has_shader_pkg,
        'shader_pkg_unkeyed': shader_pkg_unkeyed,
        'has_shader_ios': has_shader_ios,
        'has_metal_sources': has_metal_sources,
        'has_tables': has_tables,
        'has_split_tables': has_split_tables,
        'needs_chain_tables': needs_chain_tables,
        'has_aoc': has_aoc,
    }


def save_seed(
    seed_root,
    title_id,
    meta,
    work_dir,
    mac_shader_dir=None,
    profile_dir=None,
    exefs_dir=None,
    control_path=None,
    icon_path=None,
    html_dir=None,
    jit_dir=None,
    *,
    _extra_ios_dir=None,
    _extra_tables_dir=None,
    _extra_control_path=None,
    from_seed=False,
):
    """Atomically stages, validates and publishes a Schema v1 build seed with rollback protection."""
    tid = _validate_title_id(title_id)
    root_path = os.fspath(seed_root)
    work_path = os.fspath(work_dir)
    if not root_path or '\0' in root_path:
        raise ValueError('invalid seed_root')
    if os.path.islink(root_path):
        raise ValueError(f'seed_root must not be a symlink: {root_path}')
    if os.path.exists(root_path) and not os.path.isdir(root_path):
        raise ValueError(f'seed_root is not a directory: {root_path}')
    if os.path.islink(work_path):
        raise ValueError(f'work_dir must not be a symlink: {work_path}')

    os.makedirs(root_path, exist_ok=True)
    root_abs = os.path.abspath(root_path)
    _sweep_stale_temp_dirs(root_abs, tid=tid)

    meta_in = dict(meta or {})
    pid = os.getpid()
    staging_dir = os.path.join(root_abs, f'.{tid}.staging.{pid}')
    old_dir = os.path.join(root_abs, f'.{tid}.old.{pid}')
    target_dir = os.path.join(root_abs, tid)

    if os.path.lexists(staging_dir):
        if os.path.islink(staging_dir):
            os.unlink(staging_dir)
        else:
            shutil.rmtree(staging_dir)

    quota = _Quota()
    had_backup = False
    try:
        os.makedirs(staging_dir, exist_ok=False)

        # 1. Determine pkg_ver and version extraction folder
        extract_root = os.path.join(work_path, 'extract')
        disc_ver, disc_ver_dir = _highest_version_dir(extract_root, allow_patched=True)
        pkg_ver = str(meta_in.get('pkg_ver') or disc_ver or 'v0').strip()
        _validate_rel_path(pkg_ver, 'pkg_ver')
        ver_dir = os.path.join(extract_root, pkg_ver)
        if not os.path.isdir(ver_dir) and disc_ver_dir:
            ver_dir = disc_ver_dir
        base_extract_dir = os.path.join(extract_root, 'base')

        # 2. Stage ExeFS/
        eff_exefs = os.fspath(exefs_dir) if exefs_dir else None
        if not eff_exefs:
            for cand in (
                os.path.join(ver_dir, 'ExeFS'),
                os.path.join(work_path, 'ExeFS'),
                os.path.join(base_extract_dir, 'ExeFS'),
            ):
                if os.path.isdir(cand):
                    eff_exefs = cand
                    break
        if not eff_exefs or not os.path.isdir(eff_exefs):
            raise ValueError(f'ExeFS directory not found for {tid} in {work_path}')
        _stage_tree(eff_exefs, os.path.join(staging_dir, 'ExeFS'), quota, allow_subdirs=False)
        if not _dir_has_visible_files(os.path.join(staging_dir, 'ExeFS')):
            raise ValueError(f'ExeFS directory is empty: {eff_exefs}')

        # 3. Stage optional control.nacp, icon.jpg, html/, jit/, and runtime captures
        eff_control = os.fspath(control_path) if control_path else None
        if not eff_control:
            for cand in (
                os.path.join(ver_dir, 'control.nacp'),
                os.path.join(base_extract_dir, 'control.nacp'),
                os.path.join(work_path, 'control.nacp'),
                os.fspath(_extra_control_path) if _extra_control_path else '',
            ):
                if cand and os.path.isfile(cand) and not os.path.islink(cand):
                    eff_control = cand
                    break
        if eff_control and os.path.exists(eff_control):
            _link_or_copy_file(eff_control, os.path.join(staging_dir, 'control.nacp'), quota)

        eff_icon = os.fspath(icon_path) if icon_path else None
        if not eff_icon:
            for cand in (
                os.path.join(ver_dir, 'icon.jpg'),
                os.path.join(base_extract_dir, 'icon.jpg'),
                os.path.join(work_path, 'icon.jpg'),
            ):
                if os.path.isfile(cand):
                    eff_icon = cand
                    break
        has_icon = False
        if eff_icon and os.path.exists(eff_icon):
            _link_or_copy_file(eff_icon, os.path.join(staging_dir, 'icon.jpg'), quota)
            has_icon = True

        eff_html = os.fspath(html_dir) if html_dir else None
        if not eff_html:
            for cand in (
                os.path.join(ver_dir, 'html'),
                os.path.join(base_extract_dir, 'html'),
                os.path.join(work_path, 'html'),
            ):
                if os.path.isdir(cand):
                    eff_html = cand
                    break
        has_html = False
        if eff_html and os.path.exists(eff_html) and _dir_has_visible_files(eff_html):
            _stage_tree(eff_html, os.path.join(staging_dir, 'html'), quota, allow_subdirs=True)
            has_html = True

        eff_jit = os.fspath(jit_dir) if jit_dir else None
        if not eff_jit:
            for cand in (os.path.join(ver_dir, 'jit'), os.path.join(work_path, 'jit')):
                if os.path.isdir(cand):
                    eff_jit = cand
                    break
        has_jit_dir = False
        if eff_jit and os.path.exists(eff_jit) and _dir_has_visible_files(eff_jit):
            _stage_tree(eff_jit, os.path.join(staging_dir, 'jit'), quota, allow_subdirs=True)
            has_jit_dir = True

        for cap_name in _OPTIONAL_CAPTURE_DIRS:
            cap_src = os.path.join(ver_dir, cap_name)
            if os.path.isdir(cap_src) and _dir_has_visible_files(cap_src):
                _stage_tree(cap_src, os.path.join(staging_dir, 'captures', cap_name), quota, allow_subdirs=True)

        # 4. Discover / stage optional derived or provisional profile/<gid>/
        profile_id = str(meta_in.get('profile_id') or '').strip()
        profile_kind = str(meta_in.get('profile_kind') or '').strip()
        explicit_profile_dir = os.fspath(profile_dir) if profile_dir else None
        eff_profile_dir = explicit_profile_dir
        discovered_work_prof = False
        if not eff_profile_dir and profile_kind != 'registered':
            work_prof_root = os.path.join(work_path, 'profile')
            if os.path.isdir(work_prof_root) and not os.path.islink(work_prof_root):
                with os.scandir(work_prof_root) as it:
                    pdirs = sorted(
                        (
                            e
                            for e in it
                            if e.is_dir(follow_symlinks=False)
                            and not e.name.startswith('.')
                            and os.path.isfile(os.path.join(e.path, 'game.tsv'))
                        ),
                        key=lambda e: (0 if e.name in (profile_id, tid) else 1, e.name),
                    )
                if pdirs:
                    eff_profile_dir = pdirs[0].path
                    discovered_work_prof = True
                    if not profile_id:
                        profile_id = pdirs[0].name

        reg_id, reg_dir = _find_registered_profile_dir(tid, profile_id=profile_id)
        if not reg_dir and discovered_work_prof and profile_id:
            reg_id, reg_dir = _find_registered_profile_dir(tid, profile_id='')
        reg_builds = _read_game_tsv_build_versions(os.path.join(reg_dir, 'game.tsv')) if reg_dir else set()

        prof_kv = {}
        explicit_kind = str(meta_in.get('profile_kind') or '').strip()
        if eff_profile_dir and os.path.exists(eff_profile_dir):
            if os.path.islink(eff_profile_dir):
                raise ValueError(f'symlink forbidden for profile_dir: {eff_profile_dir}')
            is_repo_profile = (
                reg_dir is not None
                and os.path.exists(reg_dir)
                and os.path.realpath(eff_profile_dir) == os.path.realpath(reg_dir)
            )
            eff_tsv = os.path.join(eff_profile_dir, 'game.tsv')
            eff_kv = _read_game_tsv_kv(eff_tsv)
            eff_hdr = eff_kv.get('_header', '')
            eff_builds = _read_game_tsv_build_versions(eff_tsv)
            if (
                discovered_work_prof
                and not is_repo_profile
                and explicit_kind != 'provisional'
                and 'Provisional game profile' in eff_hdr
                and reg_dir
                and pkg_ver in reg_builds
            ):
                eff_profile_dir = None
                profile_id = reg_id
                profile_kind = 'registered'
            elif eff_builds and pkg_ver not in eff_builds:
                if discovered_work_prof and reg_dir and pkg_ver in reg_builds:
                    eff_profile_dir = None
                    profile_id = reg_id
                    profile_kind = 'registered'
                else:
                    raise ValueError(
                        f'profile in {eff_profile_dir} describes {", ".join(sorted(eff_builds))}, '
                        f'which does not match package version {pkg_ver}'
                    )

        if eff_profile_dir and os.path.exists(eff_profile_dir):
            prof_kv = _read_game_tsv_kv(os.path.join(eff_profile_dir, 'game.tsv'))
            gid = profile_id or os.path.basename(os.path.normpath(eff_profile_dir))
            _validate_rel_path(gid, 'profile_id')
            profile_id = gid
            is_repo_profile = (
                reg_dir is not None
                and os.path.exists(reg_dir)
                and os.path.realpath(eff_profile_dir) == os.path.realpath(reg_dir)
            )
            if not profile_kind:
                hdr = prof_kv.get('_header', '')
                if is_repo_profile:
                    profile_kind = 'registered'
                elif 'Provisional game profile' in hdr:
                    profile_kind = 'provisional'
                elif 'Derived ' in hdr:
                    profile_kind = 'derived'
                else:
                    profile_kind = 'derived'
            if profile_kind in ('derived', 'provisional') or (not is_repo_profile and not reg_dir):
                dst_prof_dir = os.path.join(staging_dir, 'profile', gid)
                patches_cand = os.path.join(eff_profile_dir, 'patches.py')
                reg_patches = os.path.join(reg_dir, 'patches.py') if reg_dir else ''
                skip_prof_symlinks = (
                    ('patches.py',)
                    if (
                        os.path.islink(patches_cand)
                        and reg_patches
                        and os.path.isfile(reg_patches)
                        and not os.path.islink(reg_patches)
                        and os.path.normcase(os.path.realpath(patches_cand)) == os.path.normcase(os.path.realpath(reg_patches))
                    )
                    else ()
                )
                _stage_tree(eff_profile_dir, dst_prof_dir, quota, allow_subdirs=True, skip_symlinks=skip_prof_symlinks)
                dkey = eff_profile_dir.rstrip('/\\') + '.derived.key'
                if os.path.isfile(dkey) and not os.path.islink(dkey):
                    _link_or_copy_file(dkey, os.path.join(staging_dir, 'profile', f'{gid}.derived.key'), quota)
                dskey = eff_profile_dir.rstrip('/\\') + '.derived.split.key'
                if os.path.isfile(dskey) and not os.path.islink(dskey):
                    _link_or_copy_file(dskey, os.path.join(staging_dir, 'profile', f'{gid}.derived.split.key'), quota)
        elif reg_dir:
            prof_kv = _read_game_tsv_kv(os.path.join(reg_dir, 'game.tsv'))
            if not profile_id:
                profile_id = reg_id
            if not profile_kind:
                profile_kind = 'registered'
        else:
            if not profile_id:
                profile_id = tid.lower()
            if not profile_kind:
                profile_kind = 'registered'

        # 5. Stage shader/pkg/ and sibling stamps
        dst_shader = os.path.join(staging_dir, 'shader')
        dst_pkg = os.path.join(dst_shader, 'pkg')
        os.makedirs(dst_pkg, exist_ok=True)
        src_shader = os.path.join(work_path, 'shader')
        src_pkg = os.path.join(src_shader, 'pkg')
        if os.path.exists(src_pkg):
            _stage_tree(src_pkg, dst_pkg, quota, allow_subdirs=True)
        for stamp_name in ('pkg.key', 'pkg.outputs.key', 'pso_pairs.tsv', 'geo_pairs.tsv'):
            sp = os.path.join(src_shader, stamp_name)
            if os.path.exists(sp):
                _link_or_copy_file(sp, os.path.join(dst_shader, stamp_name), quota)

        # Check any existing seed for same pkg_ver so mac-only or Path A refreshes do not drop cached artifacts
        prev_seed = {}
        prev_seed_json = os.path.join(target_dir, 'seed.json')
        if os.path.isfile(prev_seed_json) and not os.path.islink(prev_seed_json):
            try:
                with open(prev_seed_json, 'r', encoding='utf-8') as pf:
                    cand_prev = json.load(pf)
                if isinstance(cand_prev, dict) and str(cand_prev.get('pkg_ver') or '') == pkg_ver:
                    prev_seed = cand_prev
            except (OSError, ValueError):
                prev_seed = {}

        # 6. Stage shader/ios/ and metal-sources/b-<chain>.img (or vk / gl Mac shader directories)
        ios_src = _extra_ios_dir
        if not ios_src:
            cand_ios = os.path.join(src_shader, 'ios')
            cand_legacy = os.path.join(work_path, 'build', 'ios', 'dmsh_b')
            prev_ios = os.path.join(target_dir, 'shader', 'ios')
            if _dir_has_visible_files(cand_ios) and not os.path.islink(cand_ios):
                ios_src = cand_ios
            elif _dir_has_visible_files(cand_legacy) and not os.path.islink(cand_legacy):
                ios_src = cand_legacy
            elif prev_seed and _dir_has_visible_files(prev_ios) and not os.path.islink(prev_ios):
                ios_src = prev_ios

        gfx_api = _infer_gfx_api(
            explicit_api=meta_in.get('gfx_api'),
            prof_kv=prof_kv,
            exefs_dir=os.path.join(staging_dir, 'ExeFS'),
            shader_dirs=(src_shader, mac_shader_dir, os.path.join(target_dir, 'shader') if prev_seed else None),
            ios_dirs=(ios_src, os.path.join(src_shader, 'ios'), os.path.join(target_dir, 'shader', 'ios') if prev_seed else None),
            capture_roots=(os.path.join(staging_dir, 'captures'), ver_dir),
            profile_dirs=(eff_profile_dir, reg_dir),
        )
        if gfx_api not in ('nvn', 'vulkan', 'gl'):
            gfx_api = 'nvn'

        raw_chain = _norm_chain(meta_in.get('chain')) if gfx_api == 'nvn' else ''

        inferred_ios_chain = _stage_shader_ios(ios_src, raw_chain, staging_dir, quota, gfx_api=gfx_api)
        if gfx_api == 'nvn' and not raw_chain and inferred_ios_chain:
            raw_chain = inferred_ios_chain

        if gfx_api == 'nvn':
            inferred_mac_chain = _stage_metal_sources(mac_shader_dir, work_path, raw_chain, staging_dir, quota, gfx_api=gfx_api)
            if not raw_chain and inferred_mac_chain:
                raw_chain = inferred_mac_chain
            staged_metal = os.path.join(staging_dir, 'metal-sources')
            prev_metal = os.path.join(target_dir, 'metal-sources')
            if (
                prev_seed
                and not _dir_has_visible_files(staged_metal)
                and os.path.isdir(prev_metal)
                and not os.path.islink(prev_metal)
                and _dir_has_visible_files(prev_metal)
            ):
                _stage_tree(prev_metal, staged_metal, quota, allow_subdirs=True)
            if not raw_chain:
                hdr_path = os.path.join(_REPO_ROOT, 'dm', 'gfx', 'nvn', 'dmsh_chain.h')
                if os.path.isfile(hdr_path):
                    try:
                        with open(hdr_path, 'r', encoding='utf-8', errors='replace') as hf:
                            m = re.search(r'#define\s+DMSH_CHAIN\s+"([^"]+)"', hf.read())
                            if m:
                                raw_chain = _norm_chain(m.group(1))
                    except OSError:
                        pass
        else:
            raw_chain = ''
            layer_sub = 'vk' if gfx_api == 'vulkan' else 'gl'
            src_layer = os.path.join(src_shader, layer_sub)
            mac_layer = os.path.join(mac_shader_dir, layer_sub) if mac_shader_dir else ''
            prev_layer = os.path.join(target_dir, 'shader', layer_sub)
            if _dir_has_visible_files(src_layer) and not os.path.islink(src_layer):
                _stage_tree(src_layer, os.path.join(dst_shader, layer_sub), quota, allow_subdirs=True)
            elif mac_layer and _dir_has_visible_files(mac_layer) and not os.path.islink(mac_layer):
                _stage_tree(mac_layer, os.path.join(dst_shader, layer_sub), quota, allow_subdirs=True)
            elif prev_seed and _dir_has_visible_files(prev_layer) and not os.path.islink(prev_layer):
                _stage_tree(prev_layer, os.path.join(dst_shader, layer_sub), quota, allow_subdirs=True)
            for key_cand in (
                os.path.join(src_shader, f'{layer_sub}.key'),
                os.path.join(target_dir, 'shader', f'{layer_sub}.key') if prev_seed else '',
            ):
                if key_cand and os.path.isfile(key_cand) and not os.path.islink(key_cand):
                    _link_or_copy_file(key_cand, os.path.join(dst_shader, f'{layer_sub}.key'), quota)
                    break

        # 7. Stage shader/tables/{c1_full.tsv, cb_extent.tsv} (and optional shader tables)
        dst_tables = os.path.join(dst_shader, 'tables')
        os.makedirs(dst_tables, exist_ok=True)
        table_search_dirs = []
        work_prof_cand = os.path.join(work_path, 'profile', profile_id) if profile_id else ''
        if work_prof_cand and os.path.isdir(work_prof_cand) and not os.path.islink(work_prof_cand):
            wp_builds = _read_game_tsv_build_versions(os.path.join(work_prof_cand, 'game.tsv'))
            if wp_builds and pkg_ver not in wp_builds:
                work_prof_cand = ''
        else:
            work_prof_cand = ''
        cand_table_dirs = [eff_profile_dir, work_prof_cand, _extra_tables_dir, os.path.join(src_shader, 'tables')]
        if profile_kind not in ('provisional', 'derived'):
            cand_table_dirs.append(reg_dir)
        for tdir in cand_table_dirs:
            if tdir and os.path.isdir(tdir) and not os.path.islink(tdir) and tdir not in table_search_dirs:
                table_search_dirs.append(tdir)

        for tname in (
            'c1_full.tsv',
            'cb_extent.tsv',
            'shader_map.tsv',
            'shader_map.tsv.conflicts.tsv',
            'shader_facts.tsv',
            'shader_pairs.tsv',
            'pso_pairs.tsv',
            'geo_pairs.tsv',
            'bf_want.tsv',
        ):
            chosen_t = None
            fallback_t = None
            for tdir in table_search_dirs:
                cand_t = os.path.join(tdir, tname)
                if os.path.isfile(cand_t) and not os.path.islink(cand_t) and not _is_empty_table_placeholder(cand_t):
                    if fallback_t is None:
                        fallback_t = cand_t
                    if _tsv_is_populated(cand_t, tname):
                        chosen_t = cand_t
                        break
            src_t = chosen_t or fallback_t
            if src_t is not None:
                _link_or_copy_file(src_t, os.path.join(dst_tables, tname), quota)

        if gfx_api == 'nvn' and raw_chain and profile_id:
            staged_ios_lib = os.path.join(dst_shader, 'ios', f'b-{raw_chain}')
            if shader_lib.has_library(staged_ios_lib) and not shader_lib.read_stamp(staged_ios_lib):
                want_prefix = f'# chain b-{raw_chain} inputs '
                table_digests = []
                for tname in ('c1_full.tsv', 'cb_extent.tsv'):
                    tp = os.path.join(dst_tables, tname)
                    if not os.path.isfile(tp) or os.path.islink(tp):
                        table_digests = []
                        break
                    try:
                        with open(tp, 'r', encoding='utf-8', errors='replace') as tf:
                            head_ln = tf.readline().rstrip('\r\n')
                    except OSError:
                        table_digests = []
                        break
                    if not head_ln.startswith(want_prefix):
                        table_digests = []
                        break
                    dig = head_ln[len(want_prefix):].split(' ', 1)[0].strip()
                    if not dig or dig == 'none':
                        table_digests = []
                        break
                    table_digests.append(dig)
                if len(table_digests) == 2 and table_digests[0] == table_digests[1]:
                    dst_map = os.path.join(dst_tables, 'shader_map.tsv')
                    non_rt_k, rt_k = shader_map_keys_split(dst_map) if _tsv_is_populated(dst_map, 'shader_map.tsv') else (set(), set())
                    if (non_rt_k or rt_k) and verify_unstamped_shader_image(staged_ios_lib, non_rt_k, target_plat='ios', rt_keys=rt_k):
                        stamp_len = len(shader_lib.stamp_bytes(profile_id, table_digests[0]))
                        quota.charge(1, stamp_len, os.path.join(staged_ios_lib, shader_lib.STAMP))
                        shader_lib.ensure_stamp(staged_ios_lib, profile_id, table_digests[0])

        # 8. Multi-program sub-builds (work/p1, work/p2, ...) if present
        programs_meta = list(meta_in.get('programs') or [])
        if os.path.isdir(work_path):
            with os.scandir(work_path) as it:
                sub_progs = sorted(
                    (e for e in it if e.is_dir(follow_symlinks=False) and _PROG_RE.fullmatch(e.name) and e.name != 'p0'),
                    key=lambda e: int(_PROG_RE.fullmatch(e.name).group(1)),
                )
            for pe in sub_progs:
                p_ver, p_ver_dir = _highest_version_dir(os.path.join(pe.path, 'extract'), allow_patched=True)
                if p_ver_dir and os.path.isdir(os.path.join(p_ver_dir, 'ExeFS')):
                    p_dst = os.path.join(staging_dir, 'programs', pe.name)
                    _stage_tree(os.path.join(p_ver_dir, 'ExeFS'), os.path.join(p_dst, 'ExeFS'), quota, allow_subdirs=False)
                    if os.path.isdir(os.path.join(pe.path, 'shader', 'pkg')):
                        _stage_tree(os.path.join(pe.path, 'shader', 'pkg'), os.path.join(p_dst, 'shader', 'pkg'), quota)
                    if os.path.isdir(os.path.join(pe.path, 'shader', 'ios')):
                        _stage_shader_ios(os.path.join(pe.path, 'shader', 'ios'), raw_chain, p_dst, quota)
                    if not any(p.get('index') == int(pe.name[1:]) for p in programs_meta if isinstance(p, dict)):
                        programs_meta.append({'index': int(pe.name[1:]), 'pkg_ver': p_ver or 'v0'})

        # 9. Resolve NACP metadata fallbacks and build seed.json
        staged_nacp = os.path.join(staging_dir, 'control.nacp')
        has_nacp = os.path.isfile(staged_nacp)
        nacp_langs = nacp.languages(staged_nacp) if has_nacp else []
        nacp_titles = nacp.names(staged_nacp) if has_nacp else {}
        langs_available = list(meta_in.get('langs_available') or nacp_langs or list(nacp_titles.keys()))
        default_lang = (
            'en-US' if 'en-US' in langs_available
            else ('en' if 'en' in langs_available else (langs_available[0] if langs_available else 'en-US'))
        )
        lang = str(meta_in.get('lang') or default_lang).strip()
        app_name = str(
            meta_in.get('app_name')
            or nacp_titles.get(lang)
            or (nacp.name(staged_nacp) if has_nacp else '')
            or prof_kv.get('name')
            or tid
        ).strip()
        app_version = str(
            meta_in.get('app_version')
            or (nacp.version(staged_nacp) if os.path.isfile(staged_nacp) else '')
            or ''
        ).strip()
        bundle_id = str(meta_in.get('bundle_id') or f'com.nxnative.g{tid.lower()}').strip()
        base_tid_raw = str(meta_in.get('base_title_id') or _default_base_title_id(tid)).strip().upper()
        base_title_id = base_tid_raw if _TID_RE.fullmatch(base_tid_raw) else _default_base_title_id(tid)

        is_multi_program = bool(
            meta_in.get('is_multi_program')
            or bool(programs_meta)
            or bool(prof_kv.get('programs'))
        )
        uses_jit = bool(meta_in.get('uses_jit') or has_jit_dir or prof_kv.get('jit') in ('1', 'true', 'yes'))
        is_from_seed = bool(from_seed or meta_in.get('from_seed'))
        has_aoc = bool(
            meta_in.get('has_aoc')
            or os.path.isdir(os.path.join(work_path, 'aoc'))
            or (is_from_seed and prev_seed and prev_seed.get('has_aoc'))
        )
        has_html = bool(meta_in.get('has_html') or has_html)
        has_icon = bool(meta_in.get('has_icon') or has_icon)

        romfs_id = _normalize_romfs_identity(meta_in.get('romfs_identity'))
        if romfs_id is None:
            for id_cand in (
                os.path.join(ver_dir, 'RomFS.img.id'),
                os.path.join(base_extract_dir, 'RomFS.img.id'),
                os.path.join(work_path, 'romfs.img.id'),
            ):
                if os.path.isfile(id_cand) and not os.path.islink(id_cand):
                    try:
                        with open(id_cand, 'r', encoding='utf-8') as idf:
                            romfs_id = _normalize_romfs_identity(idf.read())
                        if romfs_id:
                            break
                    except (OSError, ValueError):
                        pass
        if romfs_id is None and prev_seed:
            romfs_id = _normalize_romfs_identity(prev_seed.get('romfs_identity'))

        inputs_digest = str(
            meta_in.get('inputs_digest')
            or _compute_inputs_digest(staging_dir, tid, pkg_ver, gfx_api, raw_chain)
        ).strip()

        seed_record = {
            'schema': SEED_SCHEMA_VERSION,
            'title_id': tid,
            'base_title_id': base_title_id,
            'pkg_ver': pkg_ver,
            'app_name': app_name,
            'app_version': app_version,
            'bundle_id': bundle_id,
            'lang': lang,
            'langs_available': langs_available,
            'gfx_api': gfx_api,
            'chain': raw_chain,
            'profile_id': profile_id,
            'profile_kind': profile_kind,
            'is_multi_program': is_multi_program,
            'uses_jit': uses_jit,
            'has_aoc': has_aoc,
            'has_html': has_html,
            'has_icon': has_icon,
            'inputs_digest': inputs_digest,
            'romfs_identity': romfs_id,
            'updated_at': str(meta_in.get('updated_at') or _utc_now_iso()),
            'programs': programs_meta,
        }

        seed_json_bytes = (json.dumps(seed_record, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
        quota.charge(1, len(seed_json_bytes), 'seed.json')
        with open(os.path.join(staging_dir, 'seed.json'), 'wb') as sf:
            sf.write(seed_json_bytes)
            sf.flush()
            os.fsync(sf.fileno())

        # 10. Validate staged seed before publishing
        validation = inspect_seed(staging_dir, title_id=tid)
        if not validation['valid']:
            raise ValueError(f'staged seed validation failed: {validation["reason"]}')

        # 11. Atomic swap with unconditional target cleanup + .old rollback on failure
        if os.path.lexists(old_dir):
            if os.path.islink(old_dir) or not os.path.isdir(old_dir):
                os.unlink(old_dir)
            else:
                shutil.rmtree(old_dir)

        if os.path.lexists(target_dir):
            if os.path.islink(target_dir):
                raise ValueError(f'seed target must not be a symlink: {target_dir}')
            os.rename(target_dir, old_dir)
            had_backup = True

        try:
            os.replace(staging_dir, target_dir)
        except BaseException:
            if os.path.islink(target_dir):
                try:
                    os.unlink(target_dir)
                except OSError:
                    pass
            else:
                shutil.rmtree(target_dir, ignore_errors=True)
            if had_backup and os.path.lexists(old_dir):
                try:
                    os.rename(old_dir, target_dir)
                except OSError:
                    shutil.copytree(old_dir, target_dir)
                    shutil.rmtree(old_dir, ignore_errors=True)
            raise

        if had_backup and os.path.lexists(old_dir):
            shutil.rmtree(old_dir, ignore_errors=True)
    finally:
        if os.path.lexists(staging_dir):
            if os.path.islink(staging_dir):
                try:
                    os.unlink(staging_dir)
                except OSError:
                    pass
            else:
                shutil.rmtree(staging_dir, ignore_errors=True)

    return inspect_seed(root_abs, title_id=tid)


def _mac_app_msl_dir(app_p):
    """Returns the Mac .app Metal shader library dir: PlugIns/ShaderLibraries.bundle first, then Contents/Resources/msl."""
    for cand in (
        os.path.join(app_p, 'Contents', 'PlugIns', 'ShaderLibraries.bundle', 'Contents', 'Resources', 'msl'),
        os.path.join(app_p, 'Contents', 'Resources', 'msl'),
    ):
        if os.path.isdir(cand) and not os.path.islink(cand):
            return cand
    return None


def _mac_app_romfs_img(app_p, prog_idx=0):
    """Returns a Mac .app RomFS image path: PlugIns/GameData[N].bundle first, then Contents/Resources/[pN/]romfs.img."""
    if prog_idx == 0:
        cands = (
            os.path.join(app_p, 'Contents', 'PlugIns', 'GameData.bundle', 'Contents', 'Resources', 'romfs.img'),
            os.path.join(app_p, 'Contents', 'Resources', 'romfs.img'),
        )
    else:
        cands = (
            os.path.join(app_p, 'Contents', 'PlugIns', f'GameData{prog_idx}.bundle', 'Contents', 'Resources', f'p{prog_idx}', 'romfs.img'),
            os.path.join(app_p, 'Contents', 'Resources', f'p{prog_idx}', 'romfs.img'),
        )
    for cand in cands:
        if os.path.isfile(cand) and not os.path.islink(cand):
            return cand
    return None


def _mac_app_romfs_id_path(img_p, app_p=None):
    """Returns romfs.img.id next to img_p first, falling back to <app>/Contents/Resources/romfs.img.id only for primary GameData.bundle (scheme A)."""
    sidecar = img_p + '.id'
    if os.path.isfile(sidecar) and not os.path.islink(sidecar):
        return sidecar
    parts = os.path.normpath(img_p).split(os.sep)
    # Only fall back to Contents/Resources/romfs.img.id for the primary GameData.bundle RomFS image so sub-programs never inherit the base .id.
    if len(parts) >= 6 and tuple(parts[-6:]) == ('Contents', 'PlugIns', 'GameData.bundle', 'Contents', 'Resources', 'romfs.img'):
        root = app_p if app_p else (os.sep.join(parts[:-6]) or os.sep)
        res_id = os.path.join(root, 'Contents', 'Resources', 'romfs.img.id')
        if os.path.isfile(res_id) and not os.path.islink(res_id):
            return res_id
    return None


def adopt_legacy_work(seed_root, title_id, work_dir, app_path=None, img_path=None):
    """Synthesizes a Schema v1 build seed from a legacy <TID>_build work directory,
    plus an optional Mac .app bundle and/or RomFS .img (reading .id and/or extracting DMMSLTR1 trailer)."""
    tid = _validate_title_id(title_id)
    work_p = os.fspath(work_dir)
    if not os.path.isdir(work_p) or os.path.islink(work_p):
        raise ValueError(f'legacy work_dir does not exist or is a symlink: {work_p}')

    # If caller passed a .app as img_path (e.g. via generic candidate discovery), reclassify cleanly
    if img_path and os.path.isdir(img_path) and str(img_path).endswith('.app') and not app_path:
        app_path, img_path = img_path, None

    meta = {'title_id': tid}
    extra_tables_dir = None
    extra_control_path = None
    app_msl_dir = None

    if app_path:
        app_p = os.fspath(app_path)
        if os.path.islink(app_p) or not os.path.isdir(app_p):
            raise ValueError(f'invalid app_path: {app_p}')
        info_plist = os.path.join(app_p, 'Contents', 'Info.plist')
        if os.path.isfile(info_plist) and not os.path.islink(info_plist):
            try:
                with open(info_plist, 'rb') as pf:
                    plist = plistlib.load(pf)
                if isinstance(plist, dict):
                    plist_tid = str(plist.get('DMTitleID') or '').strip().upper()
                    if plist_tid and plist_tid != tid:
                        raise ValueError(f'app DMTitleID {plist_tid} does not match {tid}')
                    if plist.get('CFBundleDisplayName') or plist.get('CFBundleName'):
                        meta.setdefault('app_name', str(plist.get('CFBundleDisplayName') or plist.get('CFBundleName')))
                    if plist.get('DMDisplayVersion'):
                        meta.setdefault('app_version', str(plist['DMDisplayVersion']))
                    if plist.get('DMPackageVersion'):
                        meta.setdefault('pkg_ver', str(plist['DMPackageVersion']))
                    if plist.get('CFBundleIdentifier'):
                        meta.setdefault('bundle_id', str(plist['CFBundleIdentifier']))
                    if plist.get('DMLanguage'):
                        meta.setdefault('lang', str(plist['DMLanguage']))
            except ValueError:
                raise
            except Exception:
                pass
        app_ctrl = os.path.join(app_p, 'Contents', 'Resources', 'control.nacp')
        if os.path.isfile(app_ctrl) and not os.path.islink(app_ctrl):
            try:
                if os.lstat(app_ctrl).st_size > 0:
                    extra_control_path = app_ctrl
            except OSError:
                pass
        dm_res = os.path.join(app_p, 'Contents', 'Resources', 'dm')
        if os.path.isdir(dm_res) and not os.path.islink(dm_res):
            extra_tables_dir = dm_res
            if extra_control_path is None:
                dm_ctrl = os.path.join(dm_res, 'control.nacp')
                if os.path.isfile(dm_ctrl) and not os.path.islink(dm_ctrl):
                    try:
                        if os.lstat(dm_ctrl).st_size > 0:
                            extra_control_path = dm_ctrl
                    except OSError:
                        pass
            lj = os.path.join(dm_res, 'launcher.json')
            if os.path.isfile(lj) and not os.path.islink(lj):
                try:
                    with open(lj, 'r', encoding='utf-8') as lf:
                        ldata = json.load(lf)
                    if isinstance(ldata, dict) and ldata.get('gfx_api'):
                        meta.setdefault('gfx_api', str(ldata['gfx_api']))
                except (OSError, ValueError):
                    pass
        cand_msl = _mac_app_msl_dir(app_p)
        if cand_msl:
            app_msl_dir = cand_msl
            b_in_app = _discover_b_libs_in_dir(cand_msl)
            if b_in_app:
                meta.setdefault('chain', _norm_chain(b_in_app[-1]))
        if not img_path:
            app_romfs = _mac_app_romfs_img(app_p)
            if app_romfs:
                img_path = app_romfs

    # Check shell-framework manifest if present inside legacy work_dir
    fws = []
    fw_root = os.path.join(work_p, 'shell-framework')
    if os.path.isdir(fw_root) and not os.path.islink(fw_root):
        try:
            with os.scandir(fw_root) as it:
                fws = sorted((e.path for e in it if e.is_dir(follow_symlinks=False) and e.name.endswith('.framework')))
        except OSError:
            fws = []
        for fw in fws:
            mp = os.path.join(fw, 'game.manifest.json')
            if os.path.isfile(mp) and not os.path.islink(mp):
                try:
                    with open(mp, 'r', encoding='utf-8') as mf:
                        mdata = json.load(mf)
                    if isinstance(mdata, dict):
                        if str(mdata.get('title_id') or '').strip().upper() in ('', tid):
                            if mdata.get('name'):
                                meta.setdefault('app_name', str(mdata['name']))
                            if mdata.get('display_version'):
                                meta.setdefault('app_version', str(mdata['display_version']))
                            if mdata.get('gfx_api'):
                                meta.setdefault('gfx_api', str(mdata['gfx_api']))
                            if mdata.get('chain'):
                                meta['chain'] = _norm_chain(mdata['chain'])
                except (OSError, ValueError):
                    pass
            if extra_control_path is None:
                fw_ctrl = os.path.join(fw, 'dm', 'control.nacp')
                if os.path.isfile(fw_ctrl) and not os.path.islink(fw_ctrl):
                    try:
                        if os.lstat(fw_ctrl).st_size > 0:
                            extra_control_path = fw_ctrl
                    except OSError:
                        pass

    if extra_tables_dir is None and not _tsv_is_populated(os.path.join(work_p, 'shader', 'tables', 'c1_full.tsv'), 'c1_full.tsv'):
        cand_dm_dirs = [
            *(os.path.join(fw, 'dm') for fw in fws),
            os.path.join(work_p, 'ipa', 'build', 'ios', 'win', 'Payload', 'DmIOS.app', 'dm'),
            os.path.join(work_p, 'ipa', 'build', 'ios', 'pkg', 'Payload', 'DmIOS.app', 'dm'),
            os.path.join(work_p, 'ipa', 'Gen', 'dm'),
        ]
        for cand_dm in cand_dm_dirs:
            if os.path.isdir(cand_dm) and not os.path.islink(cand_dm):
                if _tsv_is_populated(os.path.join(cand_dm, 'c1_full.tsv'), 'c1_full.tsv'):
                    extra_tables_dir = cand_dm
                    break

    work_ios_dir = os.path.join(work_p, 'shader', 'ios')
    has_work_ios = _dir_has_visible_files(work_ios_dir) or _dir_has_visible_files(
        os.path.join(work_p, 'build', 'ios', 'dmsh_b')
    )
    mac_cache_dir = os.path.join(work_p, 'shader', 'cache')
    has_mac_cache = _dir_has_visible_files(mac_cache_dir)

    tmp_extract_dir = None
    try:
        if img_path:
            img_p = os.fspath(img_path)
            if os.path.islink(img_p) or not os.path.isfile(img_p):
                raise ValueError(f'invalid img_path: {img_p}')
            id_sidecar = _mac_app_romfs_id_path(img_p, app_p=app_path)
            romfs_id = None
            if id_sidecar:
                try:
                    with open(id_sidecar, 'r', encoding='utf-8') as idf:
                        romfs_id = _normalize_romfs_identity(idf.read())
                except (OSError, ValueError):
                    romfs_id = None
            if not romfs_id:
                romfs_id = romfs_image.identity(img_p, title=tid, version=meta.get('pkg_ver', ''))
            meta['romfs_identity'] = romfs_id
            parsed_id = romfs_image.parse_identity(romfs_id)
            if parsed_id.get('version') and not meta.get('pkg_ver'):
                cand_ver = parsed_id['version']
                if _VER_RE.fullmatch(cand_ver):
                    meta['pkg_ver'] = cand_ver

            t_info = romfs_image.inspect_msl(img_p)
            if t_info['has_trailer']:
                if t_info.get('gfx_api'):
                    meta.setdefault('gfx_api', t_info['gfx_api'])
                if t_info.get('chain'):
                    meta['chain'] = _norm_chain(t_info['chain'])
                if t_info.get('multi_program'):
                    meta['is_multi_program'] = True
                if not has_work_ios:
                    os.makedirs(seed_root, exist_ok=True)
                    tmp_extract_dir = os.path.join(
                        os.path.abspath(seed_root), f'.{tid}.adopt_msl.{os.getpid()}'
                    )
                    if os.path.lexists(tmp_extract_dir):
                        shutil.rmtree(tmp_extract_dir)
                    romfs_image.extract_msl(img_p, tmp_extract_dir)

        eff_mac_shader = mac_cache_dir if has_mac_cache else app_msl_dir
        eff_extra_ios = tmp_extract_dir
        if not has_work_ios and not eff_extra_ios and app_msl_dir and not has_mac_cache:
            # Mac-only legacy build with .app bundle and no iOS shaders yet: keep Mac msl metadata if present
            pass

        return save_seed(
            seed_root=seed_root,
            title_id=tid,
            meta=meta,
            work_dir=work_p,
            mac_shader_dir=eff_mac_shader,
            _extra_ios_dir=eff_extra_ios,
            _extra_tables_dir=extra_tables_dir,
            _extra_control_path=extra_control_path,
        )
    finally:
        if tmp_extract_dir and os.path.lexists(tmp_extract_dir):
            shutil.rmtree(tmp_extract_dir, ignore_errors=True)


def stage_seed_to_work(seed_dir, work_dir, pkg_ver=None):
    """Stages a validated build seed into work_dir using hardlinks with streaming copy fallback."""
    info = inspect_seed(seed_dir)
    if not info['valid']:
        raise ValueError(f'cannot stage invalid seed {seed_dir}: {info["reason"]}')

    src_seed = info['path']
    seed = info['seed']
    work_p = os.fspath(work_dir)
    if os.path.islink(work_p):
        raise ValueError(f'work_dir must not be a symlink: {work_p}')
    _assert_not_overlapping_dirs(src_seed, work_p)

    eff_ver = str(pkg_ver or seed.get('pkg_ver') or 'v0').strip()
    _validate_rel_path(eff_ver, 'pkg_ver')

    quota = _Quota()
    os.makedirs(work_p, exist_ok=True)
    extract_ver_dir = os.path.join(work_p, 'extract', eff_ver)
    os.makedirs(extract_ver_dir, exist_ok=True)

    # 1. Stage ExeFS/, control.nacp, icon.jpg, html/, jit/ and optional captures into work/extract/<pkg_ver>/
    _stage_tree(os.path.join(src_seed, 'ExeFS'), os.path.join(extract_ver_dir, 'ExeFS'), quota, allow_subdirs=False)

    for single_name in ('control.nacp', 'icon.jpg'):
        sp = os.path.join(src_seed, single_name)
        if os.path.isfile(sp):
            _link_or_copy_file(sp, os.path.join(extract_ver_dir, single_name), quota)

    for opt_dir in ('html', 'jit'):
        sd = os.path.join(src_seed, opt_dir)
        if os.path.isdir(sd):
            _stage_tree(sd, os.path.join(extract_ver_dir, opt_dir), quota, allow_subdirs=True)

    cap_root = os.path.join(src_seed, 'captures')
    if os.path.isdir(cap_root):
        for cap_name in _OPTIONAL_CAPTURE_DIRS:
            cs = os.path.join(cap_root, cap_name)
            if os.path.isdir(cs):
                _stage_tree(cs, os.path.join(extract_ver_dir, cap_name), quota, allow_subdirs=True)

    # 2. Stage shader/pkg, shader/tables, shader/ios and stamps into work/shader/
    work_shader = os.path.join(work_p, 'shader')
    os.makedirs(work_shader, exist_ok=True)

    seed_pkg_dir = os.path.join(src_seed, 'shader', 'pkg')
    work_pkg_dir = os.path.join(work_shader, 'pkg')
    seed_pkg_state = inspect_shader_pkg_keys(seed_pkg_dir)
    work_pkg_state = inspect_shader_pkg_keys(work_pkg_dir)
    keep_work_pkg = (seed_pkg_state == 'unkeyed' and work_pkg_state == 'keyed')

    for sub in ('pkg', 'tables', 'ios', 'vk', 'gl'):
        if sub == 'pkg' and keep_work_pkg:
            continue
        s_sub = os.path.join(src_seed, 'shader', sub)
        if os.path.isdir(s_sub):
            _stage_tree(s_sub, os.path.join(work_shader, sub), quota, allow_subdirs=True)

    for stamp_name in ('pkg.key', 'pkg.outputs.key', 'pso_pairs.tsv', 'geo_pairs.tsv', 'vk.key', 'gl.key'):
        if keep_work_pkg and stamp_name in ('pkg.key', 'pkg.outputs.key'):
            continue
        sp = os.path.join(src_seed, 'shader', stamp_name)
        if os.path.isfile(sp):
            _link_or_copy_file(sp, os.path.join(work_shader, stamp_name), quota)

    for side_name in ('pso_pairs.tsv', 'geo_pairs.tsv'):
        tables_side = os.path.join(src_seed, 'shader', 'tables', side_name)
        if os.path.isfile(tables_side) and not os.path.exists(os.path.join(work_shader, side_name)):
            _link_or_copy_file(tables_side, os.path.join(work_shader, side_name), quota)

    # 3. Stage optional derived/provisional profile/<gid>/ into work/profile/<gid>/
    seed_prof = os.path.join(src_seed, 'profile')
    staged_profile_dir = None
    work_prof = os.path.join(work_p, 'profile')
    if os.path.isdir(seed_prof):
        _stage_tree(seed_prof, work_prof, quota, allow_subdirs=True)
        prof_id = str(seed.get('profile_id') or '').strip()
        if prof_id and os.path.isdir(os.path.join(work_prof, prof_id)):
            staged_profile_dir = os.path.join(work_prof, prof_id)
        else:
            with os.scandir(work_prof) as it:
                pdirs = sorted((e.path for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith('.')))
            if pdirs:
                staged_profile_dir = pdirs[0]

    overlay_prof_dirs = []
    if staged_profile_dir:
        overlay_prof_dirs.append(staged_profile_dir)
    else:
        prof_id = str(seed.get('profile_id') or '').strip()
        if prof_id:
            cand_wp = os.path.join(work_prof, prof_id)
            if os.path.isdir(cand_wp) and not os.path.islink(cand_wp) and os.path.isfile(os.path.join(cand_wp, 'game.tsv')):
                wp_builds = _read_game_tsv_build_versions(os.path.join(cand_wp, 'game.tsv'))
                if not wp_builds or eff_ver in wp_builds:
                    overlay_prof_dirs.append(cand_wp)

    if overlay_prof_dirs and os.path.isdir(os.path.join(src_seed, 'shader', 'tables')):
        with os.scandir(os.path.join(src_seed, 'shader', 'tables')) as it:
            table_entries = sorted(it, key=lambda e: e.name)
        for target_prof_dir in overlay_prof_dirs:
            for te in table_entries:
                if not (te.is_file(follow_symlinks=False) and te.name.endswith('.tsv')):
                    continue
                if _is_empty_table_placeholder(te.path):
                    continue
                dst_t = os.path.join(target_prof_dir, te.name)
                if not os.path.lexists(dst_t):
                    _link_or_copy_file(te.path, dst_t, quota)
                    continue
                if os.path.islink(dst_t) or os.path.isdir(dst_t):
                    raise ValueError(f'refusing to overwrite directory or symlink in staged profile: {dst_t}')
                if _path_identity_key(te.path) == _path_identity_key(dst_t):
                    continue
                if _tsv_is_populated(te.path, te.name):
                    _link_or_copy_file(te.path, dst_t, quota)

    # 4. Stage multi-program sub-trees if present
    progs_root = os.path.join(src_seed, 'programs')
    if os.path.isdir(progs_root):
        with os.scandir(progs_root) as it:
            for pe in sorted(it, key=lambda e: e.name):
                if pe.is_dir(follow_symlinks=False) and _PROG_RE.fullmatch(pe.name):
                    p_ver = 'v0'
                    for pm in seed.get('programs') or ():
                        if isinstance(pm, dict) and pm.get('index') == int(pe.name[1:]):
                            p_ver = str(pm.get('pkg_ver') or 'v0')
                            break
                    _validate_rel_path(p_ver, 'program pkg_ver')
                    p_work = os.path.join(work_p, pe.name)
                    if os.path.isdir(os.path.join(pe.path, 'ExeFS')):
                        _stage_tree(
                            os.path.join(pe.path, 'ExeFS'),
                            os.path.join(p_work, 'extract', p_ver, 'ExeFS'),
                            quota,
                            allow_subdirs=False,
                        )
                    for sub in ('pkg', 'ios'):
                        s_prog_sub = os.path.join(pe.path, 'shader', sub)
                        d_prog_sub = os.path.join(p_work, 'shader', sub)
                        if sub == 'pkg' and inspect_shader_pkg_keys(s_prog_sub) == 'unkeyed' and inspect_shader_pkg_keys(d_prog_sub) == 'keyed':
                            continue
                        if os.path.isdir(s_prog_sub):
                            _stage_tree(
                                s_prog_sub,
                                d_prog_sub,
                                quota,
                            )

    return {
        'seed_dir': src_seed,
        'work_dir': os.path.abspath(work_p),
        'extract_dir': os.path.abspath(extract_ver_dir),
        'pkg_ver': eff_ver,
        'profile_dir': os.path.abspath(staged_profile_dir) if staged_profile_dir else None,
        'seed': seed,
        'staged_files': quota.used_entries,
        'staged_bytes': quota.used_bytes,
        'kept_work_shader_pkg': keep_work_pkg,
        'shader_pkg_unkeyed': (seed_pkg_state == 'unkeyed' and not keep_work_pkg),
    }


def _classify_shader_lib_platform(lib_view, hint=None):
    """Detects whether a shader_lib view holds 'ios' or 'mac' compiled metallibs via JSON chain_metal."""
    for name in sorted(romfs.os.listdir(lib_view)):
        if not name.endswith('.json') or name == '_b_build.json' or name.startswith('.'):
            continue
        try:
            meta = json.loads((lib_view / name).read_text(encoding='utf-8', errors='replace'))
        except Exception:
            continue
        if isinstance(meta, dict):
            cm = str(meta.get('chain_metal') or '').lower()
            if 'iphoneos' in cm or 'ios' in cm:
                return 'ios'
            if 'macosx' in cm or 'macos' in cm:
                return 'mac'
    return hint or 'ios'


def _prog_sort_key(prog):
    if not prog:
        return (-1, '')
    m = _PROG_RE.fullmatch(prog)
    if m:
        return (int(m.group(1)), prog)
    return (1 << 30, prog)


def _infer_prog_from_parent(lib_path):
    norm = os.fspath(lib_path).replace('\\', '/').rstrip('/')
    parts = [p for p in norm.split('/') if p and p != '.']
    parent_base = parts[-2] if len(parts) >= 2 else ''
    return parent_base if _PROG_RE.fullmatch(parent_base) else ''


def _discover_prog_b_libs(root_dir, include_zst=False):
    """Returns [(prog, b_name, lib_path), ...] for top-level b-* (prog='') and p<N>/b-* subdirectories."""
    if not root_dir or not os.path.isdir(root_dir) or os.path.islink(root_dir):
        return []
    items = []
    for b_name in _discover_b_libs_in_dir(root_dir, include_zst=include_zst):
        items.append(('', b_name, os.path.join(root_dir, b_name)))
    prog_entries = []
    with os.scandir(root_dir) as it:
        for entry in it:
            if entry.is_symlink():
                raise ValueError(f'symlink forbidden inside shader directory: {entry.path}')
            if entry.is_dir(follow_symlinks=False) and _PROG_RE.fullmatch(entry.name):
                prog_entries.append((entry.name, entry.path))
    prog_entries.sort(key=lambda item: _prog_sort_key(item[0]))
    for prog_name, prog_path in prog_entries:
        for b_name in _discover_b_libs_in_dir(prog_path, include_zst=include_zst):
            items.append((prog_name, b_name, os.path.join(prog_path, b_name)))
    return items


_METAL_COMPILER_CACHE = {}
_STANDALONE_METALLIB_RE = re.compile(r'[0-9a-f]{16}_b\.metallib')


def _cut_from_unit(stem, names):
    """Matches dmsh_mtlcache.cut_from_unit for side libraries that mark cut shaders."""
    return any(stem + c + '.metallib' in names for c in 'xfpv')


def current_metal_compilers(targets=('mac', 'ios')):
    """Returns {target: (chain_metal_record, chain_compiler_hex)} for active Metal targets."""
    if sys.platform != 'darwin':
        return {}
    gfx_tools = os.path.join(_REPO_ROOT, 'dm', 'gfx', 'tools')
    ios_tools = os.path.join(_REPO_ROOT, 'dm', 'ios', 'tools')
    for p in (gfx_tools, ios_tools):
        if p not in sys.path:
            sys.path.insert(0, p)
    try:
        dmsh_chain = importlib.import_module('dmsh_chain')
        dmsh_mtlcache = importlib.import_module('dmsh_mtlcache')
        ios_metal = importlib.import_module('ios_metal')
    except Exception:
        return {}
    sep = chr(59) + ' '
    specs = {
        'mac': ('macosx', f'{" ".join(dmsh_chain.MAC_METAL)}{sep}xcrun -sdk macosx metallib'),
        'ios': ('iphoneos', ios_metal.RECORD),
    }
    out = {}
    for target in targets or ():
        if target not in specs:
            continue
        sdk, rec = specs[target]
        cache_key = (target, rec)
        cached = _METAL_COMPILER_CACHE.get(cache_key)
        if cached is not None:
            out[target] = cached
            continue
        try:
            cid = dmsh_mtlcache.compiler_id(sdk)
        except Exception:
            continue
        if not cid or not cid.strip():
            continue
        ident = hashlib.sha256(dmsh_mtlcache.FORMAT + b'\0' + rec.encode() + b'\0' + cid.encode()).hexdigest()
        _METAL_COMPILER_CACHE[cache_key] = (rec, ident)
        out[target] = (rec, ident)
    return out


def _sample_check_lib_compiler(lib_view, names, plat, expected_compilers, strict=False):
    """Samples one non-chain_metal_cut .json entry against expected chain_metal and chain_compiler."""
    exp = (expected_compilers or {}).get(plat)
    if not exp:
        return True, None
    exp_rec, exp_ident = exp
    names_set = set(names)
    stems = sorted(
        n[:-9]
        for n in names_set
        if _STANDALONE_METALLIB_RE.fullmatch(n) and not _cut_from_unit(n[:-9], names_set)
    )
    if not stems:
        return (False, 'no standalone shader libraries') if strict else (True, None)

    saw_cut_only = False
    for stem in stems:
        json_name = f'{stem}.json'
        if json_name not in names_set:
            if strict:
                return False, f'no readable {json_name}'
            continue
        try:
            with romfs.open(os.path.join(str(lib_view), json_name), 'rb') as jf:
                meta = json.loads(jf.read())
        except (OSError, ValueError):
            return False, f'no readable {json_name}'
        if not isinstance(meta, dict):
            return False, f'invalid {json_name}'
        if meta.get('chain_metal_cut'):
            saw_cut_only = True
            continue
        has_rec = ('chain_compiler' in meta) or str(meta.get('chain_metal') or '').startswith('xcrun ')
        if strict or has_rec:
            if meta.get('chain_metal') != exp_rec:
                return False, f'built with "{meta.get("chain_metal")}"'
            if meta.get('chain_compiler') != exp_ident:
                return False, f'{stem} has a different or unrecorded Metal compiler'
        return True, None

    if saw_cut_only:
        return False, 'contains only chain_metal_cut entries'
    return True, None


def _is_persistent_in_place_lib(lib_path, tmp_abs, overwrite_keys=()):
    """Returns True when lib_path is a persistent uncompressed .img or b-* folder directly readable by shader_lib.view."""
    p = os.path.abspath(os.fspath(lib_path))
    p_nc = os.path.normcase(p).replace('\\', '/')
    tmp_nc = os.path.normcase(tmp_abs).replace('\\', '/').rstrip('/')
    if p_nc == tmp_nc or p_nc.startswith(tmp_nc + '/') or p_nc.endswith('.img.zst'):
        return False
    if overwrite_keys and os.path.normcase(os.path.realpath(shader_lib.folder_of(p))) in overwrite_keys:
        return False
    is_img = os.path.isfile(p) and p_nc.endswith('.img')
    base = os.path.basename(p.replace('\\', '/').rstrip('/'))
    is_dir = os.path.isdir(p) and base.startswith('b-')
    if not (is_img or is_dir):
        return False
    parent = os.path.dirname(p)
    if not parent or not base.startswith('b-'):
        return False
    resolved_view = os.path.abspath(str(shader_lib.view(os.path.join(parent, base))))
    return os.path.normcase(os.path.realpath(resolved_view)) == os.path.normcase(os.path.realpath(p))


def _stage_ios_prefill_entries(ios_src_path, ios_dst, quota):
    """Copies compiled iOS shader files from ios_src_path into ios_dst."""
    os.makedirs(ios_dst, exist_ok=True)
    ios_folder = shader_lib.folder_of(ios_src_path)
    if os.path.isdir(ios_folder) and not os.path.isfile(ios_folder + '.img'):
        with os.scandir(ios_folder) as it:
            for entry in sorted(it, key=lambda e: e.name):
                if entry.is_symlink():
                    raise ValueError(f'symlink forbidden in {ios_folder}: {entry.path}')
                if entry.name.startswith('.') or '.tmp' in entry.name:
                    continue
                if entry.is_file(follow_symlinks=False) and entry.name.endswith(('.metallib', '.json', '.tsv')):
                    _validate_rel_path(entry.name, ios_folder)
                    _link_or_copy_file(entry.path, os.path.join(ios_dst, entry.name), quota)
        return
    ios_view = shader_lib.view(ios_src_path)
    with romfs.os.scandir(ios_view) as it:
        ios_entries = sorted(it, key=lambda e: e.name)
    for entry in ios_entries:
        name = entry.name
        if name.startswith('.') or '.tmp' in name:
            continue
        if name.endswith(('.metallib', '.json', '.tsv')):
            _validate_rel_path(name, ios_src_path)
            est = entry.stat(follow_symlinks=False)
            quota.charge(1, est.st_size, name)
            out_f = os.path.join(ios_dst, name)
            with romfs.open(entry.path, 'rb') as fin, open(out_f, 'wb') as fout:
                while True:
                    chunk = fin.read(COPY_CHUNK)
                    if not chunk:
                        break
                    fout.write(chunk)


def prepare_prefill(
    seed_dir,
    prefill_sources,
    tmp_dir,
    gfx_api='nvn',
    target_chain=None,
    target_targets=None,
    expected_compilers=None,
    overwrite_libs=(),
    log=None,
):
    """Prepares DMSH_PREFILL staging directories in tmp_dir from seed metal-sources and prefill_sources.
    Returns (dms_prefill_env_value, summary_dict)."""
    eff_api = str(gfx_api or 'nvn').strip().lower()
    tmp_abs = os.path.abspath(os.fspath(tmp_dir))
    if os.path.islink(tmp_dir):
        raise ValueError(f'tmp_dir must not be a symlink: {tmp_dir}')
    if eff_api != 'nvn':
        return '', {
            'gfx_api': eff_api,
            'chains': [],
            'prefill_mac': None,
            'prefill_ios': None,
            'sources_used': [],
            'skipped': [],
            'dms_prefill': '',
        }

    seed_p = os.path.abspath(os.fspath(seed_dir))
    if os.path.islink(seed_dir):
        raise ValueError(f'seed_dir must not be a symlink: {seed_dir}')

    os.makedirs(tmp_abs, exist_ok=True)
    quota = _Quota()
    norm_target = _norm_chain(target_chain)
    eff_targets = {str(t).strip().lower() for t in target_targets if str(t).strip()} if target_targets is not None else None
    want_mac = (eff_targets is None) or ('mac' in eff_targets)
    want_ios = (eff_targets is None) or ('ios' in eff_targets)
    strict_compilers = expected_compilers is not None
    eff_compilers = (
        expected_compilers
        if expected_compilers is not None
        else current_metal_compilers(tuple(sorted(eff_targets)) if eff_targets is not None else ('mac', 'ios'))
    )
    overwrite_keys = {
        os.path.normcase(os.path.realpath(shader_lib.folder_of(os.fspath(p))))
        for p in (overwrite_libs or ())
        if p
    }
    log_fn = log if log is not None else (lambda msg: print(msg, flush=True))

    metal_src_libs = {}            # (prog, raw_chain) -> path
    mac_bin_libs = {}              # (prog, raw_chain) -> path
    ios_bin_libs = {}              # (prog, raw_chain) -> path
    self_contained_mac_libs = {}   # (prog, raw_chain) -> persistent in-place path with .metal and .metallib
    in_place_metal_libs = {}       # (prog, raw_chain) -> persistent in-place path with .metal
    sources_used = []
    skipped = []

    extracted_tmp_dirs = []
    dec_tmp_dir = os.path.join(tmp_abs, '_zstd_dec')
    extracted_tmp_dirs.append(dec_tmp_dir)

    try:
        # 1. Seed's own metal-sources/b-<old>.img[.zst] and metal-sources/p<N>/b-<old>.img[.zst]
        seed_metal_dir = os.path.join(seed_p, 'metal-sources')
        if os.path.lexists(seed_metal_dir) and _is_symlink_or_reparse(seed_metal_dir, os.lstat(seed_metal_dir)):
            raise ValueError(f'symlink forbidden for metal-sources: {seed_metal_dir}')
        for prog, b_name, lib_path in _discover_prog_b_libs(seed_metal_dir, include_zst=True):
            ch = _norm_chain(b_name)
            if ch:
                metal_src_libs[(prog, ch)] = lib_path

        resolved_cache = {}

        def resolve_cached(lib_path):
            key_p = os.fspath(lib_path)
            cached = resolved_cache.get(key_p)
            if cached is not None:
                return cached
            res_p = _resolve_lib_for_read(lib_path, dec_tmp_dir, quota)
            resolved_cache[key_p] = res_p
            resolved_cache[os.fspath(res_p)] = res_p
            return res_p

        def register_lib(lib_path, prog='', chain_hint='', platform_hint=None, origin=''):
            resolved_p = resolve_cached(lib_path)
            lib_v = shader_lib.view(resolved_p)
            if not lib_v.is_dir():
                return
            names = [n for n in romfs.os.listdir(lib_v) if not n.startswith('.') and '.tmp' not in n]
            if not names:
                return
            ch = _norm_chain(chain_hint or shader_lib.name_of(_lib_folder_of(lib_path)))
            if not ch:
                stamp = shader_lib.read_stamp(lib_v)
                ch = _norm_chain(stamp.get('chain', ''))
            if not ch or (norm_target and ch == norm_target):
                return
            key = (prog, ch)
            has_metal = any(n.endswith('.metal') for n in names)
            has_real_metallib = any(_STANDALONE_METALLIB_RE.fullmatch(n) for n in names)
            in_place_ok = has_metal and _is_persistent_in_place_lib(resolved_p, tmp_abs, overwrite_keys)
            if has_metal:
                metal_src_libs.setdefault(key, os.fspath(resolved_p))
                if in_place_ok:
                    in_place_metal_libs.setdefault(key, os.fspath(resolved_p))
            if not has_real_metallib:
                return

            plat = _classify_shader_lib_platform(lib_v, hint=platform_hint)
            if eff_targets is not None and plat not in eff_targets:
                return

            ok, why = _sample_check_lib_compiler(lib_v, names, plat, eff_compilers, strict=strict_compilers)
            if not ok:
                log_fn(f'prefill: skipping {lib_path} ({why})')
                skipped.append({'source': os.fspath(lib_path), 'platform': plat, 'reason': why})
                return

            if plat == 'mac':
                mac_bin_libs.setdefault(key, os.fspath(resolved_p))
                if in_place_ok:
                    self_contained_mac_libs.setdefault(key, os.fspath(resolved_p))
            else:
                ios_bin_libs.setdefault(key, os.fspath(resolved_p))
            if origin and origin not in sources_used:
                sources_used.append(origin)

        def scan_msl_container(container_dir, platform_hint, origin):
            for prog, b_name, lib_path in _discover_prog_b_libs(container_dir, include_zst=True):
                register_lib(lib_path, prog=prog, chain_hint=b_name, platform_hint=platform_hint, origin=origin)

        # 2. Inspect external prefill_sources first (.app, RomFS .img with DMMSLTR1 trailer, msl/ dir, b-<chain>[.img[.zst]])
        seen_prefill_sources = set()
        for idx, raw_src in enumerate(prefill_sources or ()):
            if not raw_src:
                continue
            src = os.fspath(raw_src)
            if not os.path.exists(src) or os.path.islink(src):
                continue
            try:
                src_st = os.lstat(src)
            except OSError:
                continue
            if _is_symlink_or_reparse(src, src_st):
                continue
            src_key = _path_identity_key(src, src_st)
            if src_key in seen_prefill_sources:
                continue
            seen_prefill_sources.add(src_key)

            if os.path.isdir(src):
                norm_s = os.path.normpath(src)
                base_s = os.path.basename(norm_s)
                app_msl = _mac_app_msl_dir(norm_s)
                if base_s.endswith('.app') or app_msl:
                    if app_msl:
                        scan_msl_container(app_msl, 'mac', norm_s)
                elif base_s.startswith('b-'):
                    hint = 'ios' if '/ios' in norm_s.replace('\\', '/') else None
                    register_lib(
                        norm_s,
                        prog=_infer_prog_from_parent(norm_s),
                        chain_hint=base_s,
                        platform_hint=hint,
                        origin=norm_s,
                    )
                else:
                    hint = 'mac' if 'cache' in base_s else ('ios' if 'ios' in base_s else None)
                    scan_msl_container(norm_s, hint, norm_s)
            elif os.path.isfile(src):
                base_s = os.path.basename(src)
                trailer_extracted = False
                if not base_s.startswith('b-'):
                    try:
                        t_info = romfs_image.inspect_msl(src)
                    except ValueError:
                        t_info = None
                    if t_info and t_info.get('has_trailer'):
                        t_chain = _norm_chain(t_info.get('chain', ''))
                        if want_ios and not (norm_target and t_chain and t_chain == norm_target):
                            ext_dir = os.path.join(tmp_abs, f'_trailer_{idx}')
                            extracted_tmp_dirs.append(ext_dir)
                            romfs_image.extract_msl(src, ext_dir)
                            scan_msl_container(ext_dir, 'ios', src)
                        trailer_extracted = True
                if not trailer_extracted:
                    if base_s.endswith('.img.zst'):
                        stem = base_s[:-8]
                    elif base_s.endswith('.img'):
                        stem = base_s[:-4]
                    else:
                        stem = base_s
                    if stem.startswith('b-'):
                        hint = 'mac' if '.app/' in src.replace('\\', '/') else None
                        register_lib(
                            src,
                            prog=_infer_prog_from_parent(src),
                            chain_hint=stem,
                            platform_hint=hint,
                            origin=src,
                        )
                    else:
                        try:
                            t_info = romfs_image.inspect_msl(src)
                        except ValueError:
                            t_info = None
                        if t_info and t_info.get('has_trailer'):
                            t_chain = _norm_chain(t_info.get('chain', ''))
                            if want_ios and not (norm_target and t_chain and t_chain == norm_target):
                                ext_dir = os.path.join(tmp_abs, f'_trailer_{idx}')
                                extracted_tmp_dirs.append(ext_dir)
                                romfs_image.extract_msl(src, ext_dir)
                                scan_msl_container(ext_dir, 'ios', src)

        # Fallback to seed's own shader/ios/b-<old>.img and shader/ios/p<N>/b-<old>.img
        if want_ios:
            seed_ios_dir = os.path.join(seed_p, 'shader', 'ios')
            for prog, b_name, lib_path in _discover_prog_b_libs(seed_ios_dir, include_zst=False):
                ch = _norm_chain(b_name)
                key = (prog, ch)
                if not ch or key in ios_bin_libs or (norm_target and ch == norm_target):
                    continue
                lib_v = shader_lib.view(lib_path)
                if not lib_v.is_dir():
                    continue
                names = [n for n in romfs.os.listdir(lib_v) if not n.startswith('.') and '.tmp' not in n]
                ok, why = _sample_check_lib_compiler(lib_v, names, 'ios', eff_compilers, strict=strict_compilers)
                if not ok:
                    log_fn(f'prefill: skipping {lib_path} ({why})')
                    skipped.append({'source': os.fspath(lib_path), 'platform': 'ios', 'reason': why})
                    continue
                ios_bin_libs[key] = lib_path
                if seed_ios_dir not in sources_used:
                    sources_used.append(seed_ios_dir)

        # 3. Pair metal-sources with Mac and/or iOS metallibs per program group
        def _lookup_bin(bin_map, prog, ch):
            exact = bin_map.get((prog, ch))
            if exact is not None:
                return exact
            if prog:
                return bin_map.get(('', ch))
            return bin_map.get(('p0', ch))

        all_source_keys = set(metal_src_libs) | set(self_contained_mac_libs)
        progs_present = sorted({prog for prog, _ch in all_source_keys}, key=_prog_sort_key)
        paired_chains = []
        seen_chains = set()
        env_specs = []
        seen_specs = set()
        first_mac_root = None
        first_ios_root = None

        def _append_spec(mac_r, ios_r=None):
            nonlocal first_mac_root, first_ios_root
            spec = f'{mac_r}={ios_r}' if ios_r else mac_r
            if first_mac_root is None:
                first_mac_root = mac_r
            if ios_r and first_ios_root is None:
                first_ios_root = ios_r
            if spec not in seen_specs:
                seen_specs.add(spec)
                env_specs.append(spec)

        for prog in progs_present:
            mac_root = os.path.join(tmp_abs, f'prefill_mac_{prog}' if prog else 'prefill_mac')
            ios_root = os.path.join(tmp_abs, f'prefill_ios_{prog}' if prog else 'prefill_ios')
            prog_chains = sorted(ch for p, ch in all_source_keys if p == prog)
            group_merged = False
            group_merged_ios = False

            for ch in prog_chains:
                if norm_target and ch == norm_target:
                    continue
                ios_src_path = _lookup_bin(ios_bin_libs, prog, ch) if want_ios else None
                mac_src_path = _lookup_bin(mac_bin_libs, prog, ch) if want_mac else None
                if ios_src_path is None and mac_src_path is None:
                    continue

                b_tag = f'b-{ch}'
                in_place_mac = self_contained_mac_libs.get((prog, ch))
                if in_place_mac is None and not want_mac and want_ios:
                    in_place_mac = in_place_metal_libs.get((prog, ch))
                if in_place_mac is not None and (mac_src_path is None or in_place_mac == mac_src_path):
                    ip_mac_root = os.path.dirname(os.path.abspath(in_place_mac))
                    ip_ios_root = None
                    if ios_src_path is not None:
                        if _is_persistent_in_place_lib(ios_src_path, tmp_abs, overwrite_keys):
                            ip_ios_root = os.path.dirname(os.path.abspath(ios_src_path))
                        else:
                            _stage_ios_prefill_entries(ios_src_path, os.path.join(ios_root, b_tag), quota)
                            ip_ios_root = ios_root
                    _append_spec(ip_mac_root, ip_ios_root)
                    if b_tag not in seen_chains:
                        seen_chains.add(b_tag)
                        paired_chains.append(b_tag)
                    continue

                if (prog, ch) not in metal_src_libs:
                    continue
                resolved_metal_src = resolve_cached(metal_src_libs[(prog, ch)])
                src_metal_view = shader_lib.view(resolved_metal_src)
                mac_map = {}
                with romfs.os.scandir(src_metal_view) as it:
                    src_metal_entries = sorted(it, key=lambda e: e.name)
                for entry in src_metal_entries:
                    name = entry.name
                    if name.startswith('.') or '.tmp' in name:
                        continue
                    if mac_src_path is None and _STANDALONE_METALLIB_RE.fullmatch(name):
                        continue
                    _validate_rel_path(name, b_tag)
                    est = entry.stat(follow_symlinks=False)
                    quota.charge(1, est.st_size, name)
                    mac_map[name] = entry.path

                if mac_src_path is not None:
                    mac_bin_view = shader_lib.view(mac_src_path)
                    with romfs.os.scandir(mac_bin_view) as it:
                        mac_bin_entries = sorted(it, key=lambda e: e.name)
                    for entry in mac_bin_entries:
                        name = entry.name
                        if name.startswith('.') or '.tmp' in name:
                            continue
                        _validate_rel_path(name, b_tag)
                        if name.endswith(('.metallib', '.json', '.tsv')):
                            est = entry.stat(follow_symlinks=False)
                            quota.charge(1, est.st_size, name)
                            mac_map[name] = entry.path

                os.makedirs(mac_root, exist_ok=True)
                shader_lib.write(mac_map, os.path.join(mac_root, f'{b_tag}.img'))
                group_merged = True

                if ios_src_path is not None:
                    _stage_ios_prefill_entries(ios_src_path, os.path.join(ios_root, b_tag), quota)
                    group_merged_ios = True

                if b_tag not in seen_chains:
                    seen_chains.add(b_tag)
                    paired_chains.append(b_tag)

            if group_merged:
                _append_spec(mac_root, ios_root if group_merged_ios else None)
    finally:
        for ext_d in extracted_tmp_dirs:
            shutil.rmtree(ext_d, ignore_errors=True)

    if not env_specs:
        return '', {
            'gfx_api': eff_api,
            'chains': [],
            'prefill_mac': None,
            'prefill_ios': None,
            'sources_used': sources_used,
            'skipped': skipped,
            'dms_prefill': '',
        }

    env_val = os.pathsep.join(env_specs)
    return env_val, {
        'gfx_api': eff_api,
        'chains': paired_chains,
        'prefill_mac': first_mac_root,
        'prefill_ios': first_ios_root,
        'sources_used': sources_used,
        'skipped': skipped,
        'dms_prefill': env_val,
    }


def _read_seed_app_name(seed_dir):
    seed_json = os.path.join(seed_dir, 'seed.json')
    if not os.path.lexists(seed_json):
        return ''
    try:
        st = os.lstat(seed_json)
        if _is_symlink_or_reparse(seed_json, st) or not stat.S_ISREG(st.st_mode):
            return ''
        with open(seed_json, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict):
            return str(data.get('app_name') or '').strip()
    except (OSError, ValueError):
        pass
    return ''


def _refresh_seed_json_timestamp(seed_dir):
    """Best-effort atomic refresh of seed.json updated_at without altering existing fields."""
    seed_json = os.path.join(seed_dir, 'seed.json')
    if not os.path.lexists(seed_json):
        return
    try:
        st = os.lstat(seed_json)
        if _is_symlink_or_reparse(seed_json, st) or not stat.S_ISREG(st.st_mode):
            return
        with open(seed_json, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict) or data.get('schema') != SEED_SCHEMA_VERSION:
            return
        data['updated_at'] = _utc_now_iso()
        payload = (json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
        tmp_json = os.path.join(seed_dir, f'.seed.json.{os.getpid()}.tmp')
        if os.path.islink(tmp_json):
            return
        with open(tmp_json, 'wb') as tf:
            tf.write(payload)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_json, seed_json)
    except (OSError, ValueError):
        try:
            tmp_json = os.path.join(seed_dir, f'.seed.json.{os.getpid()}.tmp')
            if os.path.lexists(tmp_json) and not os.path.islink(tmp_json):
                os.unlink(tmp_json)
        except OSError:
            pass


def _scan_metal_sources_tree(metal_dir, *, allow_symlinks_as_error=False):
    """Safely walks metal-sources/ without following symlinks.
    Returns ([(relpath, abs_path, size_bytes, is_symlink_error), ...], tree_error_or_None)."""
    if not os.path.lexists(metal_dir):
        return [], None
    mst = os.lstat(metal_dir)
    if _is_symlink_or_reparse(metal_dir, mst):
        msg = f'symlink forbidden for metal-sources: {metal_dir}'
        return ([], msg) if allow_symlinks_as_error else ([], None)
    if not stat.S_ISDIR(mst.st_mode):
        return [], None

    metal_real = os.path.realpath(metal_dir)
    found = []
    stack = [(metal_dir, '')]
    visited = {_dir_loop_key(metal_dir, mst)}
    entries_seen = 0

    while stack:
        cur_dir, cur_rel = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            if allow_symlinks_as_error:
                return found, f'cannot scan {cur_dir}: {exc}'
            continue

        for entry in entries:
            entries_seen += 1
            if entries_seen > SEED_MAX_ENTRIES:
                return found, f'metal-sources exceeds entry quota ({SEED_MAX_ENTRIES})'
            name = entry.name
            if name.startswith('.') or '.tmp' in name or name.endswith('.part'):
                continue
            rel = f'{cur_rel}/{name}' if cur_rel else name
            try:
                _validate_rel_path(rel, metal_dir)
            except ValueError as exc:
                if allow_symlinks_as_error:
                    return found, str(exc)
                continue

            try:
                est = entry.stat(follow_symlinks=False)
            except OSError as exc:
                if allow_symlinks_as_error:
                    return found, f'cannot stat {entry.path}: {exc}'
                continue

            if entry.is_symlink() or _is_symlink_or_reparse(entry.path, est):
                if allow_symlinks_as_error:
                    return found, f'symlink forbidden inside metal-sources: {entry.path}'
                continue

            if stat.S_ISDIR(est.st_mode):
                try:
                    lst = os.lstat(entry.path)
                except OSError:
                    continue
                if _is_symlink_or_reparse(entry.path, lst) or not stat.S_ISDIR(lst.st_mode):
                    if allow_symlinks_as_error:
                        return found, f'symlink forbidden inside metal-sources: {entry.path}'
                    continue
                key = _dir_loop_key(entry.path, lst)
                if key in visited:
                    if allow_symlinks_as_error:
                        return found, f'directory loop inside metal-sources: {entry.path}'
                    continue
                visited.add(key)
                stack.append((entry.path, rel))
            elif stat.S_ISREG(est.st_mode) and name.startswith('b-') and name.endswith('.img'):
                try:
                    ent_real = os.path.realpath(entry.path)
                    if os.path.commonpath([metal_real, ent_real]) != metal_real:
                        if allow_symlinks_as_error:
                            return found, f'path escapes metal-sources: {entry.path}'
                        continue
                except ValueError:
                    continue
                found.append((rel, entry.path, est.st_size))

    found.sort(key=lambda item: item[0])
    return found, None


def scan_uncompressed_seeds(seed_root=None):
    """Safely scans <seed_root>/<16-hex-TID>/metal-sources/**/b-*.img and returns a summary dict."""
    root = os.fspath(seed_root) if seed_root else default_seed_root()
    root_abs = os.path.abspath(root)
    zstd_ok = zstd_available()

    if os.path.lexists(root):
        st = os.lstat(root)
        if _is_symlink_or_reparse(root, st):
            raise ValueError(f'seed_root must not be a symlink: {root}')
        if not stat.S_ISDIR(st.st_mode):
            raise ValueError(f'seed_root is not a directory: {root}')
    else:
        return {
            'seed_root': root_abs,
            'zstd_available': zstd_ok,
            'total_games': 0,
            'total_files': 0,
            'uncompressed_bytes': 0,
            'estimated_compressed_bytes': 0,
            'estimated_saved_bytes': 0,
            'games': [],
        }

    root_real = os.path.realpath(root)
    games = []
    with os.scandir(root) as it:
        entries = sorted(it, key=lambda e: e.name)

    for entry in entries:
        if entry.name.startswith('.'):
            continue
        if entry.is_symlink() or _is_symlink_or_reparse(entry.path):
            continue
        if not entry.is_dir(follow_symlinks=False):
            continue
        tid = entry.name.upper()
        if not _TID_RE.fullmatch(tid):
            continue
        try:
            if os.path.commonpath([root_real, os.path.realpath(entry.path)]) != root_real:
                continue
        except ValueError:
            continue

        metal_dir = os.path.join(entry.path, 'metal-sources')
        found, _err = _scan_metal_sources_tree(metal_dir, allow_symlinks_as_error=False)
        if not found:
            continue

        uncomp_bytes = sum(sz for _, _, sz in found)
        est_comp = int(round(uncomp_bytes * _ZSTD_ESTIMATE_RATIO)) if uncomp_bytes > 0 else 0
        games.append({
            'title_id': tid,
            'app_name': _read_seed_app_name(entry.path),
            'files': [rel for rel, _, _ in found],
            'uncompressed_bytes': uncomp_bytes,
            'estimated_compressed_bytes': est_comp,
        })

    games.sort(key=lambda g: (-g['uncompressed_bytes'], g['title_id']))
    total_files = sum(len(g['files']) for g in games)
    total_uncomp = sum(g['uncompressed_bytes'] for g in games)
    total_est_comp = sum(g['estimated_compressed_bytes'] for g in games)
    total_est_saved = max(0, total_uncomp - total_est_comp)

    return {
        'seed_root': root_abs,
        'zstd_available': zstd_ok,
        'total_games': len(games),
        'total_files': total_files,
        'uncompressed_bytes': total_uncomp,
        'estimated_compressed_bytes': total_est_comp,
        'estimated_saved_bytes': total_est_saved,
        'games': games,
    }


def compress_seeds(seed_root=None, title_ids=None, progress_cb=None, level=3):
    """Stream-compresses legacy uncompressed metal-sources/**/b-*.img files into .img.zst.
    Verifies every compressed archive before atomic replace and unlinks .img only after success."""
    if isinstance(level, bool) or not isinstance(level, int) or not (1 <= level <= 22):
        raise ValueError(f'invalid zstd compression level: {level!r}')
    if _zstd_backend() is None:
        raise RuntimeError('zstd compression is unavailable (install backports.zstd or zstd CLI)')

    root = os.fspath(seed_root) if seed_root else default_seed_root()
    if os.path.lexists(root):
        st = os.lstat(root)
        if _is_symlink_or_reparse(root, st):
            raise ValueError(f'seed_root must not be a symlink: {root}')
        if not stat.S_ISDIR(st.st_mode):
            raise ValueError(f'seed_root is not a directory: {root}')

    wanted_tids = None
    if title_ids:
        seen_tids = []
        for raw_tid in title_ids:
            t = _validate_title_id(raw_tid)
            if t not in seen_tids:
                seen_tids.append(t)
        wanted_tids = seen_tids

    worklist = []   # list of dicts: {title_id, seed_dir, files: [(rel, abs_path, img_sz, zst_sz)], before_bytes, scan_error}
    if os.path.isdir(root):
        root_real = os.path.realpath(root)
        with os.scandir(root) as it:
            dir_entries = sorted(it, key=lambda e: e.name)

        by_tid = {}
        for entry in dir_entries:
            if entry.name.startswith('.'):
                continue
            tid = entry.name.upper()
            if not _TID_RE.fullmatch(tid):
                continue
            by_tid.setdefault(tid, []).append(entry)

        iter_tids = wanted_tids if wanted_tids is not None else sorted(by_tid)
        for tid in iter_tids:
            entries_for_tid = by_tid.get(tid, [])
            if not entries_for_tid:
                continue
            entry = entries_for_tid[0]
            if entry.is_symlink() or _is_symlink_or_reparse(entry.path):
                worklist.append({
                    'title_id': tid,
                    'seed_dir': entry.path,
                    'files': [],
                    'before_bytes': 0,
                    'scan_error': f'symlink forbidden for seed directory: {entry.path}',
                })
                continue
            if not entry.is_dir(follow_symlinks=False):
                continue
            try:
                if os.path.commonpath([root_real, os.path.realpath(entry.path)]) != root_real:
                    worklist.append({
                        'title_id': tid,
                        'seed_dir': entry.path,
                        'files': [],
                        'before_bytes': 0,
                        'scan_error': f'seed directory escapes seed_root: {entry.path}',
                    })
                    continue
            except ValueError:
                continue

            metal_dir = os.path.join(entry.path, 'metal-sources')
            found, scan_err = _scan_metal_sources_tree(metal_dir, allow_symlinks_as_error=True)
            if not found and not scan_err:
                continue

            file_items = []
            game_before = 0
            for rel, img_p, img_sz in found:
                zst_p = img_p + '.zst'
                zst_sz = 0
                if os.path.lexists(zst_p) and not os.path.islink(zst_p) and os.path.isfile(zst_p):
                    try:
                        zst_sz = os.path.getsize(zst_p)
                    except OSError:
                        zst_sz = 0
                file_items.append((rel, img_p, img_sz, zst_sz))
                game_before += img_sz + zst_sz

            worklist.append({
                'title_id': tid,
                'seed_dir': entry.path,
                'files': file_items,
                'before_bytes': game_before,
                'scan_error': scan_err,
            })

    worklist.sort(key=lambda item: (-item['before_bytes'], item['title_id']))
    total_games = len(worklist)
    total_files = sum(len(item['files']) for item in worklist)
    total_bytes = sum(item['before_bytes'] for item in worklist)

    def _emit(event_dict):
        if progress_cb is not None:
            progress_cb(event_dict)

    stop_ctrl = _CompressStopController()
    installed_handlers = {}
    is_main = threading.current_thread() is threading.main_thread()
    if is_main:
        def _handle_signal(_signum, _frame):
            stop_ctrl.request_stop()
        for sig_name in ('SIGTERM', 'SIGINT'):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                try:
                    installed_handlers[sig] = signal.getsignal(sig)
                    signal.signal(sig, _handle_signal)
                except (OSError, ValueError):
                    pass

    t_start = time.monotonic()
    results = []
    completed_games = 0
    failed_games = 0
    agg_before = 0
    agg_after = 0

    try:
        _emit({
            'event': 'start',
            'total_games': total_games,
            'total_files': total_files,
            'total_bytes': total_bytes,
        })

        for idx, item in enumerate(worklist, start=1):
            if stop_ctrl.stopped:
                break

            tid = item['title_id']
            before_b = item['before_bytes']
            _emit({
                'event': 'item_start',
                'index': idx,
                'total_games': total_games,
                'title_id': tid,
                'before_bytes': before_b,
            })

            file_items = item['files']
            per_file_after = [img_sz + zst_sz for _rel, _p, img_sz, zst_sz in file_items]
            files_compressed = 0

            try:
                if item['scan_error']:
                    raise ValueError(item['scan_error'])

                for f_idx, (rel, img_path, img_sz, _zst_sz) in enumerate(file_items):
                    stop_ctrl.check()

                    # 1. Verify regular non-symlink file and DMROMFS1 magic
                    fin, fst = _open_regular_nofollow(img_path)
                    try:
                        head_magic = fin.read(len(romfs_image.MAGIC))
                    finally:
                        fin.close()
                    if head_magic != romfs_image.MAGIC:
                        raise ValueError(f'invalid RomFS magic in {tid}/{rel} (expected DMROMFS1)')
                    src_size = fst.st_size

                    zst_path = img_path + '.zst'
                    existing_valid_zst = False
                    if os.path.lexists(zst_path):
                        zst_st = os.lstat(zst_path)
                        if _is_symlink_or_reparse(zst_path, zst_st):
                            raise ValueError(f'symlink forbidden at destination: {zst_path}')
                        if not stat.S_ISREG(zst_st.st_mode):
                            raise ValueError(f'non-regular file at destination: {zst_path}')
                        try:
                            _zstd_verify_and_decompress_stream(
                                zst_path,
                                dst_path=None,
                                expected_magic=romfs_image.MAGIC,
                                stop_ctrl=stop_ctrl,
                            )
                            existing_valid_zst = True
                        except _CompressStopped:
                            raise
                        except Exception:
                            existing_valid_zst = False

                    if existing_valid_zst:
                        # 7. Existing .img.zst verified cleanly as DMROMFS1: unlink duplicate .img
                        new_zst_size = os.path.getsize(zst_path)
                        os.unlink(img_path)
                        per_file_after[f_idx] = new_zst_size
                        files_compressed += 1
                    else:
                        # 2. Disk free-space preflight on target volume
                        parent_dir = os.path.dirname(img_path)
                        free_bytes = shutil.disk_usage(parent_dir).free
                        reserve = max(_ZSTD_RESERVE_MIN_BYTES, int(src_size * _ZSTD_RESERVE_RATIO))
                        if free_bytes < reserve:
                            raise OSError(
                                errno.ENOSPC,
                                f'insufficient disk space for {tid}/{rel}: {free_bytes} bytes free, need at least {reserve} bytes',
                            )

                        # 3. Stream-compress to same-directory .tmp
                        tmp_zst = zst_path + '.tmp'
                        if os.path.islink(tmp_zst):
                            raise ValueError(f'symlink forbidden at temp path: {tmp_zst}')
                        _zstd_compress_stream(img_path, tmp_zst, level=level, stop_ctrl=stop_ctrl)

                        # 4. Full streaming decompression verify (complete frame + DMROMFS1 + exact byte count)
                        _zstd_verify_and_decompress_stream(
                            tmp_zst,
                            dst_path=None,
                            expected_size=src_size,
                            expected_magic=romfs_image.MAGIC,
                            stop_ctrl=stop_ctrl,
                        )
                        stop_ctrl.check()

                        # 5. Atomic replace
                        os.replace(tmp_zst, zst_path)
                        stop_ctrl.discard_tmp(tmp_zst)

                        # 6. Unlink original .img ONLY AFTER atomic replace succeeded
                        new_zst_size = os.path.getsize(zst_path)
                        os.unlink(img_path)
                        per_file_after[f_idx] = new_zst_size
                        files_compressed += 1

                _refresh_seed_json_timestamp(item['seed_dir'])

                after_b = sum(per_file_after)
                saved_b = max(0, before_b - after_b)
                completed_games += 1
                agg_before += before_b
                agg_after += after_b
                res_entry = {
                    'title_id': tid,
                    'status': 'completed',
                    'before_bytes': before_b,
                    'after_bytes': after_b,
                    'saved_bytes': saved_b,
                    'files_compressed': files_compressed,
                }
                results.append(res_entry)
                _emit({
                    'event': 'item_done',
                    'index': idx,
                    'total_games': total_games,
                    'title_id': tid,
                    'before_bytes': before_b,
                    'after_bytes': after_b,
                    'saved_bytes': saved_b,
                    'files_compressed': files_compressed,
                })
            except _CompressStopped:
                stop_ctrl.cleanup_tmps()
                break
            except Exception as exc:
                stop_ctrl.cleanup_tmps()
                after_b = sum(per_file_after)
                saved_b = max(0, before_b - after_b)
                failed_games += 1
                agg_before += before_b
                agg_after += after_b
                results.append({
                    'title_id': tid,
                    'status': 'error',
                    'before_bytes': before_b,
                    'after_bytes': after_b,
                    'saved_bytes': saved_b,
                    'files_compressed': files_compressed,
                    'error': str(exc),
                })
                _emit({
                    'event': 'item_error',
                    'index': idx,
                    'total_games': total_games,
                    'title_id': tid,
                    'before_bytes': before_b,
                    'error': str(exc),
                })

        status = 'stopped' if stop_ctrl.stopped else ('partial' if failed_games > 0 else 'completed')
        elapsed_sec = round(time.monotonic() - t_start, 3)
        saved_total = max(0, agg_before - agg_after)
        done_payload = {
            'event': 'done',
            'status': status,
            'completed_games': completed_games,
            'failed_games': failed_games,
            'before_bytes': agg_before,
            'after_bytes': agg_after,
            'saved_bytes': saved_total,
            'elapsed_sec': elapsed_sec,
            'results': results,
        }
        _emit(done_payload)
        return done_payload
    finally:
        stop_ctrl.cleanup_tmps()
        for sig, prev in installed_handlers.items():
            try:
                signal.signal(sig, prev)
            except (OSError, ValueError):
                pass


def _build_cli_parser():
    common_sub = argparse.ArgumentParser(add_help=False)
    common_sub.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='print structured JSON output')

    ap = argparse.ArgumentParser(
        description='Manage persistent NX2Apple / nxnative build seeds (Schema v1)',
    )
    ap.add_argument('--json', action='store_true', default=False, help='print structured JSON output')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_root = sub.add_parser('default-root', parents=[common_sub], help='print the default build seed root folder')
    p_root.set_defaults(cmd='default-root')

    p_ins = sub.add_parser('inspect', parents=[common_sub], help='inspect and validate a build seed')
    p_ins.add_argument('seed_path', nargs='?', default=None, help='seed directory or seed root')
    p_ins.add_argument('--seed-cache-dir', '--seed-root', dest='seed_root', default=None, help='seed cache root directory')
    p_ins.add_argument('--title-id', dest='title_id', default=None, help='16-digit hex title ID')

    p_adopt = sub.add_parser('adopt', parents=[common_sub], help='adopt a legacy <TID>_build folder into a persistent seed')
    p_adopt.add_argument('--seed-cache-dir', '--seed-root', dest='seed_root', default=None, help='seed cache root directory')
    p_adopt.add_argument('--title-id', required=True, dest='title_id', help='16-digit hex title ID')
    p_adopt.add_argument('--work-dir', '--work', required=True, dest='work_dir', help='legacy <TID>_build directory')
    p_adopt.add_argument('--app-path', '--app', dest='app_path', default=None, help='optional existing Mac .app bundle')
    p_adopt.add_argument(
        '--img-path', '--img', '--romfs-from', dest='img_path', default=None,
        help='optional RomFS .img file (with optional .id sidecar and/or DMMSLTR1 shader trailer)',
    )

    p_stage = sub.add_parser('stage', parents=[common_sub], help='stage a build seed into a work directory')
    p_stage.add_argument('--seed-dir', required=True, dest='seed_dir', help='path to <seed_root>/<TID>')
    p_stage.add_argument('--work-dir', '--work', required=True, dest='work_dir', help='destination work directory')
    p_stage.add_argument('--pkg-ver', dest='pkg_ver', default=None, help='override extraction version tag')

    p_pre = sub.add_parser('prepare-prefill', parents=[common_sub], help='stage DMSH_PREFILL inputs for toolchain upgrades')
    p_pre.add_argument('--seed-dir', required=True, dest='seed_dir', help='path to <seed_root>/<TID>')
    p_pre.add_argument('--tmp-dir', required=True, dest='tmp_dir', help='temporary directory for prefill_mac and prefill_ios')
    p_pre.add_argument('--source', '--prefill-msl', action='append', default=[], dest='sources', help='prefill source (.app, .img, msl dir, or b-<chain>)')
    p_pre.add_argument('--gfx-api', default='nvn', dest='gfx_api', help='graphics backend (default: nvn)')
    p_pre.add_argument('--target-chain', default=None, dest='target_chain', help='current target DMSH_CHAIN to exclude from old chains')

    p_scan = sub.add_parser('scan-uncompressed', parents=[common_sub], help='scan uncompressed metal-sources .img archives')
    p_scan.add_argument('--seed-cache-dir', '--seed-root', dest='seed_root', default=None, help='seed cache root directory')

    p_comp = sub.add_parser('compress-seeds', parents=[common_sub], help='compress legacy metal-sources .img archives with zstd')
    p_comp.add_argument('--seed-cache-dir', '--seed-root', dest='seed_root', default=None, help='seed cache root directory')
    p_comp.add_argument('--title-id', action='append', default=[], dest='title_ids', help='restrict compression to specific 16-hex title ID(s)')
    p_comp.add_argument('--progress', choices=('json', 'text'), default=None, dest='progress', help='emit line-delimited progress events')
    p_comp.add_argument('--level', type=int, default=3, dest='level', help='zstd compression level (default: 3)')

    return ap


def main(argv=None):
    ap = _build_cli_parser()
    args = ap.parse_args(argv)
    try:
        if args.cmd == 'default-root':
            root = default_seed_root()
            if args.json:
                print(json.dumps({'seed_root': root}, indent=2))
            else:
                print(root)
            return 0

        if args.cmd == 'inspect':
            target = args.seed_path or args.seed_root or default_seed_root()
            res = inspect_seed(target, title_id=args.title_id)
            if args.json:
                print(json.dumps(res, indent=2))
            else:
                state = 'valid' if res['valid'] else f"invalid ({res['reason']})"
                print(f"{res['path']}: {state}")
            return 0 if res['valid'] else 1

        if args.cmd == 'adopt':
            root = args.seed_root or default_seed_root()
            res = adopt_legacy_work(
                seed_root=root,
                title_id=args.title_id,
                work_dir=args.work_dir,
                app_path=args.app_path,
                img_path=args.img_path,
            )
            if args.json:
                print(json.dumps(res, indent=2))
            else:
                print(f"adopted {res['seed']['title_id']} -> {res['path']} (chain {res['seed']['chain'] or '-'})")
            return 0

        if args.cmd == 'stage':
            res = stage_seed_to_work(args.seed_dir, args.work_dir, pkg_ver=args.pkg_ver)
            if args.json:
                print(json.dumps(res, indent=2))
            else:
                print(f"staged {res['seed_dir']} -> {res['work_dir']} ({res['staged_files']} entries)")
            return 0

        if args.cmd == 'prepare-prefill':
            env_val, summary = prepare_prefill(
                seed_dir=args.seed_dir,
                prefill_sources=args.sources,
                tmp_dir=args.tmp_dir,
                gfx_api=args.gfx_api,
                target_chain=args.target_chain,
                log=(lambda m: print(m, file=sys.stderr, flush=True)) if args.json else None,
            )
            if args.json:
                print(json.dumps(summary, indent=2))
            else:
                print(env_val)
            return 0

        if args.cmd == 'scan-uncompressed':
            res = scan_uncompressed_seeds(seed_root=args.seed_root)
            if args.json:
                print(json.dumps(res, indent=2))
            else:
                print(
                    f"{res['seed_root']}: {res['total_games']} game(s), "
                    f"{res['total_files']} file(s), {res['uncompressed_bytes']} bytes"
                )
            return 0

        if args.cmd == 'compress-seeds':
            progress_mode = getattr(args, 'progress', None)
            sigterm_num = getattr(signal, 'SIGTERM', None)
            if sigterm_num is not None and threading.current_thread() is threading.main_thread():
                try:
                    signal.signal(sigterm_num, signal.SIG_IGN)
                except (OSError, ValueError):
                    pass

            def _progress_cb(ev):
                if progress_mode == 'json':
                    print(json.dumps(ev, ensure_ascii=False), flush=True)
                elif progress_mode == 'text':
                    kind = ev.get('event')
                    if kind == 'item_done':
                        print(
                            f"[{ev['index']}/{ev['total_games']}] {ev['title_id']}: "
                            f"{ev['before_bytes']} -> {ev['after_bytes']} bytes",
                            flush=True,
                        )
                    elif kind == 'item_error':
                        print(f"[{ev['index']}/{ev['total_games']}] {ev['title_id']}: error: {ev['error']}", flush=True)

            res = compress_seeds(
                seed_root=args.seed_root,
                title_ids=args.title_ids or None,
                progress_cb=_progress_cb if progress_mode else None,
                level=args.level,
            )
            if progress_mode != 'json':
                if args.json:
                    print(json.dumps(res, indent=2))
                else:
                    print(
                        f"{res['status']}: {res['completed_games']} completed, {res['failed_games']} failed, "
                        f"saved {res['saved_bytes']} bytes in {res['elapsed_sec']}s"
                    )
            if res['status'] == 'partial' and res['completed_games'] == 0 and res['failed_games'] > 0:
                return 1
            return 0
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        if getattr(args, 'progress', None) == 'json':
            print(json.dumps({'event': 'error', 'error': str(exc)}, ensure_ascii=False), flush=True)
            return 1
        if getattr(args, 'json', False):
            print(json.dumps({'valid': False, 'ok': False, 'error': str(exc)}, indent=2))
            return 1
        sys.stderr.write(f'[RED] {exc}\n')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
