# -*- coding: utf-8 -*-
"""M10b-0 字段策略输出纯契约（未接入 API/UI/决策执行器）。

边界：
- 不注册 `field_policy` typed decision，不改 `DECISION_TYPES` / `DECISION_TABLE_DECISION_TYPES`；
- 不新建第二套字段策略引擎，最终仍由 `FieldPolicyEngine` 提供基础元数据；
- 规则只允许在既有引擎结果上“收紧”（隐藏/只读/必填），不得放宽硬守卫；
- 权限字段过滤先于返回；本模块只提供纯函数，权限过滤由调用方执行。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Mapping

FROM_EXISTING = 'FieldPolicyEngine'

FIELD_POLICY_DECISION_TYPE = 'field_policy'
FIELD_POLICY_OUTPUT_FIELDS = (
    'field_id', 'visibility', 'required', 'read_only', 'default_value', 'reason')
FIELD_POLICY_VISIBILITY_VALUES = ('visible', 'hidden')
#: 与 FieldPolicyEngine 既有硬守卫顺序一致：规则覆盖不得突破这些前置限制
FIELD_POLICY_HARD_GUARD_ORDER = (
    'readonly_always', 'immutable', 'computed', 'ui_editable_false')
FIELD_POLICY_PRECEDENCE = (
    'permission', 'system_field', FIELD_POLICY_HARD_GUARD_ORDER[0],
    FIELD_POLICY_HARD_GUARD_ORDER[1], FIELD_POLICY_HARD_GUARD_ORDER[2],
    FIELD_POLICY_HARD_GUARD_ORDER[3], 'rule_field_policy',
    'mutability', 'field_definition')

RULE_FIELD_POLICY_FIELD_INVALID = 'RULE_FIELD_POLICY_FIELD_INVALID'
RULE_FIELD_POLICY_OUTPUT_INVALID = 'RULE_FIELD_POLICY_OUTPUT_INVALID'
FIELD_POLICY_ERROR_CODES = (
    RULE_FIELD_POLICY_FIELD_INVALID,
    RULE_FIELD_POLICY_OUTPUT_INVALID,
)


def _fail(code: str, message: str) -> ValueError:
    return ValueError('[%s] %s' % (code, message))


def validate_field_policy_output(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """校验单字段规则输出；未知字段/非法类型统一抛 owner 错误码。"""
    if not isinstance(payload, Mapping):
        raise _fail(RULE_FIELD_POLICY_OUTPUT_INVALID, '输出必须是对象')
    unknown = set(payload) - set(FIELD_POLICY_OUTPUT_FIELDS)
    if unknown:
        raise _fail(
            RULE_FIELD_POLICY_OUTPUT_INVALID,
            '输出含未知字段: %s' % ','.join(sorted(unknown)))
    field_id = payload.get('field_id')
    if not isinstance(field_id, str) or not field_id.strip():
        raise _fail(RULE_FIELD_POLICY_FIELD_INVALID, 'field_id 必须为非空字符串')
    visibility = payload.get('visibility')
    if visibility not in FIELD_POLICY_VISIBILITY_VALUES:
        raise _fail(
            RULE_FIELD_POLICY_OUTPUT_INVALID,
            'visibility 必须为 %s: %r'
            % ('/'.join(FIELD_POLICY_VISIBILITY_VALUES), visibility))
    for key in ('required', 'read_only'):
        value = payload.get(key)
        if value is not None and not isinstance(value, bool):
            raise _fail(
                RULE_FIELD_POLICY_OUTPUT_INVALID,
                '%s 必须为 bool 或 null' % key)
    default_value = payload.get('default_value')
    if default_value is not None and not isinstance(
            default_value, (str, int, float, bool)):
        raise _fail(
            RULE_FIELD_POLICY_OUTPUT_INVALID,
            'default_value 仅允许标量')
    reason = payload.get('reason')
    if reason is not None and (
            not isinstance(reason, str) or len(reason) > 200):
        raise _fail(
            RULE_FIELD_POLICY_OUTPUT_INVALID,
            'reason 必须为 <=200 字符字符串或 null')
    return {
        'field_id': field_id.strip(),
        'visibility': visibility,
        'required': payload.get('required'),
        'read_only': payload.get('read_only'),
        'default_value': default_value,
        'reason': reason,
    }


def apply_field_policy_override(
        engine_policy: Mapping[str, Any],
        override: Mapping[str, Any]) -> Dict[str, Any]:
    """在 FieldPolicyEngine 结果上应用规则覆盖：只收紧、不放宽。"""
    base_visible = bool(engine_policy.get('visible', True))
    base_editable = bool(engine_policy.get('editable', True))
    base_required = bool(engine_policy.get('required', False))
    result: Dict[str, Any] = {
        'visible': base_visible,
        'editable': base_editable,
        'required': base_required,
    }
    if engine_policy.get('default_value') is not None:
        result['default_value'] = engine_policy.get('default_value')
    data = validate_field_policy_output(override)
    if data['visibility'] == 'hidden':
        result['visible'] = False
    if data['required'] is True:
        result['required'] = True
    if data['read_only'] is True:
        result['editable'] = False
    if (data['default_value'] is not None
            and result['editable'] and result['visible']):
        result['default_value'] = data['default_value']
    if data['reason']:
        result['reason'] = data['reason']
    return result


def restrict_to_permitted_fields(
        outputs: Mapping[str, Mapping[str, Any]],
        permitted_field_ids: Iterable[str]) -> Dict[str, Mapping[str, Any]]:
    """字段权限过滤先于返回：只保留调用方有权限查看的字段。"""
    allowed = {str(field_id) for field_id in (permitted_field_ids or ())}
    return {
        str(field_id): dict(policy)
        for field_id, policy in (outputs or {}).items()
        if str(field_id) in allowed
    }


__all__ = [
    'FIELD_POLICY_DECISION_TYPE',
    'FIELD_POLICY_OUTPUT_FIELDS',
    'FIELD_POLICY_VISIBILITY_VALUES',
    'FIELD_POLICY_HARD_GUARD_ORDER',
    'FIELD_POLICY_PRECEDENCE',
    'FIELD_POLICY_ERROR_CODES',
    'RULE_FIELD_POLICY_FIELD_INVALID',
    'RULE_FIELD_POLICY_OUTPUT_INVALID',
    'validate_field_policy_output',
    'apply_field_policy_override',
    'restrict_to_permitted_fields',
]
