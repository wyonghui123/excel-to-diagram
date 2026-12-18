# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 服务测试在内存库复用 v545 福利 DDL，并手写任职 / 薪资档案 / 窗口 / 家属行构造场景。
"""[B5-T6] 福利参保服务：草稿前置校验 / 7 条状态迁移 / 快照冻结 / 家属挂解。

依据: docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T6
  · create_draft：resolve_group → evaluate_plan_eligibility → 窗口 → 区间重叠 → 落 DRAFT
  · 状态一律 apply_state；activate 冻结费率结果与 calc_snapshot_json
  · waive 终态不产生缴费；家属只存 FK，资格由 evaluate_dependent_eligibility 把关
"""

import json
import sqlite3

import pytest

from meta.migrations import v545__hcm_benefits_p0 as v545
from meta.services import benefit_enrollment_service as svc
from meta.services import benefit_plan_service as plan_service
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

DEPENDENTS_DDL = """CREATE TABLE dependents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL,
    dependent_person_id INTEGER,
    full_name VARCHAR(200) NOT NULL,
    relationship_code VARCHAR(32),
    birth_date DATETIME,
    gender_code VARCHAR(16),
    is_benefit_eligible INTEGER DEFAULT 0,
    effective_start_date DATETIME NOT NULL,
    effective_end_date DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""


@pytest.fixture
def conn():
    connection = _tds.new_compat_conn()
    connection.row_factory = sqlite3.Row
    for _name, ddl, index_sqls in v545.TABLES:
        connection.execute(ddl)
        for sql in index_sqls:
            connection.execute(sql)
    for ddl in (EMPLOYMENT_DDL, EMPLOYEES_DDL, PROFILE_DDL, DEPENDENTS_DDL):
        connection.execute(ddl)
    try:
        yield connection
    finally:
        connection.close()


# ----------------------------------------------------------------------
# 场景构造
# ----------------------------------------------------------------------
def _employee(conn, employee_id=100):
    conn.execute("INSERT INTO employees (id, name, employment_type, tenant_id) "
                 "VALUES (?, '张三', 'full_time', 1)", (employee_id,))
    conn.execute('INSERT INTO employment (id, employee_id, legal_entity_id, '
                 'employment_type, service_start_date, tenant_id) '
                 "VALUES (?, ?, NULL, 'full_time', '2020-01-01', 1)",
                 (employee_id // 10, employee_id))


def _payroll_profile(conn, employee_id=100, base_amount=8000):
    conn.execute('INSERT INTO employee_payroll_profiles (employee_id, employment_id, '
                 'pay_frequency, currency_id, base_amount, status, effective_from, '
                 "tenant_id) VALUES (?, ?, 'MONTHLY', 1, ?, 'active', '2020-01-01', 1)",
                 (employee_id, employee_id // 10, base_amount))


def _scenario(conn):
    """员工 100 / 任职 10 / 薪资档案 / 福利组 G1 / 计划 PL1（1.5% + 固定保额）。"""
    _employee(conn)
    _payroll_profile(conn)
    group = plan_service.create_group(conn, 1, {
        'code': 'G1', 'name': '默认组', 'pay_basis': 'BASE_SALARY',
        'effective_from': '2020-01-01'})
    plan = plan_service.create_plan(conn, 1, {
        'code': 'PL1', 'name': '医疗计划', 'effective_from': '2020-01-01'})
    conn.execute(
        'INSERT INTO benefit_rates (plan_id, option_id, calc_method, percent_rate, '
        'employer_share_percent, rounding_mode, rounding_unit, effective_from, '
        "status, tenant_id) VALUES (?, NULL, 'PERCENT_OF_SALARY', 0.015, 60, "
        "'HALF_UP', 0.01, '2020-01-01', 'active', 1)", (plan['id'],))
    conn.execute(
        'INSERT INTO benefit_coverage_rules (plan_id, option_id, coverage_basis, '
        'flat_amount, rounding_mode, rounding_unit, effective_from, status, tenant_id) '
        "VALUES (?, NULL, 'FLAT', 200000, 'HALF_UP', 0.01, '2020-01-01', 'active', 1)",
        (plan['id'],))
    return group, plan


def _window(conn, *, code='W1', status='OPEN', starts='2026-01-01',
            ends='2026-12-31', group_id=None, allow_changes=1):
    cursor = conn.execute(
        'INSERT INTO benefit_enrollment_windows (code, name, window_type, '
        'benefit_group_id, starts_at, ends_at, allow_changes, status, tenant_id) '
        "VALUES (?, ?, 'OPEN_ENROLLMENT', ?, ?, ?, ?, ?, 1)",
        (code, code, group_id, starts, ends, allow_changes, status))
    return cursor.lastrowid


def _draft(conn, plan, **overrides):
    payload = {
        'employee_id': 100, 'employment_id': 10, 'plan_id': plan['id'],
        'effective_from': '2026-01-01', 'source': 'ADMIN',
    }
    payload.update(overrides)
    return svc.create_draft(conn, 1, payload)


def _raw_enrollment(conn, plan, *, status, effective_from='2026-01-01',
                    effective_to=None, group_id=1, option_id=None):
    cursor = conn.execute(
        'INSERT INTO benefit_enrollments (employee_id, employment_id, '
        'payroll_profile_id, benefit_group_id, plan_id, option_id, status, '
        'effective_from, effective_to, tenant_id) VALUES (100, 10, 1, ?, ?, ?, ?, ?, ?, 1)',
        (group_id, plan['id'], option_id, status, effective_from, effective_to))
    return cursor.lastrowid


def _advance_to_active(conn, plan):
    row = _draft(conn, plan)
    svc.submit(conn, 1, row['id'])
    svc.approve(conn, 1, row['id'])
    return svc.activate(conn, 1, row['id'])


# ----------------------------------------------------------------------
# 建草稿
# ----------------------------------------------------------------------
def test_建草稿成功并冻结组与薪资关系(conn):
    group, plan = _scenario(conn)
    row = _draft(conn, plan)

    assert row['status'] == 'DRAFT'
    assert row['benefit_group_id'] == group['id']
    assert row['payroll_profile_id'] == 1
    assert row['source'] == 'ADMIN'
    assert row['coverage_tier'] == 'EE'
    assert str(row['effective_from'])[:10] == '2026-01-01'


def test_建草稿缺必填字段被拒(conn):
    _group, plan = _scenario(conn)
    with pytest.raises(ValueError, match=svc.CODE_INVALID):
        svc.create_draft(conn, 1, {'employee_id': 100, 'plan_id': plan['id']})
    with pytest.raises(ValueError, match=svc.CODE_INVALID):
        _draft(conn, plan, effective_from='2026-12-31',
               effective_to='2026-01-01')


def test_建草稿区间重叠被拒(conn):
    _group, plan = _scenario(conn)
    _raw_enrollment(conn, plan, status='ACTIVE', effective_from='2026-01-01',
                    effective_to='2026-06-30')
    with pytest.raises(ValueError, match=svc.CODE_OVERLAP):
        _draft(conn, plan, effective_from='2026-05-01')


def test_建草稿不拦截已取消历史(conn):
    _group, plan = _scenario(conn)
    _raw_enrollment(conn, plan, status='CANCELLED', effective_from='2026-01-01',
                    effective_to='2026-06-30')
    row = _draft(conn, plan, effective_from='2026-02-01')
    assert row['status'] == 'DRAFT'


def test_一人一组冲突被拒(conn):
    _group, plan = _scenario(conn)
    other_plan = plan_service.create_plan(conn, 1, {
        'code': 'PL2', 'name': '意外险', 'effective_from': '2020-01-01'})
    _raw_enrollment(conn, other_plan, status='ACTIVE',
                    effective_from='2024-01-01', group_id=999)
    with pytest.raises(ValueError, match=svc.CODE_OVERLAP):
        _draft(conn, plan, effective_from='2026-01-01')


def test_版本唯一冲突映射重复(conn):
    group, plan = _scenario(conn)
    option = plan_service.create_option(conn, 1, {
        'code': 'STD', 'name': '标准', 'coverage_target': 'EMPLOYEE'})
    plan_service.link_plan_option(conn, 1, plan['id'], option['id'])
    _raw_enrollment(conn, plan, status='CANCELLED', effective_from='2026-01-01',
                    group_id=group['id'], option_id=option['id'])
    with pytest.raises(ValueError, match=svc.CODE_DUPLICATE):
        _draft(conn, plan, option_id=option['id'])


def test_资格不通过被拒(conn):
    _group, plan = _scenario(conn)
    profile_id = conn.execute(
        'INSERT INTO benefit_eligibility_profiles (code, name, benefit_plan_id, '
        "combine_logic, effective_from, status, tenant_id) "
        "VALUES ('EL1', '仅实习生', ?, 'ALL', '2020-01-01', 'active', 1)",
        (plan['id'],)).lastrowid
    conn.execute(
        'INSERT INTO benefit_eligibility_criteria (profile_id, field_code, operator, '
        'value_text, is_negated, sort_order, tenant_id) '
        "VALUES (?, 'EMPLOYMENT_TYPE', 'EQ', 'intern', 0, 100, 1)", (profile_id,))
    with pytest.raises(ValueError, match=svc.CODE_ELIGIBILITY_FAILED):
        _draft(conn, plan)


def test_窗口未开放被拒(conn):
    _group, plan = _scenario(conn)
    window_id = _window(conn, status='PLANNED')
    with pytest.raises(ValueError, match=svc.CODE_WINDOW_CLOSED):
        _draft(conn, plan, window_id=window_id)


def test_窗口日期不符被拒(conn):
    _group, plan = _scenario(conn)
    window_id = _window(conn, starts='2026-03-01', ends='2026-03-31')
    with pytest.raises(ValueError, match=svc.CODE_WINDOW_CLOSED):
        _draft(conn, plan, window_id=window_id, effective_from='2026-01-01')


def test_窗口适用组不符被拒(conn):
    _group, plan = _scenario(conn)
    window_id = _window(conn, group_id=999)
    with pytest.raises(ValueError, match=svc.CODE_WINDOW_CLOSED):
        _draft(conn, plan, window_id=window_id)


def test_窗口不允许变更时限制已有参保(conn):
    group, plan = _scenario(conn)
    window_id = _window(conn, allow_changes=0)
    _raw_enrollment(conn, plan, status='ACTIVE', effective_from='2025-01-01',
                    group_id=group['id'])
    with pytest.raises(ValueError, match=svc.CODE_WINDOW_CLOSED):
        _draft(conn, plan, window_id=window_id)


def test_窗口通过并记录窗口号(conn):
    _group, plan = _scenario(conn)
    window_id = _window(conn)
    row = _draft(conn, plan, window_id=window_id)
    assert row['window_id'] == window_id


# ----------------------------------------------------------------------
# 状态迁移
# ----------------------------------------------------------------------
def test_七条合法迁移全程(conn):
    _group, plan = _scenario(conn)
    row = _draft(conn, plan)
    assert svc.submit(conn, 1, row['id'])['status'] == 'SUBMITTED'
    assert svc.approve(conn, 1, row['id'])['status'] == 'APPROVED'
    active = svc.activate(conn, 1, row['id'])
    assert active['status'] == 'ACTIVE'
    ended = svc.terminate(conn, 1, row['id'], '2026-12-31', '离职')
    assert ended['status'] == 'ENDED'
    assert str(ended['effective_to'])[:10] == '2026-12-31'
    assert ended['change_reason'] == '离职'


def test_驳回与取消与豁免(conn):
    _group, plan = _scenario(conn)
    other_plan = plan_service.create_plan(conn, 1, {
        'code': 'PL2', 'name': '意外险', 'effective_from': '2020-01-01'})
    first = _draft(conn, plan)
    svc.submit(conn, 1, first['id'])
    rejected = svc.reject(conn, 1, first['id'], '资料不全')
    assert rejected['status'] == 'REJECTED'
    assert rejected['change_reason'] == '资料不全'

    second = _draft(conn, other_plan, effective_from='2026-02-01')
    assert svc.cancel(conn, 1, second['id'], '重复申请')['status'] == 'CANCELLED'

    third = _draft(conn, other_plan, effective_from='2026-03-01')
    waived = svc.waive(conn, 1, third['id'], '已有其他保障')
    assert waived['status'] == 'WAIVED'
    assert conn.execute('SELECT COUNT(*) FROM benefit_contributions').fetchone()[0] == 0


def test_非法迁移映射状态错误(conn):
    _group, plan = _scenario(conn)
    row = _draft(conn, plan)
    with pytest.raises(ValueError, match=svc.CODE_STATE_INVALID):
        svc.activate(conn, 1, row['id'])
    svc.submit(conn, 1, row['id'])
    with pytest.raises(ValueError, match=svc.CODE_STATE_INVALID):
        svc.submit(conn, 1, row['id'])
    with pytest.raises(ValueError, match=svc.CODE_STATE_INVALID):
        svc.terminate(conn, 1, row['id'], '2026-12-31')


def test_跨租户不可见(conn):
    _group, plan = _scenario(conn)
    row = _draft(conn, plan)
    with pytest.raises(ValueError, match=svc.CODE_NOT_FOUND):
        svc.submit(conn, 2, row['id'])


# ----------------------------------------------------------------------
# 快照冻结
# ----------------------------------------------------------------------
def test_激活冻结金额与快照(conn):
    _group, plan = _scenario(conn)
    active = _advance_to_active(conn, plan)

    assert active['coverage_amount'] == pytest.approx(200000)
    assert active['employee_contribution'] == pytest.approx(48)
    assert active['employer_contribution'] == pytest.approx(72)
    assert active['currency_id'] == 1

    snapshot = json.loads(active['calc_snapshot_json'])
    assert snapshot['pay_basis'] == 'BASE_SALARY'
    assert snapshot['rate_method'] == 'PERCENT_OF_SALARY'
    assert snapshot['coverage_amount'] == '200000.00'
    assert snapshot['amounts']['total'] == '120.00'
    assert snapshot['amounts']['employer'] == '72.00'


def test_激活后改费率不影响历史(conn):
    _group, plan = _scenario(conn)
    active = _advance_to_active(conn, plan)
    before = json.loads(active['calc_snapshot_json'])

    conn.execute("UPDATE benefit_rates SET percent_rate = 0.02, "
                 "employer_share_percent = 50")
    row = svc.list_by_employee(conn, 1, 100)[0]
    assert row['employee_contribution'] == pytest.approx(48)
    assert row['employer_contribution'] == pytest.approx(72)
    assert json.loads(row['calc_snapshot_json']) == before


# ----------------------------------------------------------------------
# 家属
# ----------------------------------------------------------------------
def _spouse_plan(conn):
    _group, plan = _scenario(conn)
    option = plan_service.create_option(conn, 1, {
        'code': 'SP', 'name': '配偶', 'coverage_target': 'EMPLOYEE_SPOUSE'})
    plan_service.link_plan_option(conn, 1, plan['id'], option['id'])
    return plan, option


def _dependent(conn, *, relationship='SPOUSE'):
    return conn.execute(
        'INSERT INTO dependents (person_id, full_name, relationship_code, birth_date, '
        "effective_start_date, tenant_id) VALUES (100, '李四', ?, '1990-01-01', "
        "'2020-01-01', 1)", (relationship,)).lastrowid


def test_挂家属成功并解绑(conn):
    plan, _option = _spouse_plan(conn)
    enrollment = _draft(conn, plan)
    dependent_id = _dependent(conn)

    link = svc.add_dependent(conn, 1, enrollment['id'], dependent_id)
    assert link['status'] == 'active'
    assert str(link['coverage_from'])[:10] == '2026-01-01'

    removed = svc.remove_dependent(conn, 1, enrollment['id'], dependent_id,
                                   '2026-06-30')
    assert removed['status'] == 'inactive'
    assert str(removed['coverage_to'])[:10] == '2026-06-30'


def test_家属关系不符被拒(conn):
    plan, _option = _spouse_plan(conn)
    enrollment = _draft(conn, plan)
    dependent_id = _dependent(conn, relationship='PARENT')
    with pytest.raises(ValueError, match=svc.CODE_DEPENDENT_NOT_ELIGIBLE):
        svc.add_dependent(conn, 1, enrollment['id'], dependent_id)


def test_重复挂同一家属映射重复(conn):
    plan, _option = _spouse_plan(conn)
    enrollment = _draft(conn, plan)
    dependent_id = _dependent(conn)
    svc.add_dependent(conn, 1, enrollment['id'], dependent_id)
    with pytest.raises(ValueError, match=svc.CODE_DUPLICATE):
        svc.add_dependent(conn, 1, enrollment['id'], dependent_id)


def test_解绑未挂家属报不存在(conn):
    plan, _option = _spouse_plan(conn)
    enrollment = _draft(conn, plan)
    dependent_id = _dependent(conn)
    with pytest.raises(ValueError, match=svc.CODE_NOT_FOUND):
        svc.remove_dependent(conn, 1, enrollment['id'], dependent_id)


# ----------------------------------------------------------------------
# 查询
# ----------------------------------------------------------------------
def test_按员工查询并按生效日过滤(conn):
    _group, plan = _scenario(conn)
    old = _draft(conn, plan, effective_from='2026-01-01',
                 effective_to='2026-03-31')
    _draft(conn, plan, effective_from='2026-06-01')

    all_rows = svc.list_by_employee(conn, 1, 100)
    assert len(all_rows) == 2
    assert str(all_rows[0]['effective_from'])[:10] == '2026-06-01'

    hit = svc.list_by_employee(conn, 1, 100, as_of='2026-02-01')
    assert [row['id'] for row in hit] == [old['id']]

    miss = svc.list_by_employee(conn, 1, 100, as_of='2026-05-01')
    assert miss == []