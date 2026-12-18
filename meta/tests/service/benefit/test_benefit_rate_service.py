# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 服务测试在内存库复用 v545 福利 DDL，并手写费率 / 保额 / 任职 / 薪资档案行构造计算场景。
"""[B5-T5] 福利费率服务：取整单点 / 保额口径 / 4 种金额口径 / 雇主拆分 / 区间唯一行。

依据: docs/specs/spec-hcm-benefits-b5-2026-12-12.md §C5 / §C6 / §3.3
  · round_amount：NONE / HALF_UP / FLOOR / CEIL，单位默认 0.01
  · compute_coverage：FLAT / MULTIPLE_OF_SALARY / MANUAL + min/max 夹取 + 取整
  · compute_amount：FLAT / PERCENT_OF_SALARY / COMPOSITE / MANUAL，EE + ER == 总额
  · calculate：选项级费率优先、计划级兜底；金额只由费率决定，保额独立
"""

import sqlite3
from decimal import Decimal

import pytest

from meta.migrations import v545__hcm_benefits_p0 as v545
from meta.services import benefit_plan_service as plan_service
from meta.services import benefit_rate_service as svc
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


@pytest.fixture
def conn():
    connection = _tds.new_compat_conn()
    connection.row_factory = sqlite3.Row
    for _name, ddl, index_sqls in v545.TABLES:
        connection.execute(ddl)
        for sql in index_sqls:
            connection.execute(sql)
    for ddl in (EMPLOYMENT_DDL, EMPLOYEES_DDL, PROFILE_DDL):
        connection.execute(ddl)
    try:
        yield connection
    finally:
        connection.close()


# ----------------------------------------------------------------------
# 取整单点
# ----------------------------------------------------------------------
def test_取整四种模式():
    assert svc.round_amount(Decimal('1.005'), 'HALF_UP', '0.01') == Decimal('1.01')
    assert svc.round_amount(Decimal('1.009'), 'FLOOR', '0.01') == Decimal('1.00')
    assert svc.round_amount(Decimal('1.001'), 'CEIL', '0.01') == Decimal('1.01')
    assert svc.round_amount(Decimal('1.23456'), 'NONE') == Decimal('1.23456')


def test_取整单位非默认():
    assert svc.round_amount(Decimal('123.4'), 'HALF_UP', '5') == Decimal('125')
    assert svc.round_amount(Decimal('123.4'), 'FLOOR', '1') == Decimal('123')


def test_取整非法模式与单位被拒():
    with pytest.raises(ValueError, match=svc.CODE_ROUNDING_INVALID):
        svc.round_amount(Decimal('1'), 'BANKER', '0.01')
    with pytest.raises(ValueError, match=svc.CODE_ROUNDING_INVALID):
        svc.round_amount(Decimal('1'), 'HALF_UP', '0')
    with pytest.raises(ValueError, match=svc.CODE_ROUNDING_INVALID):
        svc.round_amount(None, 'HALF_UP', '0.01')


# ----------------------------------------------------------------------
# 保额
# ----------------------------------------------------------------------
def test_保额固定值():
    rule = {'coverage_basis': 'FLAT', 'flat_amount': 200000,
            'rounding_mode': 'HALF_UP', 'rounding_unit': 0.01}
    assert svc.compute_coverage(rule, 8000) == Decimal('200000.00')


def test_保额倍数并按min_max夹取():
    rule = {'coverage_basis': 'MULTIPLE_OF_SALARY', 'salary_multiple': 30,
            'min_amount': 100000, 'max_amount': 500000,
            'rounding_mode': 'HALF_UP', 'rounding_unit': 0.01}
    assert svc.compute_coverage(rule, 8000) == Decimal('240000.00')

    rule['salary_multiple'] = 3
    assert svc.compute_coverage(rule, 8000) == Decimal('100000.00')

    rule['salary_multiple'] = 100
    assert svc.compute_coverage(rule, 8000) == Decimal('500000.00')


def test_保额手工值():
    rule = {'coverage_basis': 'MANUAL', 'rounding_mode': 'HALF_UP',
            'rounding_unit': 0.01}
    assert svc.compute_coverage(rule, None, manual_amount=88888.888) \
        == Decimal('88888.89')


def test_保额口径缺值被拒():
    rule = {'coverage_basis': 'MULTIPLE_OF_SALARY', 'salary_multiple': 30}
    with pytest.raises(ValueError, match=svc.CODE_INVALID):
        svc.compute_coverage(rule, None)
    with pytest.raises(ValueError, match=svc.CODE_INVALID):
        svc.compute_coverage({'coverage_basis': 'MANUAL'}, 8000)


# ----------------------------------------------------------------------
# 金额 + 雇主拆分
# ----------------------------------------------------------------------
def test_固定金额与雇主拆分总额守恒():
    rate = {'calc_method': 'FLAT', 'flat_amount': 100,
            'employer_share_percent': 60, 'rounding_mode': 'HALF_UP',
            'rounding_unit': 0.01}
    result = svc.compute_amount(rate, None, None)
    assert result['total_amount'] == Decimal('100.00')
    assert result['employer_amount'] == Decimal('60.00')
    assert result['employee_amount'] == Decimal('40.00')
    assert result['employee_amount'] + result['employer_amount'] \
        == result['total_amount']


def test_比例金额():
    rate = {'calc_method': 'PERCENT_OF_SALARY', 'percent_rate': 0.015,
            'employer_share_percent': 0, 'rounding_mode': 'HALF_UP',
            'rounding_unit': 0.01}
    result = svc.compute_amount(rate, None, 8000)
    assert result['total_amount'] == Decimal('120.00')
    assert result['employee_amount'] == Decimal('120.00')
    assert result['employer_amount'] == Decimal('0.00')


def test_复合金额():
    rate = {'calc_method': 'COMPOSITE', 'flat_amount': 50,
            'percent_rate': 0.01, 'employer_share_percent': 50,
            'rounding_mode': 'HALF_UP', 'rounding_unit': 0.01}
    result = svc.compute_amount(rate, None, 8000)
    assert result['total_amount'] == Decimal('130.00')
    assert result['employer_amount'] == Decimal('65.00')
    assert result['employee_amount'] == Decimal('65.00')


def test_手工金额必须显式传入():
    rate = {'calc_method': 'MANUAL', 'employer_share_percent': 0}
    with pytest.raises(ValueError, match=svc.CODE_RATE_MANUAL_REQUIRED):
        svc.compute_amount(rate, None, 8000)
    result = svc.compute_amount(rate, None, 8000, manual_amount=200)
    assert result['total_amount'] == Decimal('200.00')


def test_金额min_max夹取后取整():
    rate = {'calc_method': 'PERCENT_OF_SALARY', 'percent_rate': 0.001,
            'min_amount': 30, 'max_amount': 500, 'employer_share_percent': 0,
            'rounding_mode': 'HALF_UP', 'rounding_unit': 0.01}
    assert svc.compute_amount(rate, None, 8000)['total_amount'] == Decimal('30.00')

    rate['percent_rate'] = 0.1
    assert svc.compute_amount(rate, None, 8000)['total_amount'] == Decimal('500.00')


def test_固定薪资口径不配比例金额():
    rate = {'calc_method': 'PERCENT_OF_SALARY', 'percent_rate': 0.015}
    with pytest.raises(ValueError, match=svc.CODE_INVALID):
        svc.compute_amount(rate, None, 8000, pay_basis='FIXED_AMOUNT')


def test_自定义薪资口径P0不支持():
    rate = {'calc_method': 'FLAT', 'flat_amount': 100}
    with pytest.raises(ValueError, match=svc.CODE_INVALID):
        svc.compute_amount(rate, None, 8000, pay_basis='CUSTOM')


# ----------------------------------------------------------------------
# IO：calculate
# ----------------------------------------------------------------------
def _scenario(conn, pay_basis='BASE_SALARY', base_amount=8000):
    conn.execute("INSERT INTO employees (id, name, employment_type, tenant_id) "
                 "VALUES (100, '张三', 'full_time', 1)")
    conn.execute('INSERT INTO employment (id, employee_id, legal_entity_id, '
                 'employment_type, service_start_date, tenant_id) '
                 "VALUES (10, 100, NULL, 'full_time', '2020-01-01', 1)")
    conn.execute('INSERT INTO employee_payroll_profiles (employee_id, employment_id, '
                 'pay_frequency, currency_id, base_amount, status, effective_from, '
                 "tenant_id) VALUES (100, 10, 'MONTHLY', 1, ?, 'active', '2020-01-01', 1)",
                 (base_amount,))
    group = plan_service.create_group(conn, 1, {
        'code': 'G1', 'name': '默认组', 'pay_basis': pay_basis,
        'effective_from': '2020-01-01'})
    plan = plan_service.create_plan(conn, 1, {
        'code': 'PL1', 'name': '医疗计划', 'effective_from': '2020-01-01'})
    return group, plan


def _rate(conn, plan_id, *, option_id=None, calc_method='PERCENT_OF_SALARY',
          flat_amount=None, percent_rate=None, share=60, min_amount=None,
          max_amount=None, effective_from='2020-01-01', effective_to=None,
          tenant_id=1):
    cursor = conn.execute(
        'INSERT INTO benefit_rates (plan_id, option_id, calc_method, flat_amount, '
        'percent_rate, employer_share_percent, min_amount, max_amount, '
        'rounding_mode, rounding_unit, effective_from, effective_to, status, tenant_id) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'HALF_UP', 0.01, ?, ?, 'active', ?)",
        (plan_id, option_id, calc_method, flat_amount, percent_rate, share,
         min_amount, max_amount, effective_from, effective_to, tenant_id))
    return cursor.lastrowid


def _coverage(conn, plan_id, *, option_id=None, basis='FLAT', flat_amount=200000,
              multiple=None, effective_from='2020-01-01', tenant_id=1):
    cursor = conn.execute(
        'INSERT INTO benefit_coverage_rules (plan_id, option_id, coverage_basis, '
        'flat_amount, salary_multiple, rounding_mode, rounding_unit, effective_from, '
        "status, tenant_id) VALUES (?, ?, ?, ?, ?, 'HALF_UP', 0.01, ?, 'active', ?)",
        (plan_id, option_id, basis, flat_amount, multiple, effective_from, tenant_id))
    return cursor.lastrowid


def test_计算按组薪资口径与费率(conn):
    _group, plan = _scenario(conn)
    rate_id = _rate(conn, plan['id'], percent_rate=0.015, share=60)
    coverage_id = _coverage(conn, plan['id'], flat_amount=200000)

    result = svc.calculate(conn, 1, plan['id'], None, 100, 10, '2026-06-01')
    assert result['pay_basis'] == 'BASE_SALARY'
    assert result['base_amount'] == Decimal('8000')
    assert result['total_amount'] == Decimal('120.00')
    assert result['employer_amount'] == Decimal('72.00')
    assert result['employee_amount'] == Decimal('48.00')
    assert result['coverage_amount'] == Decimal('200000.00')
    assert result['rate_id'] == rate_id
    assert result['coverage_rule_id'] == coverage_id
    assert result['currency_id'] == 1

    snapshot = result['snapshot']
    assert snapshot['rate_method'] == 'PERCENT_OF_SALARY'
    assert snapshot['rate_value']['percent_rate'] == 0.015
    assert snapshot['coverage_basis'] == 'FLAT'
    assert snapshot['rounding'] == {'mode': 'HALF_UP', 'unit': '0.01'}
    assert snapshot['amounts']['total'] == '120.00'


def test_选项级费率优先于计划级(conn):
    _group, plan = _scenario(conn)
    option = plan_service.create_option(conn, 1, {
        'code': 'SP', 'name': '配偶', 'coverage_target': 'EMPLOYEE_SPOUSE'})
    plan_service.link_plan_option(conn, 1, plan['id'], option['id'])
    _rate(conn, plan['id'], flat_amount=999, calc_method='FLAT', share=0)
    option_rate = _rate(conn, plan['id'], option_id=option['id'],
                        flat_amount=30, calc_method='FLAT', share=0)
    _coverage(conn, plan['id'], flat_amount=200000)

    result = svc.calculate(conn, 1, plan['id'], option['id'], 100, 10, '2026-06-01')
    assert result['rate_id'] == option_rate
    assert result['total_amount'] == Decimal('30.00')


def test_费率缺失与歧义(conn):
    _group, plan = _scenario(conn)
    _coverage(conn, plan['id'])
    with pytest.raises(ValueError, match=svc.CODE_RATE_NOT_FOUND):
        svc.calculate(conn, 1, plan['id'], None, 100, 10, '2026-06-01')

    _rate(conn, plan['id'], percent_rate=0.01)
    _rate(conn, plan['id'], percent_rate=0.02)
    with pytest.raises(ValueError, match=svc.CODE_RATE_AMBIGUOUS):
        svc.calculate(conn, 1, plan['id'], None, 100, 10, '2026-06-01')


def test_保额规则缺失(conn):
    _group, plan = _scenario(conn)
    _rate(conn, plan['id'], percent_rate=0.015)
    with pytest.raises(ValueError, match=svc.CODE_COVERAGE_NOT_FOUND):
        svc.calculate(conn, 1, plan['id'], None, 100, 10, '2026-06-01')


def test_固定金额计划无需薪资基数(conn):
    conn.execute("INSERT INTO employees (id, name, employment_type, tenant_id) "
                 "VALUES (100, '张三', 'full_time', 1)")
    conn.execute('INSERT INTO employment (id, employee_id, legal_entity_id, '
                 'employment_type, service_start_date, tenant_id) '
                 "VALUES (10, 100, NULL, 'full_time', '2020-01-01', 1)")
    group = plan_service.create_group(conn, 1, {
        'code': 'G1', 'name': '默认组', 'pay_basis': 'FIXED_AMOUNT',
        'effective_from': '2020-01-01'})
    plan = plan_service.create_plan(conn, 1, {
        'code': 'PL1', 'name': '意外险', 'effective_from': '2020-01-01'})
    _rate(conn, plan['id'], calc_method='FLAT', flat_amount=88, share=100)
    _coverage(conn, plan['id'], flat_amount=100000)

    result = svc.calculate(conn, 1, plan['id'], None, 100, 10, '2026-06-01')
    assert result['pay_basis'] == 'FIXED_AMOUNT'
    assert result['base_amount'] is None
    assert result['total_amount'] == Decimal('88.00')
    assert result['employer_amount'] == Decimal('88.00')
    assert result['employee_amount'] == Decimal('0.00')
    assert group['id'] == result['group_id']