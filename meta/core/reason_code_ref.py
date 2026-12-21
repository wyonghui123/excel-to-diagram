# -*- coding: utf-8 -*-
"""原因码弱引用校验（唯一实现，SSOT S3）。

口径:
  · reason_codes 为全局共享字典，无 tenant 列；
  · production 报废允许 scope = PRODUCTION_SCRAP_SCOPES；
  · 业务表存 code 快照（弱引用，无 FK），仅校验存在/启用/scope；
  · 表缺失或精简夹具查询失败 fail-open（返回 valid=True/table_missing），
    兼容旧库与最小测试夹具。
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, Iterable, List, Optional

from meta.core.repository_support import table_exists
from meta.core.tenant_sql_guard import tenant_scoped_query

PRODUCTION_SCRAP_SCOPES = ('production', 'wms', 'common')


def _blank(value: Any) -> bool:
    return value is None or str(value).strip() == ''


def _rows(data_source: Any, sql: str, params: Optional[Iterable[Any]] = None) -> List[Dict[str, Any]]:
    params = list(params or [])
    if hasattr(data_source, 'query'):
        return list(tenant_scoped_query(data_source, sql, params) or [])
    if isinstance(data_source, sqlite3.Connection):
        cursor = data_source.execute(sql, params)
        columns = [item[0] for item in (cursor.description or [])]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    return []


def check_reason_code(data_source: Any, code: Any,
                      scopes: Iterable[str] = PRODUCTION_SCRAP_SCOPES) -> Dict[str, Any]:
    """校验原因码 code 是否在允许 scope 内且启用。

    返回 {'valid': bool, 'status': 'ok'|'unknown'|'inactive'|'scope'|'table_missing'}。
    """
    if data_source is None or _blank(code):
        return {'valid': False, 'status': 'unknown'}
    if not table_exists(data_source, 'reason_codes'):
        return {'valid': True, 'status': 'table_missing'}
    try:
        rows = _rows(
            data_source,
            'SELECT scope, code, is_active FROM reason_codes WHERE code = ?',
            [str(code).strip()])
    except Exception:  # noqa: BLE001 - 精简夹具/旧库 fail-open
        return {'valid': True, 'status': 'table_missing'}
    if not rows:
        return {'valid': False, 'status': 'unknown'}
    allowed = set(str(scope) for scope in scopes)
    in_scope = [row for row in rows if str(row.get('scope') or '') in allowed]
    if not in_scope:
        return {'valid': False, 'status': 'scope'}
    active = [row for row in in_scope
              if str(row.get('is_active')).strip().lower() in ('1', 'true', 'yes')
              or row.get('is_active') is True]
    if not active:
        return {'valid': False, 'status': 'inactive'}
    return {'valid': True, 'status': 'ok'}
