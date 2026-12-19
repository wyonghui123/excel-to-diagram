# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 端到端串行用例在内存库复用 v545 福利 DDL / v538 薪资周期 DDL，
#   并手写员工任职档案、费率保额、资格条件、薪资批次行构造全链路场景。
"""[B5-T11] 福利 P0 端到端串行用例：12 步一条链路。

依据: docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T11
  1. 建组（BASE_SALARY，等待期 30 天）
  2. 建 program / plan / option
  3. 绑费率（COMPOSITE：500 + 1.5%，ER 60%）
  4. 保额（MULTIPLE_OF_SALARY=2，min 50k）
  5. 资格 profile（EMPLOYMENT_TYPE=REGULAR AND SERVICE_YEARS>=1）
  6. 建 OPEN 周期
  7. 参保 DRAFT → SUBMITTED → APPROVED → ACTIVE（快照冻结）
  8. generate_for_period
  9. 断言 contributions 1 行 + 输入行 2 行（EE 税前 / ER 成本，source_type='BENEFIT'）
 10. 周期 lock → 重跑报 BENEFIT_PERIOD_NOT_OPEN
 11. 改费率后重读参保金额不变（快照反证）
 12. void 冲销 → 镜像输入行消失

偏差（T12 回填）: 第 9 步规格原文写 PENDING，但 T7 在传入 batch_id 时同事务
镜像并 `post`，实际落 POSTED；本用例按现有实现断言 POSTED。
"""

import json
import sqlite3

import pytest

from meta.migrations import v538__hcm_payroll_period as v538
from meta.migrations import v545__hcm_benefits_p0 as v545
from meta.services import benefit_contribution_service as contribution_service
from meta.services import benefit_enrollment_service as enrollment_service
from meta.services import benefit_plan_service as plan_service
from meta.services import payroll_period_service as period_service

from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

EMPLOYMENT_DDL = """CREATE TABLE employment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER,
    legal_entity_id INTEGER,
    employment_type VARCHAR(32),
    service_start_date DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

EMPLOYEES_DDL = """CREATE TABLE employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(200),
    employment_type VARCHAR(200),
    job_grade VARCHAR(200),
    hire_date DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

PROFILE_DDL = """CREATE TABLE employee_payroll_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    employment_id INTEGER,
    pay_frequency VARCHAR(16) DEFAULT 'MONTHLY',
    currency_id INTEGER,
    base_amount REAL,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

ATTENDANCE_DDL = """CREATE TABLE attendance_period_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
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
    name VARCHAR(200),
    category VARCHAR(32),
    source_item_code VARCHAR(64),
    calc_type VARCHAR(16) NOT NULL DEFAULT 'INPUT',
    unit VARCHAR(16),
    is_taxable INTEGER DEFAULT 1,
    is_si_base INTEGER DEFAULT 0,
    is_pre_tax INTEGER DEFAULT 0,
    sort_order INTEGER DEFAULT 100,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    created_at DATETIME,
    updated_at DATETIME
)"""

EMPLOYEE_ID = 100
EMPLOYMENT_ID = 10


@pytest.fixture
def conn():
    connection = _tds.new_compat_conn()
    connection.row_factory = sqlite3.Row
    for _name, ddl, index_sqls in v545.TABLES:
        connection.execute(ddl)
        for sql in index_sqls:
            connection.execute(sql)
    connection.execute(v538.TABLE_SQL)
    for sql in v538.INDEX_SQLS:
        connection.execute(sql)
    for ddl in (EMPLOYMENT_DDL, EMPLOYEES_DDL, PROFILE_DDL, ATTENDANCE_DDL,
                BATCH_DDL, LINES_DDL, ITEMS_DDL):
        connection.execute(ddl)
    # 福利 4 个工资项走 v545 种子，避免手抄 item_code
    v545._do_seeds(connection)
    try:
        yield connection
    finally:
        connection.close()


def _employee(conn, employment_type='REGULAR', base_amount=8000):
    conn.execute(
        "INSERT INTO employees (id, name, employment_type, job_grade, hire_date, "
        "tenant_id) VALUES (?, '张三', ?, 'P5', '2020-01-01', 1)",
        (EMPLOYEE_ID, employment_type))
    conn.execute(
        'INSERT INTO employment (id, employee_id, legal_entity_id, employment_type, '
        "service_start_date, tenant_id) VALUES (?, ?, NULL, ?, '2020-01-01', 1)",
        (EMPLOYMENT_ID, EMPLOYEE_ID, employment_type))
    conn.execute(
        'INSERT INTO employee_payroll_profiles (employee_id, employment_id, '
        'pay_frequency, currency_id, base_amount, status, effective_from, tenant_id) '
        "VALUES (?, ?, 'MONTHLY', 1, ?, 'active', '2020-01-01', 1)",
        (EMPLOYEE_ID, EMPLOYMENT_ID, base_amount))


def _rate(conn, plan_id, *, calc_method='COMPOSITE', flat_amount=500,
          percent_rate=0.015, employer_share_percent=60,
          effective_from='2020-01-01'):
    cursor = conn.execute(
        'INSERT INTO benefit_rates (plan_id, option_id, calc_method, flat_amount, '
        'percent_rate, employer_share_percent, rounding_mode, rounding_unit, '
        "effective_from, status, tenant_id) VALUES (?, NULL, ?, ?, ?, ?, 'HALF_UP', "
        "0.01, ?, 'active', 1)",
        (plan_id, calc_method, flat_amount, percent_rate,
         employer_share_percent, effective_from))
    return cursor.lastrowid


def _coverage(conn, plan_id, *, coverage_basis='MULTIPLE_OF_SALARY',
              salary_multiple=2, min_amount=50000):
    cursor = conn.execute(
        'INSERT INTO benefit_coverage_rules (plan_id, option_id, coverage_basis, '
        'salary_multiple, min_amount, rounding_mode, rounding_unit, effective_from, '
        "status, tenant_id) VALUES (?, NULL, ?, ?, ?, 'HALF_UP', 0.01, "
        "'2020-01-01', 'active', 1)",
        (plan_id, coverage_basis, salary_multiple, min_amount))
    return cursor.lastrowid


def _eligibility(conn, group_id):
    cursor = conn.execute(
        'INSERT INTO benefit_eligibility_profiles (code, name, benefit_group_id, '
        "combine_logic, effective_from, status, tenant_id) VALUES "
        "('EP1', '正式员工满一年', ?, 'ALL', '2020-01-01', 'active', 1)",
        (group_id,))
    profile_id = cursor.lastrowid
    conn.executemany(
        'INSERT INTO benefit_eligibility_criteria (profile_id, field_code, operator, '
        'value_text, value_number, sort_order, tenant_id) VALUES (?, ?, ?, ?, ?, ?, 1)',
        [
            (profile_id, 'EMPLOYMENT_TYPE', 'EQ', 'REGULAR', None, 10),
            (profile_id, 'SERVICE_YEARS', 'GE', None, 1, 20),
        ])
    return profile_id


def _batch(conn, period):
    cursor = conn.execute(
        'INSERT INTO attendance_payroll_inputs (period_start, period_end, group_id, '
        "version, status, tenant_id) VALUES (?, ?, NULL, 1, 'DRAFT', 1)",
        (period['period_start'], period['period_end']))
    return cursor.lastrowid


def _rows(conn, sql, params=()):
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


# ----------------------------------------------------------------------
# 12 步串行
# ----------------------------------------------------------------------
def test_福利P0全链路串行(conn):
    # ---- 步骤 1：福利组（BASE_SALARY，等待期 30 天）
    group = plan_service.create_group(conn, 1, {
        'code': 'BG1', 'name': '正式员工福利组', 'pay_basis': 'BASE_SALARY',
        'waiting_period_value': 30, 'waiting_period_unit': 'DAY',
        'effective_from': '2020-01-01'})
    assert group['pay_basis'] == 'BASE_SALARY'
    assert group['waiting_period_value'] == 30

    # ---- 步骤 2：program / plan / option
    program = plan_service.create_program(conn, 1, {
        'code': 'BP1', 'name': '2026 福利计划集', 'effective_from': '2020-01-01'})
    plan = plan_service.create_plan(conn, 1, {
        'code': 'BPL1', 'name': '补充医疗', 'program_id': program['id'],
        'contribution_item_code': 'BENEFIT_EE_PRE_TAX',
        'effective_from': '2020-01-01'})
    option = plan_service.create_option(conn, 1, {
        'code': 'BOPT_EE', 'name': '员工本人', 'coverage_target': 'EMPLOYEE'})
    link = plan_service.link_plan_option(conn, 1, plan['id'], option['id'],
                                         is_default=True)
    assert link['plan_id'] == plan['id']
    assert plan['contribution_item_code'] == 'BENEFIT_EE_PRE_TAX'

    # ---- 步骤 3：费率（COMPOSITE 500 + 1.5%，ER 60%）
    rate_id = _rate(conn, plan['id'])
    # ---- 步骤 4：保额（MULTIPLE_OF_SALARY = 2，min 50k）
    coverage_id = _coverage(conn, plan['id'])

    # ---- 步骤 5：资格 profile（REGULAR AND 服务年限 >= 1）
    profile_id = _eligibility(conn, group['id'])

    # ---- 步骤 6：OPEN 薪资周期
    _employee(conn)
    period = period_service.ensure_period(
        conn, 1, '2026-01', period_start='2026-01-01', period_end='2026-01-31',
        pay_date='2026-02-10')
    assert period['status'] == period_service.STATUS_OPEN

    # ---- 步骤 7：参保 DRAFT → SUBMITTED → APPROVED → ACTIVE
    draft = enrollment_service.create_draft(conn, 1, {
        'employee_id': EMPLOYEE_ID, 'employment_id': EMPLOYMENT_ID,
        'plan_id': plan['id'], 'option_id': option['id'],
        'effective_from': '2026-01-01', 'source': 'ADMIN'})
    assert draft['status'] == 'DRAFT'
    assert draft['benefit_group_id'] == group['id']

    submitted = enrollment_service.submit(conn, 1, draft['id'])
    assert submitted['status'] == 'SUBMITTED'
    approved = enrollment_service.approve(conn, 1, draft['id'])
    assert approved['status'] == 'APPROVED'

    active = enrollment_service.activate(conn, 1, draft['id'])
    assert active['status'] == 'ACTIVE'
    # 620.00 = 500 + 8000 × 1.5%；ER 60% = 372.00，EE = 248.00
    assert round(active['coverage_amount'], 2) == 50000.00
    assert round(active['employee_contribution'], 2) == 248.00
    assert round(active['employer_contribution'], 2) == 372.00
    snapshot = _tds.loads_json(active['calc_snapshot_json'])
    assert round(float(snapshot['amounts']['employee']), 2) == 248.00
    assert round(float(snapshot['amounts']['employer']), 2) == 372.00

    # ---- 步骤 8：生成当期缴费
    batch_id = _batch(conn, period)
    result = contribution_service.generate_for_period(
        conn, 1, period['id'], batch_id=batch_id)
    assert result['created'] == 1
    assert result['skipped'] == 0
    assert result['warnings'] == []

    # ---- 步骤 9：contributions 1 行 + 输入行 2 行
    contributions = contribution_service.list_by_period(conn, 1, period['id'])
    assert len(contributions) == 1
    contribution = contributions[0]
    # 偏差：T7 传入 batch_id 时镜像后同事务 post，实际落 POSTED（规格原文 PENDING）
    assert contribution['status'] == contribution_service.STATUS_POSTED
    assert round(float(contribution['employee_amount']), 2) == 248.00
    assert round(float(contribution['employer_amount']), 2) == 372.00
    assert contribution['payroll_batch_id'] == batch_id

    lines = _rows(
        conn,
        'SELECT item_code, amount, unit, quantity, source_type, source_id '
        'FROM attendance_payroll_input_lines WHERE tenant_id = 1 AND batch_id = ? '
        'AND source_type = ? ORDER BY item_code',
        (batch_id, contribution_service.SOURCE_BENEFIT))
    assert len(lines) == 2
    assert {line['item_code'] for line in lines} == {
        'BENEFIT_EE_PRE_TAX', 'BENEFIT_ER_COST'}
    amounts = {line['item_code']: round(float(line['amount']), 2)
               for line in lines}
    assert amounts == {'BENEFIT_EE_PRE_TAX': 248.00, 'BENEFIT_ER_COST': 372.00}
    for line in lines:
        assert line['unit'] == contribution_service.MIRROR_UNIT
        assert line['quantity'] == 1
        assert line['source_id'] == contribution['id']

    # ---- 步骤 10：周期 lock → 重跑报 BENEFIT_PERIOD_NOT_OPEN
    locked = period_service.lock_period(conn, 1, period['id'])
    assert locked['status'] == period_service.STATUS_LOCKED
    with pytest.raises(ValueError, match=contribution_service.CODE_PERIOD_NOT_OPEN):
        contribution_service.generate_for_period(
            conn, 1, period['id'], batch_id=batch_id)
    assert len(contribution_service.list_by_period(conn, 1, period['id'])) == 1

    # ---- 步骤 11：改费率后重读参保，金额不变（快照只写一次）
    conn.execute('UPDATE benefit_rates SET percent_rate = 0.05 WHERE id = ?',
                 (rate_id,))
    conn.execute('UPDATE benefit_coverage_rules SET salary_multiple = 10 '
                 'WHERE id = ?', (coverage_id,))
    reread = enrollment_service.list_by_employee(conn, 1, EMPLOYEE_ID)[0]
    assert round(float(reread['employee_contribution']), 2) == 248.00
    assert round(float(reread['employer_contribution']), 2) == 372.00
    assert round(float(reread['coverage_amount']), 2) == 50000.00

    # ---- 步骤 12：void 冲销 → 镜像输入行消失
    voided = contribution_service.void(conn, 1, contribution['id'], '全链路冲销')
    assert voided['status'] == contribution_service.STATUS_VOID
    assert voided['void_reason'] == '全链路冲销'
    assert voided['input_line_id'] is None
    remaining = _rows(
        conn,
        'SELECT id FROM attendance_payroll_input_lines WHERE tenant_id = 1 '
        'AND source_type = ? AND source_id = ?',
        (contribution_service.SOURCE_BENEFIT, contribution['id']))
    assert remaining == []
    # 参保本身保持 ACTIVE（冲销只回退缴费，不改参保）
    assert enrollment_service.list_by_employee(conn, 1, EMPLOYEE_ID)[0]['status'] \
        == 'ACTIVE'
    # 资格 profile 已就位（供后续用例引用，避免未使用告警）
    assert profile_id > 0