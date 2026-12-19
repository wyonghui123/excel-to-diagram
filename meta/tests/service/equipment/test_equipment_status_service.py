# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例用最小 DDL 建 equipment / equipment_downtimes 夹具表，
# 不依赖生产库；raw-SQL 仅限夹具建表与读取断言。
"""设备运行状态服务（P1）：优先级 / 退役 / 幂等 / 报工钩子。

覆盖 spec-device-runtime-p1 §9：
  ① 进行中停机时 recompute 不被 IDLE 覆盖；
  ② 退役设备 recompute → OFFLINE；
  ③ 已退役设备 transition 跳过；
  ④ 同状态 transition 幂等 skipped='same_status'；
  ⑤ 报工钩子不改有进行中停机的设备状态。
"""

import pytest

from meta.core.datasource import get_data_source
from meta.services.equipment_status_service import EquipmentStatusService
from meta.services.production_reporting_service import ProductionReportingService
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


@pytest.fixture()
def ds(tmp_path):
    source = _tds.new_compat_conn()
    for ddl in DDL:
        source.execute(ddl)
    source.insert('equipment', {
        'equipment_no': 'EQ-001', 'name': '注塑机',
        'lifecycle_status': 'INSTALLED', 'operational_status': 'IDLE',
        'org_id': 1, 'resource_id': 77,
    })
    source.insert('equipment', {
        'equipment_no': 'EQ-002', 'name': '旧机床',
        'lifecycle_status': 'RETIRED', 'operational_status': 'IDLE',
        'org_id': 1, 'resource_id': 88,
    })
    source.commit()
    return source


def _add_open_downtime(ds, equipment_id, downtime_type='unplanned'):
    ds.insert('equipment_downtimes', {
        'downtime_no': 'ED-TEST-{0}'.format(equipment_id),
        'equipment_id': equipment_id,
        'start_at': '2026-11-20 08:00:00',
        'end_at': None,
        'downtime_type': downtime_type,
        'source': 'MANUAL',
    })
    ds.commit()


def _status(ds, equipment_id):
    return ds.find('equipment', {'id': equipment_id})[0]['operational_status']


def test_recompute_keeps_downtime_status(ds):
    """① 进行中停机优先：IDLE 不被 recompute 覆盖，仍推导为 DOWN。"""
    _add_open_downtime(ds, 1)
    result = EquipmentStatusService(ds).recompute(1)
    assert result['to_status'] == 'DOWN'
    assert _status(ds, 1) == 'DOWN'


def test_retired_equipment_recomputes_to_offline(ds):
    """② 退役设备 recompute → OFFLINE（生命周期优先级最高）。"""
    result = EquipmentStatusService(ds).recompute(2)
    assert result['to_status'] == 'OFFLINE'
    assert _status(ds, 2) == 'OFFLINE'


def test_transition_skipped_for_retired_equipment(ds):
    """③ 已退役设备除 OFFLINE 外一律跳过，且不写库。"""
    result = EquipmentStatusService(ds).transition(
        2, 'RUNNING', source='PRODUCTION_REPORT', source_ref='9')
    assert result['skipped'] == 'equipment_offline'
    assert _status(ds, 2) == 'IDLE'


def test_transition_same_status_idempotent(ds):
    """④ 目标状态 = 现值时跳过（不产生写操作）。"""
    ds.update('equipment', 1, {'operational_status': 'DOWN'})
    ds.commit()
    result = EquipmentStatusService(ds).transition(1, 'DOWN', source='RECOMPUTE')
    assert result['skipped'] == 'same_status'
    assert result['from_status'] == 'DOWN'


def test_production_report_hook_skips_open_downtime(ds):
    """⑤ 报工钩子遇到进行中停机不改状态（避免覆盖 DOWN）。"""
    _add_open_downtime(ds, 1)
    ds.update('equipment', 1, {'operational_status': 'DOWN'})
    ds.commit()

    ProductionReportingService(ds)._mark_equipment_running(
        {'id': 9, 'resource_id': 77})

    assert _status(ds, 1) == 'DOWN'