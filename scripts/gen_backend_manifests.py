#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gen_backend_manifests.py - Per-backend 测试/兼容清单生成器（Phase 1.6 WP4.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP4.1

职责:
- 从已注册 profile、测试注册表（backend_test_registry）与契约（backend_contracts）
  读取清单源数据，生成 ``meta/core/backend_manifests/<backend>.json``；
- 每条清单项必须带 reason/owner/removal_phase；旧字符串条目按类别补齐默认元数据；
- 确定性排序、无运行时时间戳，同输入重复生成字节一致；
- ``--check`` 比对磁盘（无漂移 0 / 漂移或缺失 1 / 生成或用法错误 2）。

用法:
  python scripts/gen_backend_manifests.py --write
  python scripts/gen_backend_manifests.py --check
  python scripts/gen_backend_manifests.py --write --backend pg
  python scripts/gen_backend_manifests.py --check --root /path/to/repo
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meta.core import backend_contracts as contracts  # noqa: E402
from meta.core import backend_profiles as profiles  # noqa: E402
from meta.core import backend_test_registry as registry  # noqa: E402

SCHEMA_VERSION = 1
SOURCE_SNAPSHOT_DATE = '2027-01-02'
MANIFEST_DIR_REL = Path('meta') / 'core' / 'backend_manifests'

SCOPE_ALLOWLIST = 'allowlist'
SCOPE_ALL = 'all'

READY_DEFAULT_METADATA: Dict[str, str] = {
    'reason': 'PG 就绪测试文件（可在 PG/SQLite 双后端运行）',
    'owner': 'test-infra',
    'removal_phase': 'Phase 5（SQLite 退役后清单随后端收敛）',
}

CI_CORE_DEFAULT_METADATA: Dict[str, str] = {
    'reason': 'CI 核心门禁套件（Phase 1.6 WP4 由 manifest 派生）',
    'owner': 'platform-core',
    'removal_phase': 'Phase 5（CI 清单随后端收敛）',
}

SCOPE_MODE_BY_BACKEND: Dict[str, str] = {
    contracts.BACKEND_PG: SCOPE_ALLOWLIST,
    contracts.BACKEND_SQLITE: SCOPE_ALL,
}

CI_CORE_TEST_FILES_BY_BACKEND: Dict[str, Tuple[str, ...]] = {
    contracts.BACKEND_PG: (
        'meta/tests/service/sql/test_db_backends_contract.py',
        'meta/tests/service/sql/test_dialect_compat_matrix.py',
        'meta/tests/service/tenant/test_tenant_core_all.py',
        'meta/tests/service/tenant/test_tenant_isolation.py',
        'meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py',
    ),
    contracts.BACKEND_SQLITE: (),
}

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


class ManifestGenerationError(ValueError):
    """清单源数据校验失败或后端不支持。"""


def _require_text(category: str, entry: Mapping[str, Any], field: str) -> str:
    value = entry.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ManifestGenerationError(
            '%s 条目缺少必填字段 %s: %r' % (category, field, entry)
        )
    return value


def _validate_metadata(category: str, entry: Mapping[str, Any]) -> Dict[str, str]:
    return {
        field: _require_text(category, entry, field)
        for field in METADATA_FIELDS
    }


def _normalize_ready_entries(
    category: str,
    raw_entries: Iterable[Any],
    default_metadata: Mapping[str, str],
) -> List[Dict[str, str]]:
    normalized: List[Dict[str, str]] = []
    seen = set()
    for raw in raw_entries:
        if isinstance(raw, str):
            path = raw.strip()
            if not path:
                raise ManifestGenerationError('%s 条目路径不能为空' % category)
            entry = {'path': path}
            entry.update(default_metadata)
        elif isinstance(raw, Mapping):
            path = _require_text(category, raw, 'path')
            entry = {'path': path}
            entry.update(_validate_metadata(category, raw))
        else:
            raise ManifestGenerationError(
                '%s 条目类型非法（需字符串或对象）: %r' % (category, raw)
            )
        if path in seen:
            raise ManifestGenerationError('%s 条目重复: %s' % (category, path))
        seen.add(path)
        normalized.append(entry)
    normalized.sort(key=lambda item: item['path'])
    return normalized


def _normalize_excluded_tests(raw_entries: Iterable[Any]) -> List[Dict[str, str]]:
    category = 'excluded_tests'
    normalized: List[Dict[str, str]] = []
    seen = set()
    for raw in raw_entries:
        if not isinstance(raw, Mapping):
            raise ManifestGenerationError(
                '%s 条目必须为对象: %r' % (category, raw)
            )
        test = _require_text(category, raw, 'test')
        entry = {'test': test}
        entry.update(_validate_metadata(category, raw))
        if test in seen:
            raise ManifestGenerationError('%s 条目重复: %s' % (category, test))
        seen.add(test)
        normalized.append(entry)
    normalized.sort(key=lambda item: item['test'])
    return normalized


def _normalize_excluded_scaffolds(raw_entries: Iterable[Any]) -> List[Dict[str, str]]:
    category = 'excluded_scaffolds'
    normalized: List[Dict[str, str]] = []
    seen = set()
    for raw in raw_entries:
        if not isinstance(raw, Mapping):
            raise ManifestGenerationError(
                '%s 条目必须为对象: %r' % (category, raw)
            )
        target = _require_text(category, raw, 'target')
        entry = {'target': target}
        entry.update(_validate_metadata(category, raw))
        kind = raw.get('kind')
        if kind is not None:
            if not isinstance(kind, str) or not kind.strip():
                raise ManifestGenerationError(
                    '%s 条目 kind 必须为非空字符串: %r' % (category, raw)
                )
            entry['kind'] = kind
        if target in seen:
            raise ManifestGenerationError('%s 条目重复: %s' % (category, target))
        seen.add(target)
        normalized.append(entry)
    normalized.sort(key=lambda item: item['target'])
    return normalized


def _normalize_excluded_patterns(raw_entries: Iterable[Any]) -> List[Dict[str, str]]:
    category = 'excluded_patterns'
    normalized: List[Dict[str, str]] = []
    seen = set()
    for raw in raw_entries:
        if not isinstance(raw, Mapping):
            raise ManifestGenerationError(
                '%s 条目必须为对象: %r' % (category, raw)
            )
        pattern_id = _require_text(category, raw, 'id')
        regex = _require_text(category, raw, 'regex')
        entry = {'id': pattern_id, 'regex': regex}
        entry.update(_validate_metadata(category, raw))
        severity = raw.get('severity')
        if severity is not None:
            if severity not in ('low', 'medium', 'high'):
                raise ManifestGenerationError(
                    '%s[%s] severity 非法: %r' % (category, pattern_id, severity)
                )
            entry['severity'] = severity
        if pattern_id in seen:
            raise ManifestGenerationError(
                '%s 条目重复: %s' % (category, pattern_id)
            )
        seen.add(pattern_id)
        normalized.append(entry)
    normalized.sort(key=lambda item: item['id'])
    return normalized


def _normalize_compat_objects(raw_entries: Iterable[Any]) -> List[Dict[str, str]]:
    category = 'compat_objects'
    normalized: List[Dict[str, str]] = []
    seen = set()
    for raw in raw_entries:
        if not isinstance(raw, Mapping):
            raise ManifestGenerationError(
                '%s 条目必须为对象: %r' % (category, raw)
            )
        name = _require_text(category, raw, 'name')
        backend = _require_text(category, raw, 'backend')
        kind = _require_text(category, raw, 'kind')
        statement = _require_text(category, raw, 'statement')
        entry = {
            'name': name,
            'backend': backend,
            'kind': kind,
            'statement': statement,
        }
        entry.update(_validate_metadata(category, raw))
        if name in seen:
            raise ManifestGenerationError('%s 条目重复: %s' % (category, name))
        seen.add(name)
        normalized.append(entry)
    normalized.sort(key=lambda item: item['name'])
    return normalized


def _normalize_dialect_diffs(raw_entries: Iterable[Any]) -> List[Dict[str, Any]]:
    category = 'dialect_diffs'
    normalized: List[Dict[str, Any]] = []
    seen = set()
    for raw in raw_entries:
        if not isinstance(raw, Mapping):
            raise ManifestGenerationError(
                '%s 条目必须为对象: %r' % (category, raw)
            )
        diff_id = _require_text(category, raw, 'id')
        tests_raw = raw.get('tests')
        if isinstance(tests_raw, str):
            tests_seq: Sequence[Any] = (tests_raw,)
        elif isinstance(tests_raw, (list, tuple)):
            tests_seq = tests_raw
        else:
            raise ManifestGenerationError(
                '%s[%s] tests 必须为字符串或列表' % (category, diff_id)
            )
        tests: List[str] = []
        for nodeid in tests_seq:
            if not isinstance(nodeid, str) or not nodeid.strip():
                raise ManifestGenerationError(
                    '%s[%s] tests 含非法 nodeid: %r'
                    % (category, diff_id, nodeid)
                )
            tests.append(nodeid)
        if not tests:
            raise ManifestGenerationError(
                '%s[%s] tests 不能为空' % (category, diff_id)
            )
        impl_key = _require_text(category, raw, 'impl')
        try:
            contracts.resolve_dialect_diff_impl(impl_key)
        except contracts.BackendConfigError as exc:
            raise ManifestGenerationError(
                '%s[%s] impl key 无法解析: %s' % (category, diff_id, exc)
            ) from exc
        entry: Dict[str, Any] = {
            'id': diff_id,
            'sqlite': _require_text(category, raw, 'sqlite'),
            'pg': _require_text(category, raw, 'pg'),
            'impl': impl_key,
            'tests': sorted(set(tests)),
        }
        entry.update(_validate_metadata(category, raw))
        if diff_id in seen:
            raise ManifestGenerationError(
                '%s 条目重复: %s' % (category, diff_id)
            )
        seen.add(diff_id)
        normalized.append(entry)
    normalized.sort(key=lambda item: item['id'])
    return normalized


def build_manifest(backend: Any) -> Dict[str, Any]:
    """构建单后端 manifest 数据（纯函数，便于单测 monkeypatch 源注册表）。"""
    try:
        name = contracts.normalize_backend_name(backend)
        contracts.get_profile(name)
    except contracts.BackendConfigError as exc:
        raise ManifestGenerationError('未知/非法后端: %r (%s)' % (backend, exc))
    if name not in SCOPE_MODE_BY_BACKEND:
        raise ManifestGenerationError('后端 %s 未配置 manifest scope_mode' % name)
    scope_mode = SCOPE_MODE_BY_BACKEND[name]

    ready_raw = registry.TEST_READY_FILES.get(name, ())
    if scope_mode == SCOPE_ALL:
        excluded_tests_raw: Iterable[Any] = ()
        excluded_scaffolds_raw: Iterable[Any] = ()
        excluded_patterns_raw: Iterable[Any] = ()
    else:
        excluded_tests_raw = registry.SQLITE_ONLY_TESTS
        excluded_scaffolds_raw = registry.SQLITE_ONLY_SCAFFOLDS
        excluded_patterns_raw = registry.SQLITE_ONLY_PATTERNS

    compat_raw = [
        obj for obj in profiles.TEST_COMPAT_OBJECTS
        if obj.get('backend') in (None, name)
    ]
    ci_core_raw = CI_CORE_TEST_FILES_BY_BACKEND.get(name, ())

    return {
        'schema_version': SCHEMA_VERSION,
        'backend': name,
        'scope_mode': scope_mode,
        'source_snapshot_date': SOURCE_SNAPSHOT_DATE,
        'ready_test_files': _normalize_ready_entries(
            'ready_test_files', ready_raw, READY_DEFAULT_METADATA,
        ),
        'excluded_tests': _normalize_excluded_tests(excluded_tests_raw),
        'excluded_scaffolds': _normalize_excluded_scaffolds(excluded_scaffolds_raw),
        'excluded_patterns': _normalize_excluded_patterns(excluded_patterns_raw),
        'compat_objects': _normalize_compat_objects(compat_raw),
        'dialect_diffs': _normalize_dialect_diffs(contracts.DIALECT_DIFFS),
        'ci_core_test_files': _normalize_ready_entries(
            'ci_core_test_files', ci_core_raw, CI_CORE_DEFAULT_METADATA,
        ),
    }


def dump_manifest(data: Mapping[str, Any]) -> str:
    """确定性 JSON 序列化（固定键序、UTF-8、无运行时时间戳）。"""
    ordered = {key: data[key] for key in MANIFEST_KEYS}
    return json.dumps(ordered, ensure_ascii=False, indent=2, sort_keys=False) + '\n'


def manifest_dir(root: Path) -> Path:
    return Path(root) / MANIFEST_DIR_REL


def manifest_path(root: Path, backend: str) -> Path:
    return manifest_dir(root) / ('%s.json' % backend)


def _selected_backends(backend: Optional[str]) -> Tuple[str, ...]:
    available = tuple(contracts.list_backends())
    if backend is None:
        return available
    try:
        name = contracts.normalize_backend_name(backend)
    except contracts.BackendConfigError as exc:
        raise ManifestGenerationError('未知/非法后端: %r (%s)' % (backend, exc))
    if name not in available:
        raise ManifestGenerationError('未注册后端: %r' % (backend,))
    return (name,)


def _write_one(root: Path, backend: str) -> Path:
    data = build_manifest(backend)
    target = manifest_path(root, backend)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dump_manifest(data), encoding='utf-8')
    return target


def _check_one(root: Path, backend: str) -> Optional[str]:
    target = manifest_path(root, backend)
    expected = dump_manifest(build_manifest(backend))
    if not target.is_file():
        return 'missing manifest: %s' % target
    actual = target.read_text(encoding='utf-8')
    if actual != expected:
        return 'drift detected: %s' % target
    return None


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='Per-backend 测试/兼容清单生成器（Phase 1.6 WP4.1）',
        epilog=(
            '退出码: 0 成功/无漂移; 1 manifest 漂移或缺失; 2 用法或生成错误。\n'
            '红线: 生成物不得手改；修改源注册表后重新 --write 并提交。'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true', help='生成并写入 manifest')
    mode.add_argument('--check', action='store_true', help='只读比对磁盘 manifest')
    parser.add_argument(
        '--backend',
        default=None,
        help='仅处理指定后端（默认全部已注册后端）',
    )
    parser.add_argument(
        '--root',
        default=None,
        help='项目根目录（默认脚本上级目录；测试/工具可用）',
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    root = Path(args.root).resolve() if args.root else PROJECT_ROOT
    if not root.is_dir():
        print('[ERROR] project root not found: %s' % root, file=sys.stderr)
        return 2
    try:
        backends = _selected_backends(args.backend)
        if args.write:
            for backend in backends:
                target = _write_one(root, backend)
                print('[MANIFEST] wrote %s' % target)
            return 0
        problems = []
        for backend in backends:
            problem = _check_one(root, backend)
            if problem:
                problems.append(problem)
        if problems:
            for problem in problems:
                print('[MANIFEST] %s' % problem, file=sys.stderr)
            print(
                '[MANIFEST] 修复: python scripts/gen_backend_manifests.py --write',
                file=sys.stderr,
            )
            return 1
        print('[MANIFEST] ok (%s)' % ', '.join(backends))
        return 0
    except ManifestGenerationError as exc:
        print('[ERROR] %s' % exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
