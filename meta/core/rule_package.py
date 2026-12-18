# -*- coding: utf-8 -*-
"""Rule Package owner 契约（spec-rule-model-evolution §15.3.1 / §15.0.1 / M9c-0）。

唯一持有包分层/状态/组件目标/清单字段/码格式/版本约束解析器/错误码常量；
schema、bundle v2 package、package service、CLI、审计必须消费本模块。
"""
from __future__ import annotations

import re
from typing import Any, Optional, Tuple

PACKAGE_LAYERS: Tuple[str, ...] = ('base', 'partner', 'tenant')
PACKAGE_STATUSES: Tuple[str, ...] = ('staged', 'installed', 'disabled', 'rolled_back')
PACKAGE_COMPONENT_TARGETS: Tuple[str, ...] = (
    'decision_table', 'decision_definition', 'decision_variant')
PACKAGE_MANIFEST_FIELDS: Tuple[str, ...] = (
    'publisher', 'package_id', 'version', 'layer',
    'display_name', 'description', 'requires')
#: bundle package.requires 条目字段（由 PACKAGE_MANIFEST_FIELDS 场景派生，不用自由 JSON）
PACKAGE_REQUIRES_FIELDS: Tuple[str, ...] = (
    'publisher', 'package_id', 'version_constraint')
PACKAGE_CODE_PATTERN = re.compile(r'^[a-z][a-z0-9_.-]{0,63}$')

RULE_PACKAGE_INVALID = 'RULE_PACKAGE_INVALID'
RULE_PACKAGE_DEP_UNKNOWN = 'RULE_PACKAGE_DEP_UNKNOWN'
RULE_PACKAGE_DEP_VERSION_MISMATCH = 'RULE_PACKAGE_DEP_VERSION_MISMATCH'
RULE_PACKAGE_DEP_DISABLED = 'RULE_PACKAGE_DEP_DISABLED'
RULE_PACKAGE_DEP_CYCLE = 'RULE_PACKAGE_DEP_CYCLE'
RULE_PACKAGE_NAMESPACE_INVALID = 'RULE_PACKAGE_NAMESPACE_INVALID'
RULE_PACKAGE_KEY_CONFLICT = 'RULE_PACKAGE_KEY_CONFLICT'
RULE_PACKAGE_ROLLBACK_CONFLICT = 'RULE_PACKAGE_ROLLBACK_CONFLICT'
RULE_PACKAGE_BASE_LOCKED = 'RULE_PACKAGE_BASE_LOCKED'
RULE_PACKAGE_IN_USE = 'RULE_PACKAGE_IN_USE'
RULE_PACKAGE_READONLY = 'RULE_PACKAGE_READONLY'
RULE_PACKAGE_REQUIRED = 'RULE_PACKAGE_REQUIRED'

RULE_PACKAGE_ERROR_CODES: Tuple[str, ...] = (
    RULE_PACKAGE_INVALID,
    RULE_PACKAGE_DEP_UNKNOWN,
    RULE_PACKAGE_DEP_VERSION_MISMATCH,
    RULE_PACKAGE_DEP_DISABLED,
    RULE_PACKAGE_DEP_CYCLE,
    RULE_PACKAGE_NAMESPACE_INVALID,
    RULE_PACKAGE_KEY_CONFLICT,
    RULE_PACKAGE_ROLLBACK_CONFLICT,
    RULE_PACKAGE_BASE_LOCKED,
    RULE_PACKAGE_IN_USE,
    RULE_PACKAGE_READONLY,
    RULE_PACKAGE_REQUIRED,
)

_VERSION_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)$')
_CONSTRAINT_RE = re.compile(r'^(>=)?\s*(\d+\.\d+\.\d+)$')


def is_valid_package_code(code: Any) -> bool:
    return bool(PACKAGE_CODE_PATTERN.match(str(code or '')))


def parse_version(raw: Any) -> Tuple[int, int, int]:
    text = str(raw or '').strip()
    match = _VERSION_RE.match(text)
    if not match:
        raise ValueError('[%s] 非法版本号: %r' % (RULE_PACKAGE_INVALID, raw))
    return tuple(int(part) for part in match.groups())


def parse_version_constraint(raw: Any) -> Tuple[str, Tuple[int, int, int]]:
    """解析依赖版本约束：精确 x.y.z 或 >=x.y.z。"""
    text = str(raw or '').strip()
    match = _CONSTRAINT_RE.match(text)
    if not match:
        raise ValueError('[%s] 非法版本约束: %r' % (RULE_PACKAGE_INVALID, raw))
    operator = match.group(1) or '=='
    return operator, parse_version(match.group(2))


def version_satisfies(version: Any, constraint: Any) -> bool:
    operator, expected = parse_version_constraint(constraint)
    actual = parse_version(version)
    if operator == '>=':
        return actual >= expected
    return actual == expected
