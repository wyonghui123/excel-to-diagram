# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 测试在临时库手写 enum_values / 明细表最小结构。
"""[B1-T3] 工资项字典服务 + 导出金额规则收敛。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §3.1
  · 字典为唯一可写源；字典不可用（旧库 / 最小夹具）才回退历史集合
  · FIXED / COMPUTED 必带 amount；INPUT 禁带 amount
"""

import sqlite3
from pathlib import Path

import pytest

from meta.migrations import v537__hcm_payroll_item as v537
from meta.services import attendance_payroll_export_service as export
from meta.services import payroll_item_service as svc

_LINES_DDL = """CREATE TABLE IF NOT EXISTS attendance_payroll_input_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    item_code VARCHAR(64) NOT NULL,
    quantity REAL NOT NULL,
    unit VARCHAR(16) NOT NULL,
    amount REAL,
    source_type VARCHAR(32),
    source_id INTEGER,
    social_insurance_city VARCHAR(40),
    payroll_profile_code VARCHAR(40),
    created_at DATETIME,
    updated_at DATETIME
)"""


def _conn():
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, '
                 'category TEXT, mutability TEXT, dimension_schema TEXT, '
                 'description TEXT, created_at TEXT)')
    conn.execute('CREATE TABLE enum_values (enum_type_id TEXT, code TEXT, name TEXT, '
                 'name_en TEXT, sort_order INTEGER, is_active INTEGER, '
                 'is_system INTEGER, created_at TEXT)')
    conn.execute(_LINES_DDL)
    conn.commit()
    return conn


def _seed_dict(conn):
    assert v537.migrate_conn(conn) is True


def test_无字典时回退历史集合():
    conn = sqlite3.connect(':memory:')
    rules = svc.load_item_rules(conn, 1)
    assert rules['source_codes'] == set(export.ITEM_CODES)
    assert rules['calc_types']['ATT_PIECE_RATE_AMOUNT'] == 'COMPUTED'
    assert svc.load_unit_codes(conn) == ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')
    conn.close()


def test_字典播种后集合与常量相等():
    conn = _conn()
    _seed_dict(conn)
    rules = svc.load_item_rules(conn, 1)
    assert rules['source_codes'] == set(export.ITEM_CODES)
    assert len(rules['source_codes']) == 13
    assert rules['calc_types']['LATE_DEDUCTION'] == 'FIXED'
    assert rules['calc_types']['ATT_WORK_MINUTES'] == 'INPUT'
    conn.close()


def test_三类金额规则():
    conn = _conn()
    _seed_dict(conn)

    with pytest.raises(ValueError) as err:
        export.add_payroll_line(conn, 1, 9, 1, 'ATT_FULL_ATTENDANCE', 1, 'AMOUNT')
    assert str(err.value) == 'PAYROLL_AMOUNT_REQUIRED'

    with pytest.raises(ValueError) as err:
        export.add_payroll_line(conn, 1, 9, 1, 'ATT_OT_WEEKDAY', 60, 'MINUTE', 100)
    assert str(err.value) == 'PAYROLL_AMOUNT_FORBIDDEN'

    with pytest.raises(ValueError) as err:
        export.add_payroll_line(conn, 1, 9, 1, 'ATT_PIECE_RATE_AMOUNT', 10, 'AMOUNT')
    assert str(err.value) == 'PAYROLL_AMOUNT_REQUIRED'

    line = export.add_payroll_line(conn, 1, 9, 1, 'ATT_OT_WEEKDAY', 60, 'MINUTE')
    assert line['amount'] is None
    line = export.add_payroll_line(conn, 1, 9, 1, 'ATT_FULL_ATTENDANCE', 1, 'AMOUNT', 200)
    assert line['amount'] == 200
    conn.close()


def test_未知内部项非法():
    conn = _conn()
    _seed_dict(conn)
    with pytest.raises(ValueError) as err:
        export.add_payroll_line(conn, 1, 9, 1, 'NOT_EXIST', 1, 'AMOUNT')
    assert str(err.value) == 'INVALID_ITEM_CODE'
    conn.close()


def test_导出服务不再持有历史金额常量():
    source = Path(export.__file__).read_text(encoding='utf-8')
    assert 'FIXED_AMOUNT_ITEMS' not in source
    assert 'COMPUTED_WITH_AMOUNT_ITEMS' not in source
    assert 'UNITS = frozenset' not in source
    assert 'ITEM_CODES = frozenset' in source