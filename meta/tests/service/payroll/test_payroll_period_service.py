# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 服务测试在内存库建表（复用迁移 DDL）并手写考勤汇总行构造门禁场景。
"""[B1-T4] 薪资周期服务：幂等建周期 / 锁定前置（考勤未关账）/ 状态与时间戳不变量 / 可编辑门禁。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.4 / §3
  · ensure_period 幂等：同 (tenant_id, period_code) 取或建
  · lock_period 前置：区间内 attendance_period_summaries 仍有 OPEN → PAYROLL_PERIOD_ATTENDANCE_OPEN
  · 时间戳：OPEN ⇒ 两戳皆空；LOCKED ⇒ closed_at；EXPORTED ⇒ exported_at；CLOSED ⇒ status 终态
  · LOCKED / EXPORTED / CLOSED 周期区间拒绝新增 / 重建批次 → PAYROLL_PERIOD_LOCKED
"""

import sqlite3

import pytest

from meta.migrations import v538__hcm_payroll_period as v538
from meta.services import payroll_period_service as svc
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

#: 仅本测试需要的考勤汇总最小列（真实表见 attendance_period_summary.yaml）
ATTENDANCE_DDL = """CREATE TABLE attendance_period_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'OPEN',
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""


@pytest.fixture
def conn():
    connection = _p2_mem_conn()
    connection.row_factory = sqlite3.Row
    connection.execute(v538.TABLE_SQL)
    for sql in v538.INDEX_SQLS:
        connection.execute(sql)
    connection.execute(ATTENDANCE_DDL)
    try:
        yield connection
    finally:
        connection.close()


def _period(conn, tenant_id, period_code):
    return conn.execute(
        'SELECT * FROM payroll_periods WHERE tenant_id = ? AND period_code = ?',
        (tenant_id, period_code)).fetchone()


def _attendance(conn, start, end, status='CLOSED', tenant_id=1):
    conn.execute(
        'INSERT INTO attendance_period_summaries (period_start, period_end, status, '
        'tenant_id) VALUES (?, ?, ?, ?)', (start, end, status, tenant_id))


# ----------------------------------------------------------------------
# 幂等建周期
# ----------------------------------------------------------------------
def test_建周期与幂等复用(conn):
    first = svc.ensure_period(conn, 1, '2026-12',
                              period_start='2026-12-01', period_end='2026-12-31',
                              pay_date='2027-01-10', org_id=None)
    assert first['status'] == svc.STATUS_OPEN
    assert first['pay_frequency'] == 'MONTHLY'
    assert first['closed_at'] is None and first['exported_at'] is None

    again = svc.ensure_period(conn, 1, '2026-12',
                              period_start='2026-12-01', period_end='2026-12-31',
                              pay_date='2027-01-15')
    assert again['id'] == first['id']
    assert again['pay_date'] == '2027-01-10'  # 不覆盖既有行


def test_同编码跨租户独立(conn):
    one = svc.ensure_period(conn, 1, '2026-12',
                            period_start='2026-12-01', period_end='2026-12-31')
    two = svc.ensure_period(conn, 2, '2026-12',
                            period_start='2026-12-01', period_end='2026-12-31')
    assert one['id'] != two['id']
    assert _period(conn, 2, '2026-12')['id'] == two['id']


def test_区间非法被拒(conn):
    with pytest.raises(ValueError, match=svc.CODE_RANGE_INVALID):
        svc.ensure_period(conn, 1, '2026-12',
                          period_start='2026-12-31', period_end='2026-12-01')


# ----------------------------------------------------------------------
# 锁定前置：考勤未关账
# ----------------------------------------------------------------------
def test_考勤未关账拒绝锁定(conn):
    period = svc.ensure_period(conn, 1, '2026-12',
                               period_start='2026-12-01', period_end='2026-12-31')
    _attendance(conn, '2026-12-01', '2026-12-15', status='OPEN')
    with pytest.raises(ValueError, match=svc.CODE_ATTENDANCE_OPEN):
        svc.lock_period(conn, 1, period['id'])
    assert _period(conn, 1, '2026-12')['status'] == svc.STATUS_OPEN


def test_区间外或已关账考勤不拦锁定(conn):
    period = svc.ensure_period(conn, 1, '2026-12',
                               period_start='2026-12-01', period_end='2026-12-31')
    _attendance(conn, '2026-12-01', '2026-12-15', status='CLOSED')
    _attendance(conn, '2027-01-01', '2027-01-31', status='OPEN')  # 周期外
    _attendance(conn, '2026-12-01', '2026-12-15', status='OPEN', tenant_id=2)  # 他租户
    result = svc.lock_period(conn, 1, period['id'])
    assert result['changed'] is True
    assert result['status'] == svc.STATUS_LOCKED
    assert result['closed_at']


# ----------------------------------------------------------------------
# 状态机与时间戳不变量
# ----------------------------------------------------------------------
def test_完整状态机与时间戳(conn):
    period = svc.ensure_period(conn, 1, '2026-12',
                               period_start='2026-12-01', period_end='2026-12-31')

    locked = svc.lock_period(conn, 1, period['id'])
    row = _period(conn, 1, '2026-12')
    assert row['status'] == svc.STATUS_LOCKED
    assert row['closed_at'] and row['exported_at'] is None

    exported = svc.mark_exported(conn, 1, period['id'])
    row = _period(conn, 1, '2026-12')
    assert exported['status'] == svc.STATUS_EXPORTED
    assert row['status'] == svc.STATUS_EXPORTED
    assert row['exported_at'] and row['closed_at']

    closed = svc.close_period(conn, 1, period['id'])
    row = _period(conn, 1, '2026-12')
    assert closed['status'] == svc.STATUS_CLOSED
    assert row['status'] == svc.STATUS_CLOSED

    # 幂等：重复动作返回 changed=False 且不覆盖时间戳
    assert svc.close_period(conn, 1, period['id'])['changed'] is False
    assert _period(conn, 1, '2026-12')['closed_at'] == row['closed_at']
    # 已归档后不允许回退到导出动作
    with pytest.raises(Exception):
        svc.mark_exported(conn, 1, period['id'])


def test_未锁定直接导出被状态机拒绝(conn):
    period = svc.ensure_period(conn, 1, '2026-12',
                               period_start='2026-12-01', period_end='2026-12-31')
    with pytest.raises(Exception):
        svc.mark_exported(conn, 1, period['id'])
    assert _period(conn, 1, '2026-12')['status'] == svc.STATUS_OPEN


def test_周期不存在报not_found(conn):
    with pytest.raises(ValueError, match=svc.CODE_NOT_FOUND):
        svc.lock_period(conn, 1, 9999)


# ----------------------------------------------------------------------
# 批次可编辑门禁
# ----------------------------------------------------------------------
def test_锁定后区间禁止编辑(conn):
    period = svc.ensure_period(conn, 1, '2026-12',
                               period_start='2026-12-01', period_end='2026-12-31')
    svc.assert_period_editable(conn, 1, '2026-12-01', '2026-12-31')  # OPEN 放行

    svc.lock_period(conn, 1, period['id'])
    with pytest.raises(ValueError, match=svc.CODE_LOCKED):
        svc.assert_period_editable(conn, 1, '2026-12-10', '2026-12-20')

    # 区间不重叠的周期不受影响
    svc.assert_period_editable(conn, 1, '2027-01-01', '2027-01-31')
    # 他租户不受影响
    svc.assert_period_editable(conn, 2, '2026-12-10', '2026-12-20')

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
