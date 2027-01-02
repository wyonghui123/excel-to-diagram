# -*- coding: utf-8 -*-
"""Per-backend manifest 只读加载器（Phase 1.6 WP4.2）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP4.2

职责:
- 读取 ``meta/core/backend_manifests/<backend>.json`` 生成物并提供只读访问 API；
- 校验 schema_version / backend / 字段类型与条目元数据完整性；
- manifest 缺失、损坏、schema 不匹配或后端未知一律 fail-closed；
- 结果按文件路径缓存，测试/工具可调用 ``clear_cache()`` 重置。

边界:
- 本模块只依赖 ``meta.core.backend_contracts`` 与标准库，不 import ``meta.tests``；
- 不修改生成物；源数据变更须运行 ``scripts/gen_backend_manifests.py --write``。
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from meta.core import backend_contracts as contracts

__all__ = [
    'MANIFEST_SCHEMA_VERSION',
    'MANIFEST_DIR',
    'SCOPE_ALLOWLIST',
    'SCOPE_ALL',
    'BackendManifestError',
    'load_manifest',
    'manifest_path',
    'clear_cache',
    'scope_mode',
    'ready_test_files',
    'is_ready',
    'excluded_tests',
    'excluded_scaffolds',
    'excluded_patterns',
    'excluded_test_reason',
    'excluded_scaffold_reason',
    'excluded_pattern_hits',
    'compat_objects',
    'dialect_diffs',
    'ci_core_test_files',
]

MANIFEST_SCHEMA_VERSION = 1
SCOPE_ALLOWLIST = 'allowlist'
SCOPE_ALL = 'all'
MANIFEST_DIR = Path(__file__).resolve().parent / 'backend_manifests'

METADATA_FIELDS = ('reason', 'owner', 'removal_phase')
MANIFEST_KEYS = (
    'schema_version',
    'backend',
    'scope_mode',
    'source_snapshot_date',
    'ready_test_files',
    'excluded_tests',
    'excluded_scaffolds',
    'excluded_patterns',
    'compat_objects',
    'dialect_diffs',
    'ci_core_test_files',
)

_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

_CACHE: Dict[str, Dict[str, Any]] = {}
_PATTERN_CACHE: Dict[str, Tuple[Tuple[str, Any, str], ...]] = {}


class BackendManifestError(contracts.BackendConfigError):
    """manifest 缺失、损坏、schema 不匹配或后端未知。"""


def manifest_path(backend: Any) -> Path:
    """返回后端 manifest 文件路径（校验后端名）。"""
    try:
        name = contracts.normalize_backend_name(backend)
    except contracts.BackendConfigError as exc:
        raise BackendManifestError('未知/非法后端: %r (%s)' % (backend, exc)) from exc
    return MANIFEST_DIR / ('%s.json' % name)


def clear_cache() -> None:
    """清空已加载 manifest 与编译模式缓存。"""
    _CACHE.clear()
    _PATTERN_CACHE.clear()


def _fail(path: Path, message: str) -> None:
    raise BackendManifestError('%s: %s' % (path, message))


def _require_mapping(path: Path, category: str, value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail(path, '%s 条目必须为对象: %r' % (category, value))
    return value


def _require_keys(
    path: Path,
    category: str,
    entry: Mapping[str, Any],
    required: Tuple[str, ...],
    optional: Tuple[str, ...] = (),
) -> None:
    allowed = set(required) | set(optional)
    extra = set(entry.keys()) - allowed
    if extra:
        _fail(path, '%s 条目含未知字段: %s' % (category, sorted(extra)))
    missing = set(required) - set(entry.keys())
    if missing:
        _fail(path, '%s 条目缺少字段: %s' % (category, sorted(missing)))


def _require_text(
    path: Path,
    category: str,
    entry: Mapping[str, Any],
    field: str,
) -> str:
    value = entry.get(field)
    if not isinstance(value, str) or not value.strip():
        _fail(path, '%s 条目字段 %s 必须为非空字符串' % (category, field))
    return value


def _require_metadata(path: Path, category: str, entry: Mapping[str, Any]) -> None:
    for field in METADATA_FIELDS:
        _require_text(path, category, entry, field)


def _require_list(path: Path, key: str, value: Any) -> List[Any]:
    if not isinstance(value, list):
        _fail(path, '%s 必须为数组' % key)
    return value


def _validate_ready_entries(
    path: Path,
    category: str,
    raw_entries: Any,
) -> List[Dict[str, Any]]:
    entries = _require_list(path, category, raw_entries)
    seen = set()
    result: List[Dict[str, Any]] = []
    required = ('path',) + METADATA_FIELDS
    for raw in entries:
        entry = _require_mapping(path, category, raw)
        _require_keys(path, category, entry, required)
        rel = _require_text(path, category, entry, 'path')
        _require_metadata(path, category, entry)
        if rel in seen:
            _fail(path, '%s 条目重复: %s' % (category, rel))
        seen.add(rel)
        result.append(dict(entry))
    return result


def _validate_excluded_tests(path: Path, raw_entries: Any) -> List[Dict[str, Any]]:
    category = 'excluded_tests'
    entries = _require_list(path, category, raw_entries)
    seen = set()
    result: List[Dict[str, Any]] = []
    required = ('test',) + METADATA_FIELDS
    for raw in entries:
        entry = _require_mapping(path, category, raw)
        _require_keys(path, category, entry, required)
        test = _require_text(path, category, entry, 'test')
        _require_metadata(path, category, entry)
        if test in seen:
            _fail(path, '%s 条目重复: %s' % (category, test))
        seen.add(test)
        result.append(dict(entry))
    return result


def _validate_excluded_scaffolds(path: Path, raw_entries: Any) -> List[Dict[str, Any]]:
    category = 'excluded_scaffolds'
    entries = _require_list(path, category, raw_entries)
    seen = set()
    result: List[Dict[str, Any]] = []
    required = ('target',) + METADATA_FIELDS
    for raw in entries:
        entry = _require_mapping(path, category, raw)
        _require_keys(path, category, entry, required, optional=('kind',))
        target = _require_text(path, category, entry, 'target')
        _require_metadata(path, category, entry)
        if 'kind' in entry:
            _require_text(path, category, entry, 'kind')
        if target in seen:
            _fail(path, '%s 条目重复: %s' % (category, target))
        seen.add(target)
        result.append(dict(entry))
    return result


def _validate_excluded_patterns(path: Path, raw_entries: Any) -> List[Dict[str, Any]]:
    category = 'excluded_patterns'
    entries = _require_list(path, category, raw_entries)
    seen = set()
    result: List[Dict[str, Any]] = []
    required = ('id', 'regex') + METADATA_FIELDS
    for raw in entries:
        entry = _require_mapping(path, category, raw)
        _require_keys(path, category, entry, required, optional=('severity',))
        pattern_id = _require_text(path, category, entry, 'id')
        regex = _require_text(path, category, entry, 'regex')
        _require_metadata(path, category, entry)
        if 'severity' in entry and entry['severity'] not in ('low', 'medium', 'high'):
            _fail(path, '%s[%s] severity 非法: %r' % (
                category, pattern_id, entry['severity']))
        try:
            re.compile(regex)
        except re.error as exc:
            _fail(path, '%s[%s] 非法正则: %s' % (category, pattern_id, exc))
        if pattern_id in seen:
            _fail(path, '%s 条目重复: %s' % (category, pattern_id))
        seen.add(pattern_id)
        result.append(dict(entry))
    return result


def _validate_compat_objects(path: Path, raw_entries: Any) -> List[Dict[str, Any]]:
    category = 'compat_objects'
    entries = _require_list(path, category, raw_entries)
    seen = set()
    result: List[Dict[str, Any]] = []
    required = ('name', 'backend', 'kind', 'statement') + METADATA_FIELDS
    for raw in entries:
        entry = _require_mapping(path, category, raw)
        _require_keys(path, category, entry, required)
        name = _require_text(path, category, entry, 'name')
        _require_text(path, category, entry, 'backend')
        _require_text(path, category, entry, 'kind')
        _require_text(path, category, entry, 'statement')
        _require_metadata(path, category, entry)
        if name in seen:
            _fail(path, '%s 条目重复: %s' % (category, name))
        seen.add(name)
        result.append(dict(entry))
    return result


def _validate_dialect_diffs(path: Path, raw_entries: Any) -> List[Dict[str, Any]]:
    category = 'dialect_diffs'
    entries = _require_list(path, category, raw_entries)
    seen = set()
    result: List[Dict[str, Any]] = []
    required = ('id', 'sqlite', 'pg', 'impl', 'tests') + METADATA_FIELDS
    for raw in entries:
        entry = _require_mapping(path, category, raw)
        _require_keys(path, category, entry, required)
        diff_id = _require_text(path, category, entry, 'id')
        _require_text(path, category, entry, 'sqlite')
        _require_text(path, category, entry, 'pg')
        impl_key = _require_text(path, category, entry, 'impl')
        tests_raw = entry.get('tests')
        if not isinstance(tests_raw, list) or not tests_raw:
            _fail(path, '%s[%s] tests 必须为非空数组' % (category, diff_id))
        for nodeid in tests_raw:
            if not isinstance(nodeid, str) or not nodeid.strip():
                _fail(path, '%s[%s] tests 含非法 nodeid: %r' % (category, diff_id, nodeid))
        try:
            contracts.resolve_dialect_diff_impl(impl_key)
        except contracts.BackendConfigError as exc:
            _fail(path, '%s[%s] impl key 无法解析: %s' % (category, diff_id, exc))
        _require_metadata(path, category, entry)
        if diff_id in seen:
            _fail(path, '%s 条目重复: %s' % (category, diff_id))
        seen.add(diff_id)
        result.append(dict(entry))
    return result


def _validate_manifest(
    name: str,
    raw: Any,
    path: Path,
) -> Dict[str, Any]:
    if not isinstance(raw, Mapping):
        _fail(path, 'manifest 顶层必须为对象')
    if set(raw.keys()) != set(MANIFEST_KEYS):
        _fail(
            path,
            'manifest 字段集合不匹配（期望 %s，实际 %s）'
            % (list(MANIFEST_KEYS), sorted(raw.keys())),
        )
    version = raw.get('schema_version')
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version != MANIFEST_SCHEMA_VERSION
    ):
        _fail(
            path,
            'schema_version 不匹配（期望 %d，实际 %r）'
            % (MANIFEST_SCHEMA_VERSION, version),
        )
    backend = raw.get('backend')
    if not isinstance(backend, str) or backend != name:
        _fail(path, 'backend 字段与文件名不一致: %r != %r' % (backend, name))
    scope = raw.get('scope_mode')
    if not isinstance(scope, str) or scope not in (SCOPE_ALLOWLIST, SCOPE_ALL):
        _fail(path, 'scope_mode 非法: %r' % (scope,))
    snapshot_date = raw.get('source_snapshot_date')
    if not isinstance(snapshot_date, str) or not _DATE_RE.match(snapshot_date):
        _fail(path, 'source_snapshot_date 非法: %r' % (snapshot_date,))

    return {
        'schema_version': version,
        'backend': backend,
        'scope_mode': scope,
        'source_snapshot_date': snapshot_date,
        'ready_test_files': _validate_ready_entries(
            path, 'ready_test_files', raw.get('ready_test_files'),
        ),
        'excluded_tests': _validate_excluded_tests(
            path, raw.get('excluded_tests'),
        ),
        'excluded_scaffolds': _validate_excluded_scaffolds(
            path, raw.get('excluded_scaffolds'),
        ),
        'excluded_patterns': _validate_excluded_patterns(
            path, raw.get('excluded_patterns'),
        ),
        'compat_objects': _validate_compat_objects(
            path, raw.get('compat_objects'),
        ),
        'dialect_diffs': _validate_dialect_diffs(
            path, raw.get('dialect_diffs'),
        ),
        'ci_core_test_files': _validate_ready_entries(
            path, 'ci_core_test_files', raw.get('ci_core_test_files'),
        ),
    }


def _resolve(backend: Any) -> Tuple[str, Dict[str, Any]]:
    path = manifest_path(backend)
    key = str(path)
    cached = _CACHE.get(key)
    if cached is not None:
        return key, cached
    if not path.is_file():
        raise BackendManifestError('manifest 缺失: %s' % path)
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackendManifestError('manifest 读取/解析失败: %s (%s)' % (path, exc)) from exc
    data = _validate_manifest(path.stem, raw, path)
    _CACHE[key] = data
    return key, data


def load_manifest(backend: Any) -> Dict[str, Any]:
    """加载并校验后端 manifest（返回深拷贝，调用方修改不污染缓存）。"""
    _key, data = _resolve(backend)
    return copy.deepcopy(data)


def scope_mode(backend: Any) -> str:
    """返回后端测试选择模式（allowlist / all）。"""
    _key, data = _resolve(backend)
    return data['scope_mode']


def ready_test_files(backend: Any) -> Tuple[str, ...]:
    """返回后端就绪测试文件元组（按 manifest 顺序）。"""
    _key, data = _resolve(backend)
    return tuple(entry['path'] for entry in data['ready_test_files'])


def is_ready(backend: Any, path: Any) -> bool:
    """判断测试文件是否属于后端就绪范围；scope_mode=all 时恒为 True。"""
    _key, data = _resolve(backend)
    if data['scope_mode'] in (SCOPE_ALL,):
        return True
    normalized = str(path or '').strip().replace('\\', '/')
    while normalized.startswith('./'):
        normalized = normalized[2:]
    target = normalized.split('::', 1)[0]
    return target in {entry['path'] for entry in data['ready_test_files']}


def excluded_tests(backend: Any) -> Tuple[Dict[str, Any], ...]:
    """返回后端 excluded_tests 条目元组（拷贝）。"""
    _key, data = _resolve(backend)
    return tuple(copy.deepcopy(entry) for entry in data['excluded_tests'])


def excluded_scaffolds(backend: Any) -> Tuple[Dict[str, Any], ...]:
    """返回后端 excluded_scaffolds 条目元组（拷贝）。"""
    _key, data = _resolve(backend)
    return tuple(copy.deepcopy(entry) for entry in data['excluded_scaffolds'])


def excluded_patterns(backend: Any) -> Tuple[Dict[str, Any], ...]:
    """返回后端 excluded_patterns 条目元组（拷贝）。"""
    _key, data = _resolve(backend)
    return tuple(copy.deepcopy(entry) for entry in data['excluded_patterns'])


def excluded_test_reason(backend: Any, nodeid: str) -> Optional[str]:
    """命中 excluded_tests 时返回原因，否则 None（匹配语义同旧登记表）。"""
    _key, data = _resolve(backend)
    normalized = str(nodeid or '').replace('\\', '/')
    for entry in data['excluded_tests']:
        target = entry['test']
        if '::' in target:
            if normalized.endswith(target):
                return entry['reason']
        elif normalized == target or normalized.startswith(target + '::'):
            return entry['reason']
    return None


def excluded_scaffold_reason(backend: Any, target: str) -> Optional[str]:
    """命中 excluded_scaffolds 时返回原因，否则 None（模块级条目匹配其下符号）。"""
    _key, data = _resolve(backend)
    module = str(target or '').split('::', 1)[0]
    for entry in data['excluded_scaffolds']:
        if entry['target'] in (target, module):
            return entry['reason']
    return None


def _pattern_entries(backend: Any) -> Tuple[Tuple[str, Any, str], ...]:
    key, data = _resolve(backend)
    cached = _PATTERN_CACHE.get(key)
    if cached is not None:
        return cached
    compiled = tuple(
        (entry['id'], re.compile(entry['regex']), entry['reason'])
        for entry in data['excluded_patterns']
    )
    _PATTERN_CACHE[key] = compiled
    return compiled


def excluded_pattern_hits(backend: Any, text: str) -> Tuple[str, ...]:
    """返回文本命中的 excluded_patterns id（manifest 顺序去重）。"""
    if not text:
        return ()
    hits: List[str] = []
    for pattern_id, pattern_re, _reason in _pattern_entries(backend):
        if pattern_re.search(text) and pattern_id not in hits:
            hits.append(pattern_id)
    return tuple(hits)


def compat_objects(backend: Any) -> Tuple[Dict[str, Any], ...]:
    """返回后端 compat_objects 条目元组（拷贝）。"""
    _key, data = _resolve(backend)
    return tuple(copy.deepcopy(entry) for entry in data['compat_objects'])


def dialect_diffs(backend: Any) -> Tuple[Dict[str, Any], ...]:
    """返回后端 dialect_diffs 条目元组（拷贝，tests 转为 tuple）。"""
    _key, data = _resolve(backend)
    result = []
    for entry in data['dialect_diffs']:
        item = copy.deepcopy(entry)
        item['tests'] = tuple(item.get('tests', ()))
        result.append(item)
    return tuple(result)


def ci_core_test_files(backend: Any) -> Tuple[str, ...]:
    """返回后端 CI 核心门禁测试文件元组。"""
    _key, data = _resolve(backend)
    return tuple(entry['path'] for entry in data['ci_core_test_files'])
