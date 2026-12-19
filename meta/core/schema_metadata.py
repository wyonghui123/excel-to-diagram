# -*- coding: utf-8 -*-
"""Schema 字段元数据读取 helper（spec-rule-model §14.3 单一事实）。

发布目标字段列表、字段默认值、必填字段均从 ``meta/schemas/*.yaml`` 派生，
避免 ``rule_targets`` / 发布归一 / bundle 再手抄一份业务字段清单。
"""
from __future__ import annotations

import copy
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import yaml

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'


@lru_cache(maxsize=None)
def load_schema_document(schema_name: str) -> Dict[str, Any]:
    path = SCHEMA_DIR / f'{schema_name}.yaml'
    if not path.exists():
        raise FileNotFoundError(f'schema 不存在: {schema_name}')
    raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    return raw if isinstance(raw, dict) else {}


def schema_fields(schema_name: str) -> Tuple[Dict[str, Any], ...]:
    raw = load_schema_document(schema_name)
    fields = raw.get('fields') or []
    return tuple(item for item in fields if isinstance(item, dict) and item.get('id'))


def schema_field_names(schema_name: str) -> Tuple[str, ...]:
    return tuple(str(item['id']) for item in schema_fields(schema_name))


def business_value_fields(
    schema_name: str,
    *,
    natural_key: str,
    managed_fields: Tuple[str, ...] = ('id', 'status'),
) -> Tuple[str, ...]:
    """可写业务字段：schema 字段顺序，排除技术主键/状态/自然键。"""
    excluded = set(managed_fields) | {natural_key}
    return tuple(
        name for name in schema_field_names(schema_name) if name not in excluded)


def schema_required_fields(schema_name: str) -> Tuple[str, ...]:
    return tuple(
        str(item['id']) for item in schema_fields(schema_name)
        if bool(item.get('required'))
    )


_TARGET_SYSTEM_FIELD_IDS = frozenset({'id', 'status', 'tenant_id'})


def derive_rule_target_fields(
        schema_name: str) -> Optional[Dict[str, Tuple[str, ...]]]:
    """由 schema 元数据派生规则目标写入契约（key/value/required）。

    声明入口：schema top-level ``semantics.rule_target.key_fields``（必需）与
    可选 ``excluded_fields``；``value_fields`` 按 schema 字段顺序派生并排除
    系统列、主键/审计列（field semantics ``primary_key`` / ``audit_field``）、
    显式排除字段与业务键字段；``required`` 取必填且无默认值的字段 id。
    未声明 ``semantics.rule_target`` 的 schema 返回 None（如决策表目标仍走
    ``value_fields`` + natural_key 既有派生）。
    """
    document = load_schema_document(schema_name)
    semantics = document.get('semantics')
    if not isinstance(semantics, dict):
        return None
    target_meta = semantics.get('rule_target')
    if not isinstance(target_meta, dict):
        return None
    raw_key_fields = target_meta.get('key_fields')
    if not isinstance(raw_key_fields, (list, tuple)) or not raw_key_fields:
        return None
    key_ids = [str(item) for item in raw_key_fields if str(item)]
    excluded_ids = {
        str(item) for item in (target_meta.get('excluded_fields') or ())
        if str(item)
    }
    key_id_set = set(key_ids)
    column_by_id: Dict[str, str] = {}
    value_ids = []
    required_ids = []
    for item in schema_fields(schema_name):
        field_id = str(item['id'])
        field_semantics = item.get('semantics')
        if not isinstance(field_semantics, dict):
            field_semantics = {}
        column_by_id[field_id] = str(item.get('db_column') or field_id)
        if (field_id in _TARGET_SYSTEM_FIELD_IDS
                or field_id in excluded_ids
                or bool(field_semantics.get('primary_key'))
                or bool(field_semantics.get('audit_field'))):
            continue
        if field_id not in key_id_set:
            value_ids.append(field_id)
        if bool(item.get('required')) and 'default' not in item:
            required_ids.append(field_id)
    return {
        'key_fields': tuple(
            column_by_id.get(field_id, field_id) for field_id in key_ids),
        'value_fields': tuple(
            column_by_id.get(field_id, field_id) for field_id in value_ids),
        'required': tuple(
            column_by_id.get(field_id, field_id)
            for field_id in required_ids),
    }


def schema_field_defaults(schema_name: str) -> Dict[str, Any]:
    return {
        str(item['id']): item.get('default')
        for item in schema_fields(schema_name)
        if 'default' in item
    }


@lru_cache(maxsize=None)
def _schema_field_map_cached(schema_name: str) -> Dict[str, Dict[str, Any]]:
    return {str(item['id']): item for item in schema_fields(schema_name)}


def schema_field_map(schema_name: str) -> Dict[str, Dict[str, Any]]:
    """字段 id → 原始字段声明（深拷贝，调用方可安全修改返回结构）。"""
    return {
        field_id: copy.deepcopy(item)
        for field_id, item in _schema_field_map_cached(schema_name).items()
    }


def schema_field_spec(schema_name: str, field_id: str) -> Optional[Dict[str, Any]]:
    """单个字段声明深拷贝；未知字段返回 None。"""
    item = _schema_field_map_cached(schema_name).get(str(field_id))
    return copy.deepcopy(item) if item is not None else None


def schema_field_labels(schema_name: str) -> Dict[str, str]:
    """字段 id → 展示标签（schema 字段 `name`；缺省回退字段 id）。"""
    return {
        field_id: str(item.get('name') or field_id)
        for field_id, item in _schema_field_map_cached(schema_name).items()
    }


def schema_field_types(schema_name: str) -> Dict[str, str]:
    """字段 id → 逻辑类型（schema 字段 `type`；缺省 string）。"""
    return {
        field_id: str(item.get('type') or 'string')
        for field_id, item in _schema_field_map_cached(schema_name).items()
    }


def schema_enum_values(schema_name: str, field_id: str) -> Tuple[str, ...]:
    """静态枚举值（仅 schema 自身拥有的 `enum_values`；无则返回空元组）。"""
    item = _schema_field_map_cached(schema_name).get(str(field_id))
    if not item:
        return ()
    raw = item.get('enum_values')
    if not isinstance(raw, (list, tuple)):
        return ()
    values = []
    for entry in raw:
        value = entry.get('value') if isinstance(entry, dict) else entry
        if value is not None:
            values.append(str(value))
    return tuple(values)


def schema_field_meta(schema_name: str, field_id: str) -> Optional[Dict[str, Any]]:
    """统一字段元数据视图（M9 派生链只读入口；未知字段返回 None）。"""
    item = _schema_field_map_cached(schema_name).get(str(field_id))
    if item is None:
        return None
    required = bool(item.get('required'))
    max_length = item.get('max_length')
    return {
        'field_id': str(field_id),
        'db_column': str(item.get('db_column') or field_id),
        'label': str(item.get('name') or field_id),
        'type': str(item.get('type') or 'string'),
        'required': required,
        'nullable': bool(item.get('nullable', not required)),
        'max_length': int(max_length) if max_length is not None else None,
        'default': copy.deepcopy(item.get('default')),
        'enum_values': schema_enum_values(schema_name, field_id),
    }
