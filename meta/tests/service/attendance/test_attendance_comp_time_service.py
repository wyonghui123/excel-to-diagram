# -*- coding: utf-8 -*-
"""[S4] HCM 考勤：attendance_comp_time_service 单元测试。

范围:
  · 余额读时 SUM 派生（空余额 = 0）
  · EARN/USE/EXPIRE/REVERSE 加权与 ADJUST 带符号
  · USE 余额不足拒绝 / 非法事件 / 非法分钟数
  · as_of 与 expire_date 过滤
  · use_comp_time 等价 USE 追加
"""
import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit


_SCHEMA = """
CREATE TABLE comp_time_ledgers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid VARCHAR(40),
    employee_id INTEGER NOT NULL,
    event_type VARCHAR(24) NOT NULL,
    minutes INTEGER NOT NULL,
    effective_date DATE,
    expire_date DATE,
    source_type VARCHAR(24) NOT NULL DEFAULT 'MANUAL',
    source_id INTEGER,
    remark VARCHAR(256),
    org_id INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
"""


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.executescript(_SCHEMA)
    yield c
    c.close()


from meta.services.attendance_comp_time_service import (  # noqa: E402
    append_comp_event,
    read_comp_balance,
    use_comp_time,
    EVENT_EARN, EVENT_USE, EVENT_EXPIRE, EVENT_ADJUST, EVENT_REVERSE,
    SOURCE_OVERTIME, SOURCE_REQUEST,
)

T = 1  # tenant_id
E = 100  # employee_id


def _ledger_count(conn):
    return conn.execute(
        'SELECT COUNT(*) FROM comp_time_ledgers WHERE tenant_id=?',
        (T,)).fetchone()[0]


# ---------------------------------------------------------------------------
# 余额读时派生
# ---------------------------------------------------------------------------

def test_balance_zero_when_empty(conn):
    assert read_comp_balance(conn, T, E) == 0
    assert read_comp_balance(conn, T, E, as_of='2026-01-01') == 0


def test_earn_and_use_weighted(conn):
    append_comp_event(conn, T, E, EVENT_EARN, 120,
                      effective_date='2026-01-01', source_type=SOURCE_OVERTIME)
    assert read_comp_balance(conn, T, E) == 120
    r = append_comp_event(conn, T, E, EVENT_USE, 30,
                          effective_date='2026-01-05', source_type=SOURCE_REQUEST)
    assert r['balance_after'] == 90
    assert read_comp_balance(conn, T, E) == 90


def test_use_rejected_when_insufficient(conn):
    append_comp_event(conn, T, E, EVENT_EARN, 60, effective_date='2026-01-01')
    with pytest.raises(ValueError) as exc:
        append_comp_event(conn, T, E, EVENT_USE, 61,
                          effective_date='2026-01-05')
    assert 'INSUFFICIENT_COMP_TIME' in str(exc.value)
    # 被拒绝的事件不得落库
    assert _ledger_count(conn) == 1


def test_use_before_earn_date_rejected(conn):
    # 获得事件在 02-01，使用事件日期在其之前 → 当日余额 0，拒绝
    append_comp_event(conn, T, E, EVENT_EARN, 60, effective_date='2026-02-01')
    with pytest.raises(ValueError) as exc:
        append_comp_event(conn, T, E, EVENT_USE, 10,
                          effective_date='2026-01-01')
    assert 'INSUFFICIENT_COMP_TIME' in str(exc.value)


def test_adjust_accepts_signed_minutes(conn):
    append_comp_event(conn, T, E, EVENT_EARN, 60, effective_date='2026-01-01')
    append_comp_event(conn, T, E, EVENT_ADJUST, -20,
                      effective_date='2026-01-02', remark='手工扣减')
    assert read_comp_balance(conn, T, E) == 40
    append_comp_event(conn, T, E, EVENT_ADJUST, 10,
                      effective_date='2026-01-03', remark='手工补发')
    assert read_comp_balance(conn, T, E) == 50


def test_expire_and_reverse_deduct_balance(conn):
    append_comp_event(conn, T, E, EVENT_EARN, 100, effective_date='2026-01-01')
    append_comp_event(conn, T, E, EVENT_EXPIRE, 30, effective_date='2026-03-01')
    append_comp_event(conn, T, E, EVENT_REVERSE, 20, effective_date='2026-03-02')
    assert read_comp_balance(conn, T, E) == 50


def test_as_of_and_expire_date_filter(conn):
    append_comp_event(conn, T, E, EVENT_EARN, 100, effective_date='2026-01-01')
    append_comp_event(conn, T, E, EVENT_EARN, 40,
                      effective_date='2026-01-01',
                      expire_date='2026-02-01')
    append_comp_event(conn, T, E, EVENT_EARN, 50, effective_date='2026-06-01')

    # 无 as_of：全部事件参与
    assert read_comp_balance(conn, T, E) == 190
    # 01-15：前两笔生效（第二笔尚未过期），第三笔未生效
    assert read_comp_balance(conn, T, E, as_of='2026-01-15') == 140
    # 03-01：第二笔已过期，第三笔未生效
    assert read_comp_balance(conn, T, E, as_of='2026-03-01') == 100
    # 07-01：第一笔 + 第三笔
    assert read_comp_balance(conn, T, E, as_of='2026-07-01') == 150


def test_invalid_event_type_rejected(conn):
    with pytest.raises(ValueError) as exc:
        append_comp_event(conn, T, E, 'GRANT', 10)
    assert 'INVALID_COMP_EVENT_TYPE' in str(exc.value)
    assert _ledger_count(conn) == 0


def test_invalid_minutes_rejected(conn):
    for minutes in (0, -5):
        with pytest.raises(ValueError) as exc:
            append_comp_event(conn, T, E, EVENT_EARN, minutes)
        assert 'INVALID_COMP_MINUTES' in str(exc.value)
    # ADJUST 允许负数，但不允许 0
    with pytest.raises(ValueError) as exc:
        append_comp_event(conn, T, E, EVENT_ADJUST, 0)
    assert 'INVALID_COMP_MINUTES' in str(exc.value)
    assert _ledger_count(conn) == 0


def test_use_comp_time_wrapper(conn):
    append_comp_event(conn, T, E, EVENT_EARN, 120, effective_date='2026-01-01')
    r = use_comp_time(conn, T, E, 45, '2026-01-10',
                      source_type=SOURCE_REQUEST, source_id=777,
                      remark='请假抵扣')
    assert r['balance_after'] == 75
    row = conn.execute(
        'SELECT event_type, minutes, source_type, source_id, remark '
        'FROM comp_time_ledgers WHERE id=?', (r['ledger_id'],)).fetchone()
    assert row == ('USE', 45, 'REQUEST', 777, '请假抵扣')
    assert read_comp_balance(conn, T, E, as_of='2026-01-10') == 75


def test_append_defaults_effective_date_today(conn):
    from datetime import date
    r = append_comp_event(conn, T, E, EVENT_EARN, 5)
    row = conn.execute(
        'SELECT effective_date FROM comp_time_ledgers WHERE id=?',
        (r['ledger_id'],)).fetchone()
    assert row[0] == date.today().isoformat()
    assert r['balance_after'] == 5


def test_balance_tenant_isolation(conn):
    append_comp_event(conn, 1, E, EVENT_EARN, 10)
    append_comp_event(conn, 2, E, EVENT_EARN, 20)
    assert read_comp_balance(conn, 1, E) == 10
    assert read_comp_balance(conn, 2, E) == 20

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
