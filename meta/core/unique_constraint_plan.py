# -*- coding: utf-8 -*-
"""[tenant-bo M5 2026-12-24] 元数据驱动的唯一约束统一规划（只读投影）。

依据: docs/specs/spec-tenant-bo-generalization-2026-12-24.md §12.4 M5 / §12.8 MD-06。

定位：
  · 与 business_key_resolver 同源：唯一身份组只来自 canonical + alternative_keys(unique)；
  · field.unique / indexes[type=unique] 仅作为 DDL 落点 hint，不再是第二身份语义；
  · schema_generator 通过本模块决定 resolver 唯一索引是否发射（不再保留本地抑制分支）；
  · review 用同一 plan 对账 DDL（identity.unique_plan）与重复声明（identity.duplicate_uniqueness）;
  · 本模块不做任何 DDL 写入、不参与运行期唯一性裁决。
"""
from __future__ import annotations

import datetime as _dt
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core import identity_contract as ic
from meta.core import tenancy as tenancy_core

DEFAULT_ROOT = Path(__file__).resolve().parents[2]


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    value = getattr(obj, name, default)
    return getattr(value, 'value', value) if hasattr(value, 'value') else value


def _field_items(obj: Any) -> List[Any]:
    return list(_get(obj, 'fields', None) or [])


def _field_id(field: Any) -> str:
    return str(_get(field, 'id', '') or '')


def _field_db_column(field: Any, fid: str) -> str:
    return str(_get(field, 'db_column', '') or fid or '')


def _field_unique(field: Any) -> bool:
    return _get(field, 'unique', False) is True


def _field_semantics(field: Any) -> Any:
    return _get(field, 'semantics', None)


def _sem_value(field: Any, name: str, default: Any = None) -> Any:
    sem = _field_semantics(field)
    if sem is None:
        return default
    if isinstance(sem, Mapping):
        return sem.get(name, default)
    return getattr(sem, name, default)


def _index_items(obj: Any) -> List[Any]:
    return list(_get(obj, 'indexes', None) or [])


def _index_fields(index: Any) -> List[str]:
    return [str(item) for item in (_get(index, 'fields', None) or [])]


def _index_unique(index: Any) -> bool:
    if _get(index, 'unique', False) is True:
        return True
    idx_type = _get(index, 'index_type', None) or _get(index, 'type', None)
    return str(idx_type or '').lower().endswith('unique')


def _normalize_condition(raw: Any) -> Optional[str]:
    text = re.split(r'--', str(raw or ''))[0]
    text = re.sub(r'\s+', ' ', text.strip().lower())
    return text or None


def _index_predicate(index: Any) -> Optional[str]:
    raw = _get(index, 'condition', None)
    if raw is None:
        return None
    return _normalize_condition(raw)


def _columns_for_fields(field_map: Mapping[str, Any], field_ids: Sequence[str]
                        ) -> Optional[List[str]]:
    columns: List[str] = []
    for fid in field_ids:
        field = field_map.get(fid)
        if field is None:
            return None
        col = _field_db_column(field, fid)
        if not col:
            return None
        columns.append(col)
    return columns


def _service_layer_unique_tables() -> set:
    try:
        from meta.masterdata.lint_rules.declarations import MDL06_EXCEPTIONS
    except Exception:  # noqa: BLE001
        return set()
    return set(MDL06_EXCEPTIONS)


def build_unique_plan(meta_object: Any, *, policy: Optional[Mapping[str, Any]] = None,
                      tenancy: Optional[str] = None) -> Dict[str, Any]:
    """构建单个对象的唯一约束计划（只读）。

    输出：
      constraints：身份唯一组（canonical + alternative_keys.unique）及其 landing 决策；
      hints：field.unique / 显式唯一索引（仅 DDL 落点）；
      resolved_hints / conflicts：hint 与身份组重叠是否被 plan 统一（resolved）或残余冲突；
      resolved_conflict_objects? 逐项列表。
    """
    if policy is None:
        policy = ic.load_policy()
    oid = str(_get(meta_object, 'id', '') or '')
    table = str(_get(meta_object, 'table_name', '') or '')
    tenancy_value = tenancy or ic.resolve_object_tenancy(meta_object)
    fields = _field_items(meta_object)
    field_map = {_field_id(field): field for field in fields}
    service_tables = _service_layer_unique_tables()

    declared_unique_tuples: set = set()
    declared_unique_entries: List[Dict[str, Any]] = []
    for index in _index_items(meta_object):
        if not _index_unique(index):
            continue
        idx_fields = tuple(_index_fields(index))
        if not idx_fields:
            continue
        idx_columns = _columns_for_fields(field_map, idx_fields)
        declared_unique_tuples.add(idx_fields)
        declared_unique_entries.append({
            'name': str(_get(index, 'name', '') or ''),
            'fields': list(idx_fields),
            'columns': idx_columns or [],
            'predicate': _index_predicate(index),
        })
    composite_unique_fields = set()
    for fields_tuple in declared_unique_tuples:
        if len(fields_tuple) > 1:
            composite_unique_fields.update(fields_tuple)

    def _suppressed_reason(field_ids: Sequence[str]) -> str:
        if any(set(field_ids) <= set(declared) for declared in declared_unique_tuples):
            return 'declared_index'
        for fid in field_ids:
            field = field_map.get(fid)
            if field is None:
                continue
            if _field_unique(field):
                return 'field_unique'
            if fid in composite_unique_fields:
                return 'field_unique'
            redundancy = _sem_value(field, 'redundancy', None)
            source_field = ''
            if isinstance(redundancy, Mapping):
                source_field = str(redundancy.get('source_field') or '')
            elif redundancy is not None:
                source_field = str(getattr(redundancy, 'source_field', '') or '')
            if source_field and source_field in composite_unique_fields:
                return 'field_unique'
            resolve_from = str(_sem_value(field, 'resolve_from_field', '') or '')
            if resolve_from and resolve_from in composite_unique_fields:
                return 'field_unique'
        return ''

    profile = ic.declaration_profile(meta_object)
    declared_canonical = [str(item) for item in (profile.get('canonical') or [])]
    declared_alt_unique = {
        tuple(str(f) for f in item.get('fields') or [])
        for item in (profile.get('alternative_keys') or [])
        if item.get('unique', True)}
    groups = ic.resolve_identity_groups(meta_object, unique_only=True, policy=policy)
    constraints: List[Dict[str, Any]] = []
    priority = 0
    for group in groups:
        if group.get('source') not in (ic.SOURCE_BUSINESS, ic.SOURCE_ALTERNATIVE):
            continue
        field_ids = [str(item) for item in group.get('fields') or []]
        columns = _columns_for_fields(field_map, field_ids)
        if not columns:
            continue
        source = str(group.get('source') or '')
        # policy.uniqueness.identity_sources 只认 canonical + alternative_keys(unique)；
        # legacy field fallback 被 resolver 归一为 business_key 来源，但不在 plan 身份来源内。
        if source == ic.SOURCE_BUSINESS:
            if not declared_canonical or sorted(field_ids) != sorted(declared_canonical):
                continue
        elif source == ic.SOURCE_ALTERNATIVE:
            if tuple(field_ids) not in declared_alt_unique:
                continue
        if table in service_tables:
            landing = 'service_layer_exception'
        elif source == ic.SOURCE_BUSINESS:
            reason = _suppressed_reason(field_ids)
            landing = 'covered_by_{0}'.format(reason) if reason else 'resolver_index'
        elif tuple(field_ids) in declared_unique_tuples:
            landing = 'covered_by_declared_index'
        else:
            landing = 'resolver_index'
        constraints.append({
            'fields': field_ids,
            'columns': columns,
            'predicate': group.get('predicate'),
            'source': source,
            'key_id': str(group.get('key_id') or ''),
            'scope': tenancy_value,
            'landing': landing,
            'priority': priority,
        })
        priority += 1

    field_unique_hints = [
        _field_id(field) for field in fields if _field_unique(field)]
    hints = {
        'field_unique': field_unique_hints,
        'declared_unique_indexes': declared_unique_entries,
    }
    identity_fields = set()
    for constraint in constraints:
        identity_fields.update(constraint['fields'])
    resolved_hints: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []

    for fid in field_unique_hints:
        if fid not in identity_fields:
            continue
        matches = [c for c in constraints
                   if c['fields'] == [fid] and c.get('predicate') is None]
        entry = {
            'kind': 'field_unique',
            'field': fid,
            'constraint_fields': list(matches[0]['fields']) if matches else [
                f for c in constraints if fid in c['fields'] for f in c['fields']],
        }
        if matches:
            entry['landing'] = matches[0]['landing']
            resolved_hints.append(entry)
        else:
            conflicts.append(entry)

    for index_entry in declared_unique_entries:
        idx_fields = list(index_entry['fields'])
        idx_columns = list(index_entry.get('columns') or [])
        # 租户表显式唯一索引常含 tenant_id 前导列；与身份列集比较前剥离该作用域列。
        norm_columns = sorted(
            col for col in idx_columns if str(col).lower() != 'tenant_id')
        pred_text = index_entry.get('predicate')
        candidates = []
        for c in constraints:
            c_columns = sorted(
                col for col in (c.get('columns') or [])
                if str(col).lower() != 'tenant_id')
            if c_columns != norm_columns:
                continue
            candidates.append(c)
        if not candidates:
            continue
        matches = [c for c in candidates
                   if ic._predicate_text(c.get('predicate')) == pred_text]
        entry = {
            'kind': 'unique_index',
            'name': index_entry.get('name') or '',
            'fields': idx_fields,
            'predicate': pred_text,
        }
        if matches:
            entry['landing'] = matches[0]['landing']
            resolved_hints.append(entry)
        else:
            conflicts.append(entry)

    return {
        'object': oid,
        'table': table,
        'tenancy': tenancy_value,
        'constraints': constraints,
        'hints': hints,
        'resolved_hints': resolved_hints,
        'conflicts': conflicts,
        'overlap_hint_count': len(resolved_hints),
        'duplicate_uniqueness': len(conflicts),
    }


def project_platform_first(plans: Sequence[Mapping[str, Any]],
                           policy: Optional[Mapping[str, Any]] = None) -> List[Dict[str, Any]]:
    """按 policy.uniqueness.scope_priority 排序（platform 先行，tenant 末位）。"""
    if policy is None:
        policy = ic.load_policy()
    scope_priority = list(
        ((policy.get('uniqueness') or {}).get('scope_priority') or [])
        or list((tenancy_core.load_tenancy_policy().get('states') or [])))
    rank = {scope: index for index, scope in enumerate(scope_priority)}
    return sorted(
        [dict(item) for item in plans],
        key=lambda item: (rank.get(item.get('tenancy'), len(scope_priority)),
                          str(item.get('object') or '')))


def parity_gaps(plan: Mapping[str, Any],
                ddl_entries: Optional[Mapping[str, List[Dict[str, Any]]]],
                ddl_tables: Optional[set],
                policy: Optional[Mapping[str, Any]] = None) -> List[Dict[str, Any]]:
    """plan 的身份唯一约束 vs DDL 唯一约束逐对象对账（含 predicate / 租户作用域）。"""
    constraints = list(plan.get('constraints') or [])
    if not constraints:
        return []
    if policy is None:
        policy = ic.load_policy()
    table = str(plan.get('table') or '').lower()
    tenancy = str(plan.get('tenancy') or '')
    if not table:
        return []
    if ddl_entries is None or ddl_tables is None:
        return [{'object': plan.get('object'), 'fields': c['fields'],
                 'detail': 'generated_schema.sql 缺失'} for c in constraints
                if c.get('landing') != 'service_layer_exception']
    if table not in ddl_tables:
        try:
            from meta.core.schema_generator import RUNTIME_MANAGED_TABLES
        except Exception:  # noqa: BLE001
            RUNTIME_MANAGED_TABLES = frozenset()
        if table in RUNTIME_MANAGED_TABLES:
            return []
        return [{'object': plan.get('object'), 'fields': c['fields'],
                 'detail': '表 {0} 不在 generated_schema.sql'.format(table)}
                for c in constraints if c.get('landing') != 'service_layer_exception']
    entries = ddl_entries.get(table) or []
    rule = ((policy.get('ddl_backing') or {}).get(tenancy) or {})
    match_mode = str(rule.get('match') or 'exact')
    prefix_columns = list(rule.get('prefix_columns') or [])
    gaps: List[Dict[str, Any]] = []
    for constraint in constraints:
        if constraint.get('landing') == 'service_layer_exception':
            continue
        columns = list(constraint.get('columns') or [])
        predicate_text = ic._predicate_text(constraint.get('predicate'))
        if tenancy == 'tenant':
            need = {str(col).lower() for col in columns}
            ok = False
            for entry in entries:
                if (entry.get('predicate') or None) != predicate_text:
                    continue
                tokens = {str(col).lower() for col in (entry.get('columns') or [])}
                if 'tenant_id' in tokens and need <= tokens:
                    ok = True
                    break
        else:
            ok = bool(ic.identity_entry_matches(
                entries, columns, constraint.get('predicate'),
                match=match_mode, prefix_columns=prefix_columns))
        if not ok:
            gaps.append({
                'object': plan.get('object'),
                'table': table,
                'tenancy': tenancy,
                'fields': constraint['fields'],
                'columns': columns,
                'predicate': predicate_text or '',
                'landing': constraint.get('landing'),
                'detail': 'plan 唯一约束 [{0}] 未在 DDL 找到匹配落点'.format(
                    ','.join(constraint['fields'])),
            })
    return gaps


def _load_duplicate_baseline(root: Optional[Path] = None, *,
                             policy: Optional[Mapping[str, Any]] = None,
                             today: Optional[_dt.date] = None) -> Tuple[set, List[str]]:
    cfg = policy if policy is not None else ic.load_policy(root)
    uni = cfg.get('uniqueness') or {}
    file_rel = ((uni.get('baseline') or {}).get('file') or '').strip()
    if not file_rel:
        return set(), []
    base = Path(root) if root is not None else DEFAULT_ROOT
    path = base / file_rel
    issues: List[str] = []
    if not path.is_file():
        if base.resolve() == DEFAULT_ROOT.resolve():
            issues.append('duplicate_uniqueness 基线文件缺失: {0}'.format(file_rel))
        return set(), issues
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        return set(), ['duplicate_uniqueness 基线解析失败: {0}'.format(exc)]
    if not isinstance(payload, Mapping):
        return set(), ['duplicate_uniqueness 基线必须是对象']
    if payload.get('version') != 1:
        issues.append('duplicate_uniqueness 基线 version 必须为 1')
    required_meta = list(((uni.get('baseline') or {}).get('required_meta') or []))
    for key in required_meta:
        if not str(payload.get(key) or '').strip():
            issues.append('duplicate_uniqueness 基线缺少必需元数据 {0}'.format(key))
    expires = payload.get('expires_on')
    parsed = None
    if expires:
        try:
            parsed = _dt.date.fromisoformat(str(expires))
        except ValueError:
            issues.append('duplicate_uniqueness 基线 expires_on 非法: {0!r}'.format(expires))
    if parsed is not None and parsed < (today or _dt.date.today()):
        issues.append('duplicate_uniqueness 基线已过期: {0}'.format(parsed))
    keys = payload.get('conflicts') or []
    if not isinstance(keys, list):
        issues.append('duplicate_uniqueness 基线 conflicts 必须是列表')
        keys = []
    return {str(item) for item in keys}, issues


def duplicate_baseline(root: Optional[Path] = None, *,
                       policy: Optional[Mapping[str, Any]] = None,
                       today: Optional[_dt.date] = None) -> Tuple[set, List[str]]:
    return _load_duplicate_baseline(root, policy=policy, today=today)


def audit(root: Optional[Path] = None, *, policy: Optional[Mapping[str, Any]] = None,
          ddl_entries: Optional[Mapping[str, List[Dict[str, Any]]]] = None,
          ddl_tables: Optional[set] = None) -> Dict[str, Any]:
    """全仓唯一定位审计（只读投影）：constraints/hints/overlaps/conflicts/parity。"""
    base = Path(root) if root is not None else DEFAULT_ROOT
    cfg = policy if policy is not None else ic.load_policy(base)
    if ddl_entries is None or ddl_tables is None:
        ddl_entries, ddl_tables = ic.load_ddl_unique_constraints(base)
    plans: List[Dict[str, Any]] = []
    parity: List[Dict[str, Any]] = []
    for _rel, doc in ic.iter_schema_documents(base):
        if tenancy_core.derive_object_kind(doc) != 'bo_table':
            continue
        if not doc.get('table_name'):
            continue
        plan = build_unique_plan(doc, policy=cfg)
        plans.append(plan)
        parity.extend(parity_gaps(plan, ddl_entries, ddl_tables, cfg))
    exceptions, exception_issues = ic.load_identity_exceptions(base, policy=cfg)
    waived_objects = {
        (entry.get('tenancy'), entry.get('object'))
        for entry in exceptions
        if entry.get('rule') in ('identity.unique_plan', 'identity.ddl_backing')
    }
    parity_all = parity
    parity_waived = [
        gap for gap in parity_all
        if (gap.get('tenancy'), gap.get('object')) in waived_objects]
    parity = [
        gap for gap in parity_all
        if (gap.get('tenancy'), gap.get('object')) not in waived_objects]
    conflict_keys = {
        '{0}::{1}::{2}'.format(
            p['object'], item.get('kind'), item.get('field') if item.get('kind') == 'field_unique' else ','.join(item.get('fields') or []))
        for p in plans for item in p.get('conflicts') or []
    }
    baseline_keys, baseline_issues = duplicate_baseline(base, policy=cfg)
    unbaselined = sorted(conflict_keys - baseline_keys)
    by_tenancy: Dict[str, Dict[str, Any]] = {}
    for plan in plans:
        bucket = by_tenancy.setdefault(plan['tenancy'], {
            'objects': 0, 'constraints': 0, 'overlap_hints': 0, 'conflicts': 0})
        bucket['objects'] += 1
        bucket['constraints'] += len(plan['constraints'])
        bucket['overlap_hints'] += plan['overlap_hint_count']
        bucket['conflicts'] += plan['duplicate_uniqueness']
    return {
        'plans_total': len(plans),
        'constraints_total': sum(len(p['constraints']) for p in plans),
        'overlap_hints_total': sum(p['overlap_hint_count'] for p in plans),
        'conflicts': [
            {'object': p['object'], 'tenancy': p['tenancy'], 'conflict': item}
            for p in plans for item in p['conflicts']],
        'conflicts_total': sum(p['duplicate_uniqueness'] for p in plans),
        'conflicts_baselined': sorted(conflict_keys & baseline_keys),
        'conflicts_unbaselined': unbaselined,
        'duplicate_uniqueness_unbaselined': len(unbaselined),
        'baseline_issues': list(baseline_issues),
        'exception_issues': [issue.message for issue in exception_issues],
        'parity_gaps': parity,
        'parity_gap_count': len(parity),
        'parity_waived_count': len(parity_waived),
        'by_tenancy': by_tenancy,
        'platform_first': project_platform_first(plans, cfg),
    }
