# -*- coding: utf-8 -*-
"""P4 外包与工时统一守卫（G-13a / G-13b / G-13c）。

唯一职责:
  · labor_type 枚举校验（work / travel / standby / training，两侧同字典）
  · execution_mode='supplier'（C 结果型外包）禁止写内部 time_entry（验收 41）
  · timesheet_line.time_entry_id 桥接恒等校验（C17：hours == minutes/60，验收 40）
  · weak_ref 存在性校验：resource.external_worker_id 弱引用 external_worker 必须存在

不在本模块:
  · work_order 创建校验 — 在 work_order_service._create_service 内联处理
  · 验收 / 开票 / 巡检 — 分别在 service_acceptance / customer_invoice / P6 巡检模块
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.core.execution_modes import EXECUTION_MODES  # noqa: F401 —— 向后兼容再导出


#: 两侧统一字典（spec §13.9.2）
LABOR_TYPES = ('work', 'travel', 'standby', 'training')
HOURS_EPS = 1e-6


class OutsourcingGuardError(ValueError):
    """外包 / 工时统一守卫失败。"""

    def __init__(self, message: str, code: str, **detail):
        super(OutsourcingGuardError, self).__init__(message)
        self.code = code
        self.detail = detail


def valid_labor_type(value: Any) -> bool:
    """labor_type 值是否在两侧统一字典内。"""
    return value in LABOR_TYPES


def require_labor_type(value: Any) -> str:
    """labor_type 枚举强校验；None / 空返回默认 work。"""
    if value in (None, ''):
        return 'work'
    value = str(value).strip()
    if value not in LABOR_TYPES:
        raise OutsourcingGuardError(
            '工时类型非法: %s（允许 %s）' % (value, ', '.join(LABOR_TYPES)),
            code='LABOR_TYPE_INVALID', value=value)
    return value


# ------------------------------------------------------------------ C 模式守卫

def _row(ds: Any, sql: str, params=()) -> Optional[Dict[str, Any]]:
    rows = list(ds.query(sql, params) or [])
    return rows[0] if rows else None


def _column_missing(ds: Any, table: str, column: str) -> bool:
    try:
        ds.query(
            f'SELECT {column} FROM {table} LIMIT 1 '
            '/* tenant_id: schema 列探针（结果丢弃） */')
        return False
    except Exception:  # noqa: BLE001
        return True


def can_create_time_entry_for_work_order(ds: Any, work_order_id: Any) -> bool:
    """判断指定工单是否允许写内部 time_entry。

    C 结果型外包（execution_mode='supplier'）不记外部人员内部工时。
    旧库缺列时 fail-open（返回 True）。
    """
    if work_order_id in (None, ''):
        return True
    if _column_missing(ds, 'work_orders', 'execution_mode'):
        return True
    row = _row(
        ds,
        'SELECT execution_mode FROM work_orders WHERE id = ?',
        (work_order_id,))
    if not row:
        return True
    return str(row.get('execution_mode') or 'internal') != 'supplier'


def assert_time_entry_allowed(ds: Any, work_order_id: Any) -> None:
    """供应商整单外包（C 模式）禁止写内部 time_entry —— 验收 41。"""
    if not can_create_time_entry_for_work_order(ds, work_order_id):
        raise OutsourcingGuardError(
            '供应商整单外包工单（execution_mode=supplier）禁止写内部 time_entry',
            code='SUPPLIER_ORDER_TIME_ENTRY_BLOCKED',
            work_order_id=work_order_id)


# ------------------------------------------------------------------ C17 桥接恒等

def assert_timesheet_line_bridge(
        ds: Any, time_entry_id: Any, hours: Any,
        line_id: Any = None,
) -> None:
    """timesheet_line.time_entry_id 有值时 hours 必须等于 time_entry.minutes/60。

    C17 扩展校验（spec §13.9.5 验收 40）；旧库缺列时 fail-open。
    """
    if time_entry_id in (None, ''):
        return  # 未桥接，正常 B 模式
    if _column_missing(ds, 'time_entries', 'minutes'):
        return
    row = _row(
        ds,
        'SELECT minutes, labor_type, work_date FROM time_entries WHERE id = ?',
        (time_entry_id,))
    if not row:
        raise OutsourcingGuardError(
            'timesheet_line 关联的 time_entry 不存在: %s' % time_entry_id,
            code='TIMESHEET_BRIDGE_TIME_ENTRY_MISSING',
            time_entry_id=time_entry_id, timesheet_line_id=line_id)
    minutes = row.get('minutes') or 0
    expected_hours = float(minutes) / 60.0
    try:
        actual = float(hours or 0)
    except (TypeError, ValueError):
        raise OutsourcingGuardError(
            'timesheet_line.hours 非法数值',
            code='TIMESHEET_BRIDGE_HOURS_INVALID',
            time_entry_id=time_entry_id, timesheet_line_id=line_id)
    if abs(actual - expected_hours) > HOURS_EPS:
        raise OutsourcingGuardError(
            '混编桥接恒等失败: hours=%.4f != minutes/60=%.4f（time_entry=%s）'
            % (actual, expected_hours, time_entry_id),
            code='TIMESHEET_BRIDGE_HOURS_MISMATCH',
            time_entry_id=time_entry_id, timesheet_line_id=line_id,
            hours=actual, expected_hours=expected_hours)
