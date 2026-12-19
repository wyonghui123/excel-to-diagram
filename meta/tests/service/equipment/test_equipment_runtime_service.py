# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例用最小 DDL 建 equipment / reason_codes / number_sequences 夹具表，
# 不依赖生产库；raw-SQL 仅限夹具建表与种子。
"""设备运行时 P1：停机服务守卫（D1–D8）与状态映射。

覆盖 spec-device-runtime-p1 §6.1：
  · open → DOWN / changeover → SETUP / planned → MAINTENANCE，close 回退 IDLE；
  · D1 进行中唯一、D2 区间不重叠、D3 时间顺序、D4 原因必填；
  · D5 已关闭不可再关、D7 IOT 拒收、D8 退役设备拒开；
  · 停机号按 `ED-{DATE}-{SEQ}` 递增。
"""

import pytest

from meta.core.datasource import get_data_source
from meta.services.equipment_downtime_service import (
    EquipmentDowntimeService,
    EquipmentRuntimeError,
)
from meta.services.equipment_status_service import EquipmentStatusService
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
)

SEQUENCE = {
    'code': 'EQUIPMENT_DOWNTIME_NO',
    'name': '设备停机单号',
    'pattern': 'ED-{DATE:yyyymmdd}-{SEQ:4}',
    'date_field': 'start_at',
    'start_value': 1,
    'on_exhaust': 'ERROR',
}


@pytest.fixture()
def ds(tmp_path):
    source = _tds.new_compat_conn()
    for ddl in DDL:
        source.execute(ddl)
    source.insert('number_sequences', dict(SEQUENCE))
    source.insert('reason_codes', {
        'scope': 'equipment', 'code': 'EQUIP_FAILURE',
        'name': '设备故障', 'category': 'downtime', 'is_active': 1,
    })
    source.commit()
    yield source


def _seed_equipment(ds, *, lifecycle='INSTALLED', status='IDLE',
                    equipment_no='EQ-001', org_id=1):
    return ds.insert('equipment', {
        'equipment_no': equipment_no,
        'name': '注塑机',
        'lifecycle_status': lifecycle,
        'operational_status': status,
        'org_id': org_id,
    })


def _open(ds, equipment_id, **kwargs):
    return EquipmentDowntimeService(ds).open(equipment_id, **kwargs)


# ------------------------------------------------------------------ 状态映射
def test_open_unplanned_maps_down_and_closes_back_to_idle(ds):
    equipment_id = _seed_equipment(ds)

    opened = _open(ds, equipment_id, start_at='2026-11-10 08:00:00',
                   reason_code='EQUIP_FAILURE')
    downtime = opened['downtime']

    assert downtime['downtime_no'] == 'ED-20261110-0001'
    assert downtime['reason_code'] == 'EQUIP_FAILURE'
    assert opened['status']['to_status'] == 'DOWN'
    assert ds.find('equipment', {'id': equipment_id})[0]['operational_status'] == 'DOWN'
    assert EquipmentStatusService(ds).resolve(equipment_id) == 'DOWN'

    closed = EquipmentDowntimeService(ds).close(
        downtime['id'], end_at='2026-11-10 09:30:00')
    assert closed['end_at'] == '2026-11-10 09:30:00'
    assert closed['status']['to_status'] == 'IDLE'
    assert EquipmentStatusService(ds).resolve(equipment_id) == 'IDLE'


def test_open_changeover_maps_setup(ds):
    equipment_id = _seed_equipment(ds)

    opened = _open(ds, equipment_id, downtime_type='changeover',
                   start_at='2026-11-10 08:00:00')

    assert opened['status']['to_status'] == 'SETUP'
    assert EquipmentStatusService(ds).resolve(equipment_id) == 'SETUP'


def test_open_planned_maps_maintenance(ds):
    equipment_id = _seed_equipment(ds)

    opened = _open(ds, equipment_id, downtime_type='planned',
                   start_at='2026-11-10 08:00:00',
                   reason_code='EQUIP_FAILURE')

    assert opened['status']['to_status'] == 'MAINTENANCE'


# ------------------------------------------------------------------ D1 / D2
def test_d1_reject_second_open_downtime(ds):
    equipment_id = _seed_equipment(ds)
    _open(ds, equipment_id, start_at='2026-11-10 08:00:00')

    with pytest.raises(EquipmentRuntimeError) as excinfo:
        _open(ds, equipment_id, start_at='2026-11-10 10:00:00')
    assert excinfo.value.code == 'EQUIPMENT_DOWNTIME_ALREADY_OPEN'


def test_d2_reject_overlapping_history(ds):
    equipment_id = _seed_equipment(ds)
    opened = _open(ds, equipment_id, start_at='2026-11-10 08:00:00',
                   reason_code='EQUIP_FAILURE')
    EquipmentDowntimeService(ds).close(opened['downtime']['id'],
                                       end_at='2026-11-10 09:00:00')

    with pytest.raises(EquipmentRuntimeError) as excinfo:
        _open(ds, equipment_id, start_at='2026-11-10 08:30:00')
    assert excinfo.value.code == 'EQUIPMENT_DOWNTIME_OVERLAP'


def test_d2_allows_adjacent_window(ds):
    equipment_id = _seed_equipment(ds)
    opened = _open(ds, equipment_id, start_at='2026-11-10 08:00:00',
                   reason_code='EQUIP_FAILURE')
    EquipmentDowntimeService(ds).close(opened['downtime']['id'],
                                       end_at='2026-11-10 09:00:00')

    again = _open(ds, equipment_id, start_at='2026-11-10 09:00:00',
                  reason_code='EQUIP_FAILURE')
    assert again['downtime']['downtime_no'] == 'ED-20261110-0002'


# ------------------------------------------------------------------ D3 / D4 / D5
def test_d3_reject_end_before_start(ds):
    equipment_id = _seed_equipment(ds)
    opened = _open(ds, equipment_id, start_at='2026-11-10 08:00:00',
                   reason_code='EQUIP_FAILURE')

    with pytest.raises(EquipmentRuntimeError) as excinfo:
        EquipmentDowntimeService(ds).close(
            opened['downtime']['id'], end_at='2026-11-10 07:00:00')
    assert excinfo.value.code == 'EQUIPMENT_DOWNTIME_TIME_INVALID'


def test_d4_close_unplanned_requires_reason(ds):
    equipment_id = _seed_equipment(ds)
    opened = _open(ds, equipment_id, start_at='2026-11-10 08:00:00')

    with pytest.raises(EquipmentRuntimeError) as excinfo:
        EquipmentDowntimeService(ds).close(
            opened['downtime']['id'], end_at='2026-11-10 09:00:00')
    assert excinfo.value.code == 'EQUIPMENT_DOWNTIME_REASON_REQUIRED'


def test_d5_reject_close_again(ds):
    equipment_id = _seed_equipment(ds)
    opened = _open(ds, equipment_id, start_at='2026-11-10 08:00:00',
                   reason_code='EQUIP_FAILURE')
    service = EquipmentDowntimeService(ds)
    service.close(opened['downtime']['id'], end_at='2026-11-10 09:00:00')

    with pytest.raises(EquipmentRuntimeError) as excinfo:
        service.close(opened['downtime']['id'], end_at='2026-11-10 10:00:00')
    assert excinfo.value.code == 'EQUIPMENT_DOWNTIME_CLOSED'


# ------------------------------------------------------------------ D7 / D8
def test_d7_reject_iot_source(ds):
    equipment_id = _seed_equipment(ds)

    with pytest.raises(EquipmentRuntimeError) as excinfo:
        _open(ds, equipment_id, source='IOT', start_at='2026-11-10 08:00:00')
    assert excinfo.value.code == 'EQUIPMENT_DOWNTIME_SOURCE_UNSUPPORTED'


def test_d8_reject_retired_equipment(ds):
    equipment_id = _seed_equipment(ds, lifecycle='RETIRED',
                                   status='OFFLINE')

    with pytest.raises(EquipmentRuntimeError) as excinfo:
        _open(ds, equipment_id, start_at='2026-11-10 08:00:00')
    assert excinfo.value.code == 'EQUIPMENT_DOWNTIME_EQUIPMENT_RETIRED'


def test_reason_scope_must_be_equipment(ds):
    equipment_id = _seed_equipment(ds)
    ds.insert('reason_codes', {
        'scope': 'work_order', 'code': 'WO_FAILURE',
        'name': '工单原因', 'category': 'downtime', 'is_active': 1,
    })
    ds.commit()

    with pytest.raises(EquipmentRuntimeError) as excinfo:
        _open(ds, equipment_id, start_at='2026-11-10 08:00:00',
              reason_code='WO_FAILURE')
    assert excinfo.value.code == 'EQUIPMENT_DOWNTIME_REASON_INVALID'


# ------------------------------------------------------------------ 列表
def test_list_open_filters_by_equipment_and_org(ds):
    first = _seed_equipment(ds, equipment_no='EQ-001', org_id=1)
    second = _seed_equipment(ds, equipment_no='EQ-002', org_id=2)
    _open(ds, first, start_at='2026-11-10 08:00:00')
    _open(ds, second, start_at='2026-11-10 09:00:00')

    service = EquipmentDowntimeService(ds)
    assert [row['equipment_id'] for row in service.list_open(org_id=1)] == [first]
    assert len(service.list_open()) == 2
    assert service.find_open(first)['equipment_id'] == first