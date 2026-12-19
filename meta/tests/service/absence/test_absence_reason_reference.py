# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例在内存库手写最小 DDL 构造 absence_reasons / absence_requests 夹具。
"""[R1-T2] 请假原因字典引用校验：validate_reason_reference + 提交入口接入。

依据: docs/specs/spec-hcm-attendance-residuals-2026-12-11.md §1.5 T2 / §1.7

范围:
  · 同类型原因通过；通用原因（无 absence_type_id）对任意类型通过
  · 跨类型拒绝 ABSENCE_REASON_TYPE_MISMATCH
  · 停用拒绝 ABSENCE_REASON_INACTIVE；不存在 / 跨租户 ABSENCE_REASON_NOT_FOUND
  · reason_id 为空合法（历史数据不报错，SSOT-3 不落 reason_valid）
  · 提交动作接入校验：非法原因不推进状态；已提交幂等分支不重复校验
"""

import pytest

from meta.services.absence_reason_service import validate_reason_reference
from meta.services.attendance_approval_service import submit_absence_request
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

TENANT = 1

_SCHEMA = """
CREATE TABLE absence_reasons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    absence_type_id INTEGER,
    sort_order INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    org_id INTEGER,
    effective_from DATE,
    effective_to DATE,
    created_at DATETIME,
    updated_at DATETIME,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
);

CREATE TABLE absence_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    absence_type_id INTEGER NOT NULL,
    reason_id INTEGER,
    reason VARCHAR(500),
    plan_id INTEGER,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY',
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    start_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (reason_id) REFERENCES absence_reasons(id)
);

CREATE TABLE absence_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY'
);

CREATE TABLE employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    hire_date DATE,
    work_start_date DATE,
    termination_date DATE,
    org_id INTEGER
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

CREATE TABLE absence_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40),
    absence_type_id INTEGER NOT NULL,
    eligibility_profile_id INTEGER,
    eligibility_scope TEXT,
    effective_from DATE,
    effective_to DATE
);
"""


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.executescript(_SCHEMA)
    c.executemany(
        'INSERT INTO absence_reasons '
        '(id, tenant_id, code, name, absence_type_id, status) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        [
            (1, 1, 'ANNUAL_PERSONAL', '年假-个人事务', 1, 'active'),
            (2, 1, 'SICK_FAMILY', '病假-家属陪护', 2, 'active'),
            (3, 1, 'ANNUAL_OLD', '年假-已停用', 1, 'inactive'),
            (4, 1, 'COMMON_TRAFFIC', '通用-交通事故', None, 'active'),
            (5, 2, 'ANNUAL_OTHER_TENANT', '年假-他租户', 1, 'active'),
        ],
    )
    c.executemany(
        'INSERT INTO absence_reasons '
        '(id, tenant_id, code, name, absence_type_id, status, effective_from, effective_to) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [
            (6, 1, 'ANNUAL_EXPIRED', '年假-已过期', 1, 'active', '2025-01-01', '2025-12-31'),
            (7, 1, 'ANNUAL_FUTURE', '年假-未生效', 1, 'active', '2027-01-01', None),
        ],
    )
    c.executemany(
        'INSERT INTO absence_requests '
        '(id, tenant_id, employee_id, absence_type_id, reason_id, status) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        [
            (10, 1, 100, 1, 1, 'draft'),
            (11, 1, 100, 1, 2, 'draft'),
            (12, 1, 100, 1, 3, 'draft'),
            (13, 1, 100, 1, 4, 'draft'),
            (14, 1, 100, 1, 5, 'draft'),
            (15, 1, 100, 1, None, 'draft'),
            (16, 1, 100, 1, 6, 'draft'),
        ],
    )
    c.execute(
        "UPDATE absence_requests SET start_at = '2026-12-10T09:00:00' WHERE id IN (10, 16)")
    c.executemany(
        'INSERT INTO absence_types (id, tenant_id, unit) VALUES (?, ?, ?)',
        [(1, 1, 'DAY'), (2, 1, 'HOUR')],
    )
    c.execute(
        "INSERT INTO employees (id, tenant_id, hire_date, org_id) "
        "VALUES (100, 1, '2020-01-01', 10)")
    c.executemany(
        'INSERT INTO absence_eligibility_profiles '
        '(id, tenant_id, code, name, min_service_days, status) VALUES (?, ?, ?, ?, ?, ?)',
        [(1, 1, 'PROF-LONG', '长期司龄', 9999, 'active'),
         (2, 1, 'PROF-OPEN', '全员', 0, 'active')],
    )
    c.executemany(
        'INSERT INTO absence_plans '
        '(id, tenant_id, code, absence_type_id, eligibility_profile_id) '
        'VALUES (?, ?, ?, ?, ?)',
        [(1, 1, 'PLAN-REJECT', 1, 1),
         (2, 1, 'PLAN-OK', 1, 2),
         (3, 1, 'PLAN-TYPE2', 2, 2)],
    )
    c.executemany(
        'INSERT INTO absence_requests '
        '(id, tenant_id, employee_id, absence_type_id, plan_id, unit, status, start_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [(17, 1, 100, 1, 1, 'DAY', 'draft', '2026-12-10T09:00:00'),
         (18, 1, 100, 1, 2, 'DAY', 'draft', '2026-12-10T09:00:00'),
         (19, 1, 100, 1, 3, 'DAY', 'draft', '2026-12-10T09:00:00')],
    )
    c.commit()
    yield c
    c.close()


def _status(conn, request_id):
    row = conn.execute(
        'SELECT status FROM absence_requests WHERE id=?', (request_id,)
    ).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------------------
# 纯校验
# ---------------------------------------------------------------------------

def test_同类型原因通过(conn):
    reason = validate_reason_reference(conn, TENANT, 1, 1)
    assert reason['code'] == 'ANNUAL_PERSONAL'
    assert reason['absence_type_id'] == 1


def test_通用原因对任意类型通过(conn):
    reason = validate_reason_reference(conn, TENANT, 4, 2)
    assert reason['id'] == 4
    assert reason['absence_type_id'] is None


def test_未传申请类型时跳过一致性校验(conn):
    assert validate_reason_reference(conn, TENANT, 2)['id'] == 2


def test_跨类型原因拒绝(conn):
    with pytest.raises(ValueError, match='ABSENCE_REASON_TYPE_MISMATCH'):
        validate_reason_reference(conn, TENANT, 2, 1)


def test_停用原因拒绝(conn):
    with pytest.raises(ValueError, match='ABSENCE_REASON_INACTIVE'):
        validate_reason_reference(conn, TENANT, 3, 1)


def test_跨租户视为不存在(conn):
    with pytest.raises(ValueError, match='ABSENCE_REASON_NOT_FOUND'):
        validate_reason_reference(conn, TENANT, 5, 1)


def test_过期原因按业务日期拒绝(conn):
    with pytest.raises(ValueError, match='ABSENCE_REASON_NOT_EFFECTIVE'):
        validate_reason_reference(conn, TENANT, 6, 1, work_date='2026-12-10')
    assert validate_reason_reference(
        conn, TENANT, 6, 1, work_date='2025-06-01')['id'] == 6


def test_未生效原因按业务日期拒绝(conn):
    with pytest.raises(ValueError, match='ABSENCE_REASON_NOT_EFFECTIVE'):
        validate_reason_reference(conn, TENANT, 7, 1, work_date='2026-12-10')
    assert validate_reason_reference(
        conn, TENANT, 7, 1, work_date='2027-01-05')['id'] == 7


@pytest.mark.parametrize('empty', [None, 0])
def test_未选原因直接返回空(conn, empty):
    assert validate_reason_reference(conn, TENANT, empty, 1) is None


# ---------------------------------------------------------------------------
# 提交入口接入（pre_check）
# ---------------------------------------------------------------------------

def test_提交时放行合法原因(conn):
    result = submit_absence_request(conn, TENANT, 10)
    assert result['new_status'] == 'submitted'
    assert result['already_applied'] is False
    assert _status(conn, 10) == 'submitted'


def test_提交时拦截跨类型原因(conn):
    with pytest.raises(ValueError, match='ABSENCE_REASON_TYPE_MISMATCH'):
        submit_absence_request(conn, TENANT, 11)
    assert _status(conn, 11) == 'draft'


def test_提交时拦截停用原因(conn):
    with pytest.raises(ValueError, match='ABSENCE_REASON_INACTIVE'):
        submit_absence_request(conn, TENANT, 12)
    assert _status(conn, 12) == 'draft'


def test_提交时拦截过期原因(conn):
    with pytest.raises(ValueError, match='ABSENCE_REASON_NOT_EFFECTIVE'):
        submit_absence_request(conn, TENANT, 16)
    assert _status(conn, 16) == 'draft'


def test_提交时拦截不符合资格条件的计划(conn):
    with pytest.raises(ValueError, match='ABSENCE_ELIGIBILITY_REJECTED'):
        submit_absence_request(conn, TENANT, 17)
    assert _status(conn, 17) == 'draft'


def test_提交时满足资格条件通过(conn):
    assert submit_absence_request(conn, TENANT, 18)['new_status'] == 'submitted'


def test_提交时计划与假别类型不一致拒绝(conn):
    with pytest.raises(ValueError, match='ABSENCE_PLAN_TYPE_MISMATCH'):
        submit_absence_request(conn, TENANT, 19)
    assert _status(conn, 19) == 'draft'


def test_提交时放行未选原因(conn):
    assert submit_absence_request(conn, TENANT, 15)['new_status'] == 'submitted'


def test_已提交幂等分支不重复校验(conn):
    submit_absence_request(conn, TENANT, 10)
    conn.execute(
        "UPDATE absence_reasons SET status='inactive' WHERE id=1")
    result = submit_absence_request(conn, TENANT, 10)
    assert result['already_applied'] is True
    assert _status(conn, 10) == 'submitted'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
