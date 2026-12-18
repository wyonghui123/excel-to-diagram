# -*- coding: utf-8 -*-
"""领域审计唯一门面（EX-03 / D14 费控单一事实规范 §18.4）。

口径:
  · 底层唯一写入者 = ``meta.core.audit_service.AuditService.log``；
  · 本模块是领域层唯一写入口，任何领域服务禁止直写 ``audit_logs`` 或直接实例化
    ``AuditService``；
  · actor 来自显式入参或平台认证上下文（``user_context.current_user``），
    ``trace_id`` 来自请求上下文（``trace_service.get_trace_id``），不允许各服务
    自造不同格式；
  · ``extra_data`` 固定子键 ``{actor_type, source, reason, trace_id, model?,
    provider?, prompt_hash?}``；``old_value/new_value`` 保留业务前后快照；
  · 严格动作（``CRITICAL_ACTIONS``）写入失败抛 ``DomainError('expense_audit_failed')``
    使事务回滚；非严格动作写入失败降级为 stderr 告警。
"""
from __future__ import annotations

import json
import sys
from typing import Any, Dict, Optional

from meta.core.domain_error import DomainError

#: 严格动作清单（唯一声明处）：提交、审批/审计/退回、付款、政策/预算/控制参数/
#: 权限配置、自动化自动通过、验真 unknown 阻断写入等。
CRITICAL_ACTIONS = frozenset({
    'submit', 'approve', 'return', 'reject', 'withdraw', 'cancel',
    'audit', 'audit_approve', 'audit_return', 'audit_reject',
    'audit_waive_receipt', 'audit_short_pay', 'audit_adjust_amount',
    'audit_bind_receipt', 'paid', 'paid_without_payment',
    'payment_create', 'payment_generated', 'payment_receipt', 'payment_fail',
    'payment_cancel', 'payment_resync',
    'policy_create', 'policy_update', 'policy_activate', 'policy_retire',
    'budget_create', 'budget_update', 'budget_activate', 'budget_close',
    'control_parameter_update', 'permission_update',
    'automation_auto_approve',
    'verification_unknown_block',
    'ai_tool_denied',
})

_DEFAULT_EXTRA_KEYS = ('actor_type', 'source', 'reason', 'trace_id')


def _json_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return str(value)


def _resolve_actor(actor: Any) -> Dict[str, Any]:
    """从显式 actor 或认证上下文解析 user_id / user_name / agent 信息。"""
    info: Dict[str, Any] = {'user_id': None, 'user_name': None}
    if isinstance(actor, dict):
        info['user_id'] = actor.get('user_id', actor.get('employee_id',
                                                     actor.get('id')))
        info['user_name'] = (actor.get('name') or actor.get('username')
                             or actor.get('user_name'))
        for key in ('agent_id', 'agent_session_id', 'tool_call_id',
                    'agent_reasoning'):
            if actor.get(key):
                info[key] = actor[key]
        if actor.get('actor_type'):
            info['actor_type'] = actor.get('actor_type')
    elif actor not in (None, ''):
        try:
            info['user_id'] = int(actor)
        except (TypeError, ValueError):
            info['user_name'] = str(actor)
            if str(actor).lower() in ('automation', 'system', 'ai', 'agent'):
                info['actor_type'] = 'agent'
    if info['user_id'] is None and info['user_name'] is None:
        try:
            from meta.core.user_context import current_user
            user = current_user() or {}
            if isinstance(user, dict):
                info['user_id'] = user.get('user_id') or user.get('id')
                info['user_name'] = (user.get('username') or user.get('name')
                                     or user.get('user_name'))
        except Exception:  # noqa: BLE001 - 无请求上下文
            pass
    return info


def _resolve_trace_id(trace_id: Optional[str]) -> Optional[str]:
    if trace_id:
        return trace_id
    try:
        from meta.services.trace_service import get_trace_id
        value = get_trace_id()
        if value:
            return str(value)
    except Exception:  # noqa: BLE001
        pass
    try:
        from flask import g
        value = getattr(g, 'trace_id', None)
        if value:
            return str(value)
    except Exception:  # noqa: BLE001
        pass
    return None


def build_extra(extra_data: Optional[Dict[str, Any]], *, actor_type: str,
                source: str, reason: Optional[str],
                trace_id: Optional[str],
                model: Optional[str] = None,
                provider: Optional[str] = None,
                prompt_hash: Optional[str] = None) -> Dict[str, Any]:
    extra: Dict[str, Any] = dict(extra_data or {})
    extra['actor_type'] = actor_type
    extra['source'] = source
    extra['reason'] = reason
    extra['trace_id'] = trace_id
    if model:
        extra['model'] = model
    if provider:
        extra['provider'] = provider
    if prompt_hash:
        extra['prompt_hash'] = prompt_hash
    return extra


def write_domain_audit(ds, object_type: str, object_id: Any, action: str, *,
                       before: Any = None, after: Any = None,
                       actor: Any = None, reason: Optional[str] = None,
                       reason_code: Optional[str] = None,
                       extra_data: Optional[Dict[str, Any]] = None,
                       actor_type: Optional[str] = None,
                       source: str = 'expense',
                       log_category: str = 'business',
                       log_level: Optional[str] = None,
                       outcome: str = 'success',
                       field_name: Optional[str] = None,
                       old_value: Any = None, new_value: Any = None,
                       trace_id: Optional[str] = None,
                       agent_id: Optional[str] = None,
                       agent_session_id: Optional[str] = None,
                       tool_call_id: Optional[str] = None,
                       agent_reasoning: Optional[str] = None,
                       model: Optional[str] = None,
                       provider: Optional[str] = None,
                       prompt_hash: Optional[str] = None,
                       strict: Optional[bool] = None) -> bool:
    """领域审计唯一写入门面（统一字段映射 → AuditService.log）。"""
    from meta.core.audit_service import AuditService
    from meta.core.domain_repo import table_exists

    if not table_exists(ds, 'audit_logs'):
        # 表缺失：严格动作 fail-closed，非严格动作静默跳过
        is_strict = (action in CRITICAL_ACTIONS) if strict is None else bool(strict)
        if is_strict:
            raise DomainError('expense_audit_failed',
                              '审计表缺失，无法记录关键动作: %s' % action, 500)
        return False

    actor_info = _resolve_actor(actor)
    resolved_actor_type = (actor_type or actor_info.get('actor_type')
                           or ('agent' if (agent_id or agent_session_id
                                           or actor_info.get('agent_id'))
                               else 'user'))
    resolved_trace_id = _resolve_trace_id(trace_id)
    extra = build_extra(
        extra_data, actor_type=resolved_actor_type, source=source,
        reason=reason, trace_id=resolved_trace_id,
        model=model, provider=provider, prompt_hash=prompt_hash)

    if old_value is None and before is not None:
        old_value = _json_text(before)
    if new_value is None and after is not None:
        new_value = _json_text(after)

    try:
        ok = AuditService(ds).log(
            object_type, object_id, action,
            user_id=actor_info.get('user_id'),
            user_name=actor_info.get('user_name'),
            field_name=field_name or '_record',
            old_value=old_value,
            new_value=new_value,
            extra_data=extra,
            reason_code=reason_code or reason,
            trace_id=resolved_trace_id,
            agent_id=agent_id or actor_info.get('agent_id'),
            agent_session_id=agent_session_id or actor_info.get('agent_session_id'),
            tool_call_id=tool_call_id or actor_info.get('tool_call_id'),
            agent_reasoning=agent_reasoning or actor_info.get('agent_reasoning'),
            log_category=log_category,
            log_level=log_level,
            outcome=outcome,
        )
    except DomainError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转失败口径
        ok = False
        print('[domain_audit] 写入异常: %s' % exc, file=sys.stderr)

    if not ok:
        is_strict = (action in CRITICAL_ACTIONS) if strict is None else bool(strict)
        if is_strict:
            raise DomainError('expense_audit_failed',
                              '审计写入失败（关键动作）: %s' % action, 500)
        print('[domain_audit] 审计写入降级（非关键动作）: %s %s %s'
              % (object_type, object_id, action), file=sys.stderr)
        return False
    return True


__all__ = ['CRITICAL_ACTIONS', 'build_extra', 'write_domain_audit']
