# -*- coding: utf-8 -*-
"""自定义字段元数据契约 owner（spec-rule-model-evolution §15.2.1 / §15.0.1 / M9b-0）。

本模块只持有契约与错误码，不访问 DB；fields / provider / bundle 的字段集合
必须从 ``CustomFieldSpec`` / ``BUNDLE_REQUIRED_FIELDS`` 派生。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, fields as dataclass_fields
from typing import Any, Iterable, List, Mapping, Optional, Set, Tuple

_CF_DRAFT = 'draft'
_CF_ACTIVE = 'active'
_CF_INACTIVE = 'inactive'
CUSTOM_FIELD_STATUSES: Tuple[str, ...] = (_CF_DRAFT, _CF_ACTIVE, _CF_INACTIVE)

#: 错误码常量（owner 唯一定义）
RULE_CUSTOM_FIELD_ID_INVALID = 'RULE_CUSTOM_FIELD_ID_INVALID'
RULE_CUSTOM_FIELD_ID_REUSED = 'RULE_CUSTOM_FIELD_ID_REUSED'
RULE_CUSTOM_FIELD_ALIAS_REUSED = 'RULE_CUSTOM_FIELD_ALIAS_REUSED'
RULE_CUSTOM_FIELD_TYPE_INVALID = 'RULE_CUSTOM_FIELD_TYPE_INVALID'
RULE_CUSTOM_FIELD_TYPE_CHANGE_FORBIDDEN = 'RULE_CUSTOM_FIELD_TYPE_CHANGE_FORBIDDEN'
RULE_CUSTOM_FIELD_MISSING = 'RULE_CUSTOM_FIELD_MISSING'
RULE_CUSTOM_FIELD_INCOMPATIBLE = 'RULE_CUSTOM_FIELD_INCOMPATIBLE'
RULE_CUSTOM_FIELD_IN_USE = 'RULE_CUSTOM_FIELD_IN_USE'

RULE_CUSTOM_FIELD_ERROR_CODES: Tuple[str, ...] = (
    RULE_CUSTOM_FIELD_ID_INVALID,
    RULE_CUSTOM_FIELD_ID_REUSED,
    RULE_CUSTOM_FIELD_ALIAS_REUSED,
    RULE_CUSTOM_FIELD_TYPE_INVALID,
    RULE_CUSTOM_FIELD_TYPE_CHANGE_FORBIDDEN,
    RULE_CUSTOM_FIELD_MISSING,
    RULE_CUSTOM_FIELD_INCOMPATIBLE,
    RULE_CUSTOM_FIELD_IN_USE,
)

FIELD_ID_PATTERN = re.compile(r'^cf_[a-z][a-z0-9_]*$')
FIELD_ID_MAX_LENGTH = 64
RESERVED_FIELD_PREFIXES: Tuple[str, ...] = ('context.', 'decisions.')


@dataclass(frozen=True)
class CustomFieldSpec:
    """自定义字段元数据契约（schema/rule_custom_field/bundle 派生源）。"""

    object_id: str
    field_id: str
    label: str = ''
    description: Optional[str] = None
    data_type: str = 'string'
    nullable: bool = True
    status: str = 'draft'
    previous_ids: Tuple[str, ...] = ()
    storage_column: Optional[str] = None
    permission_scope: Optional[str] = None


#: 契约字段名（派生视图；禁止其他模块手写第二份字段列表）
CUSTOM_FIELD_FIELDS: Tuple[str, ...] = tuple(
    item.name for item in dataclass_fields(CustomFieldSpec))

#: bundle v2 `required_custom_fields` 元素字段 = CustomFieldSpec 合同子集
BUNDLE_REQUIRED_FIELDS: Tuple[str, ...] = (
    'object_id', 'field_id', 'data_type')


def is_valid_field_id(field_id: str) -> bool:
    text = str(field_id or '')
    if not text or len(text) > FIELD_ID_MAX_LENGTH:
        return False
    if any(text.startswith(prefix) for prefix in RESERVED_FIELD_PREFIXES):
        return False
    return bool(FIELD_ID_PATTERN.match(text))


def supported_data_types() -> Tuple[str, ...]:
    """自定义字段允许的数据类型：复用 rule_predicate.FIELD_TYPE_OPERATORS 类型组。"""
    from meta.core.rule_predicate import field_type_operators_map

    return tuple(sorted(field_type_operators_map()))


def is_supported_data_type(data_type: Any) -> bool:
    return str(data_type or '').strip().lower() in set(supported_data_types())


def normalize_status(status: Any, *, default: str = 'draft') -> str:
    text = str(status or default).strip().lower()
    return text if text in CUSTOM_FIELD_STATUSES else default


def normalize_previous_ids(value: Any) -> Tuple[str, ...]:
    if value in (None, ''):
        return ()
    if isinstance(value, str):
        import json
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            value = [part.strip() for part in value.split(',') if part.strip()]
    if not isinstance(value, (list, tuple, set)):
        return ()
    result: List[str] = []
    for item in value:
        text = str(item or '').strip()
        if text and text not in result:
            result.append(text)
    return tuple(result)


def custom_field_spec_from_mapping(data: Mapping[str, Any]) -> CustomFieldSpec:
    return CustomFieldSpec(
        object_id=str(data.get('object_id') or '').strip(),
        field_id=str(data.get('field_id') or '').strip(),
        label=str(data.get('label') or '').strip(),
        description=data.get('description'),
        data_type=str(data.get('data_type') or 'string').strip().lower(),
        nullable=bool(data.get('nullable', True)),
        status=normalize_status(data.get('status')),
        previous_ids=normalize_previous_ids(data.get('previous_ids')),
        storage_column=data.get('storage_column'),
        permission_scope=data.get('permission_scope'),
    )


def custom_field_spec_to_dict(spec: CustomFieldSpec) -> dict:
    return {
        'object_id': spec.object_id,
        'field_id': spec.field_id,
        'label': spec.label,
        'description': spec.description,
        'data_type': spec.data_type,
        'nullable': bool(spec.nullable),
        'status': spec.status,
        'previous_ids': list(spec.previous_ids),
        'storage_column': spec.storage_column,
        'permission_scope': spec.permission_scope,
    }


def referenced_field_ids(value: Any) -> Set[str]:
    """从条件/输出 JSON（或已解析结构）递归收集引用的字段 id。

    只把条件节点里的 ``field`` / ``field_id`` 键当作字段引用，避免把输出文案
    或普通字符串误判为事实引用。
    """
    found: Set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, Mapping):
            for key in ('field', 'field_id'):
                candidate = node.get(key)
                if isinstance(candidate, str) and candidate.strip():
                    found.add(candidate.strip())
            for item in node.values():
                _walk(item)
        elif isinstance(node, (list, tuple, set)):
            for item in node:
                _walk(item)

    _walk(value)
    return found


def is_custom_field_id(field_id: Any) -> bool:
    return is_valid_field_id(field_id)


def custom_field_alias_map(custom_fields: Iterable[Any]) -> dict:
    """返回 previous_ids 别名 → 当前 field_id 映射（只读历史别名解析用）。"""
    aliases: dict = {}
    for raw in custom_fields or ():
        if isinstance(raw, CustomFieldSpec):
            spec = raw
        elif isinstance(raw, Mapping):
            spec = custom_field_spec_from_mapping(raw)
        else:
            continue
        if not spec.field_id:
            continue
        for alias in spec.previous_ids:
            if alias and alias != spec.field_id:
                aliases.setdefault(alias, spec.field_id)
    return aliases


def apply_custom_field_aliases(
        record: Mapping[str, Any],
        aliases: Optional[Mapping[str, str]]) -> dict:
    """读路径别名映射：current ↔ previous_ids 双向补齐（不覆盖已存在键）。"""
    result = dict(record or {})
    for alias, current in (aliases or {}).items():
        if not alias or not current:
            continue
        if current not in result and alias in result:
            result[current] = result[alias]
        if alias not in result and current in result:
            result[alias] = result[current]
    return result
