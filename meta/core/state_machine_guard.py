# -*- coding: utf-8 -*-
"""[State Machine 2026-11-17] 通用写入口状态迁移边校验。

职责：给定元模型、旧记录与本次变更，校验「当前态 → 目标态」是否存在
YAML `state_transition` 声明的迁移边。**不查库、不求值 condition /
validation_expression / preconditions** —— 那些仍由规则引擎与对象守卫负责。

启用口径：
  · 对象声明了任一 `state_transition` 规则 ⇒ 自动启用边校验；
  · 无规则但 `requires_state_machine()` 为真 ⇒ 回落任务域硬编码状态机（过渡期）；
  · 两者皆无 ⇒ 不校验（保持历史行为）。
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from meta.core.exceptions import StateMachineViolationError
from meta.core.models import RuleType
from meta.core.coercion import as_text

logger = logging.getLogger(__name__)

BYPASS_KEY = 'state_transition_bypass'
DEFAULT_STATE_FIELD = 'status'
ERROR_RULE = 'STATE_MACHINE_VIOLATION'
GUARD_MODE_ENV = 'STATE_MACHINE_GUARD_MODE'
GUARD_MODES = ('enforce', 'shadow', 'off')


def resolve_guard_mode() -> str:
    """读取灰度开关；非法值回落 enforce。"""
    mode = (os.environ.get(GUARD_MODE_ENV) or 'enforce').strip().lower()
    return mode if mode in GUARD_MODES else 'enforce'


_TRUE_STATES = frozenset({'true', '1', 'yes', 'on'})
_FALSE_STATES = frozenset({'false', '0', 'no', 'off'})


def _norm_state(value: Any) -> str:
    """状态值归一：布尔态 YAML 写 ``true/false``，数据库存 ``1/0``。

    两者表示同一状态，比较前统一为 ``true`` / ``false``；
    非布尔态（draft/approved...）仅做小写去空白。
    """
    text = as_text(value).strip().lower()
    if text in _TRUE_STATES:
        return 'true'
    if text in _FALSE_STATES:
        return 'false'
    return text


def _rule_type_value(rule: Any) -> str:
    rule_type = getattr(rule, 'rule_type', '')
    return as_text(getattr(rule_type, 'value', rule_type))


def _is_state_transition(rule: Any) -> bool:
    return _rule_type_value(rule) == as_text(RuleType.STATE_TRANSITION.value)


def _declared_state_fields(meta_object: Any) -> List[str]:
    """对象声明的状态字段名（仅用于定位状态图，不作为迁移边来源）。"""
    fields: List[str] = []
    for rule in getattr(meta_object, 'rules', None) or []:
        if not _is_state_transition(rule):
            continue
        field = as_text(getattr(rule, 'state_field', '')).strip() or DEFAULT_STATE_FIELD
        if field not in fields:
            fields.append(field)
    return fields


class _GraphRule:
    """把统一状态图（transitions 派生）适配为守卫所需的规则视图。"""

    __slots__ = ('state_field', 'from_states', 'to_state', 'id')

    def __init__(self, state_field: str, from_states: Any, to_state: str,
                 rule_id: str = ''):
        self.state_field = state_field
        self.from_states = list(from_states or [])
        self.to_state = to_state
        self.id = rule_id


def _graph_rules(meta_object: Any, state_fields: List[str]) -> List[Any]:
    """从统一状态图（build_state_graph）派生只读规则视图；不再直读 rules 边。"""
    object_id = as_text(getattr(meta_object, 'id', ''))
    if not object_id:
        return []
    from meta.core.state_machine_loader import get_state_machine

    result: List[Any] = []
    for state_field in state_fields or [DEFAULT_STATE_FIELD]:
        try:
            machine = get_state_machine(object_id, state_field)
        except Exception:  # noqa: BLE001
            continue
        if machine is None:
            continue
        result.extend(
            _GraphRule(machine.state_field, getattr(rule, 'from_states', ()),
                       getattr(rule, 'to_state', ''),
                       str(getattr(rule, 'action', '') or ''))
            for rule in machine.rules
        )
    return result


def _effective_rules(meta_object: Any) -> List[Any]:
    """迁移边唯一来源 = 统一状态图（transitions 真源，legacy rules 仅图内只读兜底）。"""
    fields = _declared_state_fields(meta_object)
    return _graph_rules(meta_object, fields or [DEFAULT_STATE_FIELD])


def resolve_state_fields(meta_object: Any) -> List[str]:
    """对象声明的状态字段（去重保序）；无声明时回落 status。"""
    return _declared_state_fields(meta_object) or [DEFAULT_STATE_FIELD]


def _object_label(meta_object: Any) -> str:
    name = as_text(getattr(meta_object, 'name', '')).strip()
    return name or as_text(getattr(meta_object, 'id', ''))


def _violation(meta_object: Any, field: str, old_value: Any, new_value: Any,
               reason: str, allowed_from: List[str],
               allowed_targets: List[str]) -> Dict[str, Any]:
    label = _object_label(meta_object)
    if reason == 'target_state_not_declared':
        message = f'{label} 未声明状态 {as_text(new_value)} 的迁入边'
    else:
        message = f'{label} 当前状态 {as_text(old_value)} 不允许迁移到 {as_text(new_value)}'
    return {
        'field_name': field,
        'rule': ERROR_RULE,
        'message': message,
        'object_type': as_text(getattr(meta_object, 'id', '')),
        'from_state': as_text(old_value),
        'to_state': as_text(new_value),
        'reason': reason,
        'allowed_from': allowed_from,
        'allowed_targets': allowed_targets,
    }


def _evaluate(meta_object: Any, rules: List[Any], field: str,
              old_value: Any, new_value: Any) -> Optional[Dict[str, Any]]:
    def rule_field(rule: Any) -> str:
        return as_text(getattr(rule, 'state_field', ''))

    def from_list(rule: Any) -> List[str]:
        return [_norm_state(x) for x in (getattr(rule, 'from_states', None) or [])]

    field_rules = [r for r in rules if rule_field(r) == field]
    old_text = _norm_state(old_value)
    new_text = _norm_state(new_value)

    matched = [r for r in field_rules
               if _norm_state(getattr(r, 'to_state', '')) == new_text]
    allowed_targets = sorted({
        as_text(getattr(r, 'to_state', ''))
        for r in field_rules
        if not from_list(r) or old_text in from_list(r)
    })

    if not matched:
        return _violation(meta_object, field, old_value, new_value,
                          'target_state_not_declared', [], allowed_targets)

    allowed_from = sorted({state for r in matched for state in from_list(r)})
    wildcard = any(not from_list(r) for r in matched)
    if not wildcard and old_text not in set(allowed_from):
        return _violation(meta_object, field, old_value, new_value,
                          'from_state_not_allowed', allowed_from, allowed_targets)
    return None


def _log_bypass(violation: Dict[str, Any], *, trace_id: str, actor: Any) -> None:
    logger.warning(
        'state_transition_bypass object=%s object_id=%s field=%s from=%s to=%s '
        'allowed_targets=%s trace_id=%s actor=%s',
        violation.get('object_type'), violation.get('object_id', ''),
        violation.get('field_name'), violation.get('from_state'),
        violation.get('to_state'), violation.get('allowed_targets'),
        trace_id or '-', actor if actor not in (None, '') else '-',
    )


def _fallback_task_machine(meta_object: Any, old_record: Optional[Dict[str, Any]],
                           changes: Dict[str, Any], *, bypass: bool,
                           trace_id: str, actor: Any) -> Optional[Dict[str, Any]]:
    """无 YAML 规则时的任务域回落（G7 硬编码状态机）。"""
    if not getattr(meta_object, 'requires_state_machine', lambda: False)():
        return None
    from meta.core.task_state_machine import (
        TaskTransitionError,
        check_meta_object_status_update,
    )

    try:
        check_meta_object_status_update(meta_object, old_record, changes)
    except TaskTransitionError as error:
        old_status = as_text((old_record or {}).get(DEFAULT_STATE_FIELD))
        new_status = as_text((changes or {}).get(DEFAULT_STATE_FIELD))
        violation = {
            'field_name': DEFAULT_STATE_FIELD,
            'rule': ERROR_RULE,
            'message': str(error),
            'object_type': as_text(getattr(meta_object, 'id', '')),
            'from_state': old_status,
            'to_state': new_status,
            'reason': 'task_state_machine',
            'allowed_from': [],
            'allowed_targets': [],
        }
        if bypass:
            _log_bypass(violation, trace_id=trace_id, actor=actor)
            return violation
        raise StateMachineViolationError(
            message=str(error), details=[violation]) from error
    return None


def check_declared_state_transition(meta_object: Any,
                                    old_record: Optional[Dict[str, Any]],
                                    changes: Dict[str, Any],
                                    *, bypass: bool = False,
                                    trace_id: str = '',
                                    actor: Any = None) -> Optional[Dict[str, Any]]:
    """校验本次变更里的状态字段迁移边。

    Args:
        meta_object: 元模型对象（需含 rules / requires_state_machine）。
        old_record: 更新前记录（已从库中载入）。
        changes: 本次变更字典。
        bypass: True = 只告警不拦截（shadow 模式或内部旁路）。
        trace_id: 日志追踪号。
        actor: 操作人（日志用）。

    Returns:
        放行返回 None；bypass 命中违规时返回违规详情字典。

    Raises:
        StateMachineViolationError: 非 bypass 且迁移非法。
    """
    if not isinstance(changes, dict):
        return None

    rules = _effective_rules(meta_object)
    if not rules:
        return _fallback_task_machine(
            meta_object, old_record, changes,
            bypass=bypass, trace_id=trace_id, actor=actor)

    old_record = old_record or {}
    for field in resolve_state_fields(meta_object):
        if field not in changes:
            continue
        old_value = old_record.get(field)
        new_value = changes.get(field)
        if old_value is None or as_text(old_value) == '':
            continue
        if _norm_state(old_value) == _norm_state(new_value):
            continue

        violation = _evaluate(meta_object, rules, field, old_value, new_value)
        if violation is None:
            continue
        record_id = (old_record or {}).get('id')
        if record_id is not None:
            violation['object_id'] = record_id
        if bypass:
            _log_bypass(violation, trace_id=trace_id, actor=actor)
            return violation
        raise StateMachineViolationError(
            message=violation['message'], details=[violation])
    return None
