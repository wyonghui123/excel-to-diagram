# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具内联 DDL 含 AUTOINCREMENT，由 new_compat_conn 在 PG 后端翻译为 IDENTITY（双后端已验）
# ALLOW_RAW_SQL: 用例用最小 DDL 建设备入站夹具表（连接/映射/事件/停机/测量点）。
"""设备事件入站 API（POST /api/v2/device/events）。

覆盖 spec §6.1：
  · HMAC 验签：缺连接 / 签名不匹配 / 时间戳超窗 → 403；
  · JSON 非法 → 400；
  · 首次回执 APPLIED、重复回执 duplicate=true（幂等，只落一行事件）；
  · STATE 等 P2 未启用类型 → 422 EVENT_TYPE_NOT_ENABLED；
  · 未映射 tag → 422 且留 REJECTED 回执；
  · 方向不含入站 → 403。
"""

import json
import time
from datetime import datetime, timedelta

import pytest
from flask import Flask

from meta.api.device_ingest_api import CONNECTION_HEADER, device_ingest_bp
from meta.core.collaboration_port import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    sign_body,
)
from meta.services.device_signal_mapping_service import DeviceSignalMappingService

DDL = (
    """CREATE TABLE equipment (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        equipment_no VARCHAR(64),
        name VARCHAR(128),
        lifecycle_status VARCHAR(32),
        operational_status VARCHAR(32),
        org_id INTEGER,
        resource_id INTEGER,
        tenant_id INTEGER DEFAULT 1
    )""",
    """CREATE TABLE reason_codes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        scope VARCHAR(32) NOT NULL,
        code VARCHAR(64) NOT NULL,
        name VARCHAR(128),
        category VARCHAR(32),
        is_active INTEGER DEFAULT 1
    )""",
    """CREATE TABLE number_sequences (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(64) NOT NULL,
        name VARCHAR(128),
        pattern VARCHAR(128),
        date_field VARCHAR(64),
        start_value INTEGER DEFAULT 1,
        on_exhaust VARCHAR(32) DEFAULT 'ERROR',
        scope_fields TEXT
    )""",
    """CREATE TABLE equipment_downtimes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        downtime_no VARCHAR(64) NOT NULL,
        equipment_id INTEGER NOT NULL,
        start_at DATETIME NOT NULL,
        end_at DATETIME,
        downtime_type VARCHAR(20) NOT NULL,
        reason_code_id INTEGER,
        reason_code VARCHAR(64),
        reason_name VARCHAR(128),
        source VARCHAR(20),
        work_order_id INTEGER,
        comment TEXT,
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER DEFAULT 1
    )""",
    """CREATE TABLE integration_connection (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(200) NOT NULL,
        name VARCHAR(200),
        channel_type VARCHAR(50),
        direction VARCHAR(20) DEFAULT 'outbound',
        enabled INTEGER DEFAULT 1,
        signature_tolerance_seconds INTEGER DEFAULT 300,
        secret_ref VARCHAR(200),
        tenant_id INTEGER DEFAULT 1
    )""",
    """CREATE TABLE device_signal_mappings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        connection_id INTEGER NOT NULL,
        tag VARCHAR(200) NOT NULL,
        tag_kind VARCHAR(20) DEFAULT 'MEASUREMENT',
        equipment_id INTEGER,
        measuring_point_id INTEGER,
        resource_id INTEGER,
        uom_id INTEGER,
        is_active INTEGER DEFAULT 1,
        note VARCHAR(500),
        tenant_id INTEGER DEFAULT 1
    )""",
    """CREATE TABLE device_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id VARCHAR(64) NOT NULL,
        connection_id INTEGER NOT NULL,
        mapping_id INTEGER,
        event_type VARCHAR(24) NOT NULL,
        equipment_id INTEGER,
        occurred_at DATETIME NOT NULL,
        quality_code VARCHAR(16),
        payload TEXT,
        status VARCHAR(16) DEFAULT 'APPLIED',
        error_code VARCHAR(40),
        target_object VARCHAR(40),
        target_id INTEGER,
        created_at DATETIME,
        tenant_id INTEGER DEFAULT 1,
        uid VARCHAR(40)
    )""",
    """CREATE TABLE measuring_points (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(64),
        object_type VARCHAR(32),
        object_id INTEGER,
        characteristic_id INTEGER,
        unit_id INTEGER
    )""",
    """CREATE TABLE measurement_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        subject_type VARCHAR(32) NOT NULL,
        subject_id INTEGER NOT NULL,
        measuring_point_id INTEGER,
        characteristic_id INTEGER,
        uom_id INTEGER,
        observed_at DATETIME NOT NULL,
        source VARCHAR(16) NOT NULL,
        source_ref VARCHAR(64),
        is_rollover INTEGER DEFAULT 0,
        is_reversed INTEGER DEFAULT 0,
        value_num REAL,
        value_text VARCHAR(200),
        created_at DATETIME,
        tenant_id INTEGER DEFAULT 1
    )""",
    """CREATE TABLE automation_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_no VARCHAR(32) NOT NULL,
        task_type VARCHAR(20) NOT NULL,
        equipment_id INTEGER,
        external_system VARCHAR(40),
        external_ref VARCHAR(64),
        status VARCHAR(16) NOT NULL,
        payload TEXT,
        is_retryable INTEGER DEFAULT 0,
        attempt_count INTEGER DEFAULT 0,
        source_ref VARCHAR(64),
        note VARCHAR(500),
        fail_reason_code VARCHAR(30),
        created_at DATETIME,
        updated_at DATETIME,
        dispatched_at DATETIME,
        accepted_at DATETIME,
        started_at DATETIME,
        completed_at DATETIME,
        tenant_id INTEGER DEFAULT 1,
        uid VARCHAR(40)
    )""",
)

SEQUENCE = {
    'code': 'EQUIPMENT_DOWNTIME_NO',
    'name': '设备停机单号',
    'pattern': 'ED-{DATE:yyyymmdd}-{SEQ:4}',
    'date_field': 'start_at',
    'start_value': 1,
    'on_exhaust': 'ERROR',
}

TASK_SEQUENCE = {
    'code': 'AUTOMATION_TASK_NO',
    'name': '自动化任务编号',
    'pattern': 'AT-{DATE:yyyymmdd}-{SEQ:5}',
    'date_field': 'created_at',
    'start_value': 1,
    'on_exhaust': 'error',
}

SECRET = 's3cr3t'
SECRET_REF = 'env:DEVICE_INGEST_TEST_SECRET'
URL = '/api/v2/device/events'


def _ago(minutes=30):
    return (datetime.now() - timedelta(minutes=minutes)).strftime(
        '%Y-%m-%d %H:%M:%S')


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVICE_INGEST_TEST_SECRET', SECRET)
    # uid 盖章每次读 INSTANCE_CODE（缺失即 UidError），与 recruiting 等用例一致
    monkeypatch.setenv('INSTANCE_CODE', 'SZ01')

    from meta.tests import test_db_support as _tds
    ds = _tds.new_compat_conn('ingest_api.db', tmp_path=tmp_path)
    for ddl in DDL:
        ds.execute(ddl)
    ds.insert('number_sequences', dict(SEQUENCE))
    ds.insert('number_sequences', dict(TASK_SEQUENCE))
    ds.insert('reason_codes', {
        'scope': 'equipment', 'code': 'UNATTRIBUTED',
        'name': '未归因', 'category': 'downtime', 'is_active': 1,
    })
    ds.insert('equipment', {
        'equipment_no': 'EQ-001', 'name': '输送线',
        'lifecycle_status': 'INSTALLED', 'operational_status': 'IDLE',
        'org_id': 1,
    })
    ds.insert('integration_connection', {
        'code': 'iot_line1', 'name': '一号线 IoT', 'channel_type': 'mqtt',
        'direction': 'inbound', 'enabled': 1,
        'signature_tolerance_seconds': 300, 'secret_ref': SECRET_REF,
    })
    ds.insert('device_signal_mappings', {
        'connection_id': 1, 'tag': 'EQ01_DOWNTIME', 'tag_kind': 'DOWNTIME',
        'equipment_id': 1, 'is_active': 1,
    })
    ds.insert('measuring_points', {
        'code': 'MP-001', 'object_type': 'EQUIPMENT', 'object_id': 1,
        'characteristic_id': 7, 'unit_id': 2,
    })
    ds.insert('device_signal_mappings', {
        'connection_id': 1, 'tag': 'EQ01_TEMP', 'tag_kind': 'MEASUREMENT',
        'measuring_point_id': 1, 'equipment_id': 1, 'is_active': 1,
    })
    ds.commit()
    DeviceSignalMappingService(ds).invalidate()

    import meta.api.device_ingest_api as api
    api.init_device_ingest_ds(ds)

    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(device_ingest_bp)
    with app.test_client() as test_client:
        yield test_client, ds

    api._ds = None
    DeviceSignalMappingService(ds).invalidate()


def _post(client, body, *, connection='iot_line1', secret=SECRET,
          timestamp=None, signature=None, raw=None, url=URL):
    if raw is None:
        raw = json.dumps(body).encode('utf-8')
    ts = str(int(time.time())) if timestamp is None else timestamp
    sig = sign_body(secret, ts, raw) if signature is None else signature
    headers = {
        CONNECTION_HEADER: connection,
        TIMESTAMP_HEADER: ts,
        SIGNATURE_HEADER: sig,
    }
    return client.post(url, data=raw, headers=headers,
                       content_type='application/json')


def _event(event_id, event_type='DOWNTIME_START', tag='EQ01_DOWNTIME', **extra):
    data = {
        'event_id': event_id,
        'event_type': event_type,
        'tag': tag,
        'occurred_at': _ago(30),
    }
    data.update(extra)
    return data


# ------------------------------------------------------------------ 鉴权
def test_missing_connection_returns_403(client):
    test_client, _ds = client

    response = _post(test_client, _event('api-e1'), connection='')

    assert response.status_code == 403
    assert response.get_json()['code'] == 'DEVICE_CONNECTION_DIRECTION_DENIED'


def test_signature_mismatch_returns_403(client):
    test_client, _ds = client

    response = _post(test_client, _event('api-e2'), signature='deadbeef')

    assert response.status_code == 403
    assert response.get_json()['code'] == 'DEVICE_SIGNATURE_INVALID'


def test_stale_timestamp_returns_403(client):
    test_client, _ds = client
    stale = str(int(time.time()) - 400)

    response = _post(test_client, _event('api-e3'), timestamp=stale)

    assert response.status_code == 403
    assert response.get_json()['code'] == 'DEVICE_SIGNATURE_INVALID'


def test_invalid_json_returns_400(client):
    test_client, _ds = client

    response = _post(test_client, None, raw=b'{not-json')

    assert response.status_code == 400
    assert response.get_json()['code'] == 'INVALID_JSON'


def test_outbound_connection_returns_403(client):
    test_client, ds = client
    ds.update('integration_connection', 1, {'direction': 'outbound'})
    ds.commit()
    DeviceSignalMappingService(ds).invalidate()

    response = _post(test_client, _event('api-e4'))

    assert response.status_code == 403
    assert response.get_json()['code'] == 'DEVICE_CONNECTION_DIRECTION_DENIED'


# ------------------------------------------------------------------ 业务
def test_first_ingest_applied_and_duplicate_is_idempotent(client):
    test_client, ds = client
    body = _event('api-e5')

    first = _post(test_client, body)
    assert first.status_code == 200
    receipt = first.get_json()['data']
    assert receipt['status'] == 'APPLIED'
    assert receipt['duplicate'] is False
    assert receipt['target_object'] == 'equipment_downtime'
    assert receipt['target_id']

    second = _post(test_client, body)
    assert second.status_code == 200
    again = second.get_json()['data']
    assert again['duplicate'] is True
    assert again['target_id'] == receipt['target_id']

    assert len(ds.find('device_events')) == 1
    downtime = ds.find('equipment_downtimes')[0]
    assert downtime['source'] == 'IOT'
    assert ds.find('equipment', {'id': 1})[0]['operational_status'] == 'DOWN'


def test_state_event_type_rejected(client):
    test_client, ds = client

    response = _post(test_client, _event('api-e6', event_type='STATE'))

    assert response.status_code == 422
    payload = response.get_json()
    assert payload['code'] == 'EVENT_TYPE_NOT_ENABLED'
    assert 'DOWNTIME_START' in payload['details']['allowed']
    assert ds.find('device_events') == []


def test_unmapped_tag_leaves_rejected_receipt(client):
    test_client, ds = client

    response = _post(test_client, _event('api-e7', tag='NO_SUCH_TAG'))

    assert response.status_code == 422
    assert response.get_json()['code'] == 'UNMAPPED_SIGNAL'

    events = ds.find('device_events', {'event_id': 'api-e7'})
    assert len(events) == 1
    assert events[0]['status'] == 'REJECTED'
    assert events[0]['error_code'] == 'UNMAPPED_SIGNAL'


def test_measurement_event_applied(client):
    test_client, ds = client

    response = _post(test_client, _event(
        'api-e8', event_type='MEASUREMENT', tag='EQ01_TEMP',
        value=36.5, quality='GOOD'))

    assert response.status_code == 200
    receipt = response.get_json()['data']
    assert receipt['status'] == 'APPLIED'
    assert receipt['target_object'] == 'measurement_record'

    records = ds.find('measurement_records')
    assert len(records) == 1
    assert records[0]['source'] == 'IOT'
    assert records[0]['source_ref'] == 'api-e8'
    assert records[0]['value_num'] == 36.5


# ------------------------------------------------------------------ 任务端点
def test_create_task_is_idempotent_by_external_ref(client):
    test_client, ds = client
    body = {'external_system': 'WCS', 'external_ref': 'WCS-9001',
            'task_type': 'MOVE', 'equipment_id': 1}

    first = _post(test_client, body, url='/api/v2/device/tasks')
    assert first.status_code == 200
    task = first.get_json()['data']
    assert task['task_no'].startswith('AT-')
    # 状态机 to_state 为小写（created/accepted/...）
    assert task['status'] == 'created'
    assert task['duplicate'] is False

    again = _post(test_client, body, url='/api/v2/device/tasks')
    assert again.status_code == 200
    assert again.get_json()['data']['duplicate'] is True
    assert again.get_json()['data']['id'] == task['id']
    assert len(ds.find('automation_tasks')) == 1


def test_task_report_advances_and_dedupes_event(client):
    test_client, ds = client
    created = _post(test_client, {
        'external_system': 'WCS', 'external_ref': 'WCS-9002',
        'task_type': 'MOVE', 'equipment_id': 1,
    }, url='/api/v2/device/tasks').get_json()['data']
    url = '/api/v2/device/tasks/{0}/events'.format(created['task_no'])

    from meta.services.automation_task_service import AutomationTaskService
    AutomationTaskService(ds).dispatch(created['id'])

    accepted = _post(test_client, {'status': 'accepted', 'event_id': 'task-e1'},
                     url=url)
    assert accepted.status_code == 200
    assert accepted.get_json()['data']['task']['status'] == 'accepted'

    duplicate = _post(test_client, {'status': 'accepted', 'event_id': 'task-e1'},
                      url=url)
    assert duplicate.status_code == 200
    assert duplicate.get_json()['data']['duplicate'] is True
    assert len(ds.find('device_events', {'event_id': 'task-e1'})) == 1

    failed = _post(test_client, {'status': 'failed', 'reason_code': 'PATH_BLOCKED',
                                 'event_id': 'task-e2'}, url=url)
    assert failed.status_code == 200
    assert failed.get_json()['data']['task']['fail_reason_code'] == 'PATH_BLOCKED'


def test_task_report_unknown_task_returns_404(client):
    test_client, _ds = client

    response = _post(test_client, {'status': 'accepted'},
                     url='/api/v2/device/tasks/AT-NOPE/events')

    assert response.status_code == 404
    assert response.get_json()['code'] == 'AUTOMATION_TASK_NOT_FOUND'


def test_task_endpoints_require_signature(client):
    test_client, _ds = client

    response = _post(test_client, {'external_system': 'WCS',
                                   'external_ref': 'WCS-9003'},
                     url='/api/v2/device/tasks', signature='bad')

    assert response.status_code == 403
    assert response.get_json()['code'] == 'DEVICE_SIGNATURE_INVALID'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield