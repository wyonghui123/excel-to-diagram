# -*- coding: utf-8 -*-
"""[P1 §11] 服务层事件发布：emit_platform_event 单元测试。

覆盖:
  · 无 event_outbox 表（单测 fixture / 裁剪库）→ 短路返回 None，不阻断业务写
  · 有表 → 以 app_id='platform' 入队，payload 快照正确
  · dedupe_suffix → 同一业务键幂等返回既有 event_id
  · 非法事件名 → EventContractError（fail-closed）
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

from meta.core.event_outbox import (  # noqa: E402
    OUTBOX_DDL,
    EventContractError,
    emit_platform_event,
)


def _conn():
    return _p2_mem_conn()


def test_no_table_short_circuit():
    conn = _conn()
    assert emit_platform_event(
        conn, 'attendance.punch_recorded', 'attendance_punch_record', 1,
        {'employee_id': 100},
    ) is None
    assert conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name='event_outbox'"
    ).fetchone()[0] == 0


def test_enqueues_with_platform_app():
    conn = _conn()
    conn.execute(OUTBOX_DDL)
    event_id = emit_platform_event(
        conn, 'attendance.punch_recorded', 'attendance_punch_record', 7,
        {'employee_id': 100, 'status': 'VALID'},
    )
    assert event_id and event_id.startswith('evt-')

    row = conn.execute(
        'SELECT event_id, event_name, source_app, entity, entity_id, status, payload '
        'FROM event_outbox'
    ).fetchone()
    assert row[0] == event_id
    assert row[1] == 'attendance.punch_recorded'
    assert row[2] == 'platform'
    assert row[3] == 'attendance_punch_record'
    assert row[4] == 7
    assert row[5] == 'pending'
    assert '"employee_id": 100' in row[6]


def test_dedupe_suffix_idempotent():
    conn = _conn()
    conn.execute(OUTBOX_DDL)
    first = emit_platform_event(
        conn, 'attendance.daily_result_calculated', 'attendance_daily_result', 3,
        {'employee_id': 100}, dedupe_suffix=5,
    )
    second = emit_platform_event(
        conn, 'attendance.daily_result_calculated', 'attendance_daily_result', 3,
        {'employee_id': 100}, dedupe_suffix=5,
    )
    assert first and second == first
    assert conn.execute('SELECT COUNT(*) FROM event_outbox').fetchone()[0] == 1


def test_without_dedupe_suffix_allows_repeat():
    conn = _conn()
    conn.execute(OUTBOX_DDL)
    emit_platform_event(
        conn, 'attendance.daily_result_calculated', 'attendance_daily_result', 3, {})
    emit_platform_event(
        conn, 'attendance.daily_result_calculated', 'attendance_daily_result', 3, {})
    assert conn.execute('SELECT COUNT(*) FROM event_outbox').fetchone()[0] == 2


def test_invalid_event_name_raises():
    conn = _conn()
    conn.execute(OUTBOX_DDL)
    with pytest.raises(EventContractError):
        emit_platform_event(conn, 'not-an-event', 'x', 1, {})

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
