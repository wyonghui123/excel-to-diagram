# -*- coding: utf-8 -*-
"""[S2] HCM 打卡采集：attendance_punch_service 单元测试。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.2 / §6.4 R3
范围:
  · 三档幂等短路（硬约束一 / 硬约束二 / 软去重）
  · append-only + status 一次性固化
  · 离线补传 is_offline=1 标志
  · 枚举合法性校验

不覆盖: 考勤组 punch_rule.methods 合法性（集成测）
"""
import os
import sqlite3
from datetime import datetime, timedelta

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

# ---------------------------------------------------------------------------
# 临时 DB 脚手架：硬编码完整 DDL（与 generated_schema.sql 保持同步）
# ---------------------------------------------------------------------------

_FULL_SCHEMA = """
CREATE TABLE attendance_punch_rules (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    methods TEXT NOT NULL,
    gps_radius_m INTEGER NOT NULL DEFAULT 100,
    wifi_bssids TEXT, device_ids TEXT,
    allow_before_minutes INTEGER NOT NULL DEFAULT 0,
    allow_after_minutes INTEGER NOT NULL DEFAULT 0,
    is_face_required INTEGER NOT NULL DEFAULT 0,
    is_face_consent_required INTEGER NOT NULL DEFAULT 1,
    rounding_mark_minutes INTEGER NOT NULL DEFAULT 0,
    rounding_break_minutes INTEGER NOT NULL DEFAULT 0,
    is_round_to_schedule INTEGER NOT NULL DEFAULT 0,
    late_grace_minutes INTEGER NOT NULL DEFAULT 0,
    early_grace_minutes INTEGER NOT NULL DEFAULT 0,
    makeup_max_days_after INTEGER NOT NULL DEFAULT 3,
    makeup_max_times_per_month INTEGER NOT NULL DEFAULT 3,
    makeup_max_minutes INTEGER NOT NULL DEFAULT 0,
    makeup_escalate_after INTEGER NOT NULL DEFAULT 0,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    created_at DATETIME, updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
);

CREATE TABLE attendance_groups (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    group_type VARCHAR(16) NOT NULL DEFAULT 'FIXED',
    work_time_system_id INTEGER,
    default_shift_id INTEGER,
    calendar_id INTEGER,
    work_location_id INTEGER,
    punch_rule_id INTEGER,
    approval_policy_id INTEGER,
    effective_from DATETIME, effective_to DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    created_at DATETIME, updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
);

CREATE TABLE attendance_punch_records (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    punch_time DATETIME NOT NULL,
    punch_type VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN',
    method VARCHAR(16) NOT NULL DEFAULT 'MANUAL',
    group_id INTEGER,
    work_location_id INTEGER,
    location_lat REAL, location_lng REAL,
    wifi_bssid VARCHAR(64), device_id VARCHAR(64),
    device_fingerprint VARCHAR(128), ip_address VARCHAR(64),
    is_mock_location INTEGER NOT NULL DEFAULT 0,
    source VARCHAR(16) NOT NULL DEFAULT 'API',
    external_id VARCHAR(128), client_uuid VARCHAR(64),
    is_offline INTEGER NOT NULL DEFAULT 0,
    synced_at DATETIME,
    photo_document_id INTEGER, consent_id INTEGER,
    raw_payload TEXT, org_id INTEGER,
    origin_type VARCHAR(32), origin_id INTEGER,
    status VARCHAR(16) NOT NULL,
    created_at DATETIME, updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
);

CREATE UNIQUE INDEX uq_spr_external
    ON attendance_punch_records(tenant_id, source, external_id)
    WHERE external_id IS NOT NULL;
CREATE UNIQUE INDEX uq_spr_client
    ON attendance_punch_records(tenant_id, client_uuid)
    WHERE client_uuid IS NOT NULL;
CREATE UNIQUE INDEX uq_spr_origin
    ON attendance_punch_records(tenant_id, origin_type, origin_id);

CREATE TABLE locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(128) NOT NULL,
    latitude REAL,
    longitude REAL
);
"""


@pytest.fixture
def conn():
    c = _tds.new_compat_conn()
    c.executescript(_FULL_SCHEMA)
    c.execute("""
        INSERT INTO attendance_punch_rules
            (tenant_id, code, name, methods, status)
        VALUES (1, 'DEFAULT', '默认打卡规则', '["GPS","WIFI"]', 'active')
    """)
    c.execute("""
        INSERT INTO attendance_groups
            (tenant_id, code, name, punch_rule_id, group_type, status)
        VALUES (1, 'G-1', '考勤组A', 1, 'FIXED', 'ACTIVE')
    """)
    c.commit()
    yield c
    c.close()


# ---------------------------------------------------------------------------
# 导入待测模块（工作目录 = excel-to-diagram）
# ---------------------------------------------------------------------------

from meta.services.attendance_punch_service import (  # noqa: E402
    record_punch,
    PunchRecordError,
    _STATUS_DUPLICATE,
    _STATUS_VALID,
    _DUP_CHANNEL_HARD_EXTERNAL,
    _DUP_CHANNEL_HARD_CLIENT_UUID,
    _DUP_CHANNEL_SHORT_WINDOW,
)
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

TENANT = 1
NOW = '2026-12-10T09:00:00'


def _payload(**overrides):
    base = dict(
        employee_id=100,
        punch_time=NOW,
        source='APP',
        method='GPS',
        punch_type='IN',
        external_id=None,
        client_uuid=None,
        group_id=1,
    )
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------

def test_first_punch_is_valid(conn):
    r = record_punch(conn, TENANT, _payload())
    assert r['status'] == _STATUS_VALID
    assert r['record_id'] is not None
    assert conn.execute('SELECT COUNT(*) FROM attendance_punch_records').fetchone()[0] == 1


def test_record_is_append_only(conn):
    r = record_punch(conn, TENANT, _payload())
    rid = r['record_id']
    # 再写一条不同时间 → 两条独立记录
    r2 = record_punch(conn, TENANT, _payload(punch_time='2026-12-10T18:00:00',
                                             punch_type='OUT'))
    assert r2['status'] == _STATUS_VALID
    assert r2['record_id'] != rid
    assert conn.execute('SELECT COUNT(*) FROM attendance_punch_records').fetchone()[0] == 2


# ---------------------------------------------------------------------------
# 三档幂等短路
# ---------------------------------------------------------------------------

def test_hard_duplicate_external_id(conn):
    r = record_punch(conn, TENANT, _payload(external_id='EXT-1'))
    assert r['status'] == _STATUS_VALID
    # 同一 (source, external_id) 再来一条
    r2 = record_punch(conn, TENANT, _payload(punch_time='2026-12-10T10:00:00',
                                             external_id='EXT-1'))
    assert r2['status'] == _STATUS_DUPLICATE
    assert r2['duplicate_channel'] == _DUP_CHANNEL_HARD_EXTERNAL
    assert conn.execute('SELECT COUNT(*) FROM attendance_punch_records').fetchone()[0] == 1


def test_hard_duplicate_client_uuid(conn):
    r = record_punch(conn, TENANT, _payload(client_uuid='UUID-A'))
    assert r['status'] == _STATUS_VALID
    r2 = record_punch(conn, TENANT, _payload(punch_time='2026-12-10T10:00:00',
                                             external_id='EXT-OTHER',
                                             client_uuid='UUID-A'))
    assert r2['status'] == _STATUS_DUPLICATE
    assert r2['duplicate_channel'] == _DUP_CHANNEL_HARD_CLIENT_UUID


def test_short_window_duplicate(conn):
    t1 = datetime.fromisoformat(NOW)
    t2 = (t1 + timedelta(seconds=60)).isoformat()  # +1min，在 5min 窗内
    r = record_punch(conn, TENANT, _payload(punch_time=NOW))
    assert r['status'] == _STATUS_VALID
    r2 = record_punch(conn, TENANT, _payload(punch_time=t2,
                                             external_id=None,
                                             client_uuid=None))
    assert r2['status'] == _STATUS_DUPLICATE
    assert r2['duplicate_channel'] == _DUP_CHANNEL_SHORT_WINDOW


def test_short_window_not_triggered_outside_window(conn):
    t1 = datetime.fromisoformat(NOW)
    t2 = (t1 + timedelta(seconds=600)).isoformat()  # +10min，窗外
    r = record_punch(conn, TENANT, _payload(punch_time=NOW))
    r2 = record_punch(conn, TENANT, _payload(punch_time=t2,
                                             external_id=None,
                                             client_uuid=None))
    assert r2['status'] == _STATUS_VALID  # 窗外 → 独立记录


def test_hard_duplicate_skip_short_window(conn):
    # 先 external_id 命中 → 不应再走软去重
    r = record_punch(conn, TENANT, _payload(external_id='EXT-1', punch_time=NOW))
    assert r['status'] == _STATUS_VALID
    r2 = record_punch(conn, TENANT, _payload(external_id='EXT-1',
                                             punch_time=NOW))  # 完全相同
    assert r2['duplicate_channel'] == _DUP_CHANNEL_HARD_EXTERNAL  # 不是 short_window


# ---------------------------------------------------------------------------
# 离线补传
# ---------------------------------------------------------------------------

def test_offline_flag_written(conn):
    from meta.services.attendance_punch_service import batch_sync_offline
    batch = [
        _payload(is_offline=True, punch_time='2026-12-10T09:00:00',
                 client_uuid='UUID-OFF1'),
        _payload(is_offline=True, punch_time='2026-12-10T10:00:00',
                 client_uuid='UUID-OFF2'),
    ]
    result = batch_sync_offline(conn, TENANT, batch)
    assert result['inserted'] == 2
    rows = conn.execute(
        'SELECT client_uuid, is_offline FROM attendance_punch_records'
    ).fetchall()
    assert all(r[1] == 1 for r in rows)


def test_offline_batch_mixed(conn):
    from meta.services.attendance_punch_service import batch_sync_offline
    batch = [
        _payload(is_offline=True, punch_time='2026-12-10T09:00:00',
                 client_uuid='UUID-OFF-A'),
        _payload(is_offline=True, punch_time='2026-12-10T09:01:00',
                 client_uuid='UUID-OFF-A'),  # 硬约束 client_uuid 重复
    ]
    result = batch_sync_offline(conn, TENANT, batch)
    assert result['inserted'] == 1
    assert result['duplicate'] == 1


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------

def test_missing_employee_id(conn):
    with pytest.raises(PunchRecordError) as exc:
        record_punch(conn, TENANT, _payload(employee_id=None))
    assert exc.value.code == 'MISSING_EMPLOYEE_ID'


def test_invalid_method(conn):
    with pytest.raises(PunchRecordError) as exc:
        record_punch(conn, TENANT, _payload(method='INVALID_X'))
    assert exc.value.code == 'INVALID_METHOD'


# ---------------------------------------------------------------------------
# 多租户隔离
# ---------------------------------------------------------------------------

def test_tenant_id_used_for_hard_duplicate(conn):
    # 租户 1 先写一条 external_id='EXT-1'
    record_punch(conn, 1, _payload(external_id='EXT-1'))
    # 租户 2 同一 external_id → 独立，不 DUPLICATE
    r = record_punch(conn, 2, _payload(external_id='EXT-1'))
    assert r['status'] == _STATUS_VALID  # 跨租户不互斥
    assert conn.execute(
        'SELECT COUNT(*) FROM attendance_punch_records WHERE external_id=?',
        ('EXT-1',)
    ).fetchone()[0] == 2


# ---------------------------------------------------------------------------
# P1：[§11] 事件发布接线 + H4 raw_payload 脱敏
# ---------------------------------------------------------------------------

def _with_outbox(conn):
    from meta.core.event_outbox import OUTBOX_DDL
    conn.execute(OUTBOX_DDL)
    return conn


def test_record_punch_emits_event(conn):
    _with_outbox(conn)
    r = record_punch(conn, TENANT, _payload())
    rows = conn.execute(
        'SELECT event_name, source_app, entity, entity_id, status '
        'FROM event_outbox'
    ).fetchall()
    assert len(rows) == 1
    event_name, source_app, entity, entity_id, status = rows[0]
    assert event_name == 'attendance.punch_recorded'
    assert source_app == 'platform'
    assert entity == 'attendance_punch_record'
    assert entity_id == r['record_id']
    assert status == 'pending'


def test_record_punch_without_outbox_table_is_noop(conn):
    # 默认 fixture 无 event_outbox 表 → 业务写不受影响
    r = record_punch(conn, TENANT, _payload())
    assert r['status'] == _STATUS_VALID


# ---------------------------------------------------------------------------
# T01 站点围栏 / 模拟定位 / WiFi 与设备白名单 / 站点快照
# ---------------------------------------------------------------------------

def _bind_site(conn, lat=31.2304, lng=121.4737):
    conn.execute(
        "INSERT INTO locations (id, tenant_id, code, name, latitude, longitude) "
        "VALUES (1, 1, 'SITE-SH', '上海园区', ?, ?)", (lat, lng))
    conn.execute('UPDATE attendance_groups SET work_location_id = 1 WHERE id = 1')
    conn.commit()


def test_gps_within_radius_is_valid_and_snapshots_work_location(conn):
    _bind_site(conn)
    r = record_punch(conn, TENANT, _payload(
        location_lat=31.2305, location_lng=121.4738))
    assert r['status'] == _STATUS_VALID
    row = conn.execute(
        'SELECT work_location_id FROM attendance_punch_records WHERE id = ?',
        (r['record_id'],)).fetchone()
    assert row[0] == 1


def test_gps_outside_radius_is_invalid(conn):
    _bind_site(conn)
    r = record_punch(conn, TENANT, _payload(
        location_lat=31.2500, location_lng=121.4737))
    assert r['status'] == 'INVALID'


def test_gps_missing_coordinates_is_invalid(conn):
    _bind_site(conn)
    r = record_punch(conn, TENANT, _payload())
    assert r['status'] == 'INVALID'


def test_mock_location_is_invalid_when_site_has_geo(conn):
    _bind_site(conn)
    r = record_punch(conn, TENANT, _payload(
        location_lat=31.2305, location_lng=121.4738, is_mock_location=True))
    assert r['status'] == 'INVALID'


def test_site_without_geo_keeps_gps_compat(conn):
    _bind_site(conn, lat=None, lng=None)
    r = record_punch(conn, TENANT, _payload())
    assert r['status'] == _STATUS_VALID
    row = conn.execute(
        'SELECT work_location_id FROM attendance_punch_records WHERE id = ?',
        (r['record_id'],)).fetchone()
    assert row[0] == 1


def test_wifi_whitelist(conn):
    conn.execute(
        "UPDATE attendance_punch_rules SET wifi_bssids = ? WHERE id = 1",
        ('["AA:BB:CC"]',))
    conn.commit()
    hit = record_punch(conn, TENANT, _payload(
        method='WIFI', wifi_bssid='AA:BB:CC', punch_time='2026-12-10T09:00:00'))
    assert hit['status'] == _STATUS_VALID
    miss = record_punch(conn, TENANT, _payload(
        method='WIFI', wifi_bssid='DD:EE:FF', punch_time='2026-12-10T10:00:00'))
    assert miss['status'] == 'INVALID'
    conn.execute("UPDATE attendance_punch_rules SET wifi_bssids = '[]' WHERE id = 1")
    conn.commit()
    free = record_punch(conn, TENANT, _payload(
        method='WIFI', wifi_bssid='DD:EE:FF', punch_time='2026-12-10T11:00:00'))
    assert free['status'] == _STATUS_VALID


def test_device_whitelist(conn):
    conn.execute(
        "UPDATE attendance_punch_rules SET methods = ?, device_ids = ? WHERE id = 1",
        ('["GPS","WIFI","DEVICE"]', '["DEV-1"]'))
    conn.commit()
    hit = record_punch(conn, TENANT, _payload(
        method='DEVICE', device_id='DEV-1', punch_time='2026-12-10T09:00:00'))
    assert hit['status'] == _STATUS_VALID
    miss = record_punch(conn, TENANT, _payload(
        method='DEVICE', device_id='DEV-2', punch_time='2026-12-10T10:00:00'))
    assert miss['status'] == 'INVALID'
    conn.execute("UPDATE attendance_punch_rules SET device_ids = '[]' WHERE id = 1")
    conn.commit()
    free = record_punch(conn, TENANT, _payload(
        method='DEVICE', device_id='DEV-2', punch_time='2026-12-10T11:00:00'))
    assert free['status'] == _STATUS_VALID


def test_method_not_in_punch_rule_is_invalid(conn):
    r = record_punch(conn, TENANT, _payload(method='FACE'))
    assert r['status'] == 'INVALID'


def test_raw_payload_masked_and_size_checked(conn):
    import json
    payload = json.dumps({
        'contact': '13812341234',
        'id_card': '110101199003071234',
    })
    record_punch(conn, TENANT, _payload(raw_payload=payload))
    stored = conn.execute(
        'SELECT raw_payload FROM attendance_punch_records LIMIT 1'
    ).fetchone()[0]
    assert '13812341234' not in stored
    assert '110101199003071234' not in stored
    assert '138****1234' in stored
    assert '110***********1234' in stored