# -*- coding: utf-8 -*-
"""全渠道（D12 / domain=omnichannel）服务层共享工具。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §11.3
口径:
  · 全渠道域错误统一为 ``OmniError(code, message, details, http_status)``；
  · raw SQL 读语句经 :func:`scoped_rows` 注入租户谓词；写语句显式带 ``tenant_id``；
  · 事务由 :func:`transaction_scope` 打开（支持嵌套透传）；
  · 本模块不写任何业务事实表（仅提供审计辅助 :func:`write_audit`）。
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Sequence

from meta.core.coercion import now_str
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import apply_tenant_scope

__all__ = (
    'OmniError', 'now', 'today', 'tenant_id', 'rows', 'scoped_rows',
    'transaction_scope', 'loads_json', 'dumps_json', 'add_minutes',
    'as_int', 'as_float', 'as_bool', 'parse_date',
    'table_has_column', 'tenant_clause', 'write_audit',
)


class OmniError(ValueError):
    """全渠道域业务错误；``code`` 为对外稳定错误码。"""

    def __init__(self, code: str, message: str,
                 details: Dict[str, Any] = None, http_status: int = 400):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message
        self.details = details or {}
        self.http_status = http_status

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message,
                'details': self.details, 'success': False}


def now() -> str:
    return now_str()


def today() -> str:
    return date.today().isoformat()


def tenant_id() -> int:
    return current_tenant_id()


def _coerce_int(value: Any, default: int = 0) -> int:
    if value is None or value == '':
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def as_int(value: Any, default: int = 0) -> int:
    return _coerce_int(value, default)


def as_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == '':
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'y', 'on'):
        return True
    if text in ('0', 'false', 'no', 'n', 'off', ''):
        return False
    return default


def parse_date(value: Any) -> str:
    if value in (None, ''):
        return ''
    if isinstance(value, (datetime, date)):
        return value.isoformat()[:10]
    return str(value).strip().replace('T', ' ')[:10]


def add_minutes(base: datetime = None, minutes: int = 0) -> str:
    stamp = base or datetime.now()
    return (stamp + timedelta(minutes=minutes)).strftime('%Y-%m-%d %H:%M:%S')


def loads_json(value: Any, default: Any = None) -> Any:
    if value is None or value == '':
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def rows(data_source: Any, sql: str, params: Sequence[Any] = None) -> List[Dict[str, Any]]:
    query = getattr(data_source, 'query', None)
    if callable(query):
        return [dict(row) for row in query(sql, list(params or []))]
    cursor = data_source.execute(sql, list(params or []))
    columns = [item[0] for item in (cursor.description or [])]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def scoped_rows(data_source: Any, sql: str, params: Sequence[Any],
                table: str) -> List[Dict[str, Any]]:
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, list(params or []), table, data_source=data_source)
    return rows(data_source, scoped_sql, scoped_params)


def table_has_column(data_source: Any, table: str, column: str) -> bool:
    try:
        info = rows(data_source, 'PRAGMA table_info("%s")' % table)
    except Exception:  # noqa: BLE001
        return False
    return any(str(row.get('name')) == column for row in info)


def tenant_clause(data_source: Any, table: str, column: str = 'tenant_id',
                  alias: str = '') -> tuple:
    """返回 (sql 片段, 参数) —— 表有 tenant_id 时追加谓词，兼容精简夹具。"""
    if not table_has_column(data_source, table, column):
        return '', []
    prefix = alias + '.' if alias else ''
    return ' AND {0}{1} = ?'.format(prefix, column), [tenant_id()]


def write_audit(data_source: Any, object_type: str, object_id: int,
                action: str, old: Any = None, new: Any = None,
                actor: Any = None, extra: Any = None) -> None:
    """审计辅助：audit_logs 不可用或写入失败时静默降级，不阻断业务。"""
    if not table_has_column(data_source, 'audit_logs', 'action'):
        return
    try:
        data_source.execute(
            'INSERT INTO audit_logs (created_by, updated_by, log_category, '
            'log_level, object_type, object_id, action, field_name, old_value, '
            'new_value, extra_data, created_at) '
            "VALUES (?, ?, 'business', 'INFO', ?, ?, ?, '*', ?, ?, ?, ?)",
            [str(actor or 'system'), str(actor or 'system'), object_type,
             as_int(object_id), action,
             dumps_json(old) if old is not None else None,
             dumps_json(new) if new is not None else None,
             dumps_json(extra) if extra is not None else None, now()])
    except Exception:  # noqa: BLE001 - 审计失败不阻断业务
        pass


@contextmanager
def transaction_scope(data_source: Any):
    txn = getattr(data_source, 'transaction', None)
    if callable(txn):
        with txn():
            yield
        return
    data_source.execute('BEGIN IMMEDIATE')
    try:
        yield
        data_source.commit()
    except Exception:
        data_source.rollback()
        raise
