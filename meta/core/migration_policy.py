# -*- coding: utf-8 -*-
"""迁移政策 owner（spec-rule-model-evolution §15.13 / M9-0c）。

唯一持有：
  - 迁移版本号解析 ``migration_version`` 与 ``PG_LEGACY_MAX_VERSION``；
  - 存量重复版本基线 ``KNOWN_DUPLICATE_VERSION_COUNTS`` 与新增重复版本门禁；
  - PG 覆盖口径：``baseline_covered``（纯结构且已进 PG 基线）/
    ``followup_backfill``（存量数据/列由后续 v617+ 迁移补齐）/ ``new_required``；
  - 新迁移文件契约检查（requires_tables/prerequisites/migrate/verify/rollback/migrate_pg）。

既有迁移文件不可修改：v603–v608 缺失 ``migrate_pg`` 只在此登记口径，不改历史文件。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from meta.core.backend_contracts import BACKEND_PG, resolve_provider

_MIGRATION_VERSION_RE = re.compile(r'^v(\d+)__')

_PG_MIGRATION_PROVIDER = resolve_provider(BACKEND_PG, 'migration')

#: PG 迁移版本边界唯一真源 = PG migration provider。
PG_LEGACY_MAX_VERSION = _PG_MIGRATION_PROVIDER.legacy_max_version()
#: M9 起新迁移统一从 v617 编号；此版本之后的全量内容兼容检查生效。
PG_NEW_MIGRATION_MIN_VERSION = _PG_MIGRATION_PROVIDER.new_migration_min_version()

#: 存量重复版本基线（版本号 → 文件数）；只允许减不增，新增重复版本一律门禁失败。
KNOWN_DUPLICATE_VERSION_COUNTS: Dict[int, int] = {
    110: 3, 111: 2, 114: 2, 138: 2, 139: 2,
    174: 2, 175: 2, 176: 2, 177: 2, 178: 2, 179: 2,
    191: 2, 228: 2, 229: 2, 230: 3, 231: 3, 247: 2, 264: 2, 271: 2,
    **{version: 2 for version in range(275, 306)},
    299: 3, 300: 4,
    317: 2, 398: 2, 483: 2, 495: 2, 520: 2, 525: 2, 608: 2,
}

#: 纯结构迁移且目标表/列已进 meta/schemas/generated_schema_pg.sql 基线。
PG_BASELINE_COVERED_MIGRATIONS: Dict[str, Dict[str, Any]] = {
    'v605__decision_table_tables.py': {
        'reason': '纯结构：decision_tables / decision_table_entries 已进 PG 基线',
        'evidence_tables': ('decision_tables', 'decision_table_entries'),
    },
    'v606__decision_definition_tables.py': {
        'reason': '纯结构：decision_definitions / decision_dependencies 已进 PG 基线',
        'evidence_tables': ('decision_definitions', 'decision_dependencies'),
    },
    'v607__decision_previous_ids.py': {
        'reason': '纯加列：previous_ids 列已进 PG 基线',
        'evidence_columns': (
            ('decision_tables', 'previous_ids'),
            ('decision_definitions', 'previous_ids'),
        ),
    },
}

#: 存量含数据/种子或基线未覆盖的迁移：PG 侧由后续迁移（v617+，带 migrate_pg）补齐。
PG_FOLLOWUP_BACKFILL_MIGRATIONS: Dict[str, Dict[str, Any]] = {
    'v603__finance_expense_control_metadata.py': {
        'reason': '含费控枚举/权限/参数/编号/类型/菜单种子，需 PG 后续回填',
        'follow_up': 'v617__rule_model_pg_legacy_parity',
    },
    'v604__finance_expense_p1_metadata.py': {
        'reason': '含费控 P1 权限/参数/菜单种子，需 PG 后续回填',
        'follow_up': 'v617__rule_model_pg_legacy_parity',
    },
    'v608__approval_condition_mode.py': {
        'reason': 'approval_policies 不在 PG 基线，需 PG 后续迁移补 condition_mode 列',
        'follow_up': 'v617__rule_model_pg_legacy_parity',
    },
    'v608__finance_expense_seed_sync.py': {
        'reason': '费控 YAML seeds 投影，需 PG 后续回填',
        'follow_up': 'v617__rule_model_pg_legacy_parity',
    },
}

NEW_MIGRATION_CONTRACT_FUNCTIONS: Tuple[str, ...] = (
    'requires_tables', 'prerequisites', 'migrate',
    'verify', 'rollback', 'migrate_pg',
)


def migration_version(migration_name: str) -> Optional[int]:
    """从迁移文件名解析版本号（v392__xxx.py → 392）；不合命名返回 None。"""
    match = _MIGRATION_VERSION_RE.match(os.path.basename(migration_name or ''))
    return int(match.group(1)) if match else None


def discover_migration_files(migrations_dir: Any) -> List[str]:
    directory = str(migrations_dir)
    if not os.path.isdir(directory):
        return []
    return sorted(
        name for name in os.listdir(directory)
        if (name.endswith('.py') or name.endswith('.sql'))
        and not name.startswith('_'))


def duplicate_version_report(migrations_dir: Any) -> Dict[str, Any]:
    """检测迁移版本号重复：存量基线只减不增，新增重复即 violation。"""
    groups: Dict[int, List[str]] = {}
    for name in discover_migration_files(migrations_dir):
        version = migration_version(name)
        if version is not None:
            groups.setdefault(version, []).append(name)
    duplicates: List[Dict[str, Any]] = []
    violations: List[Dict[str, Any]] = []
    for version, files in sorted(groups.items()):
        if len(files) <= 1:
            continue
        files = sorted(files)
        duplicates.append({'version': version, 'files': files})
        baseline = KNOWN_DUPLICATE_VERSION_COUNTS.get(version, 0)
        if len(files) > baseline:
            violations.append({
                'version': version,
                'files': files,
                'baseline_count': baseline,
                'message': 'v%d 重复版本号（%d 个文件）超出存量基线 %d'
                           % (version, len(files), baseline),
            })
    return {
        'ok': not violations,
        'duplicates': duplicates,
        'violations': violations,
        'checked_dir': str(migrations_dir),
    }


def is_pg_baseline_covered(migration_name: str) -> bool:
    return os.path.basename(migration_name) in PG_BASELINE_COVERED_MIGRATIONS


def is_pg_followup_backfill(migration_name: str) -> bool:
    return os.path.basename(migration_name) in PG_FOLLOWUP_BACKFILL_MIGRATIONS


def is_pg_skipped_legacy(migration_name: str) -> bool:
    """PG 侧不重放：<=585 历史、基线已覆盖、或已登记后续回填的存量迁移。"""
    version = migration_version(migration_name)
    if version is not None and version <= PG_LEGACY_MAX_VERSION:
        return True
    return is_pg_baseline_covered(migration_name) or is_pg_followup_backfill(
        migration_name)


def new_migration_contract_missing(file_path: Any) -> List[str]:
    """检查新迁移是否提供统一模板函数（§15.13.3）。"""
    path = Path(str(file_path))
    if not path.is_file():
        return ['file_missing']
    content = path.read_text(encoding='utf-8', errors='replace')
    missing = []
    for func in NEW_MIGRATION_CONTRACT_FUNCTIONS:
        if not re.search(r'^def\s+%s\s*\(' % func, content, re.M):
            missing.append(func)
    return missing


def pg_compatibility_report(migrations_dir: Any) -> Dict[str, Any]:
    """扫描迁移目录的 PG 覆盖口径：新迁移必须 PG 兼容，存量按登记分类。"""
    from meta.core.migration_runner import check_pg_migration_compatibility

    directory = Path(str(migrations_dir))
    errors: List[str] = []
    warnings: List[str] = []
    entries: Dict[str, Any] = {}
    existing = set(discover_migration_files(directory))
    for name in discover_migration_files(directory):
        version = migration_version(name)
        if version is None:
            entries[name] = {'status': 'unversioned_sqlite_only'}
            continue
        if version <= PG_LEGACY_MAX_VERSION:
            entries[name] = {'status': 'legacy_sqlite_only'}
            continue
        if is_pg_baseline_covered(name):
            entries[name] = {
                'status': 'baseline_covered',
                'reason': PG_BASELINE_COVERED_MIGRATIONS[name]['reason'],
            }
            continue
        if is_pg_followup_backfill(name):
            follow_up = PG_FOLLOWUP_BACKFILL_MIGRATIONS[name]['follow_up']
            follow_file = follow_up + '.py'
            covered = follow_file in existing and not new_migration_contract_missing(
                directory / follow_file)
            entries[name] = {
                'status': 'followup_backfill',
                'follow_up': follow_up,
                'covered': covered,
                'reason': PG_FOLLOWUP_BACKFILL_MIGRATIONS[name]['reason'],
            }
            if not covered:
                warnings.append(
                    '%s 需由后续迁移 %s（含 migrate_pg）补齐 PG 口径'
                    % (name, follow_up))
            continue
        if version < PG_NEW_MIGRATION_MIN_VERSION:
            # 存量 586–616 迁移：已带 migrate_pg 视为已接 PG；不再做全量内容扫描，
            # 避免历史 Python `strftime()` 等误报阻断（新迁移从 v617 起严格检查）。
            _path = directory / name
            content = _path.read_text(encoding='utf-8', errors='replace')
            if name.endswith('.py') and not re.search(
                    r'^def\s+migrate_pg\s*\(', content, re.M):
                errors.append('%s: missing migrate_pg(data_source)' % name)
                entries[name] = {
                    'status': 'rejected',
                    'hits': ['missing migrate_pg(data_source)'],
                }
            else:
                entries[name] = {'status': 'existing_pg_migration'}
            continue
        hits = check_pg_migration_compatibility(str(directory / name))
        if name.endswith('.py'):
            # 新迁移（v617+）硬契约：6 个模板函数齐全；缺一即阻断。
            for func in new_migration_contract_missing(directory / name):
                if func == 'migrate_pg' and any(
                        'migrate_pg' in hit for hit in hits):
                    continue
                hits.append('missing contract function: %s()' % func)
        if hits:
            errors.append('%s: %s' % (name, ', '.join(hits)))
            entries[name] = {'status': 'rejected', 'hits': hits}
        else:
            entries[name] = {'status': 'ok'}
    return {
        'ok': not errors,
        'errors': errors,
        'warnings': warnings,
        'migrations': entries,
    }
