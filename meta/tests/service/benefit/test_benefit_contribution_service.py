# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 服务测试在内存库复用 v545 福利 DDL，并手写薪资周期 / 批次 / 工资项字典构造场景。
"""[B5-T7] 福利缴费服务：周期门禁 / 幂等 / 薪资镜像 / 冲销。

依据: docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T7
  · 仅 payroll_periods.status='OPEN' 可生成（LOCKED/EXPORTED/CLOSED 全拒）
  · 金额读参保快照（不重算）→ PENDING 缴费 → add_payroll_line 镜像 → POSTED
  · void：apply_state → VOID，同事务删除已镜像的薪资输入行
"""

import sqlite3

import pytest

from meta.migrations import v545__hcm_benefits_p0 as v545
from meta.services import benefit_contribution_service as svc
from meta.services import benefit_plan_service as plan_service
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

PERIOD_DDL = """CREATE TABLE payroll_periods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_code VARCHAR(40),
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'OPEN',
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

BATCH_DDL = """CREATE TABLE attendance_payroll_inputs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    group_id INTEGER,
    version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

LINES_DDL = """CREATE TABLE attendance_payroll_input_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    item_code VARCHAR(32) NOT NULL,
    quantity REAL NOT NULL DEFAULT 0,
    unit VARCHAR(16) NOT NULL,
    amount REAL,
    source_type VARCHAR(32),
    source_id INTEGER,
    social_insurance_city VARCHAR(40),
    payroll_profile_code VARCHAR(40),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

ITEMS_DDL = """CREATE TABLE payroll_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(64) NOT NULL,
    source_item_code VARCHAR(64),
    calc_type VARCHAR(16) NOT NULL DEFAULT 'INPUT',
    unit VARCHAR(16),
    is_taxable INTEGER DEFAULT 1,
    is_si_base INTEGER DEFAULT 0,
    is_pre_tax INTEGER DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
)"""

_ITEMS = ('BENEFIT_EE_PRE_TAX', 'BENEFIT_EE_POST_TAX',
          'BENEFIT_ER_COST', 'BENEFIT_TAX_QUALIFIED')


@pytest.fixture
def conn():
    connection = _tds.new_compat_conn()
    connection.row_factory = sqlite3.Row
    for _name, ddl, index_sqls in v545.TABLES:
        connection.execute(ddl)
        for sql in index_sqls:
            connection.execute(sql)
    for ddl in (PERIOD_DDL, BATCH_DDL, LINES_DDL, ITEMS_DDL):
        connection.execute(ddl)
    for code in _ITEMS:
        connection.execute(
            'INSERT INTO payroll_items (tenant_id, code, source_item_code, '
            "calc_type, unit, status) VALUES (1, ?, ?, 'FIXED', 'AMOUNT', 'active')",
            (code, code))
    connection.execute(
        'INSERT INTO payroll_periods (id, period_code, period_start, period_end, '
        "status, tenant_id) VALUES (1, '2026-01', '2026-01-01', '2026-01-31', "
        "'OPEN', 1)")
    connection.execute(
        'INSERT INTO payroll_periods (id, period_code, period_start, period_end, '
        "status, tenant_id) VALUES (2, '2026-02', '2026-02-01', '2026-02-28', "
        "'OPEN', 1)")
    connection.execute(
        'INSERT INTO attendance_payroll_inputs (id, period_start, period_end, '
        "status, tenant_id) VALUES (9, '2026-01-01', '2026-01-31', 'DRAFT', 1)")
    connection.commit()
    try:
        yield connection
    finally:
        connection.close()


# ----------------------------------------------------------------------
# 场景构造
# ----------------------------------------------------------------------
def _plan(conn, code='PL1', item_code='BENEFIT_EE_PRE_TAX'):
    return plan_service.create_plan(conn, 1, {
        'code': code, 'name': code, 'effective_from': '2020-01-01',
        'contribution_item_code': item_code})


def _enrollment(conn, plan_id, *, status='ACTIVE', employee_amount=48.0,
                employer_amount=72.0, effective_from='2026-01-01',
                effective_to=None, employee_id=100, start_period=None,
                end_period=None):
    cursor = conn.execute(
        'INSERT INTO benefit_enrollments (employee_id, employment_id, '
        'payroll_profile_id, benefit_group_id, plan_id, coverage_amount, '
        'employee_contribution, employer_contribution, status, effective_from, '
        'effective_to, deduction_start_period_id, deduction_end_period_id, '
        'tenant_id) VALUES (?, 10, 1, 1, ?, 200000, ?, ?, ?, ?, ?, ?, ?, 1)',
        (employee_id, plan_id, employee_amount, employer_amount, status,
         effective_from, effective_to, start_period, end_period))
    return cursor.lastrowid


def _lines(conn, batch_id=9):
    return [dict(row) for row in conn.execute(
        'SELECT item_code, amount, source_type, source_id '
        'FROM attendance_payroll_input_lines WHERE tenant_id = 1 AND batch_id = ? '
        'ORDER BY id', (batch_id,)).fetchall()]


def _contribution(conn, contribution_id):
    row = conn.execute('SELECT * FROM benefit_contributions WHERE id = ?',
                       (contribution_id,)).fetchone()
    return dict(row) if row else None


# ----------------------------------------------------------------------
# 周期门禁
# ----------------------------------------------------------------------
@pytest.mark.parametrize('status', ['LOCKED', 'EXPORTED', 'CLOSED'])
def test_非OPEN周期拒绝生成(conn, status):
    conn.execute('UPDATE payroll_periods SET status = ? WHERE id = 1', (status,))
    plan = _plan(conn)
    _enrollment(conn, plan['id'])
    with pytest.raises(ValueError) as err:
        svc.generate_for_period(conn, 1, 1, batch_id=9)
    assert str(err.value).startswith(svc.CODE_PERIOD_NOT_OPEN)
    assert _lines(conn) == []


def test_周期不存在(conn):
    with pytest.raises(ValueError) as err:
        svc.generate_for_period(conn, 1, 999, batch_id=9)
    assert str(err.value).startswith(svc.CODE_PERIOD_NOT_FOUND)


# ----------------------------------------------------------------------
# 生成 + 镜像
# ----------------------------------------------------------------------
def test_生成缴费并镜像两方金额(conn):
    plan = _plan(conn)
    enrollment_id = _enrollment(conn, plan['id'])
    result = svc.generate_for_period(conn, 1, 1, batch_id=9)

    assert result == {'created': 1, 'skipped': 0, 'warnings': []}
    rows = svc.list_by_period(conn, 1, 1)
    assert len(rows) == 1
    row = rows[0]
    assert row['enrollment_id'] == enrollment_id
    assert row['employee_amount'] == 48.0
    assert row['employer_amount'] == 72.0
    assert row['status'] == svc.STATUS_POSTED
    assert row['payroll_batch_id'] == 9

    lines = _lines(conn)
    assert [(line['item_code'], line['amount']) for line in lines] == [
        ('BENEFIT_EE_PRE_TAX', 48.0), ('BENEFIT_ER_COST', 72.0)]
    assert {line['source_type'] for line in lines} == {svc.SOURCE_BENEFIT}
    assert {line['source_id'] for line in lines} == {row['id']}
    assert row['input_line_id'] is not None


def test_金额读参保快照不重算(conn):
    plan = _plan(conn)
    _enrollment(conn, plan['id'], employee_amount=11.11, employer_amount=22.22)
    svc.generate_for_period(conn, 1, 1, batch_id=9)
    row = svc.list_by_period(conn, 1, 1)[0]
    assert (row['employee_amount'], row['employer_amount']) == (11.11, 22.22)
    assert [(line['item_code'], line['amount']) for line in _lines(conn)] == [
        ('BENEFIT_EE_PRE_TAX', 11.11), ('BENEFIT_ER_COST', 22.22)]


def test_幂等重跑(conn):
    plan = _plan(conn)
    _enrollment(conn, plan['id'])
    assert svc.generate_for_period(conn, 1, 1, batch_id=9)['created'] == 1
    second = svc.generate_for_period(conn, 1, 1, batch_id=9)
    assert second == {'created': 0, 'skipped': 1, 'warnings': []}
    assert len(_lines(conn)) == 2
    assert len(svc.list_by_period(conn, 1, 1)) == 1


def test_无批次时只落PENDING(conn):
    plan = _plan(conn)
    _enrollment(conn, plan['id'])
    result = svc.generate_for_period(conn, 1, 1)
    assert result['created'] == 1
    row = svc.list_by_period(conn, 1, 1)[0]
    assert row['status'] == svc.STATUS_PENDING
    assert row['input_line_id'] is None
    assert _lines(conn) == []


def test_多计划同员工多行(conn):
    plan_one = _plan(conn, 'PL1', 'BENEFIT_EE_PRE_TAX')
    plan_two = _plan(conn, 'PL2', 'BENEFIT_EE_POST_TAX')
    _enrollment(conn, plan_one['id'])
    # 第二计划只由员工承担，避免同员工同工资项（雇主成本）重复镜像
    _enrollment(conn, plan_two['id'], employee_amount=10.0, employer_amount=0.0)

    result = svc.generate_for_period(conn, 1, 1, batch_id=9)
    assert result['created'] == 2
    lines = _lines(conn)
    assert [line['item_code'] for line in lines] == [
        'BENEFIT_EE_PRE_TAX', 'BENEFIT_ER_COST', 'BENEFIT_EE_POST_TAX']
    assert len(svc.list_by_period(conn, 1, 1)) == 2


def test_未映射工资项只告警不阻断(conn):
    plan = _plan(conn, 'PL3', 'BENEFIT_TAX_QUALIFIED')
    _enrollment(conn, plan['id'], employee_amount=5.0, employer_amount=6.0)
    conn.execute("DELETE FROM payroll_items WHERE code = 'BENEFIT_TAX_QUALIFIED'")
    result = svc.generate_for_period(conn, 1, 1, batch_id=9)
    assert result['created'] == 1
    assert [item['code'] for item in result['warnings']] == [svc.CODE_ITEM_UNMAPPED]
    assert [line['item_code'] for line in _lines(conn)] == ['BENEFIT_ER_COST']
    assert svc.list_by_period(conn, 1, 1)[0]['status'] == svc.STATUS_POSTED


# ----------------------------------------------------------------------
# 取数口径
# ----------------------------------------------------------------------
@pytest.mark.parametrize('status', ['WAIVED', 'ENDED', 'CANCELLED', 'DRAFT'])
def test_非ACTIVE参保不生成(conn, status):
    plan = _plan(conn)
    _enrollment(conn, plan['id'], status=status)
    assert svc.generate_for_period(conn, 1, 1, batch_id=9)['created'] == 0
    assert svc.list_by_period(conn, 1, 1) == []


def test_区间不覆盖周期不生成(conn):
    plan = _plan(conn)
    _enrollment(conn, plan['id'], effective_from='2026-07-01')
    assert svc.generate_for_period(conn, 1, 1, batch_id=9)['created'] == 0


def test_扣款起始周期未到不生成(conn):
    plan = _plan(conn)
    _enrollment(conn, plan['id'], start_period=2)
    assert svc.generate_for_period(conn, 1, 1, batch_id=9)['created'] == 0
    # 到期到 2 月后，2 月周期才生成
    assert svc.generate_for_period(conn, 1, 2, batch_id=9)['created'] == 1


def test_扣款结束周期已过不生成(conn):
    plan = _plan(conn)
    _enrollment(conn, plan['id'], end_period=1)
    assert svc.generate_for_period(conn, 1, 1, batch_id=9)['created'] == 1
    assert svc.generate_for_period(conn, 1, 2, batch_id=9)['created'] == 0


# ----------------------------------------------------------------------
# 冲销
# ----------------------------------------------------------------------
def test_VOID冲销删除镜像行(conn):
    plan = _plan(conn)
    _enrollment(conn, plan['id'])
    svc.generate_for_period(conn, 1, 1, batch_id=9)
    contribution_id = svc.list_by_period(conn, 1, 1)[0]['id']

    row = svc.void(conn, 1, contribution_id, '员工离职')
    assert row['status'] == svc.STATUS_VOID
    assert row['void_reason'] == '员工离职'
    assert row['input_line_id'] is None
    assert _lines(conn) == []


def test_重复冲销非法(conn):
    plan = _plan(conn)
    _enrollment(conn, plan['id'])
    svc.generate_for_period(conn, 1, 1, batch_id=9)
    contribution_id = svc.list_by_period(conn, 1, 1)[0]['id']
    svc.void(conn, 1, contribution_id, '错误生成')
    with pytest.raises(ValueError) as err:
        svc.void(conn, 1, contribution_id, '再次冲销')
    assert str(err.value).startswith(svc.CODE_STATE_INVALID)


def test_冲销原因必填(conn):
    plan = _plan(conn)
    _enrollment(conn, plan['id'])
    svc.generate_for_period(conn, 1, 1, batch_id=9)
    contribution_id = svc.list_by_period(conn, 1, 1)[0]['id']
    with pytest.raises(ValueError) as err:
        svc.void(conn, 1, contribution_id, '  ')
    assert str(err.value).startswith(svc.CODE_STATE_INVALID)


def test_冲销不存在的缴费(conn):
    with pytest.raises(ValueError) as err:
        svc.void(conn, 1, 999, '不存在')
    assert str(err.value).startswith(svc.CODE_NOT_FOUND)


def test_VOID后重跑计入skipped(conn):
    plan = _plan(conn)
    _enrollment(conn, plan['id'])
    svc.generate_for_period(conn, 1, 1, batch_id=9)
    contribution_id = svc.list_by_period(conn, 1, 1)[0]['id']
    svc.void(conn, 1, contribution_id, '重跑验证')
    result = svc.generate_for_period(conn, 1, 1, batch_id=9)
    assert result == {'created': 0, 'skipped': 1, 'warnings': []}
    assert svc.list_by_period(conn, 1, 1)[0]['status'] == svc.STATUS_VOID


def test_list_by_period带员工与计划(conn):
    plan = _plan(conn)
    enrollment_id = _enrollment(conn, plan['id'])
    svc.generate_for_period(conn, 1, 1, batch_id=9)
    row = svc.list_by_period(conn, 1, 1)[0]
    assert row['employee_id'] == 100
    assert row['plan_id'] == plan['id']
    assert row['enrollment_id'] == enrollment_id
    assert svc.list_by_period(conn, 1, 2) == []