# -*- coding: utf-8 -*-
"""自定义字段元数据契约 owner（spec-rule-model-evolution §15.2.1 / §15.0.1 / M9b-0）。

本模块只持有契约与错误码，不访问 DB；fields / provider / bundle 的字段集合
必须从 ``CustomFieldSpec`` / ``BUNDLE_REQUIRED_FIELDS`` 派生。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, fields as dataclass_fields
from typing import Optional, Tuple

CUSTOM_FIELD_STATUSES: Tuple[str, ...] = ('draft', 'active', 'inactive')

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
