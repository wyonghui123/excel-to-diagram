# -*- coding: utf-8 -*-
"""SSC 双向分轨权限服务（requester 走 org 维度 / provider 走队列范围 + 通用权限）。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.6 S-D8 / §8.8
口径:
  · requester 侧：源单请求方组织 ∈ 用户 org 数据范围；
  · provider 侧：任务所属队列 provider_org_id ∈ 用户组织范围，且具备通用共享服务权限码；
  · provider 还必须具备域动作权限（具体业务操作），通用权限不替代域权限；
  · 禁止仅凭角色码放开全租户；显式 is_admin 才放开；
  · 问询/异常 Case 关联源单投影：先校验源单读权限，无权时隐藏单据；有权限仅返回白名单字段。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set

from meta.core.domain_repo import fetch_one, table_exists

from meta.services.shared_service_catalog_service import get_queue
from meta.services.shared_service_common import (
    CATALOG_TABLE,
    fail,
    get_shared_service_profile,
)

TASK_READ_CODES = (
    'shared_service_task:read', 'shared_service_task:claim',
    'shared_service_task:dispatch', 'shared_service_task:close',
)


def _perm_set(values: Any) -> Set[str]:
    if values is None:
        return set()
    if isinstance(values, str):
        return {values}
    return {str(item) for item in values if str(item).strip()}


def require_permission(granted_permissions: Any, code: str, *,
                       is_admin: bool = False) -> None:
    if is_admin:
        return
    if code not in _perm_set(granted_permissions):
        fail('ssc_permission_denied', '缺少权限: %s' % code, 403)


def assert_catalog_manage(granted_permissions: Any, *, is_admin: bool = False) -> None:
    require_permission(granted_permissions, 'shared_service_catalog:manage',
                       is_admin=is_admin)


def provider_queue_ids(ds, *, granted_permissions: Any = None,
                       provider_org_ids: Optional[Iterable[Any]] = None,
                       is_admin: bool = False) -> List[int]:
    """按 provider 侧权限与组织范围返回可见队列 ID 集合（绝不默认放开全租户）。"""
    if not table_exists(ds, 'assignment_groups'):
        return []
    if is_admin:
        rows = ds.execute(
            'SELECT id FROM assignment_groups WHERE active = 1 ORDER BY id ASC'
        ).fetchall()
        return [int(row[0]) for row in rows]
    perms = _perm_set(granted_permissions)
    if not any(code in perms for code in TASK_READ_CODES):
        fail('ssc_permission_denied', '缺少共享服务任务查看权限', 403)
    orgs = [int(item) for item in (provider_org_ids or []) if item not in (None, '')]
    if not orgs:
        return []
    placeholders = ', '.join('?' for _ in orgs)
    rows = ds.execute(
        'SELECT id FROM assignment_groups WHERE active = 1 '
        'AND provider_org_id IN (%s) ORDER BY id ASC' % placeholders,
        tuple(orgs)).fetchall()
    return [int(row[0]) for row in rows]


def assert_can_manage_queue(ds, queue_id: Any, *,
                            granted_permissions: Any = None,
                            provider_org_ids: Optional[Iterable[Any]] = None,
                            is_admin: bool = False) -> Dict[str, Any]:
    queue = get_queue(ds, queue_id)
    if is_admin:
        return queue
    require_permission(granted_permissions, 'shared_service_queue:manage')
    orgs = {int(item) for item in (provider_org_ids or []) if item not in (None, '')}
    if not orgs or int(queue.get('provider_org_id') or 0) not in orgs:
        fail('ssc_out_of_scope', '队列不在承接组织范围内', 403)
    return queue


def _source_requester_org(ds, source_type: str, source_id: Any) -> Optional[int]:
    if source_type == 'service_request' and table_exists(ds, 'service_requests'):
        row = fetch_one(ds, 'SELECT requester_org_id FROM service_requests WHERE id = ?',
                        (int(source_id),), 'service_requests')
        return int(row['requester_org_id']) if row and row.get('requester_org_id') else None
    try:
        from meta.services.shared_service_adapter import get_adapter
        adapter = get_adapter(source_type)
        if adapter is not None:
            return adapter.resolve_requester_org_id(ds, source_id)
    except Exception:  # noqa: BLE001
        return None
    return None


def task_visibility(ds, task: Dict[str, Any], *,
                    requester_org_ids: Optional[Iterable[Any]] = None,
                    provider_org_ids: Optional[Iterable[Any]] = None,
                    granted_permissions: Any = None,
                    is_admin: bool = False) -> bool:
    if is_admin:
        return True
    perms = _perm_set(granted_permissions)
    if not any(code in perms for code in TASK_READ_CODES):
        return False
    # provider 侧：队列范围
    queue_id = task.get('queue_id')
    if queue_id is not None and provider_org_ids:
        queue = fetch_one(ds, 'SELECT * FROM assignment_groups WHERE id = ?',
                          (int(queue_id),), 'assignment_groups')
        orgs = {int(item) for item in provider_org_ids if item not in (None, '')}
        if queue and int(queue.get('provider_org_id') or 0) in orgs:
            return True
    # requester 侧：源单请求方组织
    if requester_org_ids:
        orgs = {int(item) for item in requester_org_ids if item not in (None, '')}
        requester_org = _source_requester_org(
            ds, str(task.get('doc_ref_type') or ''), task.get('doc_ref_id'))
        if requester_org is not None and requester_org in orgs:
            return True
    return False


def assert_can_act_on_task(ds, task: Dict[str, Any], *,
                           granted_permissions: Any = None,
                           provider_org_ids: Optional[Iterable[Any]] = None,
                           required_generic: str = 'shared_service_task:claim',
                           domain_permission: Optional[str] = None,
                           domain_permissions: Any = None,
                           is_admin: bool = False) -> bool:
    """动作前校验：通用共享服务权限 + 域动作权限（双权限）+ 队列承接组织范围。"""
    if is_admin:
        return True
    perms = _perm_set(granted_permissions)
    if required_generic not in perms:
        fail('ssc_permission_denied', '缺少通用权限: %s' % required_generic, 403)
    if domain_permission:
        domain_perms = _perm_set(
            domain_permissions if domain_permissions is not None else granted_permissions)
        if domain_permission not in domain_perms:
            fail('ssc_domain_permission_denied',
                 '缺少域动作权限: %s' % domain_permission, 403)
    if provider_org_ids is not None:
        queue_id = task.get('queue_id')
        if queue_id is None:
            fail('ssc_out_of_scope', '任务未绑定队列', 403)
        queue = fetch_one(ds, 'SELECT * FROM assignment_groups WHERE id = ?',
                          (int(queue_id),), 'assignment_groups')
        orgs = {int(item) for item in provider_org_ids if item not in (None, '')}
        if not queue or int(queue.get('provider_org_id') or 0) not in orgs:
            fail('ssc_out_of_scope', '任务队列不在承接组织范围内', 403)
    return True


def assert_domain_action(object_type: str, action_code: str, *,
                         granted_permissions: Any = None,
                         domain_permissions: Any = None,
                         is_admin: bool = False) -> None:
    """域动作校验：manifest 声明的 action_permission 必须在域权限集合中。"""
    if is_admin:
        return
    profile = get_shared_service_profile(object_type)
    action_permission = profile.get('action_permission')
    if not action_permission:
        fail('ssc_profile_missing_permission',
             '对象 %s 未声明 shared_service.action_permission' % object_type, 500)
    domain_perms = _perm_set(
        domain_permissions if domain_permissions is not None else granted_permissions)
    if action_permission not in domain_perms:
        fail('ssc_domain_permission_denied',
             '缺少域动作权限: %s' % action_permission, 403)
    if not str(action_code or '').strip():
        fail('ssc_validation_error', '缺少动作编码')


def project_fields(row: Optional[Dict[str, Any]],
                   white_list: Optional[Iterable[str]]) -> Dict[str, Any]:
    if not row or not white_list:
        return {}
    allowed = [str(field) for field in white_list]
    return {field: row.get(field) for field in allowed if field in row}


def related_source_projection(ds, *, source_type: str, source_id: Any,
                              white_list: Optional[Iterable[str]] = None,
                              granted_permissions: Any = None,
                              is_admin: bool = False,
                              requester_id: Any = None) -> Dict[str, Any]:
    """关联源单投影：先校验源单读权限，无权时隐藏单据；有权限只返回白名单字段。"""
    if not source_type or source_id in (None, ''):
        return {'visible': False, 'hidden_reason': 'no_source'}
    if not is_admin:
        read_code = '%s:read' % source_type
        if read_code not in _perm_set(granted_permissions):
            return {'visible': False, 'hidden_reason': 'no_source_read_permission',
                    'source_type': source_type}
    try:
        from meta.services.shared_service_adapter import get_adapter
        adapter = get_adapter(source_type)
    except Exception:  # noqa: BLE001
        adapter = None
    if adapter is None:
        return {'visible': False, 'hidden_reason': 'adapter_not_found',
                'source_type': source_type}
    fields_whitelist = list(white_list or [])
    if not fields_whitelist:
        profile = get_shared_service_profile(source_type)
        fields_whitelist = list(profile.get('related_snapshot_fields') or [])
    if not fields_whitelist:
        fields_whitelist = list(getattr(adapter, 'DEFAULT_PROJECTION_FIELDS', ()) or ())
    row = adapter.load_source(ds, source_id)
    if not row:
        return {'visible': False, 'hidden_reason': 'not_found',
                'source_type': source_type}
    if requester_id not in (None, '') and hasattr(adapter, 'can_requester_view_source'):
        try:
            if not adapter.can_requester_view_source(ds, row, requester_id):
                return {'visible': False, 'hidden_reason': 'source_scope_denied',
                        'source_type': source_type}
        except Exception:  # noqa: BLE001
            pass
    return {
        'visible': True,
        'source_type': source_type,
        'source_id': source_id,
        'fields': project_fields(row, fields_whitelist),
    }


__all__ = [
    'TASK_READ_CODES', 'assert_can_act_on_task', 'assert_can_manage_queue',
    'assert_catalog_manage', 'assert_domain_action', 'project_fields',
    'provider_queue_ids', 'related_source_projection', 'require_permission',
    'task_visibility',
]
