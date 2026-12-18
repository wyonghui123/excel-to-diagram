# -*- coding: utf-8 -*-
"""平台 SoD（职责分离）检查服务（PF-07）。

规则：业务发起人（申请人/报销人/收款人）不得与审批人/审计人/付款操作人同人。
可由控制参数 `expense_sod_enforce`（业务域指定 enforce_code）关闭；违规抛
DomainError，错误码由调用域传入（默认 E_SOD_VIOLATION）。
"""
from __future__ import annotations

from typing import Any, Optional

from meta.core.domain_error import DomainError
from meta.core.domain_repo import actor_id, fetch_one, get_param, table_exists


def resolve_actor_employee_id(ds, actor: Any) -> Optional[int]:
    """把 actor（dict/user_id/employee_id）归一为 employees.id。"""
    if isinstance(actor, dict):
        direct = actor.get('employee_id')
        if direct not in (None, ''):
            try:
                return int(direct)
            except (TypeError, ValueError):
                pass
    value = actor_id(actor)
    if value is None or not table_exists(ds, 'employees'):
        return None
    try:
        row = fetch_one(
            ds, 'SELECT id FROM employees WHERE user_id = ? OR id = ? LIMIT 1',
            (value, value), 'employees')
    except Exception:  # noqa: BLE001
        return None
    return int(row['id']) if row else None


def assert_separated(ds, *, subject_employee_id: Any, actor: Any,
                     rule_code: str = 'E_SOD_VIOLATION',
                     error_code: str = 'expense_sod_violation',
                     message: str = '申请人与审批/审计人不可为同一人',
                     enforce_param: Optional[str] = None,
                     default_enforce: bool = True,
                     http_status: int = 403,
                     context: Optional[dict] = None,
                     error_cls=DomainError) -> None:
    if enforce_param and not get_param(ds, enforce_param, default_enforce):
        return
    if subject_employee_id in (None, ''):
        return
    actor_employee_id = resolve_actor_employee_id(ds, actor)
    if actor_employee_id in (None, ''):
        return
    if int(actor_employee_id) == int(subject_employee_id):
        raise error_cls(error_code, message, http_status,
                        data={'rule_code': rule_code, 'context': context or {}})


__all__ = ['assert_separated', 'resolve_actor_employee_id']
