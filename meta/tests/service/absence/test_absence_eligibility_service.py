# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例在临时库手写最小资格/计划/雇佣表夹具，直接验证评估服务口径。
"""[P1 T07] 假期资格评估服务（absence_eligibility_service）单元测试。"""
import json
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import absence_eligibility_service as svc
from meta.tests import test_db_support as _tds

TENANT = 1
EMP = 100

_BASE_SCHEMA = """
CREATE TABLE employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    hire_date DATE,
    work_start_date DATE,
    termination_date DATE,
    org_id INTEGER
);
CREATE TABLE employment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL
);
CREATE TABLE assignment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employment_id INTEGER NOT NULL,
    org_unit_id INTEGER,
    fte REAL,
    is_primary INTEGER DEFAULT 0,
    status VARCHAR(16) DEFAULT 'active',
    effective_start_date DATE,
    effective_end_date DATE
);
CREATE TABLE absence_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY'
);
CREATE TABLE absence_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    absence_type_id INTEGER NOT NULL,
    eligibility_profile_id INTEGER,
    eligibility_scope TEXT,
    effective_from DATE,
    effective_to DATE
);
CREATE TABLE absence_eligibility_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40),
    name VARCHAR(128),
    org_id INTEGER,
    min_service_days INTEGER,
    max_service_days INTEGER,
    min_weekly_hours REAL,
    max_weekly_hours REAL,
    gender_limit VARCHAR(16) NOT NULL DEFAULT 'ANY',
    effective_from DATE,
    effective_to DATE,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
);
"""


@pytest.fixture
def conn():
    c = _tds.new_compat_conn()
    c.executescript(_BASE_SCHEMA)
    c.execute(
        "INSERT INTO employees (id, tenant_id, hire_date, org_id) "
        "VALUES (100, 1, '2026-01-01', 10)")
    c.execute("INSERT INTO employment (id, tenant_id, employee_id) VALUES (1, 1, 100)")
    c.execute(
        "INSERT INTO assignment (id, tenant_id, employment_id, org_unit_id, fte, "
        " is_primary, status) VALUES (1, 1, 1, 10, 1.0, 1, 'active')")
    c.execute("INSERT INTO absence_types (id, tenant_id, unit) VALUES (1, 1, 'DAY')")
    c.commit()
    yield c
    c.close()


def _add_profile(conn, **kwargs):
    fields = {
        'code': 'PROF-1', 'name': '资格条件', 'org_id': None,
        'min_service_days': None, 'max_service_days': None,
        'min_weekly_hours': None, 'max_weekly_hours': None,
        'gender_limit': 'ANY', 'effective_from': None, 'effective_to': None,
        'status': 'active',
    }
    fields.update(kwargs)
    cur = conn.execute(
        'INSERT INTO absence_eligibility_profiles '
        '(tenant_id, code, name, org_id, min_service_days, max_service_days, '
        ' min_weekly_hours, max_weekly_hours, gender_limit, effective_from, '
        ' effective_to, status) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (fields['code'], fields['name'], fields['org_id'],
         fields['min_service_days'], fields['max_service_days'],
         fields['min_weekly_hours'], fields['max_weekly_hours'],
         fields['gender_limit'], fields['effective_from'],
         fields['effective_to'], fields['status']))
    return cur.lastrowid


def _add_plan(conn, *, profile_id=None, scope=None, absence_type_id=1,
              effective_from=None, effective_to=None, code='PLAN-1'):
    cur = conn.execute(
        'INSERT INTO absence_plans '
        '(tenant_id, code, absence_type_id, eligibility_profile_id, '
        ' eligibility_scope, effective_from, effective_to) '
        'VALUES (1, ?, ?, ?, ?, ?, ?)',
        (code, absence_type_id, profile_id,
         json.dumps(scope) if scope is not None else None,
         effective_from, effective_to))
    return cur.lastrowid


# ---------------------------------------------------------------------------
# 1) 资格条件评估
# ---------------------------------------------------------------------------

def test_load_profile_missing_raises(conn):
    with pytest.raises(ValueError, match='ABSENCE_ELIGIBILITY_PROFILE_NOT_FOUND'):
        svc.load_profile(conn, TENANT, 404)


def test_evaluate_eligibility_basic_pass(conn):
    profile_id = _add_profile(conn)
    result = svc.evaluate_eligibility(conn, TENANT, profile_id, EMP, '2026-03-15')
    assert result['eligible'] is True
    assert result['reasons'] == []
    assert result['profile']['code'] == 'PROF-1'


def test_evaluate_profile_inactive_and_not_effective(conn):
    inactive_id = _add_profile(conn, code='PROF-OFF', status='inactive')
    result = svc.evaluate_eligibility(conn, TENANT, inactive_id, EMP, '2026-03-15')
    assert result['eligible'] is False
    assert 'PROFILE_INACTIVE' in result['reasons']

    expired_id = _add_profile(
        conn, code='PROF-EXP', effective_from='2026-01-01', effective_to='2026-01-31')
    result = svc.evaluate_eligibility(conn, TENANT, expired_id, EMP, '2026-03-15')
    assert result['eligible'] is False
    assert 'PROFILE_NOT_EFFECTIVE' in result['reasons']


def test_evaluate_profile_org_mismatch(conn):
    profile_id = _add_profile(conn, org_id=99)
    result = svc.evaluate_eligibility(conn, TENANT, profile_id, EMP, '2026-03-15')
    assert result['reasons'] == ['OUT_OF_ORG']


def test_evaluate_profile_service_days_bounds(conn):
    below_id = _add_profile(conn, code='PROF-LOW', min_service_days=5000)
    result = svc.evaluate_eligibility(conn, TENANT, below_id, EMP, '2026-03-15')
    assert result['reasons'] == ['SERVICE_DAYS_BELOW_MIN']

    above_id = _add_profile(conn, code='PROF-HIGH', max_service_days=10)
    result = svc.evaluate_eligibility(conn, TENANT, above_id, EMP, '2026-03-15')
    assert result['reasons'] == ['SERVICE_DAYS_ABOVE_MAX']


def test_evaluate_profile_weekly_hours_bounds(conn):
    # fte=1.0 → 周工时 40
    below_id = _add_profile(conn, code='PROF-WLOW', min_weekly_hours=50)
    result = svc.evaluate_eligibility(conn, TENANT, below_id, EMP, '2026-03-15')
    assert result['reasons'] == ['WEEKLY_HOURS_BELOW_MIN']

    above_id = _add_profile(conn, code='PROF-WHIGH', max_weekly_hours=30)
    result = svc.evaluate_eligibility(conn, TENANT, above_id, EMP, '2026-03-15')
    assert result['reasons'] == ['WEEKLY_HOURS_ABOVE_MAX']

    conn.execute('UPDATE assignment SET fte = NULL WHERE id = 1')
    unknown_id = _add_profile(conn, code='PROF-WUNK', min_weekly_hours=10)
    result = svc.evaluate_eligibility(conn, TENANT, unknown_id, EMP, '2026-03-15')
    assert result['reasons'] == ['WEEKLY_HOURS_UNKNOWN']


def test_evaluate_profile_gender_fail_closed(conn):
    profile_id = _add_profile(conn, gender_limit='FEMALE')
    result = svc.evaluate_eligibility(conn, TENANT, profile_id, EMP, '2026-03-15')
    assert result['eligible'] is False
    assert result['reasons'] == ['GENDER_UNKNOWN']


def test_evaluate_eligibility_employee_missing(conn):
    profile_id = _add_profile(conn)
    result = svc.evaluate_eligibility(conn, TENANT, profile_id, 404, '2026-03-15')
    assert result['eligible'] is False
    assert result['reasons'] == ['EMPLOYEE_NOT_FOUND']


# ---------------------------------------------------------------------------
# 2) 计划资格评估
# ---------------------------------------------------------------------------

def test_plan_eligibility_profile_source(conn):
    profile_id = _add_profile(conn, min_service_days=30)
    plan_id = _add_plan(conn, profile_id=profile_id)
    result = svc.evaluate_plan_eligibility(conn, TENANT, plan_id, EMP, '2026-03-15')
    assert result['source'] == 'PROFILE'
    assert result['eligible'] is True


def test_plan_eligibility_profile_rejected(conn):
    profile_id = _add_profile(conn, min_service_days=9999)
    plan_id = _add_plan(conn, profile_id=profile_id)
    result = svc.evaluate_plan_eligibility(conn, TENANT, plan_id, EMP, '2026-03-15')
    assert result['eligible'] is False
    assert 'SERVICE_DAYS_BELOW_MIN' in result['reasons']


def test_plan_eligibility_legacy_scope_fallback(conn):
    plan_id = _add_plan(conn, scope={'org_ids': [99], 'min_service_days': 0})
    result = svc.evaluate_plan_eligibility(conn, TENANT, plan_id, EMP, '2026-03-15')
    assert result['source'] == 'LEGACY_SCOPE'
    assert result['eligible'] is False
    assert 'LEGACY_OUT_OF_SCOPE' in result['reasons']

    ok_plan = _add_plan(
        conn, code='PLAN-2', scope={'org_ids': [10], 'min_service_days': 0})
    result = svc.evaluate_plan_eligibility(conn, TENANT, ok_plan, EMP, '2026-03-15')
    assert result['eligible'] is True


def test_plan_eligibility_none_scope_allows_all(conn):
    plan_id = _add_plan(conn)
    result = svc.evaluate_plan_eligibility(conn, TENANT, plan_id, EMP, '2026-03-15')
    assert result['source'] == 'NONE'
    assert result['eligible'] is True


def test_plan_eligibility_plan_not_found(conn):
    with pytest.raises(ValueError, match='ABSENCE_PLAN_NOT_FOUND'):
        svc.evaluate_plan_eligibility(conn, TENANT, 404, EMP, '2026-03-15')


def test_plan_eligibility_type_and_unit_mismatch(conn):
    plan_id = _add_plan(conn)
    with pytest.raises(ValueError, match='ABSENCE_PLAN_TYPE_MISMATCH'):
        svc.evaluate_plan_eligibility(
            conn, TENANT, plan_id, EMP, '2026-03-15', absence_type_id=2)
    with pytest.raises(ValueError, match='ABSENCE_UNIT_MISMATCH'):
        svc.evaluate_plan_eligibility(
            conn, TENANT, plan_id, EMP, '2026-03-15', unit='HOUR')


def test_plan_eligibility_not_effective(conn):
    plan_id = _add_plan(
        conn, effective_from='2026-01-01', effective_to='2026-01-31')
    result = svc.evaluate_plan_eligibility(conn, TENANT, plan_id, EMP, '2026-03-15')
    assert result['eligible'] is False
    assert 'PLAN_NOT_EFFECTIVE' in result['reasons']
