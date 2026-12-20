# -*- coding: utf-8 -*-
"""审批策略（Approval Policy）纯契约 owner。

边界（spec-saas-transport-agent-governance §4.3.3/§4.4.2/§5.4/§6.4/§17.2）：
  · 只持有审批决策/状态/quorum 词表、动作校验、quorum 推导与过期时间计算；
  · 受治理动作必须属于 ``tools.lib.release_gate.APPROVAL_ENV_VARS`` 的 key
    （只读引用 owner，不复制词表）；
  · 不读写 DB、不建运行时表/API；人类审批/职责分离硬校验在服务层执行。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Mapping, Optional, Tuple

APPROVAL_POLICY_OWNER = 'meta/core/approval_policy_contract.py'
RELEASE_GATE_OWNER = 'tools/lib/release_gate.py'

#: 封闭词表：审批决策（§4.3.3）
APPROVAL_DECISIONS: Tuple[str, ...] = ('approve', 'reject')

#: 封闭词表：quorum 规则（§6.4）
QUORUM_RULES: Tuple[str, ...] = ('all_of', 'any_of', 'percent')

#: 封闭词表：审批状态（唯一真源，§4.4.2）
APPROVAL_STATUSES: Tuple[str, ...] = (
    'pending', 'approved', 'rejected', 'expired', 'cancelled')
APPROVAL_TERMINAL_STATUSES: Tuple[str, ...] = (
    'approved', 'rejected', 'expired', 'cancelled')

#: 合法状态迁移（§4.4.2；终态无出边）
ALLOWED_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    'pending': ('approved', 'rejected', 'expired', 'cancelled'),
    'approved': (),
    'rejected': (),
    'expired': (),
    'cancelled': (),
}

#: 按风险等级推导的最小审批人数（高风险管理动作 ≥2 票，§6.2/§6.4）
REQUIRED_APPROVALS: Dict[str, int] = {
    'low': 1,
    'medium': 1,
    'high': 2,
    'critical': 2,
}

#: 审批单 TTL（小时，owner 常量；策略可按 ttl_hours 覆盖）
APPROVAL_TTL_HOURS_BY_RISK: Dict[str, int] = {
    'low': 168,
    'medium': 72,
    'high': 24,
    'critical': 24,
}
DEFAULT_APPROVAL_TTL_HOURS = 24

#: 错误码（§5.4 owner；APPROVAL_*）
APPROVAL_SELF_NOT_ALLOWED = 'APPROVAL_SELF_NOT_ALLOWED'
APPROVAL_QUORUM_NOT_MET = 'APPROVAL_QUORUM_NOT_MET'
APPROVAL_EXPIRED = 'APPROVAL_EXPIRED'
APPROVAL_DUPLICATE_DECISION = 'APPROVAL_DUPLICATE_DECISION'
APPROVAL_INVALID = 'APPROVAL_INVALID'
APPROVAL_AGENT_NOT_ALLOWED = 'APPROVAL_AGENT_NOT_ALLOWED'
APPROVAL_ERROR_CODES: Tuple[str, ...] = (
    APPROVAL_SELF_NOT_ALLOWED,
    APPROVAL_QUORUM_NOT_MET,
    APPROVAL_EXPIRED,
    APPROVAL_DUPLICATE_DECISION,
    APPROVAL_INVALID,
    APPROVAL_AGENT_NOT_ALLOWED,
)


class ApprovalPolicyError(ValueError):
    """审批策略契约错误（携带稳定 owner 错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> ApprovalPolicyError:
    return ApprovalPolicyError(code, message)


def _text(value: Any) -> str:
    return str(value or '').strip()


def valid_actions() -> Tuple[str, ...]:
    """返回合法受治理动作（只读引用 release_gate.APPROVAL_ENV_VARS）。"""
    from tools.lib import release_gate
    return tuple(release_gate.APPROVAL_ENV_VARS)


def validate_action(action: Any) -> str:
    """校验受治理动作必须属于 release_gate.APPROVAL_ENV_VARS 的 key。"""
    text = _text(action)
    if text not in valid_actions():
        raise _fail(
            APPROVAL_INVALID,
            '未知受治理动作: %r（合法: %s）'
            % (action, '/'.join(valid_actions())))
    return text


def validate_transition(current: Any, next_status: Any) -> bool:
    """校验审批状态迁移（非法抛 APPROVAL_INVALID）。"""
    cur = _text(current)
    nxt = _text(next_status)
    if cur not in APPROVAL_STATUSES or nxt not in APPROVAL_STATUSES:
        raise _fail(
            APPROVAL_INVALID,
            '审批状态非法: %r -> %r' % (current, next_status))
    if nxt not in ALLOWED_TRANSITIONS.get(cur, ()):
        raise _fail(
            APPROVAL_INVALID, '非法审批状态迁移: %s -> %s' % (cur, nxt))
    return True


def required_quorum(risk_level: Any, env: Any) -> Dict[str, Any]:
    """按风险等级/环境推导 quorum（确定性；高风险管理动作至少 2 票）。"""
    from meta.core.change_control_contract import RISK_LEVELS
    risk = _text(risk_level or 'low').lower()
    if risk not in RISK_LEVELS:
        raise _fail(
            APPROVAL_INVALID,
            'risk_level 非法: %r（合法: %s）'
            % (risk_level, '/'.join(RISK_LEVELS)))
    env_text = _text(env).lower()
    if not env_text:
        raise _fail(APPROVAL_INVALID, 'env 不能为空')
    required = REQUIRED_APPROVALS[risk]
    if env_text == 'production':
        required = max(required, 1)
    return {
        'quorum_rule': 'all_of' if required >= 2 else 'any_of',
        'required_approvals': required,
        'required_percent': None,
        'risk_level': risk,
        'env': env_text,
    }


def validate_quorum(
    quorum_rule: Any,
    required_approvals: Any,
    required_percent: Any = None,
) -> Dict[str, Any]:
    """校验 quorum 配置（all_of/any_of/percent）。"""
    rule = _text(quorum_rule)
    if rule not in QUORUM_RULES:
        raise _fail(
            APPROVAL_INVALID,
            'quorum_rule 非法: %r（合法: %s）'
            % (quorum_rule, '/'.join(QUORUM_RULES)))
    if isinstance(required_approvals, bool) or not isinstance(
            required_approvals, int) or required_approvals < 0:
        raise _fail(
            APPROVAL_INVALID, 'required_approvals 必须为非负整数')
    if rule == 'any_of' and required_approvals != 1:
        raise _fail(APPROVAL_INVALID, 'any_of 的 required_approvals 必须为 1')
    if rule == 'all_of' and required_approvals < 1:
        raise _fail(APPROVAL_INVALID, 'all_of 的 required_approvals 必须 >= 1')
    percent = None
    if rule == 'percent':
        if isinstance(required_percent, bool) or not isinstance(
                required_percent, int) or not 0 <= required_percent <= 100:
            raise _fail(
                APPROVAL_INVALID,
                'percent 的 required_percent 必须为 0-100 整数')
        percent = required_percent
    elif required_percent is not None:
        raise _fail(APPROVAL_INVALID, '仅 percent 规则允许 required_percent')
    return {
        'quorum_rule': rule,
        'required_approvals': required_approvals,
        'required_percent': percent,
    }


def quorum_met(
    quorum_rule: Any,
    required_approvals: Any,
    approve_count: Any,
    reject_count: Any = 0,
    required_percent: Any = None,
    total_approvers: Any = None,
) -> bool:
    """按 quorum 规则判断是否达标（任一 reject 即拒绝）。"""
    config = validate_quorum(
        quorum_rule, required_approvals, required_percent)
    if isinstance(approve_count, bool) or not isinstance(approve_count, int) \
            or approve_count < 0:
        raise _fail(APPROVAL_INVALID, 'approve_count 必须为非负整数')
    if isinstance(reject_count, bool) or not isinstance(reject_count, int) \
            or reject_count < 0:
        raise _fail(APPROVAL_INVALID, 'reject_count 必须为非负整数')
    if reject_count > 0:
        return False
    rule = config['quorum_rule']
    if rule == 'any_of':
        return approve_count >= 1
    if rule == 'all_of':
        return approve_count >= config['required_approvals']
    if isinstance(total_approvers, bool) or not isinstance(
            total_approvers, int) or total_approvers <= 0:
        return False
    needed = (total_approvers * config['required_percent'] + 99) // 100
    return approve_count >= max(needed, 1)


def validate_decision(
    decision: Any,
    *,
    approver_id: Any,
    requested_by: Any,
    principal_type: Any = 'user',
) -> str:
    """校验审批决策的职责分离与主体类型（Agent 永不可审批）。"""
    value = _text(decision)
    if value not in APPROVAL_DECISIONS:
        raise _fail(
            APPROVAL_INVALID,
            '审批决策非法: %r（合法: %s）'
            % (decision, '/'.join(APPROVAL_DECISIONS)))
    approver = _text(approver_id)
    requester = _text(requested_by)
    if not approver:
        raise _fail(APPROVAL_INVALID, 'approver_id 不能为空')
    ptype = _text(principal_type or 'user').lower()
    if ptype == 'agent':
        raise _fail(
            APPROVAL_AGENT_NOT_ALLOWED,
            'Agent principal 禁止作为审批人/审批票: %s' % approver)
    if ptype not in ('user', 'service'):
        raise _fail(APPROVAL_INVALID, '审批主体类型非法: %r' % (principal_type,))
    if requester and approver == requester:
        raise _fail(
            APPROVAL_SELF_NOT_ALLOWED,
            '申请人不得审批自己发起的变更: %s' % approver)
    return value


def _parse_now(now: Any) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    if isinstance(now, str):
        text = now.strip().replace('Z', '+00:00')
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise _fail(APPROVAL_INVALID, 'now 时间格式非法: %r' % (now,)) \
                from exc
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    raise _fail(APPROVAL_INVALID, 'now 类型非法: %r' % (now,))


def expires_at_for(
    policy: Any = None,
    *,
    now: Any = None,
) -> str:
    """计算审批过期时间（UTC ISO8601）。

    policy 支持：None / 数字小时 / Mapping（ttl_hours、risk_level）。
    """
    hours: Optional[int] = None
    if policy is None:
        hours = DEFAULT_APPROVAL_TTL_HOURS
    elif isinstance(policy, (int, float)) and not isinstance(policy, bool):
        hours = int(policy)
    elif isinstance(policy, Mapping):
        raw_ttl = policy.get('ttl_hours')
        if raw_ttl is not None:
            if isinstance(raw_ttl, bool) or not isinstance(
                    raw_ttl, (int, float)) or raw_ttl <= 0:
                raise _fail(APPROVAL_INVALID, 'ttl_hours 必须为正数')
            hours = int(raw_ttl)
        else:
            risk = _text(policy.get('risk_level') or 'low').lower()
            if risk not in APPROVAL_TTL_HOURS_BY_RISK:
                raise _fail(
                    APPROVAL_INVALID, 'risk_level 非法: %r' % (risk,))
            hours = APPROVAL_TTL_HOURS_BY_RISK[risk]
    else:
        raise _fail(APPROVAL_INVALID, 'policy 类型非法: %r' % (policy,))
    if hours is None or hours <= 0:
        raise _fail(APPROVAL_INVALID, 'ttl_hours 必须为正数')
    moment = _parse_now(now) + timedelta(hours=hours)
    return moment.astimezone(timezone.utc).isoformat(timespec='seconds')


def is_expired(expires_at: Any, *, now: Any = None) -> bool:
    """判断审批单是否已过期（无 expires_at 视为不过期）。"""
    text = _text(expires_at)
    if not text:
        return False
    moment = _parse_now(now)
    expires = _parse_now(text)
    return moment >= expires


__all__ = [
    'APPROVAL_POLICY_OWNER',
    'RELEASE_GATE_OWNER',
    'APPROVAL_DECISIONS',
    'QUORUM_RULES',
    'APPROVAL_STATUSES',
    'APPROVAL_TERMINAL_STATUSES',
    'ALLOWED_TRANSITIONS',
    'REQUIRED_APPROVALS',
    'APPROVAL_TTL_HOURS_BY_RISK',
    'DEFAULT_APPROVAL_TTL_HOURS',
    'APPROVAL_ERROR_CODES',
    'ApprovalPolicyError',
    'valid_actions',
    'validate_action',
    'validate_transition',
    'required_quorum',
    'validate_quorum',
    'quorum_met',
    'validate_decision',
    'expires_at_for',
    'is_expired',
]
