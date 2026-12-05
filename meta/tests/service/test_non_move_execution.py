# -*- coding: utf-8 -*-
"""B3 非移动类结果落点测试（AC-06 / AC-10 / AC-11 / EX-13 / A13）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_non_move_execution.py
"""
import pytest

from meta.migrations.v373__work_execution_non_move import ensure_status_category
from meta.services.inventory_guard_service import InventoryError
from meta.services.work_execution_service import WorkExecutionService
from meta.tests.inventory_test_doubles import (
    BATCH_ID, ITEM_ID, LOCATION_ID, MemDS, ORG_ID, UOM_ID)
from meta.tests.shared.work_execution_fixtures import (
    ACCEPTANCE_TASK_ID, COUNT_LINE_ID, COUNT_TASK_ID, INSTALLATION_ID,
    INSPECTION_TASK_ID, PACK_TASK_ID, PLAIN_TASK_ID, VAS_OPERATION_ID,
    VAS_TASK_ID, add_count_line, add_equipment_installation, add_item,
    add_non_move_task, add_non_move_task_with_wt, add_plain_task,
    add_task_evidence_item, add_vas_operation, build_non_move_db,
    build_work_execution_db, commission_result_accepts, count_line_state,
    installation_state, seed_non_move_txn_types, task_event_count)


def _setup():
    conn = build_non_move_db()
    return conn, MemDS(conn)


def _txns(conn):
    rows = conn.execute(
        'SELECT ty.code, tx.direction, tx.qty FROM inventory_transactions tx '
        'JOIN inventory_transaction_types ty '
        'ON ty.id = tx.transaction_type_id ORDER BY tx.id').fetchall()
    return [{'code': row[0], 'direction': row[1], 'qty': row[2]} for row in rows]


def _wt_count(conn):
    return conn.execute('SELECT COUNT(*) FROM warehouse_tasks').fetchone()[0]


def _status(conn, task_id):
    row = conn.execute('SELECT status FROM tasks WHERE id = ?',
                       [task_id]).fetchone()
    return row[0] if row else None


def _confirm(ds, task_id, token, lines, **extra):
    payload = {'client_token': token, 'lines': lines}
    payload.update(extra)
    return WorkExecutionService(ds).confirm_task(task_id, payload, 'tester')


# ----------------------------------------------------------------------
# AC-10 包装
# ----------------------------------------------------------------------
def test_ac10_pack_no_transaction_no_wt():
    """AC-10：Pack 确认不产生事务、不挂 warehouse_task，落结果行。"""
    conn, ds = _setup()
    add_non_move_task(conn, 'wms_pack', PACK_TASK_ID)
    result = _confirm(ds, PACK_TASK_ID, 'tok-pack', [{'seq': 1, 'qty': 1}])
    assert result['task_status'] == 'done'
    assert _txns(conn) == []
    assert _wt_count(conn) == 0
    assert task_event_count(conn, PACK_TASK_ID) == 1


def test_ac10_pack_replay_idempotent():
    """同一 client_token 重放：返回重放标记，不新增结果行。"""
    conn, ds = _setup()
    add_non_move_task(conn, 'wms_pack', PACK_TASK_ID)
    _confirm(ds, PACK_TASK_ID, 'tok-pack', [{'seq': 1, 'qty': 1}])
    replay = _confirm(ds, PACK_TASK_ID, 'tok-pack', [{'seq': 1, 'qty': 1}])
    assert replay.get('idempotent_replay') is True
    assert task_event_count(conn, PACK_TASK_ID) == 1


# ----------------------------------------------------------------------
# AC-06 盘点
# ----------------------------------------------------------------------
def _count_setup(qty, snapshot=10.0):
    conn, ds = _setup()
    add_non_move_task(conn, 'wms_count', COUNT_TASK_ID,
                      doc_ref_type='inventory_count_line',
                      doc_ref_id=COUNT_LINE_ID)
    add_count_line(conn, snapshot_qty=snapshot)
    result = _confirm(ds, COUNT_TASK_ID, 'tok-count', [{'seq': 1, 'qty': qty}])
    return conn, result


def test_ac06_count_zero_variance_no_transaction():
    """AC-06：盘点确认本身不动账（差异 0 不产生事务）。"""
    conn, result = _count_setup(10.0)
    assert _txns(conn) == []
    state = count_line_state(conn)
    assert state['counted_qty'] == 10.0
    assert state['variance_qty'] == 0.0
    assert result['task_status'] == 'done'


def test_ac06_count_positive_variance_adj_increase():
    """AC-06：盘盈差异 → ADJ_INCREASE 入账。"""
    conn, _result = _count_setup(13.0)
    txns = _txns(conn)
    assert len(txns) == 1
    assert txns[0]['code'] == 'ADJ_INCREASE'
    assert txns[0]['direction'] == 'in'
    assert txns[0]['qty'] == 3.0
    assert count_line_state(conn)['variance_qty'] == 3.0


def test_ac06_count_negative_variance_adj_decrease():
    """AC-06：盘亏差异 → ADJ_DECREASE 出账。"""
    conn, _result = _count_setup(8.0)
    txns = _txns(conn)
    assert len(txns) == 1
    assert txns[0]['code'] == 'ADJ_DECREASE'
    assert txns[0]['direction'] == 'out'
    assert txns[0]['qty'] == 2.0


def test_a13_count_missing_doc_ref_rejected():
    """A13：盘点确认缺少 inventory_count_line 回链必须被拒。"""
    conn, ds = _setup()
    add_non_move_task(conn, 'wms_count', COUNT_TASK_ID)
    with pytest.raises(InventoryError) as error:
        _confirm(ds, COUNT_TASK_ID, 'tok-count', [{'seq': 1, 'qty': 10}])
    assert error.value.code == 'TASK_COUNT_LINE_MISSING'


# ----------------------------------------------------------------------
# EX-13 / AC-11
# ----------------------------------------------------------------------
def test_ex13_non_move_with_wt_rejected():
    """EX-13：非移动类不得存在 warehouse_task。"""
    conn = build_work_execution_db()
    ds = MemDS(conn)
    add_non_move_task_with_wt(conn)
    with pytest.raises(InventoryError) as error:
        _confirm(ds, 't-wms-count-0001', 'tok-ex13', [{'seq': 1, 'qty': 1}])
    assert error.value.code == 'TASK_WT_NOT_ALLOWED'


def test_ac11_plain_task_confirm_has_no_wms_rows():
    """AC-11：无 task_kind 的普通任务确认不产生 WMS 事实。"""
    conn, ds = _setup()
    add_plain_task(conn, PLAIN_TASK_ID)
    result = _confirm(ds, PLAIN_TASK_ID, 'tok-plain', [{'seq': 1, 'qty': 1}])
    assert result['task_status'] == 'done'
    assert _txns(conn) == []
    assert _wt_count(conn) == 0
    assert _status(conn, PLAIN_TASK_ID) == 'done'


# ----------------------------------------------------------------------
# 检验 / 字典
# ----------------------------------------------------------------------
def test_b3_inspection_no_status_change_no_transaction():
    """不改库存状态：检验确认 0 事务，留结果行（AC-07 全链留 P2）。"""
    conn, ds = _setup()
    add_non_move_task(conn, 'wms_inspection', INSPECTION_TASK_ID,
                      doc_ref_type='inspection', doc_ref_id=1)
    result = _confirm(ds, INSPECTION_TASK_ID, 'tok-insp',
                      [{'seq': 1, 'qty': 5, 'item_id': ITEM_ID,
                        'location_id': LOCATION_ID, 'uom_id': UOM_ID,
                        'batch_id': BATCH_ID}])
    assert result['task_status'] == 'done'
    assert _txns(conn) == []
    assert task_event_count(conn, INSPECTION_TASK_ID) == 1


def test_v373_sts_types_seeded():
    """TS-4：category CHECK 扩 5 值并种下 STS_OUT / STS_IN。"""
    conn, _ds = _setup()
    rows = conn.execute(
        "SELECT code, category FROM inventory_transaction_types "
        "WHERE code IN ('STS_OUT', 'STS_IN') ORDER BY code").fetchall()
    assert [row[0] for row in rows] == ['STS_IN', 'STS_OUT']
    assert {row[1] for row in rows} == {'status'}
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' "
        "AND name='inventory_transaction_types'").fetchone()[0]
    assert "'status'" in sql
    assert ensure_status_category(conn) is False  # 幂等：已扩则跳过


# ----------------------------------------------------------------------
# 验收
# ----------------------------------------------------------------------
def test_b3_acceptance_writes_commission_result():
    """验收结论写被验收单据，不产事务、不建验收单。"""
    conn, ds = _setup()
    add_non_move_task(conn, 'acceptance', ACCEPTANCE_TASK_ID,
                      doc_ref_type='equipment_installation',
                      doc_ref_id=INSTALLATION_ID)
    add_equipment_installation(conn)
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    result = _confirm(ds, ACCEPTANCE_TASK_ID, 'tok-accept',
                      [{'seq': 1, 'qty': 1}],
                      conclusion='PASS', note='安装合格', evidence=[photo])
    assert result['task_status'] == 'done'
    assert _txns(conn) == []
    state = installation_state(conn)
    assert state['commission_result'] == 'PASS'
    assert state['commission_note'] == '安装合格'
    assert task_event_count(conn, ACCEPTANCE_TASK_ID) == 1


def test_b3_acceptance_unsupported_target():
    """delivery 无结论列：P1.5 明确拒绝而不是静默成功。"""
    conn, ds = _setup()
    add_non_move_task(conn, 'acceptance', ACCEPTANCE_TASK_ID,
                      doc_ref_type='delivery', doc_ref_id=1)
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    with pytest.raises(InventoryError) as error:
        _confirm(ds, ACCEPTANCE_TASK_ID, 'tok-accept',
                 [{'seq': 1, 'qty': 1}], conclusion='pass',
                 evidence=[photo])
    assert error.value.code == 'TASK_ACCEPTANCE_TARGET_UNSUPPORTED'


def test_acceptance_results_mirror_db_check():
    """drift：后端 ACCEPTANCE_RESULTS 必须与 DB CHECK 完全一致。"""
    from meta.services.work_execution_service import ACCEPTANCE_RESULTS
    conn, _ds = _setup()
    for value in ACCEPTANCE_RESULTS:
        assert commission_result_accepts(conn, value) is True
    assert commission_result_accepts(conn, 'pass') is False
    assert commission_result_accepts(conn, 'PENDING') is False


# ----------------------------------------------------------------------
# VAS
# ----------------------------------------------------------------------
def test_b3_vas_none_no_transaction():
    """inventory_effect=none：VAS 不改库存数量。"""
    conn, ds = _setup()
    add_non_move_task(conn, 'vas_operation', VAS_TASK_ID,
                      doc_ref_type='work_order_operation',
                      doc_ref_id=VAS_OPERATION_ID)
    add_vas_operation(conn)
    result = _confirm(ds, VAS_TASK_ID, 'tok-vas', [{'seq': 1, 'qty': 1}])
    assert result['task_status'] == 'done'
    assert _txns(conn) == []
    assert task_event_count(conn, VAS_TASK_ID) == 1


def test_b3_vas_consume_produce_issue_rcv_pair():
    """inventory_effect=consume_produce：ISSUE_TO_WO + RCV_WO 成对。"""
    conn, ds = _setup()
    add_item(conn, 901)
    add_non_move_task(conn, 'vas_operation', VAS_TASK_ID,
                      doc_ref_type='work_order_operation',
                      doc_ref_id=VAS_OPERATION_ID)
    add_vas_operation(conn)
    result = _confirm(
        ds, VAS_TASK_ID, 'tok-vas', [{
            'seq': 1, 'qty': 1, 'uom_id': UOM_ID, 'batch_id': BATCH_ID,
            'from_item_id': ITEM_ID, 'from_qty': 2,
            'to_item_id': 901, 'to_qty': 1,
        }], inventory_effect='consume_produce', org_id=ORG_ID,
        location_id=LOCATION_ID, uom_id=UOM_ID)
    assert result['task_status'] == 'done'
    txns = _txns(conn)
    assert [t['code'] for t in txns] == ['ISSUE_TO_WO', 'RCV_WO']
    assert [t['direction'] for t in txns] == ['out', 'in']
    assert [t['qty'] for t in txns] == [2.0, 1.0]
