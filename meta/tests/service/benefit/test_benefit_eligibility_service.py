# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 服务测试在内存库复用 v545 福利 DDL，并手写任职 / 员工 / 薪资关系 / 家属最小行构造资格场景。
"""[B5-T4] 福利资格服务：纯函数条件行 + ALL/ANY + 等待期 + 上下文派生 + 计划/家属资格。

依据: docs/specs/spec-hcm-benefits-b5-2026-12-12.md §C4
  · evaluate_profile 纯函数，无 conn；operator 8 种（含 BETWEEN / IN），is_negated 取反
  · 派生因子 AGE / SERVICE_YEARS / BASE_AMOUNT 读时计算
  · compute_waiting_end 三口径（HIRE_DATE / PERIOD_START / FIRST_OF_MONTH）
  · 计划级 profile 优先、组级兜底；家属按关系 × 覆盖对象判定
"""

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from meta.migrations import v545__hcm_benefits_p0 as v545
from meta.services import benefit_eligibility_service as svc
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
    status VARCHAR(16) DEFAULT 'active',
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
    social_insurance_city_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

DEPENDENTS_DDL = """CREATE TABLE dependents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name VARCHAR(200),
    relationship_code VARCHAR(32),
    birth_date DATETIME,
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


def _context(**factors):
    return {'factors': factors}


def _criterion(field_code, operator, *, value_text=None, value_number=None,
               value_to=None, is_negated=0, sort_order=100, criterion_id=1):
    return {
        'id': criterion_id,
        'field_code': field_code,
        'operator': operator,
        'value_text': value_text,
        'value_number': value_number,
        'value_to': value_to,
        'is_negated': is_negated,
        'sort_order': sort_order,
    }


# ----------------------------------------------------------------------
# 纯函数：combine_logic / operator / 取反
# ----------------------------------------------------------------------
def test_ALL全命中即通过():
    profile = {'id': 1, 'combine_logic': 'ALL'}
    criteria = [
        _criterion('EMPLOYMENT_TYPE', 'EQ', value_text='full_time'),
        _criterion('SERVICE_YEARS', 'GE', value_number=1, criterion_id=2),
    ]
    result = svc.evaluate_profile(profile, criteria, _context(
        EMPLOYMENT_TYPE='full_time', SERVICE_YEARS=Decimal('3.5')))
    assert result['eligible'] is True
    assert result['unmatched'] == []
    assert len(result['criteria_results']) == 2


def test_ALL一未命中即不通过并给出原因():
    profile = {'combine_logic': 'ALL'}
    criteria = [
        _criterion('EMPLOYMENT_TYPE', 'EQ', value_text='full_time'),
        _criterion('JOB_GRADE', 'EQ', value_text='M3', criterion_id=2),
    ]
    result = svc.evaluate_profile(profile, criteria, _context(
        EMPLOYMENT_TYPE='intern', JOB_GRADE='M3'))
    assert result['eligible'] is False
    assert len(result['unmatched']) == 1
    assert 'EMPLOYMENT_TYPE' in result['reason']


def test_ANY任一命中即通过():
    profile = {'combine_logic': 'ANY'}
    criteria = [
        _criterion('EMPLOYMENT_TYPE', 'EQ', value_text='full_time'),
        _criterion('JOB_GRADE', 'EQ', value_text='M3', criterion_id=2),
    ]
    result = svc.evaluate_profile(profile, criteria, _context(
        EMPLOYMENT_TYPE='intern', JOB_GRADE='M3'))
    assert result['eligible'] is True


def test_ANY全未命中即不通过():
    profile = {'combine_logic': 'ANY'}
    criteria = [
        _criterion('EMPLOYMENT_TYPE', 'EQ', value_text='full_time'),
        _criterion('JOB_GRADE', 'EQ', value_text='M3', criterion_id=2),
    ]
    result = svc.evaluate_profile(profile, criteria, _context(
        EMPLOYMENT_TYPE='intern', JOB_GRADE='P5'))
    assert result['eligible'] is False
    assert len(result['unmatched']) == 2


def test_否定条件取反():
    profile = {'combine_logic': 'ALL'}
    criteria = [_criterion('JOB_GRADE', 'EQ', value_text='M3', is_negated=1)]
    hit = svc.evaluate_profile(profile, criteria, _context(JOB_GRADE='M3'))
    miss = svc.evaluate_profile(profile, criteria, _context(JOB_GRADE='P5'))
    assert hit['eligible'] is False
    assert miss['eligible'] is True


def test_BETWEEN为闭区间():
    profile = {'combine_logic': 'ALL'}
    criteria = [_criterion('AGE', 'BETWEEN', value_number=18, value_to=60)]
    assert svc.evaluate_profile(profile, criteria, _context(AGE=Decimal('18')))['eligible']
    assert svc.evaluate_profile(profile, criteria, _context(AGE=Decimal('60')))['eligible']
    assert not svc.evaluate_profile(profile, criteria, _context(AGE=Decimal('61')))['eligible']


def test_IN按逗号分隔并去空格():
    profile = {'combine_logic': 'ALL'}
    criteria = [_criterion('PAY_FREQUENCY', 'IN', value_text=' MONTHLY , WEEKLY ,')]
    assert svc.evaluate_profile(profile, criteria, _context(PAY_FREQUENCY='WEEKLY'))['eligible']
    assert not svc.evaluate_profile(profile, criteria, _context(PAY_FREQUENCY='HOURLY'))['eligible']


def test_数字型IN按数值比较():
    profile = {'combine_logic': 'ALL'}
    criteria = [_criterion('SOCIAL_INSURANCE_CITY', 'IN', value_text='3, 5')]
    assert svc.evaluate_profile(profile, criteria, _context(SOCIAL_INSURANCE_CITY=5))['eligible']
    assert not svc.evaluate_profile(profile, criteria, _context(SOCIAL_INSURANCE_CITY=7))['eligible']


def test_未知字段与未知操作符被拒():
    profile = {'combine_logic': 'ALL'}
    with pytest.raises(ValueError, match=svc.CODE_FIELD_INVALID):
        svc.evaluate_profile(profile, [_criterion('FOO', 'EQ', value_text='x')],
                             _context(FOO='x'))
    with pytest.raises(ValueError, match=svc.CODE_FIELD_INVALID):
        svc.evaluate_profile(profile, [_criterion('JOB_GRADE', 'LIKE', value_text='M%')],
                             _context(JOB_GRADE='M3'))


def test_因子无取值即字段无效():
    profile = {'combine_logic': 'ALL'}
    with pytest.raises(ValueError, match=svc.CODE_FIELD_INVALID):
        svc.evaluate_profile(profile, [_criterion('AGE', 'GE', value_number=18)],
                             _context(AGE=None))


def test_静态断言_evaluate_profile不触达IO():
    import inspect

    source = inspect.getsource(svc.evaluate_profile)
    for forbidden in ('conn', 'cursor', 'conn.execute', '_rows('):
        assert forbidden not in source


# ----------------------------------------------------------------------
# 等待期
# ----------------------------------------------------------------------
def test_等待期按天起算():
    group = {'waiting_period_value': 30, 'waiting_period_unit': 'DAY',
             'waiting_start_rule': 'HIRE_DATE'}
    assert svc.compute_waiting_end(group, '2026-01-01') == date(2026, 1, 31)


def test_等待期按周起算():
    group = {'waiting_period_value': 2, 'waiting_period_unit': 'WEEK',
             'waiting_start_rule': 'PERIOD_START'}
    assert svc.compute_waiting_end(group, '2026-01-01') == date(2026, 1, 15)


def test_等待期按月起算且月末不溢出():
    group = {'waiting_period_value': 1, 'waiting_period_unit': 'MONTH',
             'waiting_start_rule': 'HIRE_DATE'}
    assert svc.compute_waiting_end(group, '2026-01-31') == date(2026, 2, 28)


def test_等待期按年起算():
    group = {'waiting_period_value': 1, 'waiting_period_unit': 'YEAR',
             'waiting_start_rule': 'HIRE_DATE'}
    assert svc.compute_waiting_end(group, '2026-03-15') == date(2027, 3, 15)


def test_等待期次月一号口径():
    group = {'waiting_period_value': 0, 'waiting_period_unit': 'DAY',
             'waiting_start_rule': 'FIRST_OF_MONTH'}
    assert svc.compute_waiting_end(group, '2026-01-20') == date(2026, 2, 1)

    group['waiting_period_value'] = 3
    group['waiting_period_unit'] = 'MONTH'
    assert svc.compute_waiting_end(group, '2026-01-20') == date(2026, 5, 1)


def test_等待期未知单位被拒():
    group = {'waiting_period_value': 1, 'waiting_period_unit': 'FORTNIGHT',
             'waiting_start_rule': 'HIRE_DATE'}
    with pytest.raises(ValueError, match=svc.CODE_FIELD_INVALID):
        svc.compute_waiting_end(group, '2026-01-01')


# ----------------------------------------------------------------------
# 上下文（IO 入口）
# ----------------------------------------------------------------------
def _employee(conn, employee_id=100, job_grade='M3', hire_date='2019-01-01'):
    conn.execute('INSERT INTO employees (id, name, employment_type, job_grade, '
                 'hire_date, tenant_id) VALUES (?, ?, ?, ?, ?, 1)',
                 (employee_id, '张三', 'full_time', job_grade, hire_date))


def _employment(conn, employment_id=10, employee_id=100, legal_entity_id=7,
                service_start_date='2020-01-01', employment_type='full_time'):
    conn.execute('INSERT INTO employment (id, employee_id, legal_entity_id, '
                 'employment_type, service_start_date, status, tenant_id) '
                 "VALUES (?, ?, ?, ?, ?, 'active', 1)",
                 (employment_id, employee_id, legal_entity_id,
                  employment_type, service_start_date))


def _profile(conn, employee_id=100, employment_id=10, base_amount=8000,
             pay_frequency='MONTHLY', city_id=5, currency_id=1):
    conn.execute('INSERT INTO employee_payroll_profiles (employee_id, employment_id, '
                 'pay_frequency, currency_id, base_amount, social_insurance_city_id, '
                 "status, effective_from, tenant_id) VALUES (?, ?, ?, ?, ?, ?, 'active', "
                 "'2020-01-01', 1)",
                 (employee_id, employment_id, pay_frequency, currency_id,
                  base_amount, city_id))


def test_上下文含派生因子与薪资口径(conn):
    _employee(conn)
    _employment(conn)
    _profile(conn)

    context = svc.build_context(conn, 1, 100, 10, '2026-01-01')
    factors = context['factors']
    assert context['employment_type'] == 'full_time'
    assert factors['JOB_GRADE'] == 'M3'
    assert factors['LEGAL_ENTITY'] == 7
    assert factors['SERVICE_YEARS'] == Decimal('6.00')
    assert factors['BASE_AMOUNT'] == Decimal('8000')
    assert factors['PAY_FREQUENCY'] == 'MONTHLY'
    assert factors['SOCIAL_INSURANCE_CITY'] == 5
    # 员工出生日期暂无库表承载 → age 为 None（AGE 条件行会显式报字段无效）
    assert factors['AGE'] is None
    assert context['payroll_profile_error'] is None


def test_上下文薪资关系缺失不阻断(conn):
    _employee(conn)
    _employment(conn)

    context = svc.build_context(conn, 1, 100, 10, '2026-01-01')
    assert context['payroll_profile_error'] == plan_service.CODE_PROFILE_MISSING
    assert context['factors']['BASE_AMOUNT'] is None
    assert context['factors']['SERVICE_YEARS'] == Decimal('6.00')


def test_上下文任职缺失即字段无效(conn):
    _employee(conn)
    with pytest.raises(ValueError, match=svc.CODE_FIELD_INVALID):
        svc.build_context(conn, 1, 100, 999999, '2026-01-01')


# ----------------------------------------------------------------------
# 计划 / 家属资格（IO）
# ----------------------------------------------------------------------
def _group_plan(conn, *, legal_entity_id=None, program_id=None):
    group = plan_service.create_group(conn, 1, {
        'code': 'G1', 'name': '默认组', 'legal_entity_id': legal_entity_id,
        'effective_from': '2020-01-01'})
    plan = plan_service.create_plan(conn, 1, {
        'code': 'PL1', 'name': '医疗计划', 'program_id': program_id,
        'effective_from': '2020-01-01'})
    return group, plan


def _profile_row(conn, *, plan_id=None, group_id=None, combine_logic='ALL'):
    next_id = conn.execute(
        'SELECT COALESCE(MAX(id), 0) + 1 FROM benefit_eligibility_profiles'
    ).fetchone()[0]
    cursor = conn.execute(
        'INSERT INTO benefit_eligibility_profiles (code, name, benefit_group_id, '
        'benefit_plan_id, combine_logic, effective_from, status, tenant_id) '
        "VALUES (?, ?, ?, ?, ?, '2020-01-01', 'active', 1)",
        ('EL%d' % next_id, '资格档案', group_id, plan_id, combine_logic))
    return cursor.lastrowid


def _criterion_row(conn, profile_id, field_code, operator, *, value_text=None,
                   value_number=None, value_to=None, is_negated=0):
    conn.execute(
        'INSERT INTO benefit_eligibility_criteria (profile_id, field_code, operator, '
        'value_text, value_number, value_to, is_negated, sort_order, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 100, 1)',
        (profile_id, field_code, operator, value_text, value_number, value_to,
         is_negated))


def test_计划级资格命中(conn):
    _employee(conn)
    _employment(conn)
    _profile(conn)
    _group, plan = _group_plan(conn)
    profile_id = _profile_row(conn, plan_id=plan['id'])
    _criterion_row(conn, profile_id, 'EMPLOYMENT_TYPE', 'EQ', value_text='full_time')

    result = svc.evaluate_plan_eligibility(conn, 1, 100, 10, plan['id'], None,
                                           '2026-01-01')
    assert result['eligible'] is True
    assert result['profile_scope'] == 'PLAN'
    assert result['group_id'] is not None


def test_组级资格兜底且未命中(conn):
    _employee(conn)
    _employment(conn)
    _profile(conn)
    group, plan = _group_plan(conn)
    profile_id = _profile_row(conn, group_id=group['id'])
    _criterion_row(conn, profile_id, 'JOB_GRADE', 'EQ', value_text='P5')

    result = svc.evaluate_plan_eligibility(conn, 1, 100, 10, plan['id'], None,
                                           '2026-01-01')
    assert result['eligible'] is False
    assert result['profile_scope'] == 'GROUP'
    assert 'JOB_GRADE' in result['reason']


def test_无资格档案视为通过(conn):
    _employee(conn)
    _employment(conn)
    _profile(conn)
    _group, plan = _group_plan(conn)

    result = svc.evaluate_plan_eligibility(conn, 1, 100, 10, plan['id'], None,
                                           '2026-01-01')
    assert result['eligible'] is True
    assert result['profile_id'] is None


def test_计划资格档案重叠即歧义(conn):
    _employee(conn)
    _employment(conn)
    _profile(conn)
    _group, plan = _group_plan(conn)
    _profile_row(conn, plan_id=plan['id'])
    _profile_row(conn, plan_id=plan['id'])

    with pytest.raises(ValueError, match=svc.CODE_PROFILE_AMBIGUOUS):
        svc.evaluate_plan_eligibility(conn, 1, 100, 10, plan['id'], None,
                                      '2026-01-01')


def test_家属关系命中配偶覆盖(conn):
    _group, plan = _group_plan(conn)
    option = plan_service.create_option(conn, 1, {
        'code': 'SP', 'name': '配偶', 'coverage_target': 'EMPLOYEE_SPOUSE'})
    plan_service.link_plan_option(conn, 1, plan['id'], option['id'])
    conn.execute("INSERT INTO dependents (id, full_name, relationship_code, "
                 "birth_date, tenant_id) VALUES (1, '李四', 'SPOUSE', '1990-01-01', 1)")

    result = svc.evaluate_dependent_eligibility(conn, 1, 1, plan['id'], '2026-01-01')
    assert result['eligible'] is True
    assert result['relationship_code'] == 'SPOUSE'


def test_家属关系不匹配被拒(conn):
    _group, plan = _group_plan(conn)
    option = plan_service.create_option(conn, 1, {
        'code': 'SP', 'name': '配偶', 'coverage_target': 'EMPLOYEE_SPOUSE'})
    plan_service.link_plan_option(conn, 1, plan['id'], option['id'])
    conn.execute("INSERT INTO dependents (id, full_name, relationship_code, "
                 "birth_date, tenant_id) VALUES (2, '小明', 'CHILD', '2015-01-01', 1)")

    with pytest.raises(ValueError, match=svc.CODE_DEPENDENT_NOT_ELIGIBLE):
        svc.evaluate_dependent_eligibility(conn, 1, 2, plan['id'], '2026-01-01')


def test_家属年龄条件未通过被拒(conn):
    _group, plan = _group_plan(conn)
    option = plan_service.create_option(conn, 1, {
        'code': 'FAM', 'name': '家庭', 'coverage_target': 'FAMILY'})
    plan_service.link_plan_option(conn, 1, plan['id'], option['id'])
    profile_id = _profile_row(conn, plan_id=plan['id'])
    _criterion_row(conn, profile_id, 'AGE', 'LE', value_number=26)
    conn.execute("INSERT INTO dependents (id, full_name, relationship_code, "
                 "birth_date, tenant_id) VALUES (3, '王五', 'CHILD', '1990-01-01', 1)")

    with pytest.raises(ValueError, match=svc.CODE_DEPENDENT_NOT_ELIGIBLE):
        svc.evaluate_dependent_eligibility(conn, 1, 3, plan['id'], '2026-01-01')