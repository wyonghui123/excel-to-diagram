# -*- coding: utf-8 -*-
"""Schema 字段元数据读取 helper（spec-rule-model §14.3 单一事实）。

发布目标字段列表、字段默认值、必填字段均从 ``meta/schemas/*.yaml`` 派生，
避免 ``rule_targets`` / 发布归一 / bundle 再手抄一份业务字段清单。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Tuple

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


def schema_field_defaults(schema_name: str) -> Dict[str, Any]:
    return {
        str(item['id']): item.get('default')
        for item in schema_fields(schema_name)
        if 'default' in item
    }
