# -*- coding: utf-8 -*-
"""[PLAT 2026-12-05] 组织作用域查询（从 OrgService 下沉到技术平台层）。

权限 / 菜单 / 认证（L0）需要"用户有效组织集合"与"组织子树用户"，
在此统一实现，避免 L0 反向依赖 L1 的 OrgService。

OrgService 的同名方法保留为薄委托，查询口径与返回结构不变。
"""
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import tenant_condition

_ORG_TABLE = 'orgs'
_MEMBER_TABLE = 'org_members'


def _rows_to_dicts(cursor) -> List[Dict[str, Any]]:
    columns = [desc[0] for desc in cursor.description] if cursor.description else []
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _fetch_org(ds: Any, org_id: int) -> Optional[Dict[str, Any]]:
    _tc, _tp = tenant_condition(_ORG_TABLE, ds)
    cursor = ds.execute(
        f"SELECT * FROM orgs WHERE id = ?{(' AND ' + _tc) if _tc else ''}",
        [org_id, *_tp],
    )
    rows = _rows_to_dicts(cursor)
    return rows[0] if rows else None


def ancestor_org_ids(ds: Any, org_id: int) -> List[int]:
    """获取所有祖先组织 ID（含环路保护）。"""
    ancestors: List[int] = []
    visited = set()
    current_id = org_id
    while current_id is not None:
        if current_id in visited:
            break
        visited.add(current_id)
        group = _fetch_org(ds, current_id)
        if not group:
            break
        parent_id = group.get('parent_id')
        if parent_id is None:
            break
        ancestors.append(parent_id)
        current_id = parent_id
    return ancestors


def child_org_ids(ds: Any, org_id: int) -> List[int]:
    _tc, _tp = tenant_condition(_ORG_TABLE, ds)
    cursor = ds.execute(
        f"SELECT * FROM orgs WHERE parent_id = ?{(' AND ' + _tc) if _tc else ''} ORDER BY name",
        [org_id, *_tp],
    )
    return [row['id'] for row in _rows_to_dicts(cursor)]


def descendant_org_ids(ds: Any, org_id: int) -> List[int]:
    """获取所有子孙组织 ID（递归）。"""
    descendants: List[int] = []
    for child_id in child_org_ids(ds, org_id):
        descendants.append(child_id)
        descendants.extend(descendant_org_ids(ds, child_id))
    return descendants


def effective_org_ids(ds: Any, user_id: int) -> List[int]:
    """用户有效组织 ID = 任职 org ∪ 各 org 祖先链（含自身）。"""
    _tc, _tp = tenant_condition(_MEMBER_TABLE, ds)
    cursor = ds.execute(
        f"SELECT DISTINCT org_id FROM org_members WHERE user_id = ?{(' AND ' + _tc) if _tc else ''}",
        [user_id, *_tp],
    )
    direct_ids = [row[0] for row in cursor.fetchall()]
    effective = set(direct_ids)
    for org_id in direct_ids:
        effective.update(ancestor_org_ids(ds, org_id))
    return sorted(effective)


def subtree_user_ids(ds: Any, org_id: int) -> List[int]:
    """组织自身 + 全部子孙组织的成员用户 ID。"""
    org_ids = [org_id] + descendant_org_ids(ds, org_id)
    if not org_ids:
        return []
    placeholders = ','.join('?' * len(org_ids))
    _tc, _tp = tenant_condition(_MEMBER_TABLE, ds)
    cursor = ds.execute(
        f"SELECT DISTINCT user_id FROM org_members WHERE org_id IN ({placeholders})"
        f"{(' AND ' + _tc) if _tc else ''}",
        [*org_ids, *_tp],
    )
    return [row[0] for row in cursor.fetchall()]