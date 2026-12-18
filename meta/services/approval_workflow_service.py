# -*- coding: utf-8 -*-
"""平台审批路由 / 任务统一门面（PF-02）。

复用 `ApprovalTaskService`（任务真源 `tasks`），补齐通用审批人解析：
  · 审批人路由类型：manager_chain（默认）/ specified；
  · 费控等业务域不再自行查 employees.manager_employee_id 或重复包 create_task/close。
"""
from __future__ import annotations

from typing import Any, Optional

from meta.core.domain_repo import actor_label, fetch_one, table_exists


def resolve_employee_manager(ds, employee_id: Any) -> Optional[str]:
    """解析直属经理（经理链首跳）；无员工表/无经理/经理为本人返回 None。"""
    if employee_id in (None, '') or not table_exists(ds, 'employees'):
        return None
    try:
        row = fetch_one(
            ds, 'SELECT manager_employee_id FROM employees WHERE id = ?',
            (int(employee_id),), 'employees')
    except Exception:  # noqa: BLE001
        return None
    if not row:
        return None
    manager = row.get('manager_employee_id')
    if manager in (None, '') or int(manager) == int(employee_id):
        return None
    return str(manager)


def resolve_approver(ds, employee_id: Any, *, routing_type: str = 'manager_chain',
                     explicit_approver: Any = None) -> Optional[str]:
    """统一审批人解析入口。"""
    kind = str(routing_type or 'manager_chain').strip().lower()
    if kind in ('specified', 'fixed'):
        return str(explicit_approver) if explicit_approver not in (None, '') else None
    if kind in ('manager', 'manager_chain', 'direct_manager'):
        return resolve_employee_manager(ds, employee_id)
    if kind == 'none':
        return None
    return resolve_employee_manager(ds, employee_id)


def create_approval_task(ds, object_type: str, object_id: Any,
                         actor: Any = None,
                         origin_key: Optional[str] = None) -> Optional[str]:
    """幂等创建审批任务（委托平台 ApprovalTaskService）。"""
    try:
        from meta.services.approval_task_service import ApprovalTaskService
        return ApprovalTaskService(ds).create_task(
            object_type, int(object_id),
            actor=str(actor_label(actor) or 'system'),
            origin_key=origin_key or '%s:%s' % (object_type, object_id))
    except Exception:  # noqa: BLE001 - 审批钩子未装配时回落调用方分支
        return None


def close_open_tasks(ds, object_type: str, object_id: Any,
                     actor: Any = None, status: str = 'done') -> int:
    """关闭未结审批任务（幂等）。"""
    try:
        from meta.services.approval_task_service import ApprovalTaskService
        return ApprovalTaskService(ds).close_open_tasks(
            object_type, int(object_id),
            status=status,
            actor=str(actor_label(actor) or 'system'))
    except Exception:  # noqa: BLE001
        return 0


__all__ = ['create_approval_task', 'close_open_tasks',
           'resolve_approver', 'resolve_employee_manager']
