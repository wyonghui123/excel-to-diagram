# -*- coding: utf-8 -*-
"""[Phase A5] HCM 换班 / 开放班次 + 排班合规校验 单元测试。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.3 L216 / §4.2 L456 / §6.5

范围:
  · SWAP: 提交 → 对方确认 → 审批通过 → 两条排班互换 employee_id 且 source=SWAP
  · OPEN: 提交直送审批 → 审批通过 → 源排班改派给认领人
  · 审批生效前复用 validate_assignment 校验最小班间休息 / 周计划工时上限
  · 发布链路同一套校验（DRAFT → PUBLISHED 时拦截不合规排班）
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit


_SCHEMA = """
CREATE TABLE shifts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    start_time VARCHAR(5) NOT NULL, end_time VARCHAR(5) NOT NULL,
    crosses_midnight INTEGER NOT NULL DEFAULT 0,
    break_minutes INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE attendance_work_time_systems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    min_rest_minutes INTEGER NOT NULL DEFAULT 660,
    max_weekly_minutes INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE attendance_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    work_time_system_id INTEGER
);

CREATE TABLE attendance_group_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    group_id INTEGER NOT NULL, employee_id INTEGER NOT NULL,
    scope_type VARCHAR(16) NOT NULL,
    effective_from DATETIME, effective_to DATETIME
);

CREATE TABLE attendance_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    group_id INTEGER NOT NULL, shift_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1, pattern_id INTEGER,
    planned_start DATETIME, planned_end DATETIME,
    break_minutes INTEGER NOT NULL DEFAULT 0,
    source VARCHAR(16) NOT NULL DEFAULT 'PATTERN',
    published_at DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    updated_at DATETIME
);

CREATE TABLE attendance_shift_swaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    request_type VARCHAR(16) NOT NULL DEFAULT 'SWAP',
    requester_employee_id INTEGER NOT NULL,
    target_employee_id INTEGER,
    work_date DATETIME,
    shift_id INTEGER,
    seq INTEGER NOT NULL DEFAULT 1,
    source_schedule_id INTEGER NOT NULL,
    target_schedule_id INTEGER,
    reason VARCHAR(500),
    status VARCHAR(16) NOT NULL,
    peer_confirmed_at DATETIME,
    approver_id INTEGER,
    approved_at DATETIME,
    applied_at DATETIME,
    org_id INTEGER,
    updated_at DATETIME
);
"""


@pytest.fixture
def conn():
    c = _tds.new_compat_conn()
    c.executescript(_SCHEMA)
    c.execute("INSERT INTO shifts (tenant_id, code, name, start_time, end_time, "
              "break_minutes) VALUES (1, 'S1', '早班', '09:00', '18:00', 60)")
    c.execute("INSERT INTO shifts (tenant_id, code, name, start_time, end_time, "
              "break_minutes) VALUES (1, 'S2', '晚班', '14:00', '22:00', 60)")
    c.execute("INSERT INTO attendance_work_time_systems "
              "(tenant_id, code, name, min_rest_minutes, max_weekly_minutes) "
              "VALUES (1, 'WS1', '标准', 660, 0)")
    c.execute("INSERT INTO attendance_groups (tenant_id, code, name, "
              "work_time_system_id) VALUES (1, 'G1', '考勤组', 1)")
    c.commit()
    yield c
    c.close()


from meta.services.attendance_schedule_generator import (  # noqa: E402
    batch_insert_schedules,
    generate_schedules_from_pattern,
    publish_schedule,
    validate_assignment,
)
from meta.services.attendance_shift_swap_service import (  # noqa: E402
    approve_request,
    cancel_request,
    confirm_peer,
    reject_request,
    submit_request,
)
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


# ---------------------------------------------------------------------------
# 脚手架
# ---------------------------------------------------------------------------

def _add_shift_rule(c, employee_id, work_date, start, end, seq=1, shift_id=1,
                    status='PUBLISHED', break_minutes=60):
    cur = c.execute(
        'INSERT INTO attendance_schedules (tenant_id, employee_id, work_date, group_id, '
        'shift_id, seq, planned_start, planned_end, break_minutes, source, status) '
        "VALUES (1, ?, ?, 1, ?, ?, ?, ?, ?, 'PATTERN', ?)",
        (employee_id, work_date, shift_id, seq,
         '%sT%s:00' % (work_date, start), '%sT%s:00' % (work_date, end),
         break_minutes, status),
    )
    return cur.lastrowid


def _add_request(c, request_type='SWAP', requester=100, target=None,
                 source_schedule_id=1, target_schedule_id=None,
                 work_date='2026-12-07', status='draft'):
    cur = c.execute(
        'INSERT INTO attendance_shift_swaps (tenant_id, request_type, '
        'requester_employee_id, target_employee_id, work_date, shift_id, seq, '
        'source_schedule_id, target_schedule_id, status) '
        "VALUES (1, ?, ?, ?, ?, 1, 1, ?, ?, ?)",
        (request_type, requester, target, work_date, source_schedule_id,
         target_schedule_id, status),
    )
    return cur.lastrowid


# ---------------------------------------------------------------------------
# SWAP 主链路
# ---------------------------------------------------------------------------

def test_submit_swap_backfills_snapshot_and_moves_to_pending_peer(conn):
    src = _add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')
    tgt = _add_shift_rule(conn, 200, '2026-12-07', '09:00', '18:00')
    rid = _add_request(conn, 'SWAP', 100, 200, src, tgt, status='draft')

    result = submit_request(conn, 1, rid)
    assert result['new_status'] == 'pending_peer'

    row = conn.execute(
        'SELECT work_date, shift_id, seq, status FROM attendance_shift_swaps WHERE id=?',
        (rid,)).fetchone()
    assert row[0] == '2026-12-07'
    assert row[1] == 1
    assert row[2] == 1
    assert row[3] == 'pending_peer'


def test_submit_swap_requires_published_target(conn):
    src = _add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')
    tgt = _add_shift_rule(conn, 200, '2026-12-07', '09:00', '18:00', status='DRAFT')
    rid = _add_request(conn, 'SWAP', 100, 200, src, tgt)

    with pytest.raises(ValueError) as exc:
        submit_request(conn, 1, rid)
    assert 'TARGET_SCHEDULE_INVALID' in str(exc.value)


def test_confirm_peer_rejects_other_employee(conn):
    src = _add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')
    tgt = _add_shift_rule(conn, 200, '2026-12-07', '09:00', '18:00')
    rid = _add_request(conn, 'SWAP', 100, 200, src, tgt)
    submit_request(conn, 1, rid)

    with pytest.raises(ValueError) as exc:
        confirm_peer(conn, 1, rid, confirmed_by_employee_id=300)
    assert 'PEER_MISMATCH' in str(exc.value)

    result = confirm_peer(conn, 1, rid, confirmed_by_employee_id=200)
    assert result['new_status'] == 'pending_approval'
    peer_at = conn.execute(
        'SELECT peer_confirmed_at FROM attendance_shift_swaps WHERE id=?', (rid,)).fetchone()
    assert peer_at[0]


def test_approve_swap_exchanges_employees_and_marks_swap_source(conn):
    src = _add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')
    tgt = _add_shift_rule(conn, 200, '2026-12-07', '09:00', '18:00')
    rid = _add_request(conn, 'SWAP', 100, 200, src, tgt)
    submit_request(conn, 1, rid)
    confirm_peer(conn, 1, rid, confirmed_by_employee_id=200)

    result = approve_request(conn, 1, rid, approver_id=900)
    assert result['new_status'] == 'applied'
    assert sorted(result['applied_schedule_ids']) == sorted([src, tgt])

    rows = conn.execute(
        'SELECT id, employee_id, source FROM attendance_schedules ORDER BY id').fetchall()
    assert rows[0][1] == 200 and rows[0][2] == 'SWAP'
    assert rows[1][1] == 100 and rows[1][2] == 'SWAP'

    row = conn.execute(
        'SELECT status, approver_id, approved_at, applied_at FROM attendance_shift_swaps '
        'WHERE id=?', (rid,)).fetchone()
    assert row[0] == 'applied'
    assert row[1] == 900
    assert row[2] and row[3]

    # 幂等：重复审批不重复改写
    again = approve_request(conn, 1, rid, approver_id=900)
    assert again['already_applied'] is True


def test_approve_swap_rejected_when_rest_too_short(conn):
    src = _add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')
    tgt = _add_shift_rule(conn, 200, '2026-12-07', '09:00', '18:00')
    # 对方 200 当晚还有一条 20:30-23:00 PUBLISHED 班次 → 换入早班后间隔不足 11h
    _add_shift_rule(conn, 200, '2026-12-07', '20:30', '23:00', seq=2, shift_id=2,
                    break_minutes=0)
    rid = _add_request(conn, 'SWAP', 100, 200, src, tgt)
    submit_request(conn, 1, rid)
    confirm_peer(conn, 1, rid, confirmed_by_employee_id=200)

    with pytest.raises(ValueError) as exc:
        approve_request(conn, 1, rid, approver_id=900)
    assert 'MIN_REST_VIOLATION' in str(exc.value)

    # 审批失败后单据停在待审批，排班未被改写
    assert conn.execute(
        'SELECT status FROM attendance_shift_swaps WHERE id=?', (rid,)).fetchone()[0] \
        == 'pending_approval'
    assert conn.execute(
        'SELECT employee_id FROM attendance_schedules WHERE id=?', (src,)).fetchone()[0] == 100


# ---------------------------------------------------------------------------
# OPEN 主链路
# ---------------------------------------------------------------------------

def test_submit_open_goes_direct_to_pending_approval(conn):
    src = _add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')
    rid = _add_request(conn, 'OPEN', 100, None, src)
    result = submit_request(conn, 1, rid)
    assert result['new_status'] == 'pending_approval'


def test_approve_open_reassigns_to_claimer(conn):
    src = _add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')
    rid = _add_request(conn, 'OPEN', 100, None, src)
    submit_request(conn, 1, rid)

    result = approve_request(conn, 1, rid, approver_id=900, claimer_employee_id=200)
    assert result['new_status'] == 'applied'
    assert conn.execute(
        'SELECT employee_id, source FROM attendance_schedules WHERE id=?', (src,)).fetchone() \
        == (200, 'SWAP')
    assert conn.execute(
        'SELECT target_employee_id FROM attendance_shift_swaps WHERE id=?', (rid,)).fetchone()[0] \
        == 200


def test_approve_open_requires_claimer(conn):
    src = _add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')
    rid = _add_request(conn, 'OPEN', 100, None, src)
    submit_request(conn, 1, rid)
    with pytest.raises(ValueError) as exc:
        approve_request(conn, 1, rid, approver_id=900)
    assert 'CLAIMER_REQUIRED' in str(exc.value)


def test_approve_open_rejects_weekly_hours_exceeded(conn):
    src = _add_shift_rule(conn, 100, '2026-12-09', '09:00', '18:00')
    # 认领人 200 本周（12-07 起）已有周一、周二 8h*2，再认领周三 8h → 超 1200 分钟上限
    _add_shift_rule(conn, 200, '2026-12-07', '09:00', '18:00')
    _add_shift_rule(conn, 200, '2026-12-08', '09:00', '18:00')
    conn.execute('UPDATE attendance_work_time_systems SET min_rest_minutes=0, '
                 'max_weekly_minutes=1200 WHERE id=1')
    rid = _add_request(conn, 'OPEN', 100, None, src, work_date='2026-12-09')
    submit_request(conn, 1, rid)

    with pytest.raises(ValueError) as exc:
        approve_request(conn, 1, rid, approver_id=900, claimer_employee_id=200)
    assert 'WEEKLY_HOURS_EXCEEDED' in str(exc.value)


# ---------------------------------------------------------------------------
# 驳回 / 取消
# ---------------------------------------------------------------------------

def test_reject_and_cancel_transitions(conn):
    src = _add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')
    tgt = _add_shift_rule(conn, 200, '2026-12-07', '09:00', '18:00')
    rid = _add_request(conn, 'SWAP', 100, 200, src, tgt)
    submit_request(conn, 1, rid)

    assert reject_request(conn, 1, rid, approver_id=900, comment='业务高峰')['new_status'] \
        == 'rejected'
    # 已驳回不可取消
    with pytest.raises(ValueError):
        cancel_request(conn, 1, rid)

    rid2 = _add_request(conn, 'OPEN', 100, None, src)
    submit_request(conn, 1, rid2)
    assert cancel_request(conn, 1, rid2, operator_employee_id=100)['new_status'] == 'cancelled'

    # 非发起人不可取消
    rid3 = _add_request(conn, 'OPEN', 100, None, src)
    submit_request(conn, 1, rid3)
    with pytest.raises(ValueError) as exc:
        cancel_request(conn, 1, rid3, operator_employee_id=200)
    assert 'PEER_MISMATCH' in str(exc.value)


# ---------------------------------------------------------------------------
# 发布链路复用同一套校验
# ---------------------------------------------------------------------------

def test_publish_enforces_min_rest(conn):
    # 已发布 09:00-18:00，再把同日 20:00-22:00 的草稿发布 → 间隔 2h < 11h
    publish_schedule(conn, 1, [_add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')])
    draft = _add_shift_rule(conn, 100, '2026-12-07', '20:00', '22:00', seq=2, shift_id=2,
                            status='DRAFT', break_minutes=0)

    with pytest.raises(ValueError) as exc:
        publish_schedule(conn, 1, [draft])
    assert 'MIN_REST_VIOLATION' in str(exc.value)
    assert conn.execute(
        'SELECT status FROM attendance_schedules WHERE id=?', (draft,)).fetchone()[0] == 'DRAFT'


def test_validate_assignment_overlap(conn):
    publish_schedule(conn, 1, [_add_shift_rule(conn, 100, '2026-12-07', '09:00', '18:00')])
    with pytest.raises(ValueError) as exc:
        validate_assignment(conn, 1, 100, '2026-12-07', '2026-12-07T17:00:00',
                            '2026-12-07T20:00:00', break_minutes=0)
    assert 'SHIFT_OVERLAP' in str(exc.value)


def test_validate_assignment_defaults_without_work_time_system(conn):
    """工时制度缺失时回落默认（min_rest=660 / max_weekly=0），不抛错。"""
    conn.execute('UPDATE attendance_groups SET work_time_system_id=NULL')
    limits = validate_assignment(conn, 1, 100, '2026-12-07', '2026-12-07T09:00:00',
                                 '2026-12-07T18:00:00', group_id=1)
    assert limits['min_rest_minutes'] == 660
    assert limits['max_weekly_minutes'] == 0


def test_generated_pattern_publish_still_works(conn):
    """pattern 生成 → 发布链路在默认约束下不被误伤。"""
    conn.executescript("""
    CREATE TABLE attendance_shift_patterns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        group_id INTEGER NOT NULL,
        code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
        cycle_days INTEGER NOT NULL, pattern_json TEXT NOT NULL,
        anchor_date DATETIME NOT NULL, status VARCHAR(16) NOT NULL DEFAULT 'DRAFT'
    );
    CREATE TABLE absence_request_days (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        employee_id INTEGER NOT NULL, work_date DATETIME NOT NULL,
        request_status VARCHAR(16) NOT NULL, absence_type_code VARCHAR(40) NOT NULL,
        quantity REAL NOT NULL DEFAULT 1
    );
    """)
    conn.execute(
        "INSERT INTO attendance_group_members (tenant_id, group_id, employee_id, "
        "scope_type, effective_from) VALUES (1, 1, 100, 'EMPLOYEE', '2026-01-01')")
    conn.execute(
        "INSERT INTO attendance_shift_patterns (tenant_id, group_id, code, name, "
        "cycle_days, pattern_json, anchor_date, status) "
        "VALUES (1, 1, 'P1', '做二休二', 2, ?, '2026-12-07', 'ACTIVE')",
        ('[{"day_index": 0, "shift_id": 1, "is_rest": false},'
         ' {"day_index": 1, "shift_id": 1, "is_rest": false}]',))
    result = generate_schedules_from_pattern(
        conn, 1, 1, '2026-12-07', '2026-12-08', [100])
    batch_insert_schedules(conn, result['inserted'])
    ids = [r[0] for r in conn.execute('SELECT id FROM attendance_schedules').fetchall()]
    assert publish_schedule(conn, 1, ids) == 2