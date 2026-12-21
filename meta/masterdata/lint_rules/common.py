# -*- coding: utf-8 -*-
"""平台通用主数据规则（MDL-*，§5.5 裁定：仅保留可稳定、声明驱动的规则）。

MDL-01 ERROR 声明式：主数据服务模块不得直写他域主数据真源表。
  声明来源：meta/config/masterdata_service_bindings.yaml + schema.master_data_profile；
  允许在 binding 中通过 allow_write_tables 显式声明例外（需评审）。
MDL-02 WARN  动态异常归因（§5.5 降级）：本批不注册（避免启发式噪声），
  由运行时守卫/健康检查/复审覆盖。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Set

from meta.masterdata.lint_rules.registry import Rule, issue, register
from meta.tools import masterdata_common as common

_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §4.6 / §5.5'
_WRITE_RE = re.compile(
    r'(?is)\b(INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM)\s+[`"\[]?([a-zA-Z_][a-zA-Z0-9_]*)')


def _md_schema_tables(root: Path) -> Dict[str, Set[str]]:
    """返回 {schema_id: {its_table}} 仅 master_data_profile 对象。"""
    result: Dict[str, Set[str]] = {}
    schema_dir = root / 'meta' / 'schemas'
    if not schema_dir.exists():
        return result
    for path in sorted(schema_dir.glob('*.yaml')):
        try:
            data = common.load_yaml_file(path)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict) or not data.get('master_data_profile'):
            continue
        schema_id = str(data.get('id') or path.stem)
        table = str(data.get('table_name') or schema_id)
        result[schema_id] = {table}
    return result


def _module_file(root: Path, module_name: str) -> Path:
    candidate = root.joinpath(*module_name.split('.'))
    if candidate.with_suffix('.py').exists():
        return candidate.with_suffix('.py')
    pkg = candidate / '__init__.py'
    if pkg.exists():
        return pkg
    return candidate.with_suffix('.py')


def _check_mdl01(root: Path, changed_files=None) -> List[Dict[str, Any]]:
    root = Path(root)
    issues: List[Dict[str, Any]] = []
    registry = root / 'meta' / 'config' / 'masterdata_service_bindings.yaml'
    if not registry.exists():
        return issues
    changed_set = None
    registry_changed = False
    schema_changed = False
    if changed_files is not None:
        changed_set = {str(p).replace('\\', '/') for p in changed_files}
        registry_changed = 'meta/config/masterdata_service_bindings.yaml' in changed_set
        schema_changed = any(p.startswith('meta/schemas/') for p in changed_set)
        if not registry_changed and not schema_changed and not any(
                p.startswith(('meta/services/', 'meta/masterdata/')) for p in changed_set):
            return issues
    try:
        data = common.load_yaml_file(registry)
    except Exception:  # noqa: BLE001
        return issues
    tables_by_schema = _md_schema_tables(root)
    if not tables_by_schema:
        return issues
    for binding in (data or {}).get('bindings') or []:
        if not isinstance(binding, dict):
            continue
        schema_id = str(binding.get('schema') or '')
        own_tables = tables_by_schema.get(schema_id, set())
        allow = set(binding.get('allow_write_tables') or ())
        allowed = own_tables | allow
        module_name = str(binding.get('module') or '')
        path = _module_file(root, module_name)
        if not path.exists():
            continue
        rel = path.relative_to(root).as_posix()
        if changed_set is not None and not registry_changed and not schema_changed:
            if rel not in changed_set:
                continue
        text = path.read_text(encoding='utf-8', errors='replace')
        for match in _WRITE_RE.finditer(text):
            table = match.group(2)
            if table in allowed:
                continue
            foreign = [sid for sid, tables in tables_by_schema.items()
                       if table in tables and sid != schema_id]
            if not foreign:
                continue
            line = text.count('\n', 0, match.start()) + 1
            issues.append(issue(
                _rule_mdl01(), 'binding %s（schema=%s）直写他域主数据表 %s（归属 %s）'
                % (binding.get('id'), schema_id, table, ','.join(foreign)),
                file=rel, line=line, object=table, field='sql_write',
                fix_hint='改用对方域服务接口；确需直写则在 binding.allow_write_tables 声明并评审',
                baseline_key='MDL-01|%s|%s|%s' % (rel, table, schema_id)))
    return issues


def _rule_mdl01() -> Rule:
    for rule in _RULES_CACHE:
        if rule.rule_id == 'MDL-01':
            return rule
    raise RuntimeError('MDL-01 not registered')


_RULES_CACHE: List[Rule] = []


def register_rules() -> None:
    if _RULES_CACHE:
        return
    rule = Rule(
        rule_id='MDL-01', domain='common',
        name='主数据服务不直写他域主数据真源表', severity='ERROR',
        spec_ref=_SPEC, owner='masterdata-governance', check=_check_mdl01)
    _RULES_CACHE.append(rule)
    register(rule)


register_rules()
