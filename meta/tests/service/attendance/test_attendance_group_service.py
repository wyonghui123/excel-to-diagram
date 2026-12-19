# -*- coding: utf-8 -*-
"""[S1] HCM 考勤配置域：attendance_group_service 单元测试。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md K1 / §2.1 / §11 S11–S12
范围:
  · 员工 → 考勤组解析（EMPLOYEE / ORG 后代 / POSITION 三种范围）
  · 缺失 / 多组冲突 / 非 ACTIVE / 超出生效区间 → fail-closed
  · 成员展开并集去重；TAG 范围 fail-closed
  · 规则束装载（工时制度 / 打卡规则）与缺失校验
"""
import json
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

from meta.services import attendance_group_service as svc

pytestmark = pytest.mark.unit


_SCHEMA = """
CREATE TABLE attendance_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    group_type VARCHAR(16) NOT NULL DEFAULT 'FIXED',
    work_time_system_id INTEGER,
    default_shift_id INTEGER,
    calendar_id INTEGER,
    work_location_id INTEGER,
    punch_rule_id INTEGER,
    approval_policy_id INTEGER,
    effective_from DATE,
    effective_to DATE,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    UNIQUE (tenant_id, code)
);

CREATE TABLE attendance_group_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    group_id INTEGER NOT NULL,
    employee_id INTEGER,
    scope_type VARCHAR(16) NOT NULL DEFAULT 'EMPLOYEE',
    scope_id INTEGER,
    effective_from DATE,
    effective_to DATE,
    created_at DATETIME,
    updated_at DATETIME
);

CREATE TABLE attendance_work_time_systems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    system_type VARCHAR(24) NOT NULL DEFAULT 'STANDARD',
    cycle_type VARCHAR(16) NOT NULL DEFAULT 'WEEK',
    day_start_time VARCHAR(8) NOT NULL DEFAULT '00:00',
    standard_daily_minutes INTEGER NOT NULL DEFAULT 480,
    standard_weekly_minutes INTEGER NOT NULL DEFAULT 2400,
    ot_daily_threshold_minutes INTEGER,
    ot_weekly_threshold_minutes INTEGER,
    ot_rates TEXT
);

CREATE TABLE attendance_punch_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    methods TEXT,
    gps_radius_m INTEGER DEFAULT 100,
    wifi_bssids TEXT,
    device_ids TEXT,
    allow_before_minutes INTEGER DEFAULT 60,
    allow_after_minutes INTEGER DEFAULT 60,
    is_face_required INTEGER DEFAULT 0,
    is_face_consent_required INTEGER DEFAULT 1,
    rounding_mark_minutes INTEGER DEFAULT 0,
    rounding_break_minutes INTEGER DEFAULT 0,
    is_round_to_schedule INTEGER DEFAULT 0,
    late_grace_minutes INTEGER DEFAULT 0,
    early_grace_minutes INTEGER DEFAULT 0,
    makeup_max_days_after INTEGER DEFAULT 3,
    makeup_max_times_per_month INTEGER DEFAULT 3,
    makeup_max_minutes INTEGER DEFAULT 0,
    makeup_escalate_after INTEGER DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    effective_from DATE,
    effective_to DATE
);

CREATE TABLE approval_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'active'
);

CREATE TABLE locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(128) NOT NULL,
    latitude REAL,
    longitude REAL
);

CREATE TABLE org_unit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    parent_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
);

CREATE TABLE employment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
);

CREATE TABLE assignment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employment_id INTEGER NOT NULL,
    org_unit_id INTEGER,
    position_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    effective_start_date DATE,
    effective_end_date DATE
);
"""


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.executescript(_SCHEMA)
    # 组织树: 1 总公司 → 2 华东事业部 → 3 上海仓库；4 其它部门
    c.executemany(
        "INSERT INTO org_unit (id, tenant_id, code, name, parent_id) VALUES (?, 1, ?, ?, ?)",
        [(1, 'HQ', '总公司', None), (2, 'EAST', '华东事业部', 1),
         (3, 'SH-WH', '上海仓库', 2), (4, 'OTHER', '其它部门', 1)])
    c.executemany(
        "INSERT INTO employment (id, tenant_id, employee_id) VALUES (?, 1, ?)",
        [(1, 101), (2, 102), (3, 103), (4, 201)])
    c.executemany(
        'INSERT INTO assignment (tenant_id, employment_id, org_unit_id, position_id, status, '
        'effective_start_date, effective_end_date) VALUES (1, ?, ?, ?, ?, ?, ?)',
        [(1, 3, 11, 'active', '2026-01-01', '2026-12-31'),
         (2, 4, 12, 'active', '2026-01-01', '2026-12-31'),
         (3, 3, 13, 'active', '2026-01-01', '2026-12-31'),
         (4, 3, 14, 'ended', '2020-01-01', '2023-12-31')])
    c.execute("""INSERT INTO attendance_work_time_systems
                 (id, tenant_id, code, name, ot_rates) VALUES (1, 1, 'STD', '标准工时', ?)""",
              (json.dumps({'WEEKDAY': 1.5, 'REST_DAY': 2.0, 'HOLIDAY': 3.0}),))
    c.execute("""INSERT INTO attendance_punch_rules (id, tenant_id, code, name, methods, status)
                 VALUES (1, 1, 'PR-1', '默认打卡', '["GPS", "WIFI"]', 'active')""")
    c.execute("""INSERT INTO attendance_punch_rules (id, tenant_id, code, name, methods, status)
                 VALUES (2, 1, 'PR-2', '停用打卡', '["GPS"]', 'inactive')""")
    c.execute("""INSERT INTO approval_policies (id, code, name, status)
                 VALUES (5, 'AP-5', '默认审批策略', 'active')""")
    c.execute("""INSERT INTO locations (id, tenant_id, code, name, latitude, longitude)
                 VALUES (1, 1, 'SITE-SH', '上海园区', 31.2304, 121.4737)""")
    c.execute("""INSERT INTO locations (id, tenant_id, code, name, latitude, longitude)
                 VALUES (2, 1, 'SITE-PARTIAL', '半坐标站点', 31.2304, NULL)""")
    c.execute("""INSERT INTO attendance_groups
                 (id, tenant_id, code, name, work_time_system_id, calendar_id, punch_rule_id,
                  approval_policy_id, effective_from, effective_to, status)
                 VALUES (1, 1, 'G1', '默认组', 1, 9, 1, 5, '2026-01-01', '2026-12-31', 'ACTIVE')""")
    c.execute("""INSERT INTO attendance_groups
                 (id, tenant_id, code, name, work_time_system_id, calendar_id, punch_rule_id,
                  effective_from, effective_to, status)
                 VALUES (3, 1, 'G3', '缺工时制度', NULL, 9, 1, '2026-01-01', '2026-12-31', 'ACTIVE')""")
    c.execute("""INSERT INTO attendance_groups
                 (id, tenant_id, code, name, work_time_system_id, calendar_id, punch_rule_id,
                  effective_from, effective_to, status)
                 VALUES (4, 1, 'G4', '停用打卡规则', 1, 9, 2, '2026-01-01', '2026-12-31', 'ACTIVE')""")
    c.executemany(
        'INSERT INTO attendance_group_members '
        '(tenant_id, group_id, employee_id, scope_type, scope_id) VALUES (1, ?, ?, ?, ?)',
        [(1, 101, 'EMPLOYEE', 101),
         (1, None, 'ORG', 2),
         (1, None, 'POSITION', 12)])
    c.commit()
    yield c
    c.close()


# ---------------------------------------------------------------------------
# 员工 → 考勤组
# ---------------------------------------------------------------------------

def test_resolve_group_for_direct_employee(conn):
    group = svc.resolve_group(conn, 1, 101, '2026-12-14')
    assert group['id'] == 1
    assert group['code'] == 'G1'
    assert group['calendar_id'] == 9


def test_resolve_group_by_org_scope_descendant(conn):
    # 员工 103 任职在「上海仓库」(3)，命中父组织范围 (2)
    assert svc.resolve_group_id(conn, 1, 103, '2026-12-14') == 1


def test_resolve_group_by_position_scope(conn):
    # 员工 102 任职岗位 12
    assert svc.resolve_group_id(conn, 1, 102, '2026-12-14') == 1


def test_resolve_group_missing_when_no_scope_match(conn):
    with pytest.raises(ValueError, match='ATTENDANCE_GROUP_MISSING'):
        svc.resolve_group_id(conn, 1, 999, '2026-12-14')


def test_resolve_group_conflict_when_multiple_active_groups(conn):
    conn.execute("""INSERT INTO attendance_groups
                    (id, tenant_id, code, name, work_time_system_id, punch_rule_id,
                     effective_from, effective_to, status)
                    VALUES (2, 1, 'G2', '重叠组', 1, 1, '2026-01-01', '2026-12-31', 'ACTIVE')""")
    conn.execute("""INSERT INTO attendance_group_members
                    (tenant_id, group_id, employee_id, scope_type, scope_id)
                    VALUES (1, 2, 101, 'EMPLOYEE', 101)""")
    conn.commit()
    with pytest.raises(ValueError, match='ATTENDANCE_GROUP_CONFLICT'):
        svc.resolve_group_id(conn, 1, 101, '2026-12-14')


def test_draft_group_and_out_of_window_are_ignored(conn):
    conn.execute("UPDATE attendance_groups SET status='DRAFT' WHERE id=1")
    conn.commit()
    with pytest.raises(ValueError, match='ATTENDANCE_GROUP_MISSING'):
        svc.resolve_group_id(conn, 1, 101, '2026-12-14')

    conn.execute("UPDATE attendance_groups SET status='ACTIVE' WHERE id=1")
    conn.commit()
    with pytest.raises(ValueError, match='ATTENDANCE_GROUP_MISSING'):
        svc.resolve_group_id(conn, 1, 101, '2027-01-05')


# ---------------------------------------------------------------------------
# 成员展开
# ---------------------------------------------------------------------------

def test_expand_members_union_and_dedupe(conn):
    # 直接 101 + ORG(2→2,3) 命中 101/103 + POSITION 12 命中 102；ended 任职的 201 排除
    assert svc.expand_members(conn, 1, 1, '2026-12-14') == [101, 102, 103]


def test_expand_members_tag_scope_fails_closed(conn):
    conn.execute("""INSERT INTO attendance_group_members
                    (tenant_id, group_id, employee_id, scope_type, scope_id)
                    VALUES (1, 1, NULL, 'TAG', 7)""")
    conn.commit()
    with pytest.raises(ValueError, match='ATTENDANCE_GROUP_SCOPE_UNSUPPORTED'):
        svc.expand_members(conn, 1, 1, '2026-12-14')


# ---------------------------------------------------------------------------
# 规则束
# ---------------------------------------------------------------------------

def test_resolve_rules_loads_bundle(conn):
    rules = svc.resolve_rules(conn, 1, 1)
    assert rules['group']['code'] == 'G1'
    assert rules['work_time_system']['code'] == 'STD'
    assert rules['work_time_system']['ot_rates']['REST_DAY'] == 2.0
    assert rules['punch_rule']['methods'] == ['GPS', 'WIFI']
    assert rules['calendar_id'] == 9
    assert rules['approval_policy_id'] == 5
    assert rules['work_location_id'] is None
    assert rules['work_location'] is None


def test_resolve_rules_missing_work_time_system(conn):
    with pytest.raises(ValueError, match='WORK_TIME_SYSTEM_MISSING'):
        svc.resolve_rules(conn, 1, 3)


def test_resolve_rules_inactive_punch_rule(conn):
    with pytest.raises(ValueError, match='PUNCH_RULE_MISSING'):
        svc.resolve_rules(conn, 1, 4)


def test_resolve_group_by_id_missing(conn):
    with pytest.raises(ValueError, match='ATTENDANCE_GROUP_MISSING'):
        svc.resolve_rules(conn, 1, 404)


def test_resolve_group_exposes_work_location_id(conn):
    conn.execute('UPDATE attendance_groups SET work_location_id = 1 WHERE id = 1')
    conn.commit()
    group = svc.resolve_group(conn, 1, 101, '2026-12-14')
    assert group['work_location_id'] == 1


def test_resolve_rules_loads_work_location(conn):
    conn.execute('UPDATE attendance_groups SET work_location_id = 1 WHERE id = 1')
    conn.commit()
    rules = svc.resolve_rules(conn, 1, 1)
    assert rules['work_location_id'] == 1
    assert rules['work_location']['code'] == 'SITE-SH'
    assert rules['work_location']['latitude'] == 31.2304
    # 默认日历仍只认考勤组 calendar_id，不读 location.calendar_id
    assert rules['calendar_id'] == 9


def test_resolve_rules_missing_work_location(conn):
    conn.execute('UPDATE attendance_groups SET work_location_id = 404 WHERE id = 1')
    conn.commit()
    with pytest.raises(ValueError, match='WORK_LOCATION_MISSING'):
        svc.resolve_rules(conn, 1, 1)


def test_resolve_rules_partial_geo_fails_closed(conn):
    conn.execute('UPDATE attendance_groups SET work_location_id = 2 WHERE id = 1')
    conn.commit()
    with pytest.raises(ValueError, match='WORK_LOCATION_GEO_INVALID'):
        svc.resolve_rules(conn, 1, 1)


def test_resolve_rules_missing_approval_policy(conn):
    conn.execute('UPDATE attendance_groups SET approval_policy_id = 999 WHERE id = 1')
    conn.commit()
    with pytest.raises(ValueError, match='APPROVAL_POLICY_MISSING'):
        svc.resolve_rules(conn, 1, 1)


def test_resolve_rules_inactive_approval_policy(conn):
    conn.execute("UPDATE approval_policies SET status='inactive' WHERE id = 5")
    conn.commit()
    with pytest.raises(ValueError, match='APPROVAL_POLICY_MISSING'):
        svc.resolve_rules(conn, 1, 1)


def test_resolve_rules_punch_rule_not_effective(conn):
    conn.execute(
        "UPDATE attendance_punch_rules SET effective_from='2026-01-01', "
        "effective_to='2026-01-31' WHERE id = 1")
    conn.commit()
    with pytest.raises(ValueError, match='PUNCH_RULE_NOT_EFFECTIVE'):
        svc.resolve_rules(conn, 1, 1, '2026-12-14')
    # 区间内仍可装载
    rules = svc.resolve_rules(conn, 1, 1, '2026-01-15')
    assert rules['punch_rule']['effective_to'] == '2026-01-31'


# ---------------------------------------------------------------------------
# 组织变动：调岗换组（§4.10）
# ---------------------------------------------------------------------------

def _create_group_2(conn):
    conn.execute("""INSERT INTO attendance_groups
                    (id, tenant_id, code, name, work_time_system_id, calendar_id,
                     punch_rule_id, effective_from, effective_to, status)
                    VALUES (2, 1, 'G2', '新组', 1, 9, 1, '2026-01-01', '2026-12-31', 'ACTIVE')""")
    conn.commit()


def _add_direct_member(conn, group_id, employee_id):
    cur = conn.execute(
        'INSERT INTO attendance_group_members '
        '(tenant_id, group_id, employee_id, scope_type, scope_id, effective_from) '
        "VALUES (1, ?, ?, 'EMPLOYEE', ?, '2026-01-01')",
        (group_id, employee_id, employee_id))
    conn.commit()
    return cur.lastrowid


def test_transfer_group_member_closes_old_and_opens_new(conn):
    _create_group_2(conn)
    old_member_id = _add_direct_member(conn, 1, 104)
    assert svc.resolve_group_id(conn, 1, 104, '2026-12-14') == 1

    result = svc.transfer_group_member(conn, 1, 104, 2, '2026-12-15')

    assert result['inserted'] is True
    assert result['closed_member_ids'] == [old_member_id]
    assert svc.resolve_group_id(conn, 1, 104, '2026-12-14') == 1
    assert svc.resolve_group_id(conn, 1, 104, '2026-12-15') == 2
    row = conn.execute(
        'SELECT effective_to FROM attendance_group_members WHERE id = ?',
        (old_member_id,)).fetchone()
    assert row[0] == '2026-12-14'


def test_transfer_group_member_is_idempotent(conn):
    _create_group_2(conn)
    _add_direct_member(conn, 1, 104)

    first = svc.transfer_group_member(conn, 1, 104, 2, '2026-12-15')
    second = svc.transfer_group_member(conn, 1, 104, 2, '2026-12-15')

    assert first['inserted'] is True
    assert second['inserted'] is False
    assert second['closed_member_ids'] == []
    assert second['member_id'] == first['member_id']
    count = conn.execute(
        'SELECT COUNT(*) FROM attendance_group_members WHERE group_id = 2').fetchone()
    assert count[0] == 1


def test_transfer_group_member_missing_group(conn):
    with pytest.raises(ValueError, match='ATTENDANCE_GROUP_MISSING'):
        svc.transfer_group_member(conn, 1, 104, 404, '2026-12-15')


def test_transfer_group_member_rejects_inactive_group(conn):
    _create_group_2(conn)
    conn.execute("UPDATE attendance_groups SET status = 'DRAFT' WHERE id = 2")
    conn.commit()

    with pytest.raises(ValueError, match='ATTENDANCE_GROUP_MISSING'):
        svc.transfer_group_member(conn, 1, 104, 2, '2026-12-15')


def test_transfer_group_member_rejects_out_of_window(conn):
    _create_group_2(conn)

    with pytest.raises(ValueError, match='ATTENDANCE_GROUP_MISSING'):
        svc.transfer_group_member(conn, 1, 104, 2, '2027-01-05')


def test_transfer_group_member_keeps_inherited_scopes(conn):
    # 103 仅通过 ORG 范围归属；调岗只新增直接成员，不关闭继承范围
    _create_group_2(conn)

    result = svc.transfer_group_member(conn, 1, 103, 2, '2026-12-15')

    assert result['inserted'] is True
    assert result['closed_member_ids'] == []

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
