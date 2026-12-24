# -*- coding: utf-8 -*-
"""[ITEM-LOC P0-1 2026-12-23] 位置域 profile 配置加载与解析。

单一事实：profile 的 field + values 形状只在 meta/config/location_domain.yaml 定义。
schema 字段/关系只引用 profile 名；守卫 / lint / value_help / 数据审计共用本模块。
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from meta.core import yaml_compat

CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'config', 'location_domain.yaml')

ALLOWED_CATEGORIES = frozenset({'role', 'capability', 'topology', 'usage'})

_CACHE: Dict[str, Any] = {'mtime': None, 'data': None, 'path': None}


class ProfileNotFoundError(KeyError):
    """引用了未注册的 profile。"""


def clear_cache() -> None:
    _CACHE['mtime'] = None
    _CACHE['data'] = None
    _CACHE['path'] = None


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    """加载 location_domain.yaml（按 mtime 缓存）。"""
    target = path or CONFIG_PATH
    try:
        mtime = os.path.getmtime(target)
    except OSError:
        return {'version': 1, 'profiles': {}, 'condition_profiles': {},
                'hierarchy_parent_rules': {}}
    if _CACHE['path'] == target and _CACHE['mtime'] == mtime and _CACHE['data'] is not None:
        return _CACHE['data']
    with open(target, 'r', encoding='utf-8') as fp:
        data = yaml_compat.safe_load(fp) or {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault('profiles', {})
    data.setdefault('condition_profiles', {})
    data.setdefault('hierarchy_parent_rules', {})
    _CACHE.update({'path': target, 'mtime': mtime, 'data': data})
    return data


def profiles(path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    return dict(load_config(path).get('profiles') or {})


def profile_names(path: Optional[str] = None) -> List[str]:
    return sorted(profiles(path).keys())


def get_profile(name: str, path: Optional[str] = None) -> Dict[str, Any]:
    prof = profiles(path).get(str(name or ''))
    if not isinstance(prof, dict):
        raise ProfileNotFoundError(name)
    return prof


def profile_constraint(name: str, path: Optional[str] = None) -> Tuple[str, List[Any]]:
    """profile -> (field, values)。"""
    prof = get_profile(name, path)
    field = str(prof.get('field') or '')
    values = prof.get('values')
    if not isinstance(values, (list, tuple)):
        values = [values] if values not in (None, '') else []
    return field, list(values)


def normalize_ref(ref: Any) -> Dict[str, Any]:
    """把字段 reference_profile 归一化为 {profile, when}。"""
    if isinstance(ref, str):
        return {'profile': ref.strip(), 'when': None}
    if isinstance(ref, Mapping):
        return {'profile': str(ref.get('profile') or '').strip(),
                'when': ref.get('when') if isinstance(ref.get('when'), Mapping) else None}
    return {'profile': '', 'when': None}


def resolve_ref(ref: Any, path: Optional[str] = None) -> Dict[str, Any]:
    """解析 reference_profile 引用 -> 统一约束描述。

    返回 {profile, when, constraint: {field, values}}；profile 未注册抛 ProfileNotFoundError。
    """
    norm = normalize_ref(ref)
    name = norm['profile']
    field, values = profile_constraint(name, path)
    return {
        'profile': name,
        'when': norm['when'],
        'constraint': {'field': field, 'values': values},
    }


def profile_category(name: str, path: Optional[str] = None) -> str:
    return str(get_profile(name, path).get('category') or '')


def match_condition(record: Mapping[str, Any], cond: Optional[Mapping[str, Any]]) -> bool:
    """字段条件匹配：支持 {field, value} / {field, values} / {field, exists}。"""
    if not cond:
        return True
    field = str(cond.get('field') or '')
    if not field:
        return True
    present = field in record and record.get(field) not in (None, '')
    if 'exists' in cond:
        expected = bool(cond.get('exists'))
        if present != expected:
            return False
    value = record.get(field)
    if 'values' in cond:
        allowed = cond.get('values')
        if not isinstance(allowed, (list, tuple, set)):
            allowed = [allowed]
        if str(value) not in {str(v) for v in allowed}:
            return False
    if 'value' in cond:
        if str(value) != str(cond.get('value')):
            return False
    return True


def hierarchy_rules(path: Optional[str] = None) -> Dict[str, Any]:
    return dict(load_config(path).get('hierarchy_parent_rules') or {})


def condition_profiles(path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    return dict(load_config(path).get('condition_profiles') or {})


def condition_profiles_for_object(object_id: str,
                                  path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    return {
        name: cfg for name, cfg in condition_profiles(path).items()
        if isinstance(cfg, Mapping) and str(cfg.get('object') or '') == str(object_id)
    }


def iter_values(values: Iterable[Any]) -> List[str]:
    return [str(v) for v in values]


def value_help_base_filter(path: Optional[str] = None) -> Dict[str, Any]:
    """位置引用候选过滤的公共基础条件（策略真源 location_domain.yaml）。"""
    value = load_config(path).get('value_help_base_filter')
    return dict(value) if isinstance(value, Mapping) else {}
