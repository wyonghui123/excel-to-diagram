# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例用最小 DDL 建 resource_groups / members / equipment /
# equipment_downtimes 夹具表，不依赖生产库。
"""设备组运行时归约（P2 §5.4）。

覆盖：
  · 组内多设备重叠停机按区间并集只算一次（30min 而非 60min）；
  · 子组递归汇总、成员资源→设备映射、非在役设备忽略；
  · 窗口裁剪；空成员返回零值；事件数取合并后区间数；
  · 防环抛 GROUP_HIERARCHY_CYCLE；瓶颈取最大子组。
"""

import pytest

from meta.core.datasource import get_data_source
from meta.services.equipment_group_runtime_service import (
    EquipmentGroupRuntimeService,
    GroupRuntimeError,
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
        resource_id INTEGER,
        org_id INTEGER,
        tenant_id INTEGER DEFAULT 1
    )""",
    """CREATE TABLE resource_groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(64),
        name VARCHAR(128),
        group_kind VARCHAR(32),
        work_center_kind VARCHAR(32),
        membership_mode VARCHAR(16) DEFAULT 'members',
        parent_group_id INTEGER,
        is_bottleneck INTEGER DEFAULT 0,
        is_active INTEGER DEFAULT 1,
        org_id INTEGER,
        tenant_id INTEGER DEFAULT 1
    )""",
    """CREATE TABLE resource_group_members (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        group_id INTEGER NOT NULL,
        resource_id INTEGER NOT NULL,
        is_primary INTEGER DEFAULT 1,
        tenant_id INTEGER DEFAULT 1
    )""",
    """CREATE TABLE equipment_downtimes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        downtime_no VARCHAR(64) NOT NULL,
        equipment_id INTEGER NOT NULL,
        start_at DATETIME NOT NULL,
        end_at DATETIME,
        downtime_type VARCHAR(20) NOT NULL,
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

WINDOW = ('2026-11-01 00:00:00', '2026-11-01 01:00:00')


@pytest.fixture()
def ds(tmp_path):
    source = _tds.new_compat_conn()
    for ddl in DDL:
        source.execute(ddl)
    source.commit()
    return source


def _group(ds, *, name='产线', mode='members', parent=None, active=1):
    return ds.insert('resource_groups', {
        'code': 'G-{0}'.format(name), 'name': name, 'group_kind': 'LINE',
        'membership_mode': mode, 'parent_group_id': parent,
        'is_active': active,
    })


def _equipment(ds, *, no, resource_id, lifecycle='INSTALLED'):
    return ds.insert('equipment', {
        'equipment_no': no, 'name': no, 'lifecycle_status': lifecycle,
        'operational_status': 'IDLE', 'resource_id': resource_id,
    })


def _downtime(ds, equipment_id, start, end, kind='unplanned'):
    return ds.insert('equipment_downtimes', {
        'downtime_no': 'ED-{0}'.format(equipment_id),
        'equipment_id': equipment_id,
        'start_at': start, 'end_at': end, 'downtime_type': kind,
    })


def _kpi(ds, group_id):
    return EquipmentGroupRuntimeService(ds).kpi(group_id, *WINDOW)


# ------------------------------------------------------------------ 并集
def test_overlapping_downtime_counts_once(ds):
    group_id = _group(ds, name='产线A')
    eq1 = _equipment(ds, no='EQ-1', resource_id=11)
    eq2 = _equipment(ds, no='EQ-2', resource_id=12)
    ds.insert('resource_group_members', {'group_id': group_id, 'resource_id': 11})
    ds.insert('resource_group_members', {'group_id': group_id, 'resource_id': 12})
    # 两台设备同时停 30 分钟
    _downtime(ds, eq1, '2026-11-01 00:10:00', '2026-11-01 00:40:00')
    _downtime(ds, eq2, '2026-11-01 00:10:00', '2026-11-01 00:40:00')

    kpi = _kpi(ds, group_id)

    assert kpi['equipment_count'] == 2
    assert kpi['observed_minutes'] == 60.0
    assert kpi['unplanned_minutes'] == 30.0
    assert kpi['unplanned_events'] == 1
    assert kpi['mttr_minutes'] == 30.0
    assert kpi['mtbf_minutes'] == 30.0
    assert kpi['unplanned_availability_pct'] == 50.0
    assert kpi['formula_version'] == 'p2_group'


def test_downtime_clipped_to_window(ds):
    group_id = _group(ds, name='产线B')
    eq = _equipment(ds, no='EQ-3', resource_id=13)
    ds.insert('resource_group_members', {'group_id': group_id, 'resource_id': 13})
    # 跨窗口边界：窗口内实际 20 分钟
    _downtime(ds, eq, '2026-10-31 23:50:00', '2026-11-01 00:20:00')

    kpi = _kpi(ds, group_id)

    assert kpi['unplanned_minutes'] == 20.0


def test_ignores_non_active_equipment(ds):
    group_id = _group(ds, name='产线C')
    _equipment(ds, no='EQ-4', resource_id=14, lifecycle='RETIRED')
    ds.insert('resource_group_members', {'group_id': group_id, 'resource_id': 14})

    kpi = _kpi(ds, group_id)

    assert kpi['equipment_count'] == 0
    assert kpi['unplanned_minutes'] == 0.0


# ------------------------------------------------------------------ 组树
def test_children_mode_recurses_into_subgroups(ds):
    root = _group(ds, name='总装', mode='children')
    left = _group(ds, name='装配左', parent=root)
    right = _group(ds, name='装配右', parent=root)
    eq1 = _equipment(ds, no='EQ-5', resource_id=15)
    eq2 = _equipment(ds, no='EQ-6', resource_id=16)
    ds.insert('resource_group_members', {'group_id': left, 'resource_id': 15})
    ds.insert('resource_group_members', {'group_id': right, 'resource_id': 16})
    _downtime(ds, eq1, '2026-11-01 00:00:00', '2026-11-01 00:15:00')
    _downtime(ds, eq2, '2026-11-01 00:00:00', '2026-11-01 00:45:00')

    kpi = _kpi(ds, root)

    assert kpi['equipment_count'] == 2
    # 并集 45 分钟（15 被 45 覆盖）
    assert kpi['unplanned_minutes'] == 45.0
    # 瓶颈：右组 45min > 左组 15min
    assert kpi['bottleneck']['type'] == 'group'
    assert kpi['bottleneck']['id'] == right
    assert kpi['bottleneck']['unplanned_minutes'] == 45.0


def test_cycle_detected(ds):
    a = _group(ds, name='环A', mode='children')
    b = _group(ds, name='环B', mode='children', parent=a)
    ds.execute('UPDATE resource_groups SET parent_group_id = ? WHERE id = ?',
               [b, a])
    ds.commit()

    with pytest.raises(GroupRuntimeError) as excinfo:
        EquipmentGroupRuntimeService(ds).descendants(a)
    assert excinfo.value.code == 'GROUP_HIERARCHY_CYCLE'


def test_empty_group_returns_zeros(ds):
    group_id = _group(ds, name='空组')

    kpi = _kpi(ds, group_id)

    assert kpi['equipment_count'] == 0
    assert kpi['observed_minutes'] == 60.0
    assert kpi['unplanned_minutes'] == 0.0
    assert kpi['unplanned_events'] == 0
    assert kpi['mttr_minutes'] is None
    assert kpi['mtbf_minutes'] is None
    assert kpi['unplanned_availability_pct'] == 100.0
    assert kpi['bottleneck'] is None


def test_unknown_group_raises_not_found(ds):
    with pytest.raises(GroupRuntimeError) as excinfo:
        _kpi(ds, 999)
    assert excinfo.value.code == 'RESOURCE_GROUP_NOT_FOUND'
    assert excinfo.value.status == 404


def test_invalid_window_rejected(ds):
    group_id = _group(ds, name='产线D')

    with pytest.raises(GroupRuntimeError) as excinfo:
        EquipmentGroupRuntimeService(ds).kpi(group_id, *reversed(WINDOW))
    assert excinfo.value.code == 'INVALID_ARGUMENT'