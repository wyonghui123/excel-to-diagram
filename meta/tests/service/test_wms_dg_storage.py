# -*- coding: utf-8 -*-
"""W10 危险品隔离组 / 温区一致性守卫测试（对应 spec §15.5.1 T1-T5）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_wms_dg_storage.py
"""
import json

import pytest

from meta.core.asset_rule_codes import (
    LOC_MIX_FORBIDDEN, LOC_STORAGE_CONDITION_MISMATCH)
from meta.core.asset_rule_params import (
    PARAM_WMS_DG_SEGREGATION_MODE, PARAM_WMS_STORAGE_CONDITION_MODE)
from meta.services.inventory_guard_service import InventoryError
from meta.services.work_execution_service import WorkExecutionService
from meta.tests.inventory_test_doubles import ITEM_ID, MemDS
from meta.tests.shared.work_execution_fixtures import (
    PUTAWAY_TASK_ID, TO_LOCATION_ID, add_balance, add_dangerous_goods,
    add_storage_condition, build_dg_storage_db, set_item_storage_condition,
    set_location_class_storage_condition, set_rule_parameter)

OTHER_ITEM_ID = 2


def _confirm(ds, token='tok-dg', qty=10):
    return WorkExecutionService(ds).confirm_task(
        PUTAWAY_TASK_ID,
        {'client_token': token, 'lines': [{'seq': 1, 'qty': qty}]}, 'tester')


def _traces(conn, code):
    return conn.execute(
        'SELECT decision, object_type, object_id, inputs_json '
        'FROM rule_traces WHERE violation_code = ? ORDER BY id', [code]
    ).fetchall()


def _seed_conflicts(conn):
    """目标库位已有不同隔离组库存；物料温区与库位分类温区不一致。"""
    add_dangerous_goods(conn, ITEM_ID, 'A')
    add_dangerous_goods(conn, OTHER_ITEM_ID, 'B')
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=5,
                item_id=OTHER_ITEM_ID)
    add_storage_condition(conn, 1)
    add_storage_condition(conn, 2)
    set_item_storage_condition(conn, 1)
    set_location_class_storage_condition(conn, 2)


def test_modes_off_allow_without_trace():
    """1. 两模式默认 off：冲突数据齐全也放行且零留痕。"""
    conn = build_dg_storage_db()
    _seed_conflicts(conn)
    result = _confirm(MemDS(conn))
    assert result['task_status'] == 'done'
    assert _traces(conn, LOC_MIX_FORBIDDEN) == []
    assert _traces(conn, LOC_STORAGE_CONDITION_MISMATCH) == []


def test_dg_warn_traces_override_with_segregation_group():
    """2. DG warn：不同隔离组合位 → override 轨迹且只记隔离组维度。"""
    conn = build_dg_storage_db()
    _seed_conflicts(conn)
    set_rule_parameter(conn, PARAM_WMS_DG_SEGREGATION_MODE, 'warn')
    result = _confirm(MemDS(conn))
    assert result['task_status'] == 'done'
    rows = _traces(conn, LOC_MIX_FORBIDDEN)
    assert len(rows) == 1
    assert rows[0][0] == 'override'
    assert rows[0][1] == 'location'
    assert rows[0][2] == TO_LOCATION_ID
    inputs = json.loads(rows[0][3])
    assert inputs['conflict_dimensions'] == ['segregation_group']
    assert inputs['existing_group'] == 'B'
    assert inputs['candidate_group'] == 'A'
    assert 'hu' not in rows[0][3].lower()


def test_dg_block_rejects_and_traces_block():
    """3. DG block：不同隔离组直接拒绝，事务外补 block 轨迹。"""
    conn = build_dg_storage_db()
    _seed_conflicts(conn)
    set_rule_parameter(conn, PARAM_WMS_DG_SEGREGATION_MODE, 'block')
    with pytest.raises(InventoryError) as error:
        _confirm(MemDS(conn))
    assert error.value.code == LOC_MIX_FORBIDDEN
    rows = _traces(conn, LOC_MIX_FORBIDDEN)
    assert len(rows) == 1 and rows[0][0] == 'block'


def test_storage_condition_warn_traces_two_ids_only():
    """4. 温区 warn：物料与库位温区不一致 → override，输入仅两个 id。"""
    conn = build_dg_storage_db()
    _seed_conflicts(conn)
    set_rule_parameter(conn, PARAM_WMS_STORAGE_CONDITION_MODE, 'warn')
    result = _confirm(MemDS(conn))
    assert result['task_status'] == 'done'
    rows = _traces(conn, LOC_STORAGE_CONDITION_MISMATCH)
    assert len(rows) == 1
    assert rows[0][0] == 'override'
    assert rows[0][1] == 'location'
    assert rows[0][2] == TO_LOCATION_ID
    inputs = json.loads(rows[0][3])
    assert inputs == {'item_storage_condition_id': 1,
                      'location_storage_condition_id': 2}


def test_storage_condition_block_rejects_and_traces_block():
    """5. 温区 block：不一致直接拒绝并留 block 轨迹。"""
    conn = build_dg_storage_db()
    _seed_conflicts(conn)
    set_rule_parameter(conn, PARAM_WMS_STORAGE_CONDITION_MODE, 'block')
    with pytest.raises(InventoryError) as error:
        _confirm(MemDS(conn))
    assert error.value.code == LOC_STORAGE_CONDITION_MISMATCH
    rows = _traces(conn, LOC_STORAGE_CONDITION_MISMATCH)
    assert len(rows) == 1 and rows[0][0] == 'block'


def test_same_group_and_condition_not_intercepted():
    """6. 同隔离组 + 同温区：两模式均 block 也不误拦、零轨迹。"""
    conn = build_dg_storage_db()
    add_dangerous_goods(conn, ITEM_ID, 'A')
    add_dangerous_goods(conn, OTHER_ITEM_ID, 'A')
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=5,
                item_id=OTHER_ITEM_ID)
    add_storage_condition(conn, 1)
    set_item_storage_condition(conn, 1)
    set_location_class_storage_condition(conn, 1)
    set_rule_parameter(conn, PARAM_WMS_DG_SEGREGATION_MODE, 'block')
    set_rule_parameter(conn, PARAM_WMS_STORAGE_CONDITION_MODE, 'block')
    result = _confirm(MemDS(conn))
    assert result['task_status'] == 'done'
    assert _traces(conn, LOC_MIX_FORBIDDEN) == []
    assert _traces(conn, LOC_STORAGE_CONDITION_MISMATCH) == []


def test_unregistered_dg_and_blank_condition_skip():
    """7. 物料未登记危险品 / 温区为空：block 模式下也不误拦、零轨迹。"""
    conn = build_dg_storage_db()
    add_storage_condition(conn, 2)
    set_location_class_storage_condition(conn, 2)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=5,
                item_id=OTHER_ITEM_ID)
    set_rule_parameter(conn, PARAM_WMS_DG_SEGREGATION_MODE, 'block')
    set_rule_parameter(conn, PARAM_WMS_STORAGE_CONDITION_MODE, 'block')
    result = _confirm(MemDS(conn))
    assert result['task_status'] == 'done'
    assert _traces(conn, LOC_MIX_FORBIDDEN) == []
    assert _traces(conn, LOC_STORAGE_CONDITION_MISMATCH) == []