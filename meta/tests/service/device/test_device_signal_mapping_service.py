# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例用最小 DDL 建连接/映射夹具表，不依赖生产库。
"""设备信号映射：M1–M4 校验与解析缓存（spec §3.2 / §5.1）。"""

import pytest

from meta.core.datasource import get_data_source
from meta.services.device_signal_mapping_service import (
    DeviceMappingError,
    DeviceSignalMappingService,
)
from meta.tests import test_db_support as _tds

@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


DDL = (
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
    """CREATE TABLE measuring_points (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(64),
        object_type VARCHAR(32),
        object_id INTEGER,
        characteristic_id INTEGER,
        unit_id INTEGER
    )""",
)


@pytest.fixture()
def ds(tmp_path):
    source = _tds.new_compat_conn()
    for ddl in DDL:
        source.execute(ddl)
    source.insert('integration_connection', {
        'code': 'iot_line1', 'name': '一号线 IoT', 'channel_type': 'mqtt',
        'direction': 'inbound', 'enabled': 1,
        'signature_tolerance_seconds': 300, 'secret_ref': 'env:TEST_SECRET',
    })
    source.commit()
    DeviceSignalMappingService(source).invalidate()
    yield source
    DeviceSignalMappingService(source).invalidate()


def _payload(**overrides):
    data = {
        'connection_id': 1, 'tag': 'EQ01_RUN', 'tag_kind': 'DOWNTIME',
        'equipment_id': 10, 'is_active': True,
    }
    data.update(overrides)
    return data


def test_validate_ok_normalizes(ds):
    result = DeviceSignalMappingService(ds).validate(_payload())

    assert result['tag'] == 'EQ01_RUN'
    assert result['tag_kind'] == 'DOWNTIME'
    assert result['equipment_id'] == 10
    assert result['measuring_point_id'] is None
    assert result['is_active'] == 1


def test_validate_m1_requires_target(ds):
    with pytest.raises(DeviceMappingError) as exc:
        DeviceSignalMappingService(ds).validate(_payload(equipment_id=None))
    assert exc.value.code == 'DEVICE_MAPPING_TARGET_REQUIRED'


def test_validate_m2_measurement_needs_point(ds):
    with pytest.raises(DeviceMappingError) as exc:
        DeviceSignalMappingService(ds).validate(
            _payload(tag_kind='MEASUREMENT', equipment_id=None,
                     measuring_point_id=None, resource_id=3))
    assert exc.value.code == 'DEVICE_MAPPING_POINT_REQUIRED'


def test_validate_m3_downtime_needs_equipment(ds):
    with pytest.raises(DeviceMappingError) as exc:
        DeviceSignalMappingService(ds).validate(
            _payload(tag_kind='DOWNTIME', equipment_id=None,
                     measuring_point_id=5))
    assert exc.value.code == 'DEVICE_MAPPING_EQUIPMENT_REQUIRED'


@pytest.mark.parametrize('updates', [
    {'enabled': 0},
    {'direction': 'outbound'},
])
def test_validate_m4_connection_gate(ds, updates):
    ds.update('integration_connection', 1, updates)
    with pytest.raises(DeviceMappingError) as exc:
        DeviceSignalMappingService(ds).validate(_payload())
    assert exc.value.code == 'DEVICE_CONNECTION_DIRECTION_DENIED'
    assert exc.value.status == 403


def test_validate_rejects_unknown_tag_kind(ds):
    with pytest.raises(DeviceMappingError) as exc:
        DeviceSignalMappingService(ds).validate(_payload(tag_kind='STATE'))
    assert exc.value.code == 'DEVICE_MAPPING_KIND_INVALID'


def test_resolve_hit_and_invalidate(ds):
    mapping_id = ds.insert('device_signal_mappings', {
        'connection_id': 1, 'tag': 'EQ01_RUN', 'tag_kind': 'DOWNTIME',
        'equipment_id': 10, 'is_active': 1,
    })
    ds.commit()
    service = DeviceSignalMappingService(ds)

    assert service.resolve(1, 'EQ01_RUN')['id'] == mapping_id

    # 命中缓存：库里改了也仍旧值
    ds.update('device_signal_mappings', mapping_id, {'equipment_id': 99})
    assert service.resolve(1, 'EQ01_RUN')['equipment_id'] == 10

    service.invalidate(1)
    assert service.resolve(1, 'EQ01_RUN')['equipment_id'] == 99


def test_resolve_inactive_or_missing_raises(ds):
    ds.insert('device_signal_mappings', {
        'connection_id': 1, 'tag': 'EQ01_OFF', 'tag_kind': 'DOWNTIME',
        'equipment_id': 10, 'is_active': 0,
    })
    ds.commit()
    with pytest.raises(DeviceMappingError) as exc:
        DeviceSignalMappingService(ds).resolve(1, 'EQ01_OFF')
    assert exc.value.code == 'UNMAPPED_SIGNAL'

    with pytest.raises(DeviceMappingError) as exc:
        DeviceSignalMappingService(ds).resolve(1, 'NOT_EXIST')
    assert exc.value.code == 'UNMAPPED_SIGNAL'