# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例用最小 DDL 建设备/停机/连接/映射/事件/测量夹具表，不依赖生产库。
"""设备事件入站：幂等回执与业务应用（spec §5.2 / §6.1，E1–E6）。"""

from datetime import datetime, timedelta

import pytest

from meta.core.datasource import get_data_source
from meta.services.device_event_ingest_service import (
    DeviceEventIngestService,
    DeviceIngestError,
)
from meta.tests import test_db_support as _tds

@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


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
)

SEQUENCE = {
    'code': 'EQUIPMENT_DOWNTIME_NO',
    'name': '设备停机单号',
    'pattern': 'ED-{DATE:yyyymmdd}-{SEQ:4}',
    'date_field': 'start_at',
    'start_value': 1,
    'on_exhaust': 'ERROR',
}


def _ago(minutes=30):
    return (datetime.now() - timedelta(minutes=minutes)).strftime(
        '%Y-%m-%d %H:%M:%S')


@pytest.fixture()
def ds(tmp_path):
    source = _tds.new_compat_conn()
    for ddl in DDL:
        source.execute(ddl)
    source.insert('number_sequences', dict(SEQUENCE))
    source.insert('reason_codes', {
        'scope': 'equipment', 'code': 'UNATTRIBUTED',
        'name': '未归因', 'category': 'downtime', 'is_active': 1,
    })
    source.insert('equipment', {
        'equipment_no': 'EQ-001', 'name': '输送线', 'lifecycle_status': 'INSTALLED',
        'operational_status': 'IDLE', 'org_id': 1,
    })
    source.insert('integration_connection', {
        'code': 'iot_line1', 'name': '一号线 IoT', 'channel_type': 'mqtt',
        'direction': 'inbound', 'enabled': 1,
        'signature_tolerance_seconds': 300, 'secret_ref': 'env:TEST_SECRET',
    })
    source.insert('device_signal_mappings', {
        'connection_id': 1, 'tag': 'EQ01_DOWNTIME', 'tag_kind': 'DOWNTIME',
        'equipment_id': 1, 'is_active': 1,
    })
    source.insert('measuring_points', {
        'code': 'MP-001', 'object_type': 'EQUIPMENT', 'object_id': 1,
        'characteristic_id': 7, 'unit_id': 2,
    })
    source.insert('device_signal_mappings', {
        'connection_id': 1, 'tag': 'EQ01_TEMP', 'tag_kind': 'MEASUREMENT',
        'measuring_point_id': 1, 'equipment_id': 1, 'is_active': 1,
    })
    source.commit()
    yield source


def _service(ds):
    return DeviceEventIngestService(ds)


def _event(event_id, event_type, tag, **overrides):
    data = {
        'event_id': event_id,
        'event_type': event_type,
        'tag': tag,
        'occurred_at': _ago(30),
    }
    data.update(overrides)
    return data


def _count(ds, table, **filters):
    rows = ds.find(table, filters or None)
    return len(rows)


def test_connection_direction_gate(ds):
    ds.update('integration_connection', 1, {'direction': 'outbound'})
    with pytest.raises(DeviceIngestError) as exc:
        _service(ds).ingest('iot_line1', _event('e1', 'DOWNTIME_START',
                                                'EQ01_DOWNTIME'))
    assert exc.value.code == 'DEVICE_CONNECTION_DIRECTION_DENIED'
    assert exc.value.status == 403


def test_unsupported_event_type_rejected(ds):
    for event_type in ('STATE', 'TASK_EVENT', 'WHATEVER'):
        with pytest.raises(DeviceIngestError) as exc:
            _service(ds).ingest('iot_line1', _event('e2', event_type,
                                                    'EQ01_DOWNTIME'))
        assert exc.value.code == 'EVENT_TYPE_NOT_ENABLED'
    assert _count(ds, 'device_events') == 0


def test_future_occurred_at_rejected(ds):
    future = (datetime.now() + timedelta(minutes=10)).strftime(
        '%Y-%m-%d %H:%M:%S')
    with pytest.raises(DeviceIngestError) as exc:
        _service(ds).ingest('iot_line1', _event(
            'e3', 'DOWNTIME_START', 'EQ01_DOWNTIME', occurred_at=future))
    assert exc.value.code == 'EVENT_TIME_INVALID'


def test_unmapped_signal_leaves_rejected_receipt(ds):
    with pytest.raises(DeviceIngestError) as exc:
        _service(ds).ingest('iot_line1', _event('e4', 'DOWNTIME_START',
                                                'NO_SUCH_TAG'))
    assert exc.value.code == 'UNMAPPED_SIGNAL'

    events = ds.find('device_events', {'event_id': 'e4'})
    assert len(events) == 1
    assert events[0]['status'] == 'REJECTED'
    assert events[0]['error_code'] == 'UNMAPPED_SIGNAL'


def test_downtime_start_is_idempotent(ds):
    service = _service(ds)
    first = service.ingest('iot_line1', _event('e5', 'DOWNTIME_START',
                                               'EQ01_DOWNTIME'))

    assert first['status'] == 'APPLIED'
    assert first['duplicate'] is False
    assert first['target_object'] == 'equipment_downtime'
    assert first['target_id']

    second = service.ingest('iot_line1', _event('e5', 'DOWNTIME_START',
                                                'EQ01_DOWNTIME'))
    assert second['duplicate'] is True
    assert second['target_id'] == first['target_id']

    assert _count(ds, 'device_events') == 1
    downtime = ds.find('equipment_downtimes')[0]
    assert downtime['source'] == 'IOT'
    assert downtime['reason_code'] == 'UNATTRIBUTED'
    assert ds.find('equipment', {'id': 1})[0]['operational_status'] == 'DOWN'


def test_downtime_end_without_open_is_rejected(ds):
    with pytest.raises(DeviceIngestError) as exc:
        _service(ds).ingest('iot_line1', _event('e6', 'DOWNTIME_END',
                                                'EQ01_DOWNTIME'))
    assert exc.value.code == 'NO_OPEN_DOWNTIME'
    assert exc.value.status == 409

    events = ds.find('device_events', {'event_id': 'e6'})
    assert events[0]['status'] == 'REJECTED'
    assert events[0]['error_code'] == 'NO_OPEN_DOWNTIME'


def test_downtime_end_closes_open_and_restores_status(ds):
    service = _service(ds)
    service.ingest('iot_line1', _event('e7', 'DOWNTIME_START',
                                       'EQ01_DOWNTIME', occurred_at=_ago(30)))

    receipt = service.ingest('iot_line1', _event(
        'e8', 'DOWNTIME_END', 'EQ01_DOWNTIME', occurred_at=_ago(5)))
    assert receipt['status'] == 'APPLIED'
    assert receipt['target_object'] == 'equipment_downtime'

    downtime = ds.find('equipment_downtimes')[0]
    assert downtime['end_at']
    assert ds.find('equipment', {'id': 1})[0]['operational_status'] == 'IDLE'


def test_measurement_writes_record(ds):
    receipt = _service(ds).ingest('iot_line1', _event(
        'e9', 'MEASUREMENT', 'EQ01_TEMP', value=36.5, quality='GOOD'))

    assert receipt['status'] == 'APPLIED'
    assert receipt['target_object'] == 'measurement_record'

    records = ds.find('measurement_records')
    assert len(records) == 1
    assert records[0]['source'] == 'IOT'
    assert records[0]['source_ref'] == 'e9'
    assert records[0]['subject_type'] == 'EQUIPMENT'
    assert records[0]['subject_id'] == 1
    assert records[0]['characteristic_id'] == 7
    assert records[0]['uom_id'] == 2
    assert records[0]['value_num'] == 36.5


def test_payload_truncated_to_budget(ds):
    big = {'blob': 'x' * 5000}
    receipt = _service(ds).ingest('iot_line1', _event(
        'e10', 'MEASUREMENT', 'EQ01_TEMP', value=1, payload=big))
    assert receipt['status'] == 'APPLIED'

    event = ds.find('device_events', {'event_id': 'e10'})[0]
    assert '_truncated' in event['payload']