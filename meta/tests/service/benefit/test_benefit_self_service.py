# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 服务测试在内存库复用 v545 福利 DDL，并手写员工 / 任职 / 薪资档案 / 家属行构造场景。
"""[B5-T10] 员工福利自助服务：批量资格求值 / 窗口 / 本人参保 / 家属挂接。

依据: docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T10
  · list_available_plans：组解析 → 计划集 → 资格批量（组级 / 计划级一次 IN）
    → 开放窗口 → 已参保标记，全链路不逐计划回查（避免 N+1）；
  · enroll：补全 employee_id / employment_id / source=SELF_SERVICE 后走 create_draft；
  · 状态流转与家属挂接必须做归属校验（非本人参保一律按不存在处理）。
"""

import sqlite3

import pytest

from meta.migrations import v545__hcm_benefits_p0 as v545
from meta.services import benefit_plan_service as plan_service
from meta.services import benefit_self_service as svc
from meta.services.employee_self_service_service import SelfContext

EMPLOYMENT_DDL = """CREATE TABLE employment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER,
    person_id INTEGER,
    legal_entity_id INTEGER,
    employment_type VARCHAR(32),
    service_start_date DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'planned',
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
    from meta.tests import test_db_support as _tds
    connection = _tds.new_compat_conn('benefit_self_service.db')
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
def _employee(conn, employee_id=100, employment_pk=10, status='active'):
    conn.execute('INSERT INTO employees (id, name, employment_type, tenant_id) '
                 "VALUES (?, '张三', 'full_time', 1)", (employee_id,))
    conn.execute('INSERT INTO employment (id, employee_id, person_id, legal_entity_id, '
                 'employment_type, service_start_date, status, tenant_id) '
                 "VALUES (?, ?, 7, NULL, 'full_time', '2020-01-01', ?, 1)",
                 (employment_pk, employee_id, status))
    conn.execute('INSERT INTO employee_payroll_profiles (employee_id, employment_id, '
                 'pay_frequency, currency_id, base_amount, status, effective_from, '
                 "tenant_id) VALUES (?, ?, 'MONTHLY', 1, 8000, 'active', '2020-01-01', 1)",
                 (employee_id, employment_pk))


def _scenario(conn):
    """员工 100 / 任职 10 / 福利组 G1 / 计划 PL1 / 组级资格档案 / 开放窗口。"""
    _employee(conn)
    group = plan_service.create_group(conn, 1, {
        'code': 'G1', 'name': '默认组', 'pay_basis': 'BASE_SALARY',
        'effective_from': '2020-01-01'})
    plan = plan_service.create_plan(conn, 1, {
        'code': 'PL1', 'name': '医疗计划', 'effective_from': '2020-01-01'})
    conn.execute(
        'INSERT INTO benefit_options (code, name, coverage_target, status, tenant_id) '
        "VALUES ('O1', '员工+配偶', 'FAMILY', 'active', 1)")
    option_id = conn.execute(
        "SELECT id FROM benefit_options WHERE code = 'O1'").fetchone()[0]
    plan_service.link_plan_option(conn, 1, plan['id'], option_id, is_default=True)
    conn.execute(
        'INSERT INTO benefit_eligibility_profiles (code, name, benefit_group_id, '
        'benefit_plan_id, combine_logic, effective_from, status, tenant_id) '
        "VALUES ('EP1', '组级默认资格', ?, NULL, 'ALL', '2020-01-01', 'active', 1)",
        (group['id'],))
    window_id = conn.execute(
        'INSERT INTO benefit_enrollment_windows (code, name, window_type, '
        'benefit_group_id, starts_at, ends_at, allow_changes, status, tenant_id) '
        "VALUES ('W1', '年度参保窗口', 'OPEN_ENROLLMENT', ?, '2026-01-01', "
        "'2026-12-31', 1, 'OPEN', 1)", (group['id'],)).lastrowid
    conn.commit()
    return {'group': group, 'plan': plan, 'option_id': option_id,
            'window_id': window_id}


def _ctx(employee_id=100, employment_id=10, party_id=7):
    return SelfContext(
        user_id=1, party_id=party_id, employee_id=employee_id,
        employment_id=employment_id, primary_assignment_id=0,
        org_unit_id=0, legal_entity_id=1, employee_no='E100', name='张三')


def _raw_enrollment(conn, plan, *, status='ACTIVE', employee_id=100,
                    employment_id=10, group_id=1, effective_from='2026-01-01'):
    return conn.execute(
        'INSERT INTO benefit_enrollments (employee_id, employment_id, '
        'payroll_profile_id, benefit_group_id, plan_id, status, effective_from, '
        'tenant_id) VALUES (?, ?, 1, ?, ?, ?, ?, 1)',
        (employee_id, employment_id, group_id, plan['id'], status,
         effective_from)).lastrowid


def _dependent(conn, full_name='李四'):
    return conn.execute(
        'INSERT INTO dependents (person_id, full_name, relationship_code, birth_date, '
        'is_benefit_eligible, effective_start_date, effective_end_date, tenant_id) '
        "VALUES (7, ?, 'SPOUSE', '1995-01-01', 1, '2020-01-01', NULL, 1)",
        (full_name,)).lastrowid


# ----------------------------------------------------------------------
# 可参保计划
# ----------------------------------------------------------------------
def test_可参保计划含资格窗口与选项映射(conn):
    scene = _scenario(conn)
    data = svc.list_available_plans(conn, _ctx(), as_of='2026-03-01')

    assert data['as_of'] == '2026-03-01'
    assert data['benefit_group']['code'] == 'G1'
    assert data['window']['name'] == '年度参保窗口'
    assert len(data['plans']) == 1
    item = data['plans'][0]
    assert item['plan_code'] == 'PL1'
    assert item['eligible'] is True
    assert item['enrolled_status'] is None
    assert item['options'] == [
        {'id': scene['option_id'], 'code': 'O1', 'name': '员工+配偶',
         'coverage_target': 'FAMILY', 'is_default': 1}]


def test_已参保计划带状态标记(conn):
    scene = _scenario(conn)
    _raw_enrollment(conn, scene['plan'], status='SUBMITTED')
    data = svc.list_available_plans(conn, _ctx(), as_of='2026-03-01')
    assert data['plans'][0]['enrolled_status'] == 'SUBMITTED'


def test_无在职任职报错(conn):
    scene = _scenario(conn)
    conn.execute("UPDATE employment SET status = 'ended'")
    conn.commit()
    with pytest.raises(ValueError) as err:
        svc.list_available_plans(conn, _ctx(employment_id=None), as_of='2026-03-01')
    assert svc.CODE_NO_EMPLOYMENT in str(err.value)


def test_无生效福利组返回空清单(conn):
    scene = _scenario(conn)
    # 员工尚未纳入任何福利组属正常状态：返回空清单 + notice，而不是抛 400
    conn.execute("UPDATE benefit_groups SET effective_to = '2025-12-31'")
    conn.commit()
    data = svc.list_available_plans(conn, _ctx(), as_of='2026-03-01')
    assert data['plans'] == []
    assert data['benefit_group'] is None
    assert data['window'] is None
    assert data['notice'] == plan_service.CODE_GROUP_NOT_FOUND


def test_上下文任职id为员工id时按归属回落(conn):
    scene = _scenario(conn)
    # 平台 SelfContext.employment_id 可能与 employees.id 同值（100），
    # 归属校验不通过时回落到按 employee_id 查到的在职任职（10）。
    row = svc.enroll(conn, _ctx(employment_id=100),
                     {'plan_id': scene['plan']['id'], 'effective_from': '2026-01-01'})
    assert row['employment_id'] == 10


# ----------------------------------------------------------------------
# 参保与状态流转
# ----------------------------------------------------------------------
def test_自助参保落草稿且来源自助(conn):
    scene = _scenario(conn)
    row = svc.enroll(conn, _ctx(), {
        'plan_id': scene['plan']['id'], 'option_id': scene['option_id'],
        'effective_from': '2026-01-01', 'window_id': scene['window_id']})

    assert row['status'] == 'DRAFT'
    assert row['employee_id'] == 100
    assert row['employment_id'] == 10
    assert row['source'] == 'SELF_SERVICE'
    assert row['benefit_group_id'] == scene['group']['id']


def test_我的参保按生效期倒序(conn):
    scene = _scenario(conn)
    _raw_enrollment(conn, scene['plan'], status='ACTIVE',
                    effective_from='2026-01-01')
    _raw_enrollment(conn, scene['plan'], status='DRAFT',
                    effective_from='2026-06-01')
    rows = svc.list_my_enrollments(conn, _ctx())
    assert [row['effective_from'] for row in rows] == ['2026-06-01', '2026-01-01']
    assert rows[0]['plan_name'] == '医疗计划'


def test_提交与撤销本人参保(conn):
    scene = _scenario(conn)
    row = svc.enroll(conn, _ctx(), {
        'plan_id': scene['plan']['id'], 'effective_from': '2026-01-01'})
    assert svc.submit(conn, _ctx(), row['id'])['status'] == 'SUBMITTED'
    assert svc.cancel(conn, _ctx(), row['id'], '不想参保了')['status'] == 'CANCELLED'


def test_非本人参保不可操作(conn):
    scene = _scenario(conn)
    other = _raw_enrollment(conn, scene['plan'], status='DRAFT', employee_id=200)
    with pytest.raises(ValueError) as err:
        svc.submit(conn, _ctx(), other)
    assert svc.CODE_NOT_FOUND in str(err.value)


# ----------------------------------------------------------------------
# 家属
# ----------------------------------------------------------------------
def test_家属列表与挂接解绑(conn):
    scene = _scenario(conn)
    dependent_id = _dependent(conn)
    enrollment_id = _raw_enrollment(conn, scene['plan'], status='ACTIVE')
    conn.commit()

    rows = svc.list_dependents(conn, _ctx())
    assert [row['full_name'] for row in rows] == ['李四']

    svc.add_dependent(conn, _ctx(), enrollment_id, dependent_id)
    linked = conn.execute(
        'SELECT COUNT(*) FROM benefit_enrollment_dependents '
        'WHERE enrollment_id = ? AND dependent_id = ?',
        (enrollment_id, dependent_id)).fetchone()[0]
    assert linked == 1

    svc.remove_dependent(conn, _ctx(), enrollment_id, dependent_id)
    # 解绑为软删除：行保留、状态置 inactive
    status = conn.execute(
        'SELECT status FROM benefit_enrollment_dependents '
        'WHERE enrollment_id = ? AND dependent_id = ?',
        (enrollment_id, dependent_id)).fetchone()[0]
    assert status == 'inactive'


def test_非本人参保不可挂家属(conn):
    scene = _scenario(conn)
    dependent_id = _dependent(conn)
    other = _raw_enrollment(conn, scene['plan'], status='ACTIVE', employee_id=200)
    conn.commit()
    with pytest.raises(ValueError) as err:
        svc.add_dependent(conn, _ctx(), other, dependent_id)
    assert svc.CODE_NOT_FOUND in str(err.value)


# --- P2 PG 兼容（批 53）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
