# -*- coding: utf-8 -*-
"""平台审批路由 / 任务统一门面（PF-02 / EX-02 纯 adapter）。

唯一执行期读取链:
  `meta.schemas.*.yaml seeds.approval` → `seed_generator/sync_expense_seeds`
  → 运行库 `approval_policies/conditions/steps`
  → `DocumentApprovalResolver.resolve()` → `ApprovalTaskService.create_task()`。

本模块只做薄 adapter：
  · 不再自行按 `approval_meta_loader` 拼 approver 规则；
  · 不再在业务侧直查 `employees.manager_employee_id` 生成审批链；
  · `close_open_tasks` 在 strict 模式下吞掉的异常会转为
    ``DomainError('expense_approval_task_failed')`` 由调用方事务回滚
    （T19：不再依赖 D14 expense_common 的 ExpenseError）。

兼容说明：当运行库完全未配置任何 active 审批策略（旧库/最小测试夹具）时，
`resolve_approval_plan` 以历史“有经理则待审批、无经理则免审批”的兼容计划返回，
不产生第二套配置事实；一旦配置了平台策略，严格走 DocumentApprovalResolver。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.core.domain_repo import fetch_one, table_exists


def _configured_policy_count(ds, object_type: str, trigger_action: str) -> int:
    if not table_exists(ds, 'approval_policies'):
        return 0
    try:
        row = fetch_one(
            ds,
            "SELECT COUNT(1) AS cnt FROM approval_policies WHERE scope_bo = ? "
            "AND trigger_action = ? AND status = 'active'",
            (object_type, trigger_action), 'approval_policies')
    except Exception:  # noqa: BLE001
        return 0
    return int((row or {}).get('cnt') or 0)


def _legacy_manager_approver(ds, record: Dict[str, Any]) -> Optional[str]:
    """兼容路径：仅当平台未配置任何审批策略时使用。"""
    if not table_exists(ds, 'employees'):
        return None
    employee_id = record.get('requester_employee_id') \
        or record.get('employee_id') or record.get('requester_id')
    if employee_id in (None, '') or str(employee_id) == '':
        # 事前申请/预支字段名不同
        employee_id = record.get('employee_id') or record.get('requester_employee_id')
    if employee_id in (None, ''):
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


def resolve_approval_plan(ds, object_type: str, record: Dict[str, Any],
                          *, trigger_action: str = 'submit') -> Dict[str, Any]:
    """统一审批计划解析（唯一入口）。

    返回 {required, policy_snapshot, policy_code, steps, reason, source}；
    `source='platform_policy'` 时 create_approval_task 必须成功，失败即回滚。
    """
    configured = _configured_policy_count(ds, object_type, trigger_action)
    if configured > 0:
        from meta.services.document_approval_service import DocumentApprovalResolver
        result = DocumentApprovalResolver(ds).resolve(
            object_type, record.get('id'), trigger_action)
        if result.get('required'):
            return {'required': True, 'policy_snapshot': result.get('snapshot'),
                    'policy_code': result.get('policy_code'),
                    'steps': result.get('steps') or [],
                    'reason': result.get('reason') or 'matched',
                    'source': 'platform_policy'}
        return {'required': False, 'policy_snapshot': None, 'policy_code': None,
                'steps': [], 'reason': result.get('reason') or 'no_policy',
                'source': 'platform_policy'}
    # 未配置任何平台策略：兼容旧测试/旧库，不产生第二套配置源
    approver = _legacy_manager_approver(ds, record)
    return {'required': bool(approver), 'policy_snapshot': None,
            'policy_code': None, 'steps': [], 'approver': approver,
            'reason': 'legacy_manager' if approver else 'no_policy',
            'source': 'legacy_unconfigured'}


def create_approval_task(ds, object_type: str, object_id: Any,
                         actor: Any = None,
                         origin_key: Optional[str] = None,
                         policy_snapshot: Optional[Dict[str, Any]] = None,
                         strict: bool = False) -> Optional[str]:
    """幂等创建审批任务（委托平台 ApprovalTaskService）。

    strict=True（配置了平台审批策略）时不再吞异常，抛
    ``DomainError('expense_approval_task_failed')`` 由调用方事务回滚。
    """
    try:
        from meta.services.approval_task_service import ApprovalTaskService
        from meta.core.domain_repo import actor_label
        return ApprovalTaskService(ds).create_task(
            object_type, int(object_id),
            actor=str(actor_label(actor) or 'system'),
            policy_snapshot=policy_snapshot,
            origin_key=origin_key or '%s:%s' % (object_type, object_id))
    except Exception as exc:  # noqa: BLE001
        if strict:
            from meta.core.domain_error import DomainError
            raise DomainError('expense_approval_task_failed',
                              '创建审批任务失败: %s' % exc, 500)
        return None


def close_open_tasks(ds, object_type: str, object_id: Any,
                     actor: Any = None, status: str = 'done',
                     strict: bool = False) -> int:
    """关闭未结审批任务（幂等）。"""
    try:
        from meta.services.approval_task_service import ApprovalTaskService
        from meta.core.domain_repo import actor_label
        return ApprovalTaskService(ds).close_open_tasks(
            object_type, int(object_id),
            status=status,
            actor=str(actor_label(actor) or 'system'))
    except Exception as exc:  # noqa: BLE001
        if strict:
            from meta.core.domain_error import DomainError
            raise DomainError('expense_approval_task_failed',
                              '关闭审批任务失败: %s' % exc, 500)
        return 0


def resolve_employee_manager(ds, employee_id: Any) -> Optional[str]:
    """[兼容保留] 仅只读查询直属主管（不再被费控审批写路径调用）。"""
    if employee_id in (None, '') or not table_exists(ds, 'employees'):
        return None
    try:
        row = fetch_one(ds, 'SELECT manager_employee_id FROM employees WHERE id = ?',
                        (int(employee_id),), 'employees')
    except Exception:  # noqa: BLE001
        return None
    if not row:
        return None
    manager = row.get('manager_employee_id')
    if manager in (None, '') or int(manager) == int(employee_id):
        return None
    return str(manager)


def resolve_approver(ds, employee_id: Any, routing_type: Optional[str] = None,
                     explicit_approver: Any = None) -> Optional[str]:
    """[兼容保留] 旧审批人解析只读视图（写路径已统一 DocumentApprovalResolver）。"""
    if routing_type == 'specified' and explicit_approver not in (None, ''):
        return str(explicit_approver)
    return resolve_employee_manager(ds, employee_id)


__all__ = ['close_open_tasks', 'create_approval_task',
           'resolve_approval_plan', 'resolve_approver',
           'resolve_employee_manager']
