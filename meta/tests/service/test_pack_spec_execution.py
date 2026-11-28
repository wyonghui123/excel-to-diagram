# -*- coding: utf-8 -*-
"""pack_spec 装箱服务测试（wms_pack 按规格产出嵌套 handling_unit）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_pack_spec_execution.py

依据: docs/specs/spec-wms-pack-spec-2026-11-26.md §5.1 / §6。
"""
import logging

from meta.core.asset_rule_codes import PACK_MIXING_VIOLATION
from meta.core.asset_rule_params import PARAM_WMS_MIXING_TRACE_ENABLED
from meta.services.work_execution_service import WorkExecutionService
from meta.tests.inventory_test_doubles import LOCATION_ID, MemDS, ORG_ID, UOM_ID
from meta.tests.shared.schema_subset import create_tables
from meta.tests.shared.work_execution_fixtures import (
    add_container_type, add_non_move_task, add_pack_spec, add_pack_tables,
    add_uom_conversion_mismatch, build_non_move_db, set_rule_parameter)

PACK_TASK_ID = 't-wms-pack-spec-0001'
PACK_SPEC_ID = 9001
CTN_TYPE_ID = 9101
PLT_TYPE_ID = 9102
PACK_UOM_ID = 31


def _setup(pack_spec_id=PACK_SPEC_ID, mixing=None, level2_qty=12,
           level3_qty=50):
    conn = build_non_move_db()
    add_pack_tables(conn)
    add_container_type(conn, CTN_TYPE_ID, category='carton', code='CTN_S')
    add_container_type(conn, PLT_TYPE_ID, category='pallet', code='PLT_1200')
    spec_lines = [
        (1, None, None, UOM_ID, 1),
        (2, 1, CTN_TYPE_ID, UOM_ID, level2_qty),
        (3, 2, PLT_TYPE_ID, UOM_ID, level3_qty),
    ]
    add_pack_spec(conn, pack_spec_id, spec_lines, mixing_constraint=mixing)
    add_non_move_task(conn, 'wms_pack', PACK_TASK_ID,
                      inputs={'pack_spec_id': pack_spec_id})
    return conn, MemDS(conn)


def _confirm(ds, token, lines, **extra):
    payload = {'client_token': token, 'lines': lines}
    payload.update(extra)
    return WorkExecutionService(ds).confirm_task(PACK_TASK_ID, payload, 'tester')


def _hus_by_type(conn, hu_type):
    return conn.execute(
        'SELECT id, parent_hu_id, root_hu_id, container_type_id '
        'FROM handling_units WHERE hu_type = ? ORDER BY id',
        [hu_type]).fetchall()


def _txn_count(conn):
    return conn.execute(
        'SELECT COUNT(*) FROM inventory_transactions').fetchone()[0]


def _cartons_per_parent(conn):
    return [row[1] for row in conn.execute(
        'SELECT parent_hu_id, COUNT(*) FROM handling_units '
        "WHERE hu_type = 'carton' GROUP BY parent_hu_id ORDER BY parent_hu_id"
    ).fetchall()]


# ----------------------------------------------------------------------
# §6.2 装箱产出嵌套 handling_unit（12 件/箱 → 50 箱/托）
# ----------------------------------------------------------------------
def test_pack_spec_nested_hu_120_10_1():
    """120 件 → 10 箱 → 1 托；箱挂托下，托为根；不产数量事务。"""
    conn, ds = _setup()
    result = _confirm(ds, 'tok-pack-120', [{'seq': 1, 'qty': 120}],
                      org_id=ORG_ID, location_id=LOCATION_ID)
    assert result['task_status'] == 'done'
    assert _txn_count(conn) == 0

    pallets = _hus_by_type(conn, 'pallet')
    cartons = _hus_by_type(conn, 'carton')
    assert len(pallets) == 1
    assert len(cartons) == 10

    pallet_id, pallet_parent, pallet_root, pallet_ct = pallets[0]
    assert pallet_parent is None
    assert pallet_root == pallet_id
    assert pallet_ct == PLT_TYPE_ID
    for _cid, parent, root, ct in cartons:
        assert parent == pallet_id
        assert root == pallet_id
        assert ct == CTN_TYPE_ID


def test_pack_spec_rounds_up_partial_pallet():
    """非整托向上取整：61 件 → 6 箱 → 2 托（5 箱/托，最后一托 1 箱）。"""
    conn, ds = _setup(level3_qty=5)
    _confirm(ds, 'tok-pack-61', [{'seq': 1, 'qty': 61}],
             org_id=ORG_ID, location_id=LOCATION_ID)
    assert len(_hus_by_type(conn, 'carton')) == 6
    assert len(_hus_by_type(conn, 'pallet')) == 2
    assert sorted(_cartons_per_parent(conn)) == [1, 5]


# ----------------------------------------------------------------------
# §6.3 qty_per_parent vs uom_conversion.factor 冲突告警
# ----------------------------------------------------------------------
def test_pack_spec_uom_mismatch_warns(caplog):
    """装箱 12 件/箱 与账务换算 factor=10 冲突 → PACK_SPEC_UOM_MISMATCH 告警。"""
    conn = build_non_move_db()
    add_pack_tables(conn)
    add_uom_conversion_mismatch(conn, base_uom_id=UOM_ID, pack_uom_id=PACK_UOM_ID,
                                factor=10.0)
    add_container_type(conn, CTN_TYPE_ID, category='carton', code='CTN_S')
    add_container_type(conn, PLT_TYPE_ID, category='pallet', code='PLT_1200')
    spec_lines = [
        (1, None, None, UOM_ID, 1),
        (2, 1, CTN_TYPE_ID, PACK_UOM_ID, 12),
        (3, 2, PLT_TYPE_ID, UOM_ID, 50),
    ]
    add_pack_spec(conn, PACK_SPEC_ID, spec_lines)
    add_non_move_task(conn, 'wms_pack', PACK_TASK_ID,
                      inputs={'pack_spec_id': PACK_SPEC_ID})
    with caplog.at_level(logging.WARNING,
                         logger='meta.services.work_execution_service'):
        _confirm(MemDS(conn), 'tok-pack-mismatch', [{'seq': 1, 'qty': 12}],
                 org_id=ORG_ID, location_id=LOCATION_ID)
    assert 'PACK_SPEC_UOM_MISMATCH' in caplog.text


# ----------------------------------------------------------------------
# §6.5 混装约束：值变化即换箱
# ----------------------------------------------------------------------
def test_pack_spec_mixing_constraint_split():
    """mixing_constraint=['batch_id'] 时不同批次不共箱（各成一组、各产一托）。"""
    conn, ds = _setup(mixing=['batch_id'])
    lines = [
        {'seq': 1, 'qty': 60, 'batch_id': 11},
        {'seq': 2, 'qty': 60, 'batch_id': 12},
    ]
    result = _confirm(ds, 'tok-pack-mix', lines, org_id=ORG_ID,
                      location_id=LOCATION_ID)
    assert result['task_status'] == 'done'
    assert len(_hus_by_type(conn, 'carton')) == 10
    assert len(_hus_by_type(conn, 'pallet')) == 2
    assert sorted(_cartons_per_parent(conn)) == [5, 5]


# ----------------------------------------------------------------------
# W6 分组原语接线：新旧等价 + 缺失值语义 + 词表过滤
# ----------------------------------------------------------------------
def _legacy_group(lines, fields):
    """W6 接线前的 tuple-key 分组（仅测试内用于等价断言）。"""
    groups = {}
    for line in lines:
        key = tuple(line.get(field) for field in fields)
        groups.setdefault(key, []).append(line)
    return list(groups.values())


def test_pack_grouping_matches_legacy_tuple_key():
    """完整维度值下，新原语分组结果与旧 tuple-key 分组一致。"""
    conn, ds = _setup()
    service = WorkExecutionService(ds)
    lines = [
        {'seq': 1, 'batch_id': 11},
        {'seq': 2, 'batch_id': 12},
        {'seq': 3, 'batch_id': 11},
    ]
    fields = ['batch_id']
    new_groups = service._group_lines_by_mixing(lines, fields)
    assert [[line['seq'] for line in group] for group in new_groups] == \
        [[line['seq'] for line in group] for group in _legacy_group(lines, fields)]


def test_pack_grouping_missing_dimension_splits_groups():
    """缺失值不可比较：双 None 与 None vs 值都不共组（W5 缺失语义）。"""
    conn, ds = _setup()
    service = WorkExecutionService(ds)
    groups = service._group_lines_by_mixing(
        [{'seq': 1, 'batch_id': None}, {'seq': 2, 'batch_id': None},
         {'seq': 3, 'batch_id': 11}], ['batch_id'])
    assert len(groups) == 3


def test_mixing_fields_drops_unknown_dimensions():
    """历史脏配置里的未知维度被读取端过滤，不阻断装箱。"""
    conn, ds = _setup(mixing=['batch_id', 'stock_status'])
    assert WorkExecutionService(ds)._mixing_fields(PACK_SPEC_ID) == ['batch_id']


# ----------------------------------------------------------------------
# 无装箱规格：保持 none 行为（只结果行）
# ----------------------------------------------------------------------
def test_pack_spec_missing_spec_no_hu():
    """task.inputs 无 pack_spec_id：不装箱，只写结果行。"""
    conn = build_non_move_db()
    add_non_move_task(conn, 'wms_pack', PACK_TASK_ID)
    result = WorkExecutionService(MemDS(conn)).confirm_task(
        PACK_TASK_ID,
        {'client_token': 'tok-pack-none', 'lines': [{'seq': 1, 'qty': 10}]},
        'tester')
    assert result['task_status'] == 'done'
    assert conn.execute('SELECT COUNT(*) FROM inventory_transactions').fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM task_events WHERE task_id = ? "
        "AND event_type = 'confirm'", [PACK_TASK_ID]).fetchone()[0] == 1


# ----------------------------------------------------------------------
# W7：容器级混装留痕（默认 false → 零 trace；开启后只记约束不记产出 HU）
# ----------------------------------------------------------------------
def _pack_mixing_lines():
    return [{'seq': 1, 'qty': 60, 'batch_id': 11},
            {'seq': 2, 'qty': 60, 'batch_id': 12}]


def test_pack_mixing_trace_disabled_writes_nothing():
    conn, ds = _setup(mixing=['batch_id'])
    create_tables(conn, ['rule_traces'])
    _confirm(ds, 'tok-pack-trace-off', _pack_mixing_lines(), org_id=ORG_ID,
             location_id=LOCATION_ID)
    assert conn.execute(
        'SELECT COUNT(*) FROM rule_traces WHERE violation_code = ?',
        [PACK_MIXING_VIOLATION]).fetchone()[0] == 0


def test_pack_mixing_trace_records_constraint_only():
    conn, ds = _setup(mixing=['batch_id'])
    create_tables(conn, ['rule_traces'])
    set_rule_parameter(conn, PARAM_WMS_MIXING_TRACE_ENABLED, 'true')
    _confirm(ds, 'tok-pack-trace-on', _pack_mixing_lines(), org_id=ORG_ID,
             location_id=LOCATION_ID)
    rows = conn.execute(
        'SELECT decision, object_type, inputs_json FROM rule_traces '
        'WHERE violation_code = ? ORDER BY id', [PACK_MIXING_VIOLATION]
    ).fetchall()
    assert len(rows) == 1
    decision, object_type, inputs_json = rows[0]
    assert decision == 'override'
    assert object_type == 'handling_unit'
    assert 'batch_id' in inputs_json
    assert 'hu' not in inputs_json.lower()

