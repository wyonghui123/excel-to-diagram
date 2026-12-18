# -*- coding: utf-8 -*-
"""[OD-P2 2026-12-18] 多用途组织层级只读查询/切换开关共享 helper。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.4 / §2.5

分层:
  · meta/core 层（不 import meta/services，保持 layering 契约）；
  · OrgHierarchyService 与 meta/core/org_scope.py 共用同一闭包查询实现，
    禁止新增第二套递归 CTE。
"""
from __future__ import annotations

import os
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from meta.core.domain_error import DomainError
from meta.core.tenant_sql_guard import tenant_condition

SECURITY_PURPOSE = 'security'


def source_mode(purpose: str) -> str:
    """返回 purpose 的层级真源模式: 'legacy' | 'new'。

    开关顺序: ORG_HIERARCHY_SOURCE_<PURPOSE> → ORG_HIERARCHY_SOURCE → 默认 legacy。
    """
    key = 'ORG_HIERARCHY_SOURCE_{0}'.format(str(purpose or '').upper())
    value = os.environ.get(key) or os.environ.get('ORG_HIERARCHY_SOURCE') or 'legacy'
    return str(value).strip().lower()


def is_new_source(purpose: str) -> bool:
    return source_mode(purpose) == 'new'


def write_mode() -> str:
    return str(os.environ.get('ORG_HIERARCHY_WRITE_MODE', 'readonly')).strip().lower()


def is_writable() -> bool:
    return write_mode() == 'new'


def _rows_to_dicts(cursor) -> List[Dict[str, Any]]:
    columns = [d[0] for d in cursor.description] if cursor.description else []
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def table_exists(ds, table: str) -> bool:
    try:
        row = ds.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if row:
            return True
    except Exception:  # noqa: BLE001 - 非 SQLite 适配器回退
        pass
    try:
        return bool(ds.table_exists(table))
    except Exception:  # noqa: BLE001
        return False


def get_default_hierarchy(ds, purpose: str) -> Dict[str, Any]:
    if not table_exists(ds, 'org_hierarchy_defs'):
        raise DomainError(
            'ORG_HIERARCHY_NOT_PUBLISHED',
            '组织层级定义表尚未迁移（purpose=%s）' % purpose, 422)
    tc, tp = tenant_condition('org_hierarchy_defs', ds)
    sql = ("SELECT * FROM org_hierarchy_defs WHERE purpose = ? "
           "AND status = 'active' AND is_default = 1")
    params: List[Any] = [purpose]
    if tc:
        sql += ' AND ' + tc
        params.extend(tp)
    rows = _rows_to_dicts(ds.execute(sql, params))
    if not rows:
        raise DomainError('NOT_FOUND', 'purpose=%s 缺少默认组织层级定义' % purpose, 404)
    if len(rows) > 1:
        raise DomainError(
            'ORG_HIERARCHY_DEFAULT_CONFLICT',
            'purpose=%s 存在多个 active 默认层级定义' % purpose, 422)
    return rows[0]


def as_of_date(as_of: Optional[str] = None) -> str:
    if as_of is None:
        return date.today().isoformat()
    if isinstance(as_of, date):
        return as_of.isoformat()
    text = str(as_of).strip()
    if len(text) >= 10:
        text = text[:10]
    try:
        date.fromisoformat(text)
    except ValueError:
        raise DomainError(
            'ORG_HIERARCHY_VERSION_INVALID', '非法 as_of 日期: %r' % (as_of,), 422)
    return text


def find_published_version(ds, hierarchy_id: int,
                           as_of: Optional[str] = None) -> Dict[str, Any]:
    point = as_of_date(as_of)
    tc, tp = tenant_condition('org_hierarchy_versions', ds)
    sql = ("SELECT * FROM org_hierarchy_versions WHERE hierarchy_id = ? "
           "AND status = 'published' AND effective_from <= ? "
           "AND (effective_to IS NULL OR effective_to > ?)")
    params: List[Any] = [hierarchy_id, point, point]
    if tc:
        sql += ' AND ' + tc
        params.extend(tp)
    sql += ' ORDER BY effective_from DESC'
    rows = _rows_to_dicts(ds.execute(sql, params))
    if not rows:
        raise DomainError(
            'ORG_HIERARCHY_NOT_PUBLISHED',
            'hierarchy#%s 在 %s 无已发布版本' % (hierarchy_id, point), 422)
    if len(rows) > 1:
        raise DomainError(
            'ORG_HIERARCHY_VERSION_INVALID',
            'hierarchy#%s 在 %s 命中多个已发布版本（区间重叠）' % (
                hierarchy_id, point), 422)
    return rows[0]


def closure_descendants(ds, version_id: int, scope_entity: str, org_id: int,
                        include_self: bool = True) -> List[int]:
    if not table_exists(ds, 'org_hierarchy_closures'):
        return []
    tc, tp = tenant_condition('org_hierarchy_closures', ds)
    sql = ("SELECT descendant_id, depth FROM org_hierarchy_closures "
           "WHERE version_id = ? AND ancestor_entity = ? AND ancestor_id = ? "
           "AND descendant_entity = ?")
    params: List[Any] = [version_id, scope_entity, org_id, scope_entity]
    if not include_self:
        sql += ' AND depth > 0'
    if tc:
        sql += ' AND ' + tc
        params.extend(tp)
    sql += ' ORDER BY depth ASC, descendant_id ASC'
    return [row[0] for row in ds.execute(sql, params).fetchall()]


def closure_ancestors(ds, version_id: int, scope_entity: str, org_id: int,
                      include_self: bool = True) -> List[int]:
    if not table_exists(ds, 'org_hierarchy_closures'):
        return []
    tc, tp = tenant_condition('org_hierarchy_closures', ds)
    sql = ("SELECT ancestor_id, depth FROM org_hierarchy_closures "
           "WHERE version_id = ? AND descendant_entity = ? AND descendant_id = ? "
           "AND ancestor_entity = ?")
    params: List[Any] = [version_id, scope_entity, org_id, scope_entity]
    if not include_self:
        sql += ' AND depth > 0'
    if tc:
        sql += ' AND ' + tc
        params.extend(tp)
    sql += ' ORDER BY depth DESC, ancestor_id ASC'
    return [row[0] for row in ds.execute(sql, params).fetchall()]


def security_descendants(ds, org_id: int, as_of: Optional[str] = None,
                         include_self: bool = True) -> List[int]:
    """security 默认层级子树（供 org_scope.py / OrgScopeService 委托）。"""
    definition = get_default_hierarchy(ds, SECURITY_PURPOSE)
    version = find_published_version(ds, definition['id'], as_of)
    return closure_descendants(
        ds, version['id'], definition['scope_entity'], org_id, include_self)


def security_ancestors(ds, org_id: int, as_of: Optional[str] = None,
                       include_self: bool = True) -> List[int]:
    definition = get_default_hierarchy(ds, SECURITY_PURPOSE)
    version = find_published_version(ds, definition['id'], as_of)
    return closure_ancestors(
        ds, version['id'], definition['scope_entity'], org_id, include_self)
