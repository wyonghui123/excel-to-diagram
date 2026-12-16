# -*- coding: utf-8 -*-
"""PII 访问审计查询（子规格 D-PII-07 / §7.4）。

仅服务 ``GET /api/v2/security/access-audit``：

  · 返回列走白名单，杜绝明文/密文进入响应；
  · 强制租户过滤，时间区间由 API 层校验后传入；
  · 查询动作本身追加一条 ``action='query'`` 审计（fail-closed：
    写审计失败则整个查询失败，避免“无审计的访问”）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from meta.core.pii_access_audit import (
    AUDIT_TABLE,
    QUERY_ACTION,
    write_audit,
)
from meta.core.sql_paging import page_query
from meta.core.tenant_sql_guard import tenant_condition

#: 允许返回给前端的元数据列（白名单）
AUDIT_COLUMNS = (
    'id', 'tenant_id', 'user_id', 'user_name', 'action', 'object_type',
    'object_id', 'field_name', 'purpose_code', 'reason', 'result',
    'deny_reason', 'ip_address', 'user_agent', 'trace_id', 'request_id',
    'approval_instance_id', 'created_at',
)

#: 查询参数名 → 审计表列名
FILTER_COLUMNS: Dict[str, str] = {
    'user_id': 'user_id',
    'object_type': 'object_type',
    'object_id': 'object_id',
    'field': 'field_name',
    'result': 'result',
    'purpose_code': 'purpose_code',
}

MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 20

#: 审计表上的查询对象标识（查询动作自身的 object_type）
QUERY_OBJECT_TYPE = 'access_audit'


def _build_where(tenant_clause: str, tenant_params: List[Any],
                 from_ts: str, to_ts: str,
                 filters: Dict[str, Any]) -> Tuple[str, List[Any]]:
    clauses = [tenant_clause, 'created_at >= ?', 'created_at <= ?']
    params: List[Any] = list(tenant_params) + [from_ts, to_ts]
    for key, column in FILTER_COLUMNS.items():
        value = filters.get(key)
        if value is None or value == '':
            continue
        clauses.append('%s = ?' % column)
        params.append(value)
    return ' AND '.join(clauses), params


def query_audit(ds, *, tenant_id: int, from_ts: str, to_ts: str,
                filters: Optional[Dict[str, Any]] = None,
                page: int = 1, size: int = DEFAULT_PAGE_SIZE
                ) -> Dict[str, Any]:
    """分页查询审计元数据；默认按 ``created_at DESC, id DESC``。"""
    tenant_clause, tenant_params = tenant_condition(
        AUDIT_TABLE, ds, tenant_id=tenant_id)
    if not tenant_clause:
        tenant_clause, tenant_params = 'tenant_id = ?', [int(tenant_id)]
    where, params = _build_where(
        tenant_clause, tenant_params, from_ts, to_ts, filters or {})
    count_sql = 'SELECT COUNT(*) FROM %s WHERE %s' % (AUDIT_TABLE, where)
    sql = ('SELECT %s FROM %s WHERE %s '
           'ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?'
           % (', '.join(AUDIT_COLUMNS), AUDIT_TABLE, where))
    total, rows = page_query(ds, count_sql, sql, params,
                             limit=size, offset=(page - 1) * size)
    return {
        'items': [dict(row) for row in rows],
        'total': total,
        'page': page,
        'page_size': size,
    }


def _filter_summary(filters: Dict[str, Any]) -> str:
    parts = []
    for key in FILTER_COLUMNS:
        value = filters.get(key)
        if value is None or value == '':
            continue
        parts.append('%s=%s' % (key, value))
    return ','.join(parts)


def record_query(ds, *, tenant_id: int, user_id: Any, user_name: str,
                 from_ts: str, to_ts: str,
                 filters: Optional[Dict[str, Any]] = None,
                 request_meta: Optional[Dict[str, str]] = None) -> Any:
    """为本次查询追加 ``action='query'`` 审计（含查询时段与过滤条件）。"""
    reason = 'from=%s;to=%s' % (from_ts, to_ts)
    summary = _filter_summary(filters or {})
    if summary:
        reason = '%s;%s' % (reason, summary)
    try:
        return write_audit(
            ds, tenant_id=tenant_id, user_id=user_id, user_name=user_name,
            action=QUERY_ACTION, object_type=QUERY_OBJECT_TYPE, object_id=None,
            field_name='', purpose_code='', reason=reason, result='success',
            **(request_meta or {}))
    except Exception:
        # 审计失败必须让业务失败（§7.2 fail-closed）
        raise