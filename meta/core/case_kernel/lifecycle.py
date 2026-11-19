# -*- coding: utf-8 -*-
"""[K2 2026-11-20] 平台级 Case 内核 — 状态 / 阶段 / 审批判定（纯逻辑）。

依据: docs/specs/spec-platform-case-2026-11-19/spec.md §5.1–§5.5
分层纪律:
- 纯逻辑：不做 DB 读写、不发事件；状态由服务层独占写入。
- 状态机固定（status），阶段由 `case_types.stages` 配置驱动（stage），二者正交。
- fail-closed：表外迁移 / 阶段回退一律拒绝。
"""
from __future__ import annotations

from typing import Any, Dict, FrozenSet, Iterable, Mapping, Optional

from meta.core.case_kernel.config import CaseTypeConfig

# ─────────────────────────────────────────────────────────────────────────────
# 错误码
# ─────────────────────────────────────────────────────────────────────────────

CASE_TRANSITION_INVALID = 'CASE_TRANSITION_INVALID'
CASE_ACTION_STATE_INVALID = 'CASE_ACTION_STATE_INVALID'
CASE_STAGE_INVALID = 'CASE_STAGE_INVALID'
CASE_STAGE_REGRESS = 'CASE_STAGE_REGRESS'


class CaseLifecycleError(Exception):
    """状态 / 阶段迁移非法（携带 `CASE_*` 错误码）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


# ─────────────────────────────────────────────────────────────────────────────
# Case 状态机（固定，不可配置 —— spec §5.1）
# ─────────────────────────────────────────────────────────────────────────────

CASE_STATUSES = ('draft', 'open', 'in_progress', 'resolved', 'closed', 'cancelled')

#: 终态：closed 仅允许 reopen（→ open），cancelled 无出边
CASE_TERMINAL_STATUSES: FrozenSet[str] = frozenset({'cancelled'})

CASE_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    'draft': frozenset({'open', 'cancelled'}),
    'open': frozenset({'in_progress', 'cancelled'}),
    'in_progress': frozenset({'resolved', 'cancelled'}),
    'resolved': frozenset({'closed', 'in_progress', 'cancelled'}),
    'closed': frozenset({'open'}),          # reopen
    'cancelled': frozenset(),
}

# ─────────────────────────────────────────────────────────────────────────────
# CaseAction 状态机（固定 —— spec §5.3）
# ─────────────────────────────────────────────────────────────────────────────

ACTION_STATUSES = ('proposed', 'approval_pending', 'approved', 'rejected',
                   'executing', 'executed', 'failed', 'cancelled')

#: 终结动作状态：rejected / executed / cancelled
ACTION_TERMINAL_STATUSES: FrozenSet[str] = frozenset(
    {'rejected', 'executed', 'cancelled'})

ACTION_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    'proposed': frozenset({'approval_pending', 'approved', 'cancelled'}),
    'approval_pending': frozenset({'approved', 'rejected', 'cancelled'}),
    'approved': frozenset({'executing', 'failed', 'cancelled'}),
    'executing': frozenset({'executed', 'failed'}),
    'failed': frozenset({'approved', 'cancelled'}),   # 重试回 approved
    'rejected': frozenset(),
    'executed': frozenset(),
    'cancelled': frozenset(),
}


# ─────────────────────────────────────────────────────────────────────────────
# 状态迁移
# ─────────────────────────────────────────────────────────────────────────────

def _check_status(status: str, transitions: Mapping[str, FrozenSet[str]],
                  code: str, label: str) -> None:
    if status not in transitions:
        raise CaseLifecycleError(
            code, '{0} {1!r} 未知（合法值: {2}）'.format(
                label, status, list(transitions)))


def can_transition(from_status: str, to_status: str) -> bool:
    """Case 状态迁移是否允许（含 reopen：closed → open）。"""
    return to_status in CASE_TRANSITIONS.get(from_status, frozenset())


def assert_transition(from_status: str, to_status: str) -> str:
    """校验 Case 状态迁移，返回目标状态；非法抛 `CASE_TRANSITION_INVALID`。"""
    _check_status(from_status, CASE_TRANSITIONS,
                  CASE_TRANSITION_INVALID, 'case.status')
    if to_status not in CASE_STATUSES:
        raise CaseLifecycleError(
            CASE_TRANSITION_INVALID,
            'case.status 目标 {0!r} 未知（合法值: {1}）'.format(
                to_status, list(CASE_STATUSES)))
    if not can_transition(from_status, to_status):
        raise CaseLifecycleError(
            CASE_TRANSITION_INVALID,
            '非法状态迁移: {0} → {1}'.format(from_status, to_status))
    return to_status


def is_case_terminal(status: str) -> bool:
    return status in CASE_TERMINAL_STATUSES


def can_transition_action(from_status: str, to_status: str) -> bool:
    """CaseAction 状态迁移是否允许。"""
    return to_status in ACTION_TRANSITIONS.get(from_status, frozenset())


def assert_action_transition(from_status: str, to_status: str) -> str:
    """校验动作迁移，返回目标状态；非法抛 `CASE_ACTION_STATE_INVALID`。"""
    _check_status(from_status, ACTION_TRANSITIONS,
                  CASE_ACTION_STATE_INVALID, 'case_actions.status')
    if to_status not in ACTION_STATUSES:
        raise CaseLifecycleError(
            CASE_ACTION_STATE_INVALID,
            'case_actions.status 目标 {0!r} 未知（合法值: {1}）'.format(
                to_status, list(ACTION_STATUSES)))
    if not can_transition_action(from_status, to_status):
        raise CaseLifecycleError(
            CASE_ACTION_STATE_INVALID,
            '动作非法迁移: {0} → {1}'.format(from_status, to_status))
    return to_status


def is_action_terminal(status: str) -> bool:
    return status in ACTION_TERMINAL_STATUSES


# ─────────────────────────────────────────────────────────────────────────────
# 阶段（类型配置驱动 —— spec §5.2）
# ─────────────────────────────────────────────────────────────────────────────

def stage_index(cfg: CaseTypeConfig, stage: str) -> int:
    """阶段在配置中的序号；不在配置内抛 `CASE_STAGE_INVALID`。"""
    stages = list(cfg.stages)
    try:
        return stages.index(str(stage))
    except ValueError:
        raise CaseLifecycleError(
            CASE_STAGE_INVALID,
            '阶段 {0!r} 不在类型 {1} 的 stages {2} 内'.format(
                stage, cfg.code or cfg.id, stages))


def next_stage(cfg: CaseTypeConfig, current: str, target: str) -> str:
    """计算推进后的阶段：只允许前进（可跳阶）；回退抛 `CASE_STAGE_REGRESS`。"""
    current_index = stage_index(cfg, current)
    target_index = stage_index(cfg, target)
    if target_index < current_index:
        raise CaseLifecycleError(
            CASE_STAGE_REGRESS,
            '阶段不可回退: {0} → {1}（类型 {2} 的 stages {3}）'.format(
                current, target, cfg.code or cfg.id, list(cfg.stages)))
    return str(target)


def assert_stage(cfg: CaseTypeConfig, stage: str) -> str:
    """校验阶段属于类型配置，返回原值。"""
    stage_index(cfg, stage)
    return str(stage)


# ─────────────────────────────────────────────────────────────────────────────
# 审批判定（只决定「是否审」—— spec §5.5）
# ─────────────────────────────────────────────────────────────────────────────

def _rule_hit(rule: Mapping[str, Any], qty: Optional[float],
              amount: Optional[float]) -> bool:
    """单条 approval_rule 是否命中：所有给出的阈值条件均需满足。"""
    if rule.get('min_amount') is not None:
        if amount is None or float(amount) < float(rule['min_amount']):
            return False
    if rule.get('min_qty') is not None:
        if qty is None or float(qty) < float(rule['min_qty']):
            return False
    # 未配置任何阈值 = 该动作条款恒生效（仍需 action_code 匹配）
    return True


def requires_approval(cfg: CaseTypeConfig, action_code: str,
                      qty: Optional[float] = None,
                      amount: Optional[float] = None) -> bool:
    """动作是否需要审批（spec §5.5）。

    命中任一即需审批：
      1. `action_code ∈ approval_action_codes`；
      2. `approval_rules` 中同动作且阈值条件满足。
    「谁审、几级审」由 approval_policies + tasks 决定，不在此处。
    """
    if action_code in set(cfg.approval_action_codes):
        return True
    for rule in cfg.approval_rules:
        if str(rule.get('action_code') or '') != action_code:
            continue
        if _rule_hit(rule, qty, amount):
            return True
    return False


def matched_approval_rules(cfg: CaseTypeConfig, action_code: str,
                           qty: Optional[float] = None,
                           amount: Optional[float] = None) -> Iterable[Mapping[str, Any]]:
    """命中审批规则明细（供审计 / 日志），不改判定结果。"""
    for rule in cfg.approval_rules:
        if str(rule.get('action_code') or '') == action_code \
                and _rule_hit(rule, qty, amount):
            yield rule
