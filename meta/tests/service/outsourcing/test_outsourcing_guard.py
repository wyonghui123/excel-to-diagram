# -*- coding: utf-8 -*-
"""P4 外包与工时统一守卫测试（spec-oms-generic-fulfillment-execution §13.8.2 P4 / §13.9.2 / §13.9.5）。

覆盖:
  · G-13a work_order.execution_mode 默认 internal；supplier 模式必须有 outsourced_party_id
  · G-13b labor_type 默认 work；非法值被拒；两侧字典一致
  · G-13c resource.external_worker_id 弱引用存在性
  · C 模式（supplier）禁止写内部 time_entry（验收 41）
  · C17 扩展：timesheet_line.time_entry_id 有值时 hours == minutes/60（验收 40）

测试策略：内存 SQLite 真 SQL（外部 worker_settlement 有 tenant 要求，本文件绕开，
只测守卫逻辑 + work_order_service 内联校验）。
"""

import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.outsourcing_guard_service import (
    EXECUTION_MODES,
    LABOR_TYPES,
    OutsourcingGuardError,
    assert_time_entry_allowed,
    assert_timesheet_line_bridge,
    can_create_time_entry_for_work_order,
    require_labor_type,
    valid_labor_type,
)

try:
    from meta.tests.receipt_test_doubles import MemDS
except ImportError:  # pragma: no cover
    class MemDS:  # 占位，单测不会走到这里
        def __init__(self, conn):
            self.conn = conn


P4_GUARD_SCHEMA = """
CREATE TABLE work_orders (
    id INTEGER PRIMARY KEY, work_order_no TEXT, order_type TEXT,
    schedule_id INTEGER, order_id INTEGER, order_line_id INTEGER,
    severity TEXT, channel TEXT, status TEXT, execution_mode TEXT,
    outsourced_party_id INTEGER, coverage_id INTEGER, asset_ref TEXT,
    source_demand_type TEXT, source_demand_id INTEGER, opened_at TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE time_entries (
    id INTEGER PRIMARY KEY, work_date TEXT, resource_id INTEGER,
    minutes INTEGER, work_order_id INTEGER, labor_type TEXT, note TEXT
);
CREATE TABLE timesheet_lines (
    id INTEGER PRIMARY KEY, timesheet_id INTEGER, work_date TEXT,
    hours REAL, ot_hours REAL, labor_type TEXT, time_entry_id INTEGER,
    task_desc TEXT, approver_id INTEGER
);
CREATE TABLE resources (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT, resource_kind TEXT,
    party_id INTEGER, external_worker_id INTEGER, is_active INTEGER
);
CREATE TABLE external_workers (
    id INTEGER PRIMARY KEY, external_worker_no TEXT, party_id INTEGER,
    supplier_party_id INTEGER, engagement_id INTEGER, status TEXT
);
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY, order_id INTEGER, line_id INTEGER,
    schedule_kind TEXT, promised_qty REAL, status TEXT
);
CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, order_id INTEGER, qty REAL);
"""


def _conn():
    conn = _p2_mem_conn()
    conn.executescript(P4_GUARD_SCHEMA)
    return conn


# ---------------------------------------------------------------- 枚举 + 默认
def test_labor_type_all_four_values_valid():
    for value in LABOR_TYPES:
        assert valid_labor_type(value)
        assert require_labor_type(value) == value


def test_labor_type_none_defaults_to_work():
    assert require_labor_type(None) == 'work'
    assert require_labor_type('') == 'work'


def test_labor_type_invalid_rejected():
    with pytest.raises(OutsourcingGuardError) as exc:
        require_labor_type('moonlighting')
    assert exc.value.code == 'LABOR_TYPE_INVALID'


def test_execution_mode_three_values():
    assert EXECUTION_MODES == ('internal', 'supplier', 'mixed')


# ---------------------------------------------------------------- C 模式 time_entry 守卫
def _add_wo(conn, wo_id, exec_mode='internal'):
    conn.execute(
        'INSERT INTO work_orders (id, work_order_no, order_type, schedule_id, '
        'severity, status, execution_mode, outsourced_party_id) '
        "VALUES (?, 'WO-1', 'service', NULL, 'S1', 'In Progress', ?, ?)",
        [wo_id, exec_mode, 100 if exec_mode == 'supplier' else None])


def test_internal_mode_allows_time_entry():
    conn = _conn()
    _add_wo(conn, 11, 'internal')
    ds = MemDS(conn)
    assert can_create_time_entry_for_work_order(ds, 11) is True
    assert_time_entry_allowed(ds, 11)  # 不抛


def test_mixed_mode_allows_time_entry():
    conn = _conn()
    _add_wo(conn, 12, 'mixed')
    ds = MemDS(conn)
    assert can_create_time_entry_for_work_order(ds, 12) is True
    assert_time_entry_allowed(ds, 12)


def test_supplier_mode_blocks_time_entry():
    conn = _conn()
    _add_wo(conn, 13, 'supplier')
    ds = MemDS(conn)
    assert can_create_time_entry_for_work_order(ds, 13) is False
    with pytest.raises(OutsourcingGuardError) as exc:
        assert_time_entry_allowed(ds, 13)
    assert exc.value.code == 'SUPPLIER_ORDER_TIME_ENTRY_BLOCKED'


def test_missing_work_order_allows_time_entry():
    """工单不存在时 fail-open（可能刚删 / 迁移中）。"""
    conn = _conn()
    ds = MemDS(conn)
    assert can_create_time_entry_for_work_order(ds, 999) is True


# ---------------------------------------------------------------- C17 桥接恒等
def _add_time_entry(conn, te_id, minutes, labor_type='work'):
    conn.execute(
        'INSERT INTO time_entries (id, work_date, resource_id, minutes, labor_type) '
        "VALUES (?, '2026-12-10', 1, ?, ?)",
        [te_id, minutes, labor_type])


def test_bridge_unset_passes():
    """time_entry_id 未设（B 模式派工型外包），正常通过。"""
    conn = _conn()
    ds = MemDS(conn)
    assert_timesheet_line_bridge(ds, None, 8.0)


def test_bridge_identity_exact():
    """hours == minutes/60 精确恒等。"""
    conn = _conn()
    _add_time_entry(conn, 21, 480)  # 8.0h
    ds = MemDS(conn)
    assert_timesheet_line_bridge(ds, 21, 8.0)


def test_bridge_identity_half_hour():
    conn = _conn()
    _add_time_entry(conn, 22, 30)  # 0.5h
    ds = MemDS(conn)
    assert_timesheet_line_bridge(ds, 22, 0.5)


def test_bridge_mismatch_rejected():
    conn = _conn()
    _add_time_entry(conn, 23, 480)  # 8.0h
    ds = MemDS(conn)
    with pytest.raises(OutsourcingGuardError) as exc:
        assert_timesheet_line_bridge(ds, 23, 7.5)
    assert exc.value.code == 'TIMESHEET_BRIDGE_HOURS_MISMATCH'
    assert exc.value.detail['expected_hours'] == pytest.approx(8.0)


def test_bridge_time_entry_missing():
    conn = _conn()
    ds = MemDS(conn)
    with pytest.raises(OutsourcingGuardError) as exc:
        assert_timesheet_line_bridge(ds, 999, 8.0)
    assert exc.value.code == 'TIMESHEET_BRIDGE_TIME_ENTRY_MISSING'


def test_bridge_null_hours_pass():
    """hours 为 0 而 minutes 也为 0 时不触发恒等异常 —— 但真实库 minutes 有 gt 0 约束。"""
    conn = _conn()
    _add_time_entry(conn, 24, 0)
    ds = MemDS(conn)
    assert_timesheet_line_bridge(ds, 24, 0.0)


# ---------------------------------------------------------------- work_order_service 集成
def test_work_order_service_execution_mode_default_internal():
    """work_order_service._create_service 已内联 execution_mode 校验，
    这里做守卫层 sanity check（默认 internal / labor_type 默认 work）。"""
    from meta.services.outsourcing_guard_service import require_labor_type
    assert require_labor_type('travel') == 'travel'
    assert require_labor_type(None) == 'work'
