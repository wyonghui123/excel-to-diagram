# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 服务测试在内存库建福利表（复用 v545 DDL）并手写任职 / 薪资关系行构造解析场景。
"""[B5-T3] 福利计划服务：配置主数据 / code 唯一 / 组互斥解析 / 薪资口径单点 / 组内计划集。

依据: docs/specs/spec-hcm-benefits-b5-2026-12-12.md §3.1
  · create_* 主数据：code 唯一冲突 → BENEFIT_CODE_DUPLICATE
  · resolve_group：一人一组；同口径重叠 → BENEFIT_GROUP_AMBIGUOUS；具体法人优先
  · resolve_payroll_profile：任职级优先、员工级回退；零行 MISSING / 多行 AMBIGUOUS
  · list_group_plans：计划集只由 program_id 合成；Plan Not In Program 仅组无 program 时可见
"""

import sqlite3

import pytest

from meta.migrations import v545__hcm_benefits_p0 as v545
from meta.services import benefit_plan_service as svc
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

#: 仅本测试需要的任职 / 薪资关系最小列（真实表见 employment.yaml / employee_payroll_profile.yaml）
EMPLOYMENT_DDL = """CREATE TABLE employment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    legal_entity_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

PROFILE_DDL = """CREATE TABLE employee_payroll_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    employment_id INTEGER,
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
    connection.execute(EMPLOYMENT_DDL)
    connection.execute(PROFILE_DDL)
    try:
        yield connection
    finally:
        connection.close()


def _group(conn, tenant_id=1, code='G1', legal_entity_id=None,
           effective_from='2026-01-01', effective_to=None, status='active'):
    return svc.create_group(conn, tenant_id, {
        'code': code,
        'name': code,
        'legal_entity_id': legal_entity_id,
        'effective_from': effective_from,
        'effective_to': effective_to,
        'status': status,
    })


def _employment(conn, employee_id=100, legal_entity_id=None, tenant_id=1):
    cursor = conn.execute(
        'INSERT INTO employment (employee_id, legal_entity_id, tenant_id) '
        'VALUES (?, ?, ?)', (employee_id, legal_entity_id, tenant_id))
    return cursor.lastrowid


def _profile(conn, employee_id=100, employment_id=None, effective_from='2026-01-01',
             effective_to=None, status='active', tenant_id=1):
    cursor = conn.execute(
        'INSERT INTO employee_payroll_profiles (employee_id, employment_id, status, '
        'effective_from, effective_to, tenant_id) VALUES (?, ?, ?, ?, ?, ?)',
        (employee_id, employment_id, status, effective_from, effective_to, tenant_id))
    return cursor.lastrowid


# ----------------------------------------------------------------------
# 配置主数据
# ----------------------------------------------------------------------
def test_建组返回声明字段与默认值(conn):
    row = _group(conn, code='HEALTH')
    assert row['code'] == 'HEALTH' and row['name'] == 'HEALTH'
    assert row['status'] == svc.ACTIVE
    assert row['waiting_period_value'] == 0
    assert row['waiting_period_unit'] == 'DAY'
    assert row['waiting_start_rule'] == 'HIRE_DATE'
    assert row['pay_basis'] == 'BASE_SALARY'
    assert row['tenant_id'] == 1


def test_建组编码重复被拒(conn):
    _group(conn, code='HEALTH')
    with pytest.raises(ValueError, match=svc.CODE_CODE_DUPLICATE):
        _group(conn, code='HEALTH')


def test_同编码跨租户独立(conn):
    one = _group(conn, tenant_id=1, code='HEALTH')
    two = _group(conn, tenant_id=2, code='HEALTH')
    assert one['id'] != two['id']


def test_建组缺必填字段被拒(conn):
    with pytest.raises(ValueError, match=svc.CODE_INVALID):
        svc.create_group(conn, 1, {'code': 'X', 'name': 'X'})


def test_改组与不存在(conn):
    row = _group(conn, code='HEALTH')
    updated = svc.update_group(conn, 1, row['id'], {'name': '医疗福利'})
    assert updated['name'] == '医疗福利'
    assert updated['code'] == 'HEALTH'

    with pytest.raises(ValueError, match=svc.CODE_GROUP_NOT_FOUND):
        svc.update_group(conn, 1, 999999, {'name': '不存在'})


def test_建计划集计划选项与保障年度(conn):
    program = svc.create_program(conn, 1, {
        'code': 'P1', 'name': '基础计划集', 'effective_from': '2026-01-01'})
    plan = svc.create_plan(conn, 1, {
        'code': 'PL1', 'name': '医疗计划', 'program_id': program['id'],
        'effective_from': '2026-01-01'})
    option = svc.create_option(conn, 1, {
        'code': 'O1', 'name': '员工本人', 'coverage_target': 'EMPLOYEE'})
    year = svc.create_plan_year(conn, 1, {
        'code': '2027', 'name': '2027 年度', 'start_date': '2027-01-01',
        'end_date': '2027-12-31'})

    assert plan['program_id'] == program['id']
    assert plan['contribution_item_code'] == 'BENEFIT_EE_PRE_TAX'
    assert option['sort_order'] == 100
    assert year['status'] == svc.ACTIVE


def test_保障年度区间非法被拒(conn):
    with pytest.raises(ValueError, match=svc.CODE_INVALID):
        svc.create_plan_year(conn, 1, {
            'code': '2027', 'name': '2027 年度', 'start_date': '2027-12-31',
            'end_date': '2027-01-01'})


def test_计划关联选项与重复关联(conn):
    plan = svc.create_plan(conn, 1, {
        'code': 'PL1', 'name': '医疗计划', 'effective_from': '2026-01-01'})
    option = svc.create_option(conn, 1, {'code': 'O1', 'name': '员工本人'})

    link = svc.link_plan_option(conn, 1, plan['id'], option['id'],
                                is_default=True, sort_order=10)
    assert link['is_default'] == 1 and link['sort_order'] == 10

    with pytest.raises(ValueError, match=svc.CODE_PLAN_OPTION_DUPLICATE):
        svc.link_plan_option(conn, 1, plan['id'], option['id'])


def test_关联不存在计划被拒(conn):
    option = svc.create_option(conn, 1, {'code': 'O1', 'name': '员工本人'})
    with pytest.raises(ValueError, match=svc.CODE_PLAN_NOT_FOUND):
        svc.link_plan_option(conn, 1, 999999, option['id'])


# ----------------------------------------------------------------------
# 组互斥解析
# ----------------------------------------------------------------------
def test_解析组具体法人优先于全法人(conn):
    legal = 7
    _group(conn, code='GLOBAL')
    specific = _group(conn, code='LE', legal_entity_id=legal)
    employment_id = _employment(conn, legal_entity_id=legal)

    row = svc.resolve_group(conn, 1, 100, employment_id, '2026-06-01')
    assert row['id'] == specific['id']


def test_解析组同口径重叠即歧义(conn):
    legal = 7
    _group(conn, code='LE_A', legal_entity_id=legal)
    _group(conn, code='LE_B', legal_entity_id=legal)
    employment_id = _employment(conn, legal_entity_id=legal)

    with pytest.raises(ValueError, match=svc.CODE_GROUP_AMBIGUOUS):
        svc.resolve_group(conn, 1, 100, employment_id, '2026-06-01')


def test_解析组无覆盖即未找到(conn):
    _group(conn, code='OLD', effective_to='2025-12-31')
    employment_id = _employment(conn, legal_entity_id=None)

    with pytest.raises(ValueError, match=svc.CODE_GROUP_NOT_FOUND):
        svc.resolve_group(conn, 1, 100, employment_id, '2026-06-01')


def test_解析组任职不存在或不属于该员工(conn):
    with pytest.raises(ValueError, match=svc.CODE_GROUP_NOT_FOUND):
        svc.resolve_group(conn, 1, 100, 999999, '2026-06-01')

    _group(conn, code='GLOBAL')
    employment_id = _employment(conn, employee_id=200)
    with pytest.raises(ValueError, match=svc.CODE_GROUP_NOT_FOUND):
        svc.resolve_group(conn, 1, 100, employment_id, '2026-06-01')


# ----------------------------------------------------------------------
# 薪资口径单点
# ----------------------------------------------------------------------
def test_解析薪资关系任职级(conn):
    employment_id = _employment(conn)
    profile_id = _profile(conn, employment_id=employment_id)

    row = svc.resolve_payroll_profile(conn, 1, employment_id, '2026-06-01')
    assert row['id'] == profile_id


def test_解析薪资关系零行即缺失(conn):
    employment_id = _employment(conn)
    _profile(conn, employment_id=employment_id, status='inactive')

    with pytest.raises(ValueError, match=svc.CODE_PROFILE_MISSING):
        svc.resolve_payroll_profile(conn, 1, employment_id, '2026-06-01')


def test_解析薪资关系多行即歧义(conn):
    employment_id = _employment(conn)
    _profile(conn, employment_id=employment_id)
    _profile(conn, employment_id=employment_id)

    with pytest.raises(ValueError, match=svc.CODE_PROFILE_AMBIGUOUS):
        svc.resolve_payroll_profile(conn, 1, employment_id, '2026-06-01')


def test_解析薪资关系回退员工级(conn):
    employment_id = _employment(conn, employee_id=100)
    profile_id = _profile(conn, employee_id=100, employment_id=None)

    row = svc.resolve_payroll_profile(conn, 1, employment_id, '2026-06-01')
    assert row['id'] == profile_id


# ----------------------------------------------------------------------
# 组内计划集
# ----------------------------------------------------------------------
def test_组有计划集时只见计划集内计划(conn):
    legal = 7
    group = _group(conn, code='LE', legal_entity_id=legal)
    program = svc.create_program(conn, 1, {
        'code': 'P1', 'name': '基础计划集', 'legal_entity_id': legal,
        'effective_from': '2026-01-01'})
    in_program = svc.create_plan(conn, 1, {
        'code': 'PL1', 'name': '医疗计划', 'program_id': program['id'],
        'effective_from': '2026-01-01'})
    svc.create_plan(conn, 1, {
        'code': 'PL_FREE', 'name': '孤立计划', 'effective_from': '2026-01-01'})
    option = svc.create_option(conn, 1, {'code': 'O1', 'name': '员工本人'})
    svc.link_plan_option(conn, 1, in_program['id'], option['id'],
                         is_default=True, sort_order=5)

    plans = svc.list_group_plans(conn, 1, group['id'], '2026-06-01')
    assert [plan['id'] for plan in plans] == [in_program['id']]
    assert plans[0]['is_plan_not_in_program'] is False
    assert [item['option_id'] for item in plans[0]['options']] == [option['id']]
    assert plans[0]['options'][0]['option_code'] == 'O1'


def test_组无计划集时只见PlanNotInProgram(conn):
    group = _group(conn, code='GLOBAL')
    free_plan = svc.create_plan(conn, 1, {
        'code': 'PL_FREE', 'name': '孤立计划', 'effective_from': '2026-01-01'})

    plans = svc.list_group_plans(conn, 1, group['id'], '2026-06-01')
    assert [plan['id'] for plan in plans] == [free_plan['id']]
    assert plans[0]['is_plan_not_in_program'] is True


def test_组不存在时列计划被拒(conn):
    with pytest.raises(ValueError, match=svc.CODE_GROUP_NOT_FOUND):
        svc.list_group_plans(conn, 1, 999999, '2026-06-01')