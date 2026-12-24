# -*- coding: utf-8 -*-
"""[ITEM-LOC P0-3 2026-12-23] 引用约束统一解析器（SSOT 消费入口）。

职责：
  · 把字段 reference_profile / 关系 target_constraint 归一为同一约束形状；
  · profile 形状只来自 meta/config/location_domain.yaml；
  · 守卫、lint、value_help、数据审计共用本模块，禁止各自解析。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from meta.core import location_domain as ld


def _attr(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _field_lookup(obj: Any) -> Dict[str, Any]:
    fields = _attr(obj, 'fields', None) or []
    result: Dict[str, Any] = {}
    for f in fields:
        fid = _attr(f, 'id', None)
        if fid:
            result[str(fid)] = f
    return result


def get_field_meta(obj: Any, field_id: str) -> Optional[Any]:
    return _field_lookup(obj).get(str(field_id or ''))


def field_reference_profile(obj: Any, field_id: str) -> Any:
    field = get_field_meta(obj, field_id)
    if field is None:
        return None
    return _attr(field, 'reference_profile', None)


def field_allowed_when(obj: Any, field_id: str) -> Dict[str, Any]:
    field = get_field_meta(obj, field_id)
    if field is None:
        return {}
    value = _attr(field, 'allowed_when', None)
    return dict(value) if isinstance(value, Mapping) else {}


def relation_profile(obj: Any, relation: Any) -> Optional[Dict[str, Any]]:
    """关系有效 profile：字段 reference_profile 优先；否则由 target_constraint 反查注册 profile。"""
    source_field = str(_attr(relation, 'source_field', '') or '')
    target = str(_attr(relation, 'target_object', '') or _attr(relation, 'target', '') or '')
    ref = field_reference_profile(obj, source_field)
    if ref:
        try:
            resolved = ld.resolve_ref(ref)
        except ld.ProfileNotFoundError:
            return None
        if not target or _profile_target_matches(resolved['profile'], target):
            return resolved
        return resolved
    constraint = _attr(relation, 'target_constraint', None)
    if isinstance(constraint, Mapping):
        name = match_profile_constraint(constraint, target=target)
        if name:
            return {'profile': name, 'when': None,
                    'constraint': {
                        'field': str(constraint.get('field') or ''),
                        'values': _constraint_values(constraint),
                    }}
    return None


def _constraint_values(constraint: Mapping[str, Any]) -> List[Any]:
    values = constraint.get('values')
    if values is None and constraint.get('value') is not None:
        values = [constraint.get('value')]
    if not isinstance(values, (list, tuple)):
        values = [values] if values is not None else []
    return list(values)


def _profile_target_matches(profile_name: str, target: str) -> bool:
    # profile 不携带 target 时默认视为 location 域；带 target 时精确匹配
    try:
        prof = ld.get_profile(profile_name)
    except ld.ProfileNotFoundError:
        return False
    declared = str(prof.get('target') or '')
    return not declared or declared == target


def match_profile_constraint(constraint: Mapping[str, Any], target: str = '') -> Optional[str]:
    """由 target_constraint 的 field+values 反查已注册 profile（单点形状比对）。"""
    field = str(constraint.get('field') or '')
    values = [str(v) for v in _constraint_values(constraint)]
    if not field or not values:
        return None
    for name, prof in sorted(ld.profiles().items()):
        if not isinstance(prof, Mapping):
            continue
        declared_target = str(prof.get('target') or '')
        if target and declared_target and declared_target != target:
            continue
        p_field = str(prof.get('field') or '')
        p_values = prof.get('values')
        if not isinstance(p_values, (list, tuple)):
            p_values = [p_values] if p_values is not None else []
        if p_field == field and sorted(str(v) for v in p_values) == sorted(values):
            return name
    return None


def value_filter_for_profile(profile_name: str) -> Dict[str, Any]:
    field, values = ld.profile_constraint(profile_name)
    if not field or not values:
        return {}
    if len(values) == 1:
        return {field: values[0]}
    return {field + '__in': list(values)}


def value_filter_for_ref(ref: Any) -> Dict[str, Any]:
    """非条件 profile 派生 value_help 候选过滤；条件型由 UI 运行时处理，静态返回空。

    派生结果 = 公共基础过滤（value_help_base_filter，如主数据生命周期 status=active）
    + profile 约束（同名键以 profile 约束为准）。
    """
    norm = ld.normalize_ref(ref)
    if norm.get('when'):
        return {}
    try:
        derived = value_filter_for_profile(norm['profile'])
    except ld.ProfileNotFoundError:
        return {}
    merged = dict(ld.value_help_base_filter())
    merged.update(derived)
    return merged


def derive_value_filter(field_meta: Any, target_bo: str = 'location') -> Dict[str, Any]:
    """字段元数据派生 value_help filter（单点：reference_profile -> profile 形状）。"""
    if target_bo != 'location':
        return {}
    ref = _attr(field_meta, 'reference_profile', None)
    if not ref:
        return {}
    return value_filter_for_ref(ref)


def condition_matches(record: Mapping[str, Any], when: Optional[Mapping[str, Any]]) -> bool:
    return ld.match_condition(record, when)


def normalize_constraint(constraint: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        'field': str(constraint.get('field') or ''),
        'values': _constraint_values(constraint),
    }


def field_allowed_when_ok(record: Mapping[str, Any], allowed_when: Mapping[str, Any]) -> bool:
    """字段合法条件：条件不匹配但字段有值时违规；条件匹配则放行。"""
    if not allowed_when:
        return True
    return ld.match_condition(record, allowed_when)
