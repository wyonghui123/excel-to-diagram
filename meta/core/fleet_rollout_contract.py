# -*- coding: utf-8 -*-
"""多租户舰队渐进发布（Fleet Rollout）纯契约 owner。

边界（spec-saas-transport-agent-governance §4.3.5/§4.4.3/§5.4/§7.2/§17.2）：
  · 只持有 rollout/step 状态词表、策略词表、状态机迁移、环/目标完整性校验；
  · 不建运行时表、不定义健康阈值（阈值引用 deploy_topology/health_gate owner）；
  · 环码（ring_code）不在契约里固定枚举，由 rollout plan 显式声明。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

FLEET_ROLLOUT_OWNER = 'meta/core/fleet_rollout_contract.py'

#: 封闭词表：rollout 策略（§4.3.5）
ROLLOUT_STRATEGIES: Tuple[str, ...] = ('all_at_once', 'rings', 'canary')
#: 封闭词表：rollout 计划状态（§4.4.3）
ROLLOUT_STATUSES: Tuple[str, ...] = (
    'draft', 'running', 'paused', 'completed', 'failed', 'rolled_back',
    'cancelled')
#: 封闭词表：rollout step 状态（§4.3.5；23.6 扩展补偿结果态）
STEP_STATUSES: Tuple[str, ...] = (
    'pending', 'running', 'succeeded', 'failed', 'skipped', 'paused',
    'rolled_back', 'compensated', 'compensation_failed', 'restore_required')

#: 补偿结果态（终态；由 adapter compensate/restore 真实结果写入）
COMPENSATION_STEP_STATUSES: Tuple[str, ...] = (
    'compensated', 'compensation_failed', 'restore_required')

#: 合法 rollout 状态迁移（§4.4.3）
ALLOWED_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    'draft': ('running', 'cancelled'),
    'running': ('paused', 'completed', 'failed', 'rolled_back', 'cancelled'),
    'paused': ('running', 'cancelled', 'rolled_back'),
    'failed': ('rolled_back',),
    'completed': (),
    'rolled_back': (),
    'cancelled': (),
}

#: 合法 step 状态迁移（续跑仅允许 pending/failed → running）
STEP_ALLOWED_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    'pending': ('running', 'skipped'),
    'running': ('succeeded', 'failed', 'paused', 'rolled_back',
                'compensated', 'compensation_failed', 'restore_required'),
    'paused': ('running', 'rolled_back', 'failed'),
    'failed': ('running', 'skipped', 'rolled_back', 'compensated',
               'compensation_failed', 'restore_required'),
    # 自动/人工回退会把已成功步骤标记 rolled_back（spec §7.3）；
    # 23.6 真实补偿结果写 compensated/compensation_failed/restore_required
    'succeeded': ('rolled_back', 'compensated', 'compensation_failed',
                  'restore_required'),
    'skipped': (),
    'rolled_back': (),
    'compensated': (),
    'compensation_failed': (),
    'restore_required': (),
}

#: 终态
TERMINAL_ROLLOUT_STATUSES: Tuple[str, ...] = (
    'completed', 'rolled_back', 'cancelled')
TERMINAL_STEP_STATUSES: Tuple[str, ...] = (
    'succeeded', 'skipped', 'rolled_back', 'compensated',
    'compensation_failed', 'restore_required')

#: 错误码（§5.4 owner；ROLLOUT_*）
ROLLOUT_INVALID = 'ROLLOUT_INVALID'
ROLLOUT_INVALID_TRANSITION = 'ROLLOUT_INVALID_TRANSITION'
ROLLOUT_RING_INCOMPLETE = 'ROLLOUT_RING_INCOMPLETE'
ROLLOUT_HEALTH_GATE_FAILED = 'ROLLOUT_HEALTH_GATE_FAILED'
ROLLOUT_ERROR_CODES: Tuple[str, ...] = (
    ROLLOUT_INVALID,
    ROLLOUT_INVALID_TRANSITION,
    ROLLOUT_RING_INCOMPLETE,
    ROLLOUT_HEALTH_GATE_FAILED,
)

_RING_CODE_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,23}$')
_ENV_RE = re.compile(r'^[a-z][a-z0-9_]{0,15}$')


class FleetRolloutError(ValueError):
    """舰队发布契约错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> FleetRolloutError:
    return FleetRolloutError(code, message)


def _text(value: Any) -> str:
    return str(value or '').strip()


def validate_ring_code(ring_code: Any) -> str:
    """校验环码（1-24 字符，小写字母/数字/下划线/连字符）。"""
    code = _text(ring_code).lower()
    if not _RING_CODE_RE.match(code):
        raise _fail(ROLLOUT_INVALID, 'ring_code 非法: %r' % (ring_code,))
    return code


def validate_transition(current: Any, next_status: Any) -> bool:
    """校验 rollout 计划状态迁移（非法抛 ROLLOUT_INVALID_TRANSITION）。"""
    cur = _text(current)
    nxt = _text(next_status)
    if cur not in ROLLOUT_STATUSES or nxt not in ROLLOUT_STATUSES:
        raise _fail(
            ROLLOUT_INVALID,
            'rollout 状态非法: %r -> %r' % (current, next_status))
    if nxt not in ALLOWED_TRANSITIONS.get(cur, ()):
        raise _fail(
            ROLLOUT_INVALID_TRANSITION,
            '非法 rollout 状态迁移: %s -> %s' % (cur, nxt))
    return True


def validate_step_transition(current: Any, next_status: Any) -> bool:
    """校验 rollout step 状态迁移（非法抛 ROLLOUT_INVALID_TRANSITION）。"""
    cur = _text(current)
    nxt = _text(next_status)
    if cur not in STEP_STATUSES or nxt not in STEP_STATUSES:
        raise _fail(
            ROLLOUT_INVALID,
            'step 状态非法: %r -> %r' % (current, next_status))
    if nxt not in STEP_ALLOWED_TRANSITIONS.get(cur, ()):
        raise _fail(
            ROLLOUT_INVALID_TRANSITION,
            '非法 step 状态迁移: %s -> %s' % (cur, nxt))
    return True


def ring_complete(step_statuses: Sequence[Any]) -> bool:
    """判断当前环是否全部成功/跳过（可进入下一环）。"""
    statuses = [_text(item) for item in step_statuses]
    if not statuses:
        return False
    return all(item in ('succeeded', 'skipped') for item in statuses)


def _normalize_target(
    item: Any,
    *,
    default_ring: Optional[str] = None,
    path: str = 'targets',
) -> Dict[str, Any]:
    if not isinstance(item, Mapping):
        raise _fail(ROLLOUT_INVALID, '%s 目标必须为对象' % path)
    unknown = set(item) - {'tenant_id', 'env', 'ring_code'}
    if unknown:
        raise _fail(
            ROLLOUT_INVALID, '%s 含非白名单键: %s' % (path, sorted(unknown)))
    tenant_id = item.get('tenant_id')
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) \
            or tenant_id < 0:
        raise _fail(
            ROLLOUT_INVALID, '%s.tenant_id 必须为非负整数' % path)
    env = _text(item.get('env')).lower()
    if not _ENV_RE.match(env):
        raise _fail(ROLLOUT_INVALID, '%s.env 非法: %r' % (path, item.get('env')))
    raw_ring = item.get('ring_code', default_ring)
    ring_code = validate_ring_code(raw_ring)
    return {'tenant_id': tenant_id, 'env': env, 'ring_code': ring_code}


def validate_rings(
    rings: Sequence[Any],
    targets: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    """校验环声明与目标分配（顺序/完整/租户唯一）。

    rings 支持字符串环码或对象 ``{ring_code/code/ring, targets?}``；
    targets 支持对象列表 ``{tenant_id, env, ring_code}``。
    """
    if not isinstance(rings, (list, tuple)) or not rings:
        raise _fail(ROLLOUT_INVALID, 'rings 必须为非空列表')
    ring_codes: List[str] = []
    embedded: List[Dict[str, Any]] = []
    for index, entry in enumerate(rings):
        if isinstance(entry, Mapping):
            code = validate_ring_code(
                entry.get('ring_code') or entry.get('code')
                or entry.get('ring'))
            unknown = set(entry) - {'ring_code', 'code', 'ring', 'targets'}
            if unknown:
                raise _fail(
                    ROLLOUT_INVALID,
                    'rings[%d] 含非白名单键: %s' % (index, sorted(unknown)))
            inner = entry.get('targets')
            if inner is not None:
                if not isinstance(inner, (list, tuple)) or not inner:
                    raise _fail(
                        ROLLOUT_INVALID,
                        'rings[%d].targets 必须为非空列表' % index)
                for inner_index, target in enumerate(inner):
                    embedded.append(_normalize_target(
                        target, default_ring=code,
                        path='rings[%d].targets[%d]' % (index, inner_index)))
        else:
            code = validate_ring_code(entry)
        if code in ring_codes:
            raise _fail(ROLLOUT_INVALID, 'rings 存在重复环码: %s' % code)
        ring_codes.append(code)

    normalized_targets: List[Dict[str, Any]] = []
    if targets is not None:
        if not isinstance(targets, (list, tuple)):
            raise _fail(ROLLOUT_INVALID, 'targets 必须为列表')
        for index, target in enumerate(targets):
            normalized_targets.append(_normalize_target(
                target, path='targets[%d]' % index))
    normalized_targets.extend(embedded)
    if not normalized_targets:
        raise _fail(ROLLOUT_RING_INCOMPLETE, 'targets 不能为空')

    seen: Dict[Tuple[int, str], str] = {}
    by_ring: Dict[str, List[Dict[str, Any]]] = {
        code: [] for code in ring_codes}
    for target in normalized_targets:
        ring_code = target['ring_code']
        if ring_code not in by_ring:
            raise _fail(
                ROLLOUT_INVALID,
                '目标引用了未声明的环: %s' % ring_code)
        key = (target['tenant_id'], target['env'])
        if key in seen:
            raise _fail(
                ROLLOUT_INVALID,
                '目标租户/env 重复: %r（环 %s/%s）'
                % (key, seen[key], ring_code))
        seen[key] = ring_code
        by_ring[ring_code].append(target)
    for code in ring_codes:
        if not by_ring[code]:
            raise _fail(
                ROLLOUT_RING_INCOMPLETE, '环 %s 缺少目标租户' % code)
    return {
        'rings': tuple(ring_codes),
        'ring_targets': {
            code: tuple(items) for code, items in by_ring.items()},
        'targets': tuple(normalized_targets),
    }


__all__ = [
    'FLEET_ROLLOUT_OWNER',
    'ROLLOUT_STRATEGIES',
    'ROLLOUT_STATUSES',
    'STEP_STATUSES',
    'COMPENSATION_STEP_STATUSES',
    'ALLOWED_TRANSITIONS',
    'STEP_ALLOWED_TRANSITIONS',
    'TERMINAL_ROLLOUT_STATUSES',
    'TERMINAL_STEP_STATUSES',
    'ROLLOUT_ERROR_CODES',
    'FleetRolloutError',
    'validate_ring_code',
    'validate_transition',
    'validate_step_transition',
    'ring_complete',
    'validate_rings',
]
