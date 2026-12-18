# -*- coding: utf-8 -*-
"""平台数据范围解析器（PF-12）。

口径：
  · actor → employee → manager chain / org subtree 只有本模块一套推导；
  · 业务服务/API 只调用本模块，不各自写经理链或组织子树 SQL；
  · 现有 org_data_permissions / employee_data_scope / permission_set_dimension_scope
    保持原样，本模块在其之上提供统一只读解析入口，不新建权限表。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set

from meta.core.domain_repo import fetch_all, fetch_one, table_exists


def _actor_employee_id_from_dict(actor: Dict[str, Any]) -> Optional[int]:
    for key in ('employee_id', 'employeeId'):
        value = actor.get(key)
        if value not in (None, ''):
            try:
                return int(value)
            except (TypeError, ValueError):
                pass
    return None


def resolve_actor_employee_id(ds, actor: Any = None) -> Optional[int]:
    """解析当前操作人绑定的员工 ID（不抛错，无绑定返回 None）。"""
    if actor in (None, ''):
        return None
    if isinstance(actor, dict):
        direct = _actor_employee_id_from_dict(actor)
        if direct is not None:
            return direct
        user_id = actor.get('user_id', actor.get('userId'))
    else:
        try:
            direct = int(actor)
        except (TypeError, ValueError):
            direct = None
        if direct is not None:
            return direct
        user_id = actor
    if user_id in (None, ''):
        return None
    try:
        rows = fetch_all(
            ds, 'SELECT id FROM employees WHERE user_id = ? ORDER BY id LIMIT 1',
            (int(user_id),))
    except Exception:  # noqa: BLE001 - 测试环境缺表时返回 None
        return None
    return int(rows[0]['id']) if rows else None


def get_employee(ds, employee_id: Any) -> Optional[Dict[str, Any]]:
    if employee_id in (None, '') or not table_exists(ds, 'employees'):
        return None
    try:
        return fetch_one(ds, 'SELECT * FROM employees WHERE id = ?',
                         (int(employee_id),))
    except Exception:  # noqa: BLE001
        return None


def manager_chain(ds, employee_id: Any, *, include_self: bool = False,
                  max_depth: int = 32) -> List[int]:
    """沿 manager_employee_id 向上解析经理链（防环）。"""
    if employee_id in (None, ''):
        return []
    chain: List[int] = []
    seen: Set[int] = set()
    current = int(employee_id)
    if include_self:
        chain.append(current)
    seen.add(current)
    depth = 0
    while depth < max_depth:
        emp = get_employee(ds, current)
        if not emp:
            break
        manager = emp.get('manager_employee_id')
        if manager in (None, ''):
            break
        try:
            manager_id = int(manager)
        except (TypeError, ValueError):
            break
        if manager_id in seen:
            break
        chain.append(manager_id)
        seen.add(manager_id)
        current = manager_id
        depth += 1
    return chain


def direct_report_ids(ds, manager_employee_id: Any) -> List[int]:
    if manager_employee_id in (None, '') or not table_exists(ds, 'employees'):
        return []
    rows = fetch_all(
        ds, 'SELECT id FROM employees WHERE manager_employee_id = ? ORDER BY id',
        (int(manager_employee_id),))
    return [int(row['id']) for row in rows]


def org_subtree_ids(ds, org_id: Any, *, max_depth: int = 32) -> List[int]:
    """返回组织及其下级组织 ID 列表（orgs 无 parent_id 列时仅返回自身）。"""
    if org_id in (None, ''):
        return []
    root = int(org_id)
    if not table_exists(ds, 'orgs'):
        return [root]
    try:
        rows = fetch_all(ds, 'SELECT * FROM orgs', ())
    except Exception:  # noqa: BLE001
        return [root]
    parent_field = None
    for row in rows:
        for key in ('parent_id', 'parent_org_id', 'parent_org_unit_id'):
            if key in row:
                parent_field = key
                break
        if parent_field:
            break
    if not parent_field:
        return [root]
    children: Dict[int, List[int]] = {}
    for row in rows:
        if row.get(parent_field) in (None, ''):
            continue
        try:
            children.setdefault(int(row[parent_field]), []).append(int(row['id']))
        except (TypeError, ValueError):
            continue
    result: List[int] = []
    seen: Set[int] = set()
    queue = [(root, 0)]
    while queue:
        current, depth = queue.pop(0)
        if current in seen or depth > max_depth:
            continue
        seen.add(current)
        result.append(current)
        for child in children.get(current, []):
            queue.append((child, depth + 1))
    return result


def visible_employee_ids(ds, actor: Any = None, *, permission: Optional[str] = None,
                         object_type: Optional[str] = None,
                         manager_employee_id: Any = None,
                         org_id: Any = None,
                         include_self: bool = True,
                         expand_org_subtree: bool = False) -> Optional[Set[int]]:
    """解析可见员工集合。

    返回 None 表示不限制（调用方视为全量可见）；否则返回员工 ID 集合。
    优先级：显式 manager_employee_id > actor 绑定员工；org_id 可叠加组织过滤。
    """
    manager = manager_employee_id
    if manager in (None, ''):
        manager = resolve_actor_employee_id(ds, actor)
    visible: Optional[Set[int]] = None
    if manager not in (None, ''):
        manager_int = int(manager)
        visible = {manager_int} if include_self else set()
        visible.update(direct_report_ids(ds, manager_int))
    if org_id not in (None, '') and expand_org_subtree:
        org_ids = set(org_subtree_ids(ds, org_id))
        if table_exists(ds, 'employees'):
            rows = fetch_all(ds, 'SELECT id, org_id FROM employees', ())
            org_visible = {
                int(row['id']) for row in rows
                if row.get('org_id') not in (None, '')
                and int(row['org_id']) in org_ids}
        else:
            org_visible = set()
        visible = org_visible if visible is None else visible & org_visible
    return visible


def visible_org_ids(ds, actor: Any = None, *, permission: Optional[str] = None,
                    object_type: Optional[str] = None,
                    expand_subtree: bool = True) -> Optional[Set[int]]:
    """按 employee 所属组织推导可见组织集合（None=不限制）。"""
    employee_id = resolve_actor_employee_id(ds, actor)
    if employee_id in (None, ''):
        return None
    emp = get_employee(ds, employee_id)
    if not emp or emp.get('org_id') in (None, ''):
        return None
    if expand_subtree:
        return set(org_subtree_ids(ds, emp['org_id']))
    return {int(emp['org_id'])}


__all__ = [
    'direct_report_ids', 'get_employee', 'manager_chain', 'org_subtree_ids',
    'resolve_actor_employee_id', 'visible_employee_ids', 'visible_org_ids',
]
