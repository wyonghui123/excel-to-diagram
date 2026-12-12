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

import sqlite3

import pytest

from meta.services.absence_reason_service import validate_reason_reference
from meta.services.attendance_approval_service import submit_absence_request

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
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    org_id INTEGER,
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
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    updated_at DATETIME,
    FOREIGN KEY (reason_id) REFERENCES absence_reasons(id)
);
"""


@pytest.fixture
def conn():
    c = sqlite3.connect(':memory:')
    c.executescript(_SCHEMA)
    c.executemany(
        'INSERT INTO absence_reasons '
        '(id, tenant_id, code, name, absence_type_id, status) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        [
            (1, 1, 'ANNUAL_PERSONAL', '年假-个人事务', 1, 'ACTIVE'),
            (2, 1, 'SICK_FAMILY', '病假-家属陪护', 2, 'ACTIVE'),
            (3, 1, 'ANNUAL_OLD', '年假-已停用', 1, 'INACTIVE'),
            (4, 1, 'COMMON_TRAFFIC', '通用-交通事故', None, 'ACTIVE'),
            (5, 2, 'ANNUAL_OTHER_TENANT', '年假-他租户', 1, 'ACTIVE'),
        ],
    )
    c.executemany(
        'INSERT INTO absence_requests '
        '(id, tenant_id, employee_id, absence_type_id, reason_id, status) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        [
            (10, 1, 100, 1, 1, 'DRAFT'),
            (11, 1, 100, 1, 2, 'DRAFT'),
            (12, 1, 100, 1, 3, 'DRAFT'),
            (13, 1, 100, 1, 4, 'DRAFT'),
            (14, 1, 100, 1, 5, 'DRAFT'),
            (15, 1, 100, 1, None, 'DRAFT'),
        ],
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


@pytest.mark.parametrize('empty', [None, 0])
def test_未选原因直接返回空(conn, empty):
    assert validate_reason_reference(conn, TENANT, empty, 1) is None


# ---------------------------------------------------------------------------
# 提交入口接入（pre_check）
# ---------------------------------------------------------------------------

def test_提交时放行合法原因(conn):
    result = submit_absence_request(conn, TENANT, 10)
    assert result['new_status'] == 'SUBMITTED'
    assert result['already_applied'] is False
    assert _status(conn, 10) == 'SUBMITTED'


def test_提交时拦截跨类型原因(conn):
    with pytest.raises(ValueError, match='ABSENCE_REASON_TYPE_MISMATCH'):
        submit_absence_request(conn, TENANT, 11)
    assert _status(conn, 11) == 'DRAFT'


def test_提交时拦截停用原因(conn):
    with pytest.raises(ValueError, match='ABSENCE_REASON_INACTIVE'):
        submit_absence_request(conn, TENANT, 12)
    assert _status(conn, 12) == 'DRAFT'


def test_提交时放行未选原因(conn):
    assert submit_absence_request(conn, TENANT, 15)['new_status'] == 'SUBMITTED'


def test_已提交幂等分支不重复校验(conn):
    submit_absence_request(conn, TENANT, 10)
    conn.execute(
        "UPDATE absence_reasons SET status='INACTIVE' WHERE id=1")
    result = submit_absence_request(conn, TENANT, 10)
    assert result['already_applied'] is True
    assert _status(conn, 10) == 'SUBMITTED'