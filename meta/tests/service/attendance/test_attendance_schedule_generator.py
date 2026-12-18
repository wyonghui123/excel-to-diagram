# -*- coding: utf-8 -*-
"""[S3] HCM 排班域：attendance_schedule_generator 单元测试。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.3 / §4.2
范围:
  · shift_pattern 生成公式 day_index = (work_date − anchor_date) mod cycle_days
  · is_rest=true 跳过实例生成
  · 已批准休假日期跳过
  · 同日 seq 自增不冲突
  · publish 状态更新 + 模板变更不回溯
"""
import os
import sqlite3
from datetime import datetime, timedelta

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# 临时 DB 脚手架（shift_pattern / schedule / shift / absence_request_day / group_member）
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE attendance_punch_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    methods TEXT NOT NULL, status VARCHAR(16) NOT NULL DEFAULT 'active'
);

CREATE TABLE attendance_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    group_type VARCHAR(16) NOT NULL DEFAULT 'FIXED',
    punch_rule_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    UNIQUE (tenant_id, code)
);

CREATE TABLE attendance_group_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    group_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    scope_type VARCHAR(16) NOT NULL,
    effective_from DATETIME, effective_to DATETIME
);

CREATE TABLE shifts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    start_time VARCHAR(5) NOT NULL,
    end_time VARCHAR(5) NOT NULL,
    crosses_midnight INTEGER NOT NULL DEFAULT 0,
    break_minutes INTEGER NOT NULL DEFAULT 0,
    shift_type VARCHAR(200) NOT NULL DEFAULT 'regular'
);

CREATE TABLE attendance_shift_patterns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    group_id INTEGER NOT NULL,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    cycle_days INTEGER NOT NULL,
    pattern_json TEXT NOT NULL,
    anchor_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    UNIQUE (tenant_id, group_id, code)
);

CREATE TABLE attendance_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    group_id INTEGER NOT NULL,
    shift_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    pattern_id INTEGER,
    planned_start DATETIME, planned_end DATETIME,
    break_minutes INTEGER NOT NULL DEFAULT 0,
    source VARCHAR(16) NOT NULL DEFAULT 'PATTERN',
    published_at DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT'
);

CREATE TABLE absence_request_days (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    request_status VARCHAR(16) NOT NULL,
    absence_type_code VARCHAR(40) NOT NULL,
    quantity REAL NOT NULL DEFAULT 1
);
"""

# 做二休二 pattern (cycle_days=4): [早,早,休息,休息]
# anchor_date = 2026-12-07 (周一) → 2026-12-08 (周二) day_index=1
# cycle: day 0 → shift 1; day 1 → shift 1; day 2 → rest; day 3 → rest
_TWO_WEEK_ONE_REST = [
    {'day_index': 0, 'shift_id': 1, 'is_rest': False},
    {'day_index': 1, 'shift_id': 1, 'is_rest': False},
    {'day_index': 2, 'shift_id': None, 'is_rest': True},
    {'day_index': 3, 'shift_id': None, 'is_rest': True},
]


@pytest.fixture
def conn():
    c = _tds.new_compat_conn()
    c.executescript(_SCHEMA)
    c.execute("INSERT INTO attendance_punch_rules (tenant_id, code, name, methods) VALUES (1, 'DEFAULT', '默认', '[]')")
    c.execute("INSERT INTO attendance_groups (tenant_id, code, name, punch_rule_id) VALUES (1, 'G1', '考勤组', 1)")
    c.execute("""INSERT INTO attendance_group_members
        (tenant_id, group_id, employee_id, scope_type, effective_from)
        VALUES (1, 1, 100, 'EMPLOYEE', '2026-01-01')""")
    c.execute("""INSERT INTO shifts
        (tenant_id, code, name, start_time, end_time, break_minutes, crosses_midnight)
        VALUES (1, 'S1', '早班', '09:00', '18:00', 60, 0)""")
    c.execute("""INSERT INTO attendance_shift_patterns
        (tenant_id, group_id, code, name, cycle_days, pattern_json, anchor_date, status)
        VALUES (1, 1, 'P1', '做二休二', 4, ?, '2026-12-07', 'ACTIVE')""",
              (__import__('json').dumps(_TWO_WEEK_ONE_REST),))
    c.commit()
    yield c
    c.close()


# ---------------------------------------------------------------------------
# 待测函数
# ---------------------------------------------------------------------------

from meta.services.attendance_schedule_generator import (  # noqa: E402
    compute_day_index,
    generate_schedules_from_pattern,
    batch_insert_schedules,
    publish_schedule,
)
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _run_gen(conn, from_date, to_date, employee_ids=(100,)):
    return generate_schedules_from_pattern(
        conn, tenant_id=1, pattern_id=1,
        date_from=from_date, date_to=to_date,
        employee_ids=list(employee_ids),
    )


# ---------------------------------------------------------------------------
# compute_day_index
# ---------------------------------------------------------------------------

def test_day_index_cycle_boundary():
    # anchor=2026-12-07, cycle=4
    # 2026-12-07  Δ=0 → idx=0
    assert compute_day_index('2026-12-07', '2026-12-07', 4) == 0
    # 2026-12-08  Δ=1 → idx=1
    assert compute_day_index('2026-12-08', '2026-12-07', 4) == 1
    # 2026-12-09  Δ=2 → idx=2
    assert compute_day_index('2026-12-09', '2026-12-07', 4) == 2
    # 2026-12-10  Δ=3 → idx=3
    assert compute_day_index('2026-12-10', '2026-12-07', 4) == 3
    # 2026-12-11  Δ=4 → idx=0（循环）
    assert compute_day_index('2026-12-11', '2026-12-07', 4) == 0
    # 负数 → 也取模
    assert compute_day_index('2026-12-06', '2026-12-07', 4) == 3


# ---------------------------------------------------------------------------
# pattern 生成
# ---------------------------------------------------------------------------

def test_generates_on_workdays_only(conn):
    # 2026-12-07 到 2026-12-14 共 8 天
    # day_index 分布: 0 1 2 3 0 1 2 3
    # is_workday:     ✓ ✓ ✗ ✗ ✓ ✓ ✗ ✗
    result = _run_gen(conn, '2026-12-07', '2026-12-14')
    assert len(result['inserted']) == 4  # 8 天里 4 个非 rest
    assert result['skipped_rest'] == 4
    dates = sorted(s['work_date'] for s in result['inserted'])
    assert dates == ['2026-12-07', '2026-12-08', '2026-12-11', '2026-12-12']


def test_skips_approved_absence(conn):
    # 给 2026-12-07 插一条 APPROVED absence_request_day
    conn.execute("""INSERT INTO absence_request_days
        (tenant_id, employee_id, work_date, request_status, absence_type_code)
        VALUES (1, 100, '2026-12-07', 'APPROVED', 'SICK')""")
    result = _run_gen(conn, '2026-12-07', '2026-12-14')
    assert result['skipped_absence'] == 1
    # 2026-12-07 被跳过 → 只剩 3 天
    dates = sorted(s['work_date'] for s in result['inserted'])
    assert '2026-12-07' not in dates
    assert len(result['inserted']) == 3


def test_employee_not_in_group(conn):
    result = _run_gen(conn, '2026-12-07', '2026-12-09', employee_ids=(999,))
    assert len(result['inserted']) == 0
    assert result['skipped_out_of_group'] == 3


def test_template_snapshot_fields(conn):
    """生成的 schedule 应包含 shift 模板快照字段。"""
    result = _run_gen(conn, '2026-12-07', '2026-12-07')
    s = result['inserted'][0]
    assert s['shift_id'] == 1
    assert s['planned_start'] == '2026-12-07T09:00:00'
    assert s['planned_end'] == '2026-12-07T18:00:00'
    assert s['break_minutes'] == 60
    assert s['source'] == 'PATTERN'
    assert s['status'] == 'DRAFT'


# ---------------------------------------------------------------------------
# 发布
# ---------------------------------------------------------------------------

def test_publish_updates_status_and_sets_timestamp(conn):
    result = _run_gen(conn, '2026-12-07', '2026-12-08')
    batch_insert_schedules(conn, result['inserted'])
    rows = conn.execute('SELECT id FROM attendance_schedules').fetchall()
    ids = [r[0] for r in rows]
    assert len(ids) == 2
    published = publish_schedule(conn, 1, ids)
    assert published == 2
    rows = conn.execute(
        'SELECT id, status, published_at FROM attendance_schedules ORDER BY id'
    ).fetchall()
    assert all(r[1] == 'PUBLISHED' for r in rows)
    assert all(r[2] is not None for r in rows)  # published_at 已设置


def test_publish_does_not_affect_non_draft(conn):
    result = _run_gen(conn, '2026-12-07', '2026-12-07')
    batch_insert_schedules(conn, result['inserted'])
    conn.execute("UPDATE attendance_schedules SET status='CANCELLED'")
    conn.commit()
    published = publish_schedule(conn, 1, [1])
    assert published == 0  # 没有 DRAFT 了
    row = conn.execute('SELECT status FROM attendance_schedules').fetchone()
    assert row[0] == 'CANCELLED'  # 保持原状态


def test_seq_auto_increment_same_day(conn):
    """同日 seq 自增，不冲突。"""
    # 先手动插一条 2026-12-07 seq=1
    conn.execute("""INSERT INTO attendance_schedules
        (tenant_id, employee_id, work_date, group_id, shift_id, seq, status)
        VALUES (1, 100, '2026-12-07', 1, 1, 1, 'MANUAL')""")
    conn.commit()
    result = _run_gen(conn, '2026-12-07', '2026-12-07')
    # 同日已有 seq=1 → 新 schedule 应 seq=2
    assert result['inserted'][0]['seq'] == 2


def test_inactive_pattern_rejected(conn):
    conn.execute("UPDATE attendance_shift_patterns SET status='INACTIVE'")
    conn.commit()
    with pytest.raises(ValueError) as exc:
        _run_gen(conn, '2026-12-07', '2026-12-07')
    assert 'not ACTIVE' in str(exc.value)


# ---------------------------------------------------------------------------
# pattern_json 校验（SHIFT_PATTERN_INVALID）
# ---------------------------------------------------------------------------

def _set_pattern_json(conn, entries):
    import json
    conn.execute(
        'UPDATE attendance_shift_patterns SET pattern_json=? WHERE id=1',
        (json.dumps(entries),))
    conn.commit()


def test_pattern_missing_day_index_rejected(conn):
    _set_pattern_json(conn, _TWO_WEEK_ONE_REST[:3])
    with pytest.raises(ValueError) as exc:
        _run_gen(conn, '2026-12-07', '2026-12-07')
    assert 'SHIFT_PATTERN_INVALID' in str(exc.value)


def test_pattern_duplicate_day_index_rejected(conn):
    bad = list(_TWO_WEEK_ONE_REST)
    bad[1] = {'day_index': 0, 'shift_id': 1, 'is_rest': False}
    _set_pattern_json(conn, bad)
    with pytest.raises(ValueError) as exc:
        _run_gen(conn, '2026-12-07', '2026-12-07')
    assert 'SHIFT_PATTERN_INVALID' in str(exc.value)


def test_pattern_day_index_out_of_range_rejected(conn):
    bad = [{'day_index': 0, 'shift_id': 1, 'is_rest': False},
           {'day_index': 1, 'shift_id': 1, 'is_rest': False},
           {'day_index': 2, 'shift_id': 1, 'is_rest': False},
           {'day_index': 4, 'shift_id': 1, 'is_rest': False}]
    _set_pattern_json(conn, bad)
    with pytest.raises(ValueError) as exc:
        _run_gen(conn, '2026-12-07', '2026-12-07')
    assert 'SHIFT_PATTERN_INVALID' in str(exc.value)


def test_pattern_unknown_shift_rejected(conn):
    conn.execute('DELETE FROM shifts')
    conn.commit()
    with pytest.raises(ValueError) as exc:
        _run_gen(conn, '2026-12-07', '2026-12-07')
    assert 'SHIFT_PATTERN_INVALID' in str(exc.value)


# ---------------------------------------------------------------------------
# 发布冲突（SHIFT_PATTERN_CONFLICT）
# ---------------------------------------------------------------------------

def test_publish_conflict_two_active_patterns(conn):
    import json
    conn.execute(
        """INSERT INTO attendance_shift_patterns
           (tenant_id, group_id, code, name, cycle_days, pattern_json, anchor_date, status)
           VALUES (1, 1, 'P2', '做一休零', 1, ?, '2026-12-07', 'ACTIVE')""",
        (json.dumps([{'day_index': 0, 'shift_id': 1, 'is_rest': False}]),))
    conn.execute("""INSERT INTO attendance_schedules
        (tenant_id, employee_id, work_date, group_id, shift_id, seq, pattern_id, status)
        VALUES (1, 100, '2026-12-07', 1, 1, 1, 1, 'DRAFT')""")
    conn.execute("""INSERT INTO attendance_schedules
        (tenant_id, employee_id, work_date, group_id, shift_id, seq, pattern_id, status)
        VALUES (1, 100, '2026-12-07', 1, 1, 2, 2, 'DRAFT')""")
    conn.commit()
    ids = [r[0] for r in conn.execute('SELECT id FROM attendance_schedules').fetchall()]
    with pytest.raises(ValueError) as exc:
        publish_schedule(conn, 1, ids)
    assert 'SHIFT_PATTERN_CONFLICT' in str(exc.value)