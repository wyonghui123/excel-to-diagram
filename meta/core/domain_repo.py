# -*- coding: utf-8 -*-
"""领域服务公共数据访问辅助（平台层）。

职责：租户谓词、行读写、审计、outbox、控制参数读取、金额舍入、JSON 工具。
业务域不得各自复制一套同语义的封装；本模块不提交事务，事务边界由调用方控制。
"""
from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_iso
from meta.core.event_outbox import emit_platform_event
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import apply_tenant_scope


def table_exists(ds, table: str) -> bool:
    try:
        checker = getattr(ds, 'table_exists', None)
        if callable(checker):
            return bool(checker(table))
    except Exception:  # noqa: BLE001
        pass
    try:
        row = ds.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        return bool(row)
    except Exception:  # noqa: BLE001
        return False


def has_column(ds, table: str, column: str) -> bool:
    if not table_exists(ds, table):
        return False
    try:
        getter = getattr(ds, 'get_table_columns', None)
        if callable(getter):
            cols = getter(table) or []
            names = [c.get('name') if isinstance(c, dict) else c for c in cols]
            if names:
                return column in names
    except Exception:  # noqa: BLE001
        pass
    try:
        rows = ds.execute('PRAGMA table_info(%s)' % table).fetchall()
        return any(row[1] == column for row in rows)
    except Exception:  # noqa: BLE001
        return False


def scoped(ds, sql: str, params: Any, table: str):
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, list(params or []), table, data_source=ds)
    return scoped_sql, tuple(scoped_params)


def fetch_all(ds, sql: str, params: Any = (), table: str = '') -> List[Dict[str, Any]]:
    if table:
        sql, params = scoped(ds, sql, params, table)
    cursor = ds.execute(sql, tuple(params or ()))
    columns = [item[0] for item in (cursor.description or [])]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def fetch_one(ds, sql: str, params: Any = (), table: str = '') -> Optional[Dict[str, Any]]:
    rows = fetch_all(ds, sql, params, table)
    return rows[0] if rows else None


def insert_row(ds, table: str, data: Dict[str, Any]) -> int:
    values = dict(data)
    values.setdefault('tenant_id', current_tenant_id())
    if 'created_at' not in values and has_column(ds, table, 'created_at'):
        values['created_at'] = now_iso()
    if 'updated_at' not in values and has_column(ds, table, 'updated_at'):
        values['updated_at'] = now_iso()
    columns = ', '.join(values.keys())
    placeholders = ', '.join('?' for _ in values)
    sql, params = scoped(
        ds, 'INSERT INTO %s (%s) VALUES (%s)' % (table, columns, placeholders),
        list(values.values()), table)
    cursor = ds.execute(sql, params)
    return int(cursor.lastrowid)


def update_row(ds, table: str, row_id: int, data: Dict[str, Any],
               expected_version: Optional[int] = None,
               version_field: str = 'version') -> int:
    values = dict(data)
    if 'updated_at' not in values and has_column(ds, table, 'updated_at'):
        values['updated_at'] = now_iso()
    if not values:
        return 0
    assignments = ', '.join('%s = ?' % key for key in values)
    params: List[Any] = list(values.values()) + [int(row_id)]
    sql = 'UPDATE %s SET %s WHERE id = ?' % (table, assignments)
    if expected_version is not None and has_column(ds, table, version_field):
        sql += ' AND %s = ?' % version_field
        params.append(int(expected_version))
    sql, params = scoped(ds, sql, params, table)
    cursor = ds.execute(sql, params)
    return int(cursor.rowcount or 0)


def actor_label(actor: Any) -> Optional[str]:
    if actor in (None, ''):
        return None
    if isinstance(actor, dict):
        for key in ('name', 'username', 'user_id', 'employee_id', 'id'):
            value = actor.get(key)
            if value not in (None, ''):
                return str(value)
        return None
    return str(actor)


def actor_id(actor: Any) -> Optional[int]:
    if actor in (None, ''):
        return None
    if isinstance(actor, dict):
        for key in ('user_id', 'employee_id', 'party_id', 'id'):
            value = actor.get(key)
            if value not in (None, ''):
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return None
        return None
    try:
        return int(actor)
    except (TypeError, ValueError):
        return None


def audit(ds, object_type: str, object_id: Any, action: str, *,
          before: Any = None, after: Any = None, actor: Any = None,
          reason: Optional[str] = None) -> None:
    """写业务审计（失败不阻断业务）。

    NOTE: 保持现有 audit_logs 列语义（old_value/new_value/reason_code/extra_data），
    历史测试直接断言 new_value；后续由 PF-05 统一迁移到 AuditService 契约。
    """
    if not table_exists(ds, 'audit_logs'):
        return
    try:
        ds.execute(
            'INSERT INTO audit_logs (log_category, log_level, object_type, '
            'object_id, action, old_value, new_value, user_id, created_at, '
            'reason_code, extra_data, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ('business', 'INFO', object_type, int(object_id or 0), action,
             json.dumps(before, ensure_ascii=False, default=str)
             if before is not None else None,
             json.dumps(after, ensure_ascii=False, default=str)
             if after is not None else None,
             actor_id(actor), now_iso(), reason,
             json.dumps({'reason': reason}, ensure_ascii=False)
             if reason else None, current_tenant_id()))
    except Exception:  # noqa: BLE001 - 审计失败不阻断业务
        pass


def emit_event(ds, event_name: str, entity: str, entity_id: Any,
               payload: Dict[str, Any], dedupe_suffix: Any = None) -> None:
    try:
        emit_platform_event(ds, event_name, entity, entity_id,
                            payload=payload, dedupe_suffix=dedupe_suffix)
    except Exception:  # noqa: BLE001 - outbox 缺失不阻断业务
        pass


def get_param(ds, code: str, default: Any = None) -> Any:
    """读取控制参数：默认经 ControlParameterResolver，表缺失/未定义回落 default。"""
    if not table_exists(ds, 'control_parameter_defs'):
        return default
    if table_exists(ds, 'control_parameter_values'):
        try:
            from meta.core.control_parameter_service import ControlParameterResolver
            value = ControlParameterResolver(ds).resolve(code, {})
            if value is not None and value != '':
                return value
        except Exception:  # noqa: BLE001 - 环境不完整时回落直接读取
            pass
    try:
        row = fetch_one(
            ds,
            'SELECT default_value, value_type FROM control_parameter_defs '
            'WHERE code = ? ORDER BY id LIMIT 1', (code,))
    except Exception:  # noqa: BLE001
        return default
    if not row or row.get('default_value') in (None, ''):
        return default
    value = row.get('default_value')
    value_type = (row.get('value_type') or '').lower()
    if value_type in ('int', 'integer'):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    if value_type in ('number', 'decimal', 'float'):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
    if value_type == 'bool':
        return str(value).strip().lower() in ('1', 'true', 'yes', 'on')
    return value


def round_money(value: Any, places: int = 2) -> float:
    """ROUND_HALF_UP 舍入（避免 float banker's rounding）。"""
    try:
        dec = Decimal(str(value if value is not None else 0))
    except Exception:
        dec = Decimal('0')
    quant = Decimal('1').scaleb(-int(places or 2))
    return float(dec.quantize(quant, rounding=ROUND_HALF_UP))


def today_iso() -> str:
    return now_iso()[:10]


def parse_json(value: Any, default: Any = None) -> Any:
    if value in (None, ''):
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:  # noqa: BLE001
        return default


def dumps_json(value: Any) -> Optional[str]:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


__all__ = [
    'actor_id', 'actor_label', 'audit', 'dumps_json', 'emit_event',
    'fetch_all', 'fetch_one', 'get_param', 'has_column', 'insert_row',
    'now_iso', 'parse_json', 'round_money', 'scoped', 'table_exists',
    'today_iso', 'update_row',
]
