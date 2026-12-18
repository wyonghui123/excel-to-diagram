# -*- coding: utf-8 -*-
"""设备/工装校准与寿命主数据服务（PE-M2 唯一服务入口）。

依据：docs/specs/spec-mes-masterdata-followup-2026-12-18.md PE-M2 / §2.6。
纯判定/租户查询逻辑在 meta/core/equipment_state.py（供 L1-L3 共享）；
本模块只保留服务入口与写操作（投影刷新、寿命累加）。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from meta.core.equipment_state import (
    CALIBRATION_DUE_SOON_DAYS,
    CALIBRATION_STATUSES,
    EquipmentStateError,
    compute_calibration_status,
    get_equipment_dispatch_state,
    resolve_calibration_status,
    scoped_rows,
    scoped_write,
)
from meta.core.repository_support import table_exists


class EquipmentMasterdataError(EquipmentStateError):
    """设备主数据服务错误（兼容 core 状态错误码）。"""


def refresh_calibration_status(data_source: Any,
                                equipment_ids: Optional[Iterable[Any]] = None,
                                as_of: Any = None) -> int:
    """把计算结果写回 calibration_status 投影，返回更新条数。"""
    if not table_exists(data_source, 'equipment'):
        return 0
    sql = 'SELECT id, calibration_due_at FROM equipment'
    params: List[Any] = []
    ids = list(equipment_ids or [])
    if ids:
        sql += ' WHERE id IN (%s)' % ', '.join('?' for _ in ids)
        params.extend(ids)
    try:
        rows = scoped_rows(data_source, sql, params, 'equipment')
    except Exception:  # noqa: BLE001 - 缺列/精简夹具 fail-open
        return 0
    updated = 0
    for row in rows:
        status = resolve_calibration_status(row, as_of)
        try:
            scoped_write(
                data_source,
                'UPDATE equipment SET calibration_status = ? WHERE id = ?',
                [status, row.get('id')], 'equipment')
            updated += 1
        except Exception:  # noqa: BLE001 - 列缺失时跳过
            continue
    return updated


def record_life_usage(data_source: Any, equipment_id: Any, delta: Any,
                      occurred_at: Any = None) -> Dict[str, Any]:
    """事务内累加已用寿命；delta 必须为正整数。"""
    if isinstance(delta, bool) or not isinstance(delta, int) or delta <= 0:
        raise EquipmentMasterdataError(
            '寿命增量必须为正整数: %r' % (delta,),
            'EQUIPMENT_LIFE_DELTA_INVALID')
    if not table_exists(data_source, 'equipment'):
        raise EquipmentMasterdataError(
            'equipment 表不存在', 'EQUIPMENT_NOT_FOUND')
    rows = scoped_rows(
        data_source,
        'SELECT id, life_limit, life_warn_pct, life_used FROM equipment WHERE id = ?',
        [equipment_id], 'equipment')
    if not rows:
        raise EquipmentMasterdataError(
            '设备不存在: %s' % equipment_id, 'EQUIPMENT_NOT_FOUND')
    row = rows[0]
    current = int(row.get('life_used') or 0)
    new_value = current + delta
    scoped_write(
        data_source,
        'UPDATE equipment SET life_used = ? WHERE id = ?',
        [new_value, equipment_id], 'equipment')
    limit = row.get('life_limit')
    warn_pct = row.get('life_warn_pct')
    warn_value = 80.0 if warn_pct is None else float(warn_pct)
    life_exceeded = limit is not None and int(limit) > 0 and new_value >= int(limit)
    life_warning = (limit is not None and int(limit) > 0
                    and (new_value * 100.0 / int(limit)) >= warn_value)
    return {
        'id': row.get('id'),
        'life_used': new_value,
        'life_limit': int(limit) if limit is not None else None,
        'life_warn_pct': warn_value,
        'life_exceeded': life_exceeded,
        'life_warning': life_warning,
    }


__all__ = [
    'CALIBRATION_DUE_SOON_DAYS', 'CALIBRATION_STATUSES',
    'EquipmentMasterdataError', 'compute_calibration_status',
    'resolve_calibration_status', 'refresh_calibration_status',
    'record_life_usage', 'get_equipment_dispatch_state',
]
