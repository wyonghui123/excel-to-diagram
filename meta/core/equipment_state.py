# -*- coding: utf-8 -*-
"""设备校准/寿命状态纯逻辑与租户作用域查询（跨服务唯一实现）。

依据：docs/specs/spec-mes-masterdata-followup-2026-12-18.md PE-M2 / §2.6。
放在 core 供 L0-L3 共享（resource_matching_service L1 不得 import L3 服务）。
"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any, Dict, Iterable, List, Optional

from meta.core.date_windows import normalize_date
from meta.core.repository_support import table_exists
from meta.core.tenant_sql_guard import (
    apply_tenant_scope,
    tenant_scoped_query,
)

CALIBRATION_DUE_SOON_DAYS = 30
CALIBRATION_STATUSES = ('not_required', 'valid', 'due_soon', 'overdue')


class EquipmentStateError(ValueError):
    """设备状态计算错误（可由服务层错误类型继承）。"""

    def __init__(self, message: str, code: str = 'EQUIPMENT_MASTERDATA_ERROR'):
        super().__init__(message)
        self.code = code


def _blank(value: Any) -> bool:
    return value is None or str(value).strip() == ''


def _as_date(value: Any, label: str = 'as_of') -> date:
    normalized = normalize_date(value)
    if not normalized:
        raise EquipmentStateError(
            '%s 不能为空' % label, 'EQUIPMENT_DATE_INVALID')
    try:
        return date.fromisoformat(normalized[:10])
    except ValueError:
        raise EquipmentStateError(
            '%s 日期格式非法: %r' % (label, value), 'EQUIPMENT_DATE_INVALID')


def scoped_rows(data_source: Any, sql: str, params: Optional[Iterable[Any]] = None,
                table: str = 'equipment') -> List[Dict[str, Any]]:
    """租户作用域读取；表/列缺失由调用方决定 fail-open。"""
    params = list(params or [])
    if hasattr(data_source, 'query'):
        return list(tenant_scoped_query(data_source, sql, params) or [])
    if isinstance(data_source, sqlite3.Connection):
        scoped_sql, scoped_params = apply_tenant_scope(
            sql, params, table, data_source=data_source)
        cursor = data_source.execute(scoped_sql, scoped_params)
        columns = [item[0] for item in (cursor.description or [])]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    return []


def scoped_write(data_source: Any, sql: str,
                 params: Optional[Iterable[Any]] = None,
                 table: str = 'equipment') -> None:
    """租户作用域写入。"""
    params = list(params or [])
    if hasattr(data_source, 'execute'):
        scoped_sql, scoped_params = apply_tenant_scope(
            sql, params, table, data_source=data_source)
        data_source.execute(scoped_sql, scoped_params)
        if hasattr(data_source, 'commit'):
            data_source.commit()


def compute_calibration_status(due_at: Any, as_of: Any = None,
                               due_soon_days: Optional[int] = None) -> str:
    """计算校准状态；due_at 空返回 not_required。"""
    due_text = normalize_date(due_at)
    if not due_text:
        return 'not_required'
    due_day = _as_date(due_at, 'calibration_due_at')
    current = _as_date(as_of or date.today(), 'as_of')
    window = (CALIBRATION_DUE_SOON_DAYS if due_soon_days is None
              else int(due_soon_days))
    if due_day < current:
        return 'overdue'
    if (due_day - current).days <= window:
        return 'due_soon'
    return 'valid'


def resolve_calibration_status(equipment_row: Dict[str, Any],
                               as_of: Any = None) -> str:
    """读取时实时计算校准状态（不依赖可能过期的 calibration_status 投影）。"""
    row = equipment_row or {}
    return compute_calibration_status(row.get('calibration_due_at'), as_of)


def get_equipment_dispatch_state(data_source: Any, resource_id: Any,
                                 as_of: Any = None) -> Dict[str, Any]:
    """按调度资源读取设备校准/寿命派工状态；无设备/缺表 fail-open。"""
    state = {
        'calibration_status': 'not_required',
        'calibration_block': False,
        'life_block': False,
        'life_warning': False,
        'reasons': [],
    }
    if resource_id is None or not table_exists(data_source, 'equipment'):
        return state
    try:
        rows = scoped_rows(
            data_source,
            'SELECT id, asset_class, calibration_due_at, life_limit, '
            'life_warn_pct, life_used FROM equipment WHERE resource_id = ?',
            [resource_id], 'equipment')
    except Exception:  # noqa: BLE001 - 旧库/精简夹具缺列 fail-open
        return state
    if not rows:
        return state
    row = rows[0]
    status = resolve_calibration_status(row, as_of)
    state['calibration_status'] = status
    state['calibration_block'] = status == 'overdue'
    if status == 'overdue':
        state['reasons'].append('CALIBRATION_OVERDUE')
    limit = row.get('life_limit')
    used = row.get('life_used')
    if limit is not None and int(limit) > 0:
        used_value = int(used or 0)
        if used_value >= int(limit):
            state['life_block'] = True
            state['reasons'].append('LIFE_LIMIT_EXCEEDED')
        warn_pct = row.get('life_warn_pct')
        warn_value = 80.0 if warn_pct is None else float(warn_pct)
        if used_value * 100.0 / int(limit) >= warn_value:
            state['life_warning'] = True
    return state


__all__ = [
    'CALIBRATION_DUE_SOON_DAYS', 'CALIBRATION_STATUSES',
    'EquipmentStateError', 'compute_calibration_status',
    'resolve_calibration_status', 'get_equipment_dispatch_state',
    'scoped_rows', 'scoped_write',
]
