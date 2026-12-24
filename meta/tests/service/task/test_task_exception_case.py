# -*- coding: utf-8 -*-
"""B4 异常升级与案接缝测试（AC-13 / AC-14 / AC-15 / EX-19 / EX-20 / EX-21 / EX-22）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_task_exception_case.py
"""
import pytest

from meta.services.case_service import CaseError, CaseService
from meta.services.inventory_guard_service import InventoryError
from meta.services.work_execution_service import WorkExecutionService
from meta.tests.inventory_test_doubles import BATCH_ID, LOCATION_ID, MemDS
from meta.tests.shared.work_execution_fixtures import (
    CASE_MISMATCH_ID, EXCEPTION_TASK_ID, INSPECTION_TASK_ID,
    OPEN_EXCEPTION_ID, TO_LOCATION_ID, add_case_row, add_non_move_task,
    add_open_exception, add_work_area_for_task, build_task_exception_case_db,
    enable_serial_tracking, exception_state, first_exception_id,
    serial_txn_count, set_case_type_sources, set_serial_location)


def _setup():
    conn = build_task_exception_case_db()
    return conn, MemDS(conn)


def _confirm(ds, token, qty=5.0, **extra):
    payload = {'client_token': token, 'lines': [{'seq': 1, 'qty': qty}]}
    payload.update(extra)
    return WorkExecutionService(ds).confirm_task(
        EXCEPTION_TASK_ID, payload, 'tester')


def _case_count(conn):
    return conn.execute('SELECT COUNT(*) FROM cases').fetchone()[0]


def _case_row(conn, case_id):
    row = conn.execute(
        'SELECT source_object_type, source_object_id, case_type_code, status '
        'FROM cases WHERE id = ?', [case_id]).fetchone()
    if not row:
        return None
    return {'source_object_type': row[0], 'source_object_id': row[1],
            'case_type_code': row[2], 'status': row[3]}


def _case_action_txns(conn):
    rows = conn.execute(
        "SELECT tx.source_doc_id, tx.source_event_key, ty.code, "
        "tx.direction, tx.qty FROM inventory_transactions tx "
        'JOIN inventory_transaction_types ty '
        "ON ty.id = tx.transaction_type_id "
        "WHERE tx.source_doc_type = 'case_action' ORDER BY tx.id").fetchall()
    return [{'source_doc_id': row[0], 'source_event_key': row[1],
             'code': row[2], 'direction': row[3], 'qty': row[4]}
            for row in rows]


def _escalate(ds, token):
    _confirm(ds, token, exception={'type': 'short_pick',
                                   'resolution': 'escalate_case'})


# ----------------------------------------------------------------------
# AC-13：现场闭环不建案
# ----------------------------------------------------------------------
def test_ac13_onsite_resolution_no_case():
    """AC-13：短拣现场再分配成功，只留 1 条 resolved 异常，不产生 case。"""
    conn, ds = _setup()
    result = _confirm(ds, 'tok-ac13',
                      exception={'type': 'short_pick',
                                 'resolution': 'reallocate'})
    assert result['task_status'] == 'done'
    assert _case_count(conn) == 0
    state = exception_state(conn, first_exception_id(conn))
    assert state['status'] == 'resolved'
    assert state['resolution'] == 'reallocate'
    assert state['case_id'] is None


# ----------------------------------------------------------------------
# AC-14：双向互指 + 一次过账 + case_action 回链
# ----------------------------------------------------------------------
def test_ac14_escalate_bidirectional_and_single_posting():
    """AC-14：升级后异常 ↔ 案互指；adjust_qty 只过账一次并回链 case_action。"""
    conn, ds = _setup()
    _escalate(ds, 'tok-ac14')

    exception_id = first_exception_id(conn)
    state = exception_state(conn, exception_id)
    assert state['status'] == 'escalated'
    assert state['resolution'] == 'escalate_case'
    case = _case_row(conn, state['case_id'])
    assert case['source_object_type'] == 'task_exception'
    assert str(case['source_object_id']) == str(exception_id)
    assert case['case_type_code'] == 'WMS_TASK_EXCEPTION'

    service = CaseService(ds)
    action = service.propose_action(
        state['case_id'], {'action_code': 'adjust_qty'}, actor='tester')
    assert action['status'] == 'approved'
    executed = service.execute_action(action['id'], actor='tester')
    assert executed['status'] == 'executed'

    txns = _case_action_txns(conn)
    assert len(txns) == 1
    assert str(txns[0]['source_doc_id']) == str(action['id'])
    assert txns[0]['code'] == 'ADJ_DECREASE'
    assert txns[0]['direction'] == 'out'
    assert txns[0]['qty'] == 5.0

    # 再次执行不产生第二条过账
    service.execute_action(action['id'], actor='tester')
    assert len(_case_action_txns(conn)) == 1


# ----------------------------------------------------------------------
# AC-15：同一异常重复升级不产生第二个未关闭案
# ----------------------------------------------------------------------
def test_ac15_repeat_escalate_reuses_case():
    """AC-15：重复升级复用既有案，case_id 不变。"""
    conn, ds = _setup()
    _escalate(ds, 'tok-ac15')
    exception_id = first_exception_id(conn)
    first_case_id = exception_state(conn, exception_id)['case_id']
    assert _case_count(conn) == 1

    again = WorkExecutionService(ds).escalate_exception(
        exception_id, actor='tester')
    assert again['case_id'] == first_case_id
    assert again['created'] is False
    assert _case_count(conn) == 1


# ----------------------------------------------------------------------
# EX-19 / EX-20 / EX-21
# ----------------------------------------------------------------------
def test_ex19_case_id_must_match_source():
    """EX-19：显式 case_id 与异常来源不互指时必须被拒。"""
    conn, ds = _setup()
    add_open_exception(conn, 'open')
    add_case_row(conn, CASE_MISMATCH_ID, source_id='999')
    with pytest.raises(InventoryError) as error:
        WorkExecutionService(ds).escalate_exception(
            OPEN_EXCEPTION_ID, {'case_id': CASE_MISMATCH_ID}, 'tester')
    assert error.value.code == 'TASK_EXCEPTION_CASE_MISMATCH'


def test_ex20_case_type_source_whitelist():
    """EX-20：案类型来源白名单不含 task_exception 时开案被拒。"""
    conn, ds = _setup()
    add_open_exception(conn, 'open')
    set_case_type_sources(conn, ['inspection'])
    with pytest.raises(CaseError) as error:
        WorkExecutionService(ds).escalate_exception(
            OPEN_EXCEPTION_ID, actor='tester')
    assert error.value.code == 'CASE_SOURCE_INVALID'


def test_ex21_open_case_reused():
    """EX-21：同来源存在未关闭案时升级复用，不再开第二个案。"""
    conn, ds = _setup()
    add_open_exception(conn, 'open')
    add_case_row(conn, CASE_MISMATCH_ID, source_id=str(OPEN_EXCEPTION_ID))
    result = WorkExecutionService(ds).escalate_exception(
        OPEN_EXCEPTION_ID, actor='tester')
    assert result['case_id'] == CASE_MISMATCH_ID
    assert _case_count(conn) == 1
    assert exception_state(conn, OPEN_EXCEPTION_ID)['status'] == 'escalated'


# ----------------------------------------------------------------------
# EX-22：案动作过账来源固定为 case_action
# ----------------------------------------------------------------------
def test_ex22_case_action_posting_source():
    """EX-22：案动作产生的事务带 source_doc_type='case_action' 与确定事件键。"""
    conn, ds = _setup()
    _escalate(ds, 'tok-ex22')
    case_id = exception_state(conn, first_exception_id(conn))['case_id']
    service = CaseService(ds)
    action = service.propose_action(
        case_id, {'action_code': 'adjust_qty'}, actor='tester')
    service.execute_action(action['id'], actor='tester')

    txns = _case_action_txns(conn)
    assert len(txns) == 1
    assert str(txns[0]['source_doc_id']) == str(action['id'])
    assert txns[0]['source_event_key'] == 'case_action:%s' % action['id']


# ----------------------------------------------------------------------
# 二次检查补充：A13 回链 / EX-23 同仓 / case_id 仅限升级 / 注册表恢复
# ----------------------------------------------------------------------
def test_a13_inspection_missing_doc_ref_rejected():
    """A13：检验确认缺 inspection 回链必须被拒。"""
    conn, ds = _setup()
    add_non_move_task(conn, 'wms_inspection', INSPECTION_TASK_ID)
    with pytest.raises(InventoryError) as error:
        WorkExecutionService(ds).confirm_task(
            INSPECTION_TASK_ID,
            {'client_token': 'tok-insp-ref', 'lines': [{'seq': 1, 'qty': 1}]},
            'tester')
    assert error.value.code == 'TASK_INSPECTION_REF_MISSING'


def test_ex23_work_area_cross_warehouse_rejected():
    """EX-23：派工区仓库与任务库位不同仓时拒绝确认。"""
    conn, ds = _setup()
    add_work_area_for_task(conn)
    with pytest.raises(InventoryError) as error:
        _confirm(ds, 'tok-ex23-bad')
    assert error.value.code == 'TASK_WORK_AREA_MISMATCH'


def test_ex23_work_area_same_warehouse_allowed():
    """EX-23：源/目标库位都在派工区仓库下时放行。"""
    conn, ds = _setup()
    add_work_area_for_task(
        conn, chain_locations=(LOCATION_ID, TO_LOCATION_ID))
    result = _confirm(ds, 'tok-ex23-ok')
    assert result['task_status'] == 'in_progress'


def test_exc_case_id_only_for_escalation():
    """EX-C1/C2：非升级处置携带 case_id 必须被拒。"""
    conn, ds = _setup()
    with pytest.raises(InventoryError) as error:
        _confirm(ds, 'tok-case-id',
                 exception={'type': 'short_pick', 'resolution': 'reallocate',
                            'case_id': 123})
    assert error.value.code == 'TASK_EXCEPTION_CASE_NOT_ALLOWED'


def test_registry_recovered_after_clear():
    """执行器注册以注册表内容判重：clear_registry 后仍能补登记。"""
    from meta.core.case_kernel.executors import (
        clear_registry, registered_action_codes)

    conn, ds = _setup()
    clear_registry()
    CaseService(ds)._ensure_domain_executors()
    codes = registered_action_codes('WMS_TASK_EXCEPTION')
    assert 'adjust_qty' in codes
    assert 'use_as_is' in codes


# ----------------------------------------------------------------------
# A8 缺口补齐：序列台账 / 序列位置 / 批次一致性
# ----------------------------------------------------------------------
SERIAL_LINES = [{'seq': 1, 'qty': 2,
                 'serial_nos': ['SN-EXC-1', 'SN-EXC-2']}]


def test_a8_move_serial_ledger_and_location():
    """A8：移动确认后序列主档改位置，且只写一次 transfer_out/in 台账。"""
    conn, ds = _setup()
    enable_serial_tracking(conn)
    result = _confirm(ds, 'tok-serial', lines=SERIAL_LINES)
    assert result['task_status'] == 'in_progress'

    locations = [row[0] for row in conn.execute(
        'SELECT current_location_id FROM serial_numbers ORDER BY id')]
    assert locations == [TO_LOCATION_ID, TO_LOCATION_ID]
    assert serial_txn_count(conn, EXCEPTION_TASK_ID) == 4
    # TS-8：序列事件必须桥接到本次数量分录（出腿 -> MOVE_OUT，入腿 -> MOVE_IN）
    bridged = conn.execute(
        'SELECT COUNT(*) FROM serial_transactions WHERE doc_type = ? '
        'AND doc_id = ? AND inventory_transaction_id IS NOT NULL',
        ['warehouse_task', EXCEPTION_TASK_ID]).fetchone()[0]
    assert bridged == 4
    mismatched = conn.execute(
        'SELECT COUNT(*) FROM serial_transactions t '
        'JOIN inventory_transactions i ON i.id = t.inventory_transaction_id '
        'WHERE t.doc_type = ? AND t.doc_id = ? '
        "AND ((t.txn_type = 'transfer_out' AND i.source_line_id % 10 <> 1) "
        "OR (t.txn_type = 'transfer_in' AND i.source_line_id % 10 <> 2))",
        ['warehouse_task', EXCEPTION_TASK_ID]).fetchone()[0]
    assert mismatched == 0

    replay = _confirm(ds, 'tok-serial', lines=SERIAL_LINES)
    assert replay['idempotent_replay'] is True
    assert serial_txn_count(conn, EXCEPTION_TASK_ID) == 4


def test_a8_serial_location_mismatch_rejected():
    """A8：序列当前位置与任务源库位不一致时拒绝确认。"""
    conn, ds = _setup()
    serial_ids = enable_serial_tracking(conn)
    set_serial_location(conn, serial_ids[0], TO_LOCATION_ID)
    with pytest.raises(InventoryError) as error:
        _confirm(ds, 'tok-serial-bad', lines=SERIAL_LINES)
    assert error.value.code == 'TASK_SERIAL_LOCATION_MISMATCH'


def test_a8_batch_mismatch_rejected():
    """A8：确认行批次与 WT 快照不一致时拒绝（不能借确认改批次）。"""
    conn, ds = _setup()
    with pytest.raises(InventoryError) as error:
        _confirm(ds, 'tok-batch-bad',
                 lines=[{'seq': 1, 'qty': 2, 'batch_id': BATCH_ID + 999}])
    assert error.value.code == 'TASK_BATCH_MISMATCH'


def test_a8_serial_reversal_restores_location():
    """A8：冲销后序列位置回退到源库位，并追加 adjust 反向台账。"""
    conn, ds = _setup()
    enable_serial_tracking(conn)
    _confirm(ds, 'tok-serial-rev', lines=SERIAL_LINES)
    result = WorkExecutionService(ds).reverse_task(
        EXCEPTION_TASK_ID, {'reason': 'test reversal'}, 'tester')
    assert result['serial_reversed'] == 2
    locations = [row[0] for row in conn.execute(
        'SELECT current_location_id FROM serial_numbers ORDER BY id')]
    assert locations == [LOCATION_ID, LOCATION_ID]
    adjust = conn.execute(
        "SELECT COUNT(*) FROM serial_transactions WHERE txn_type = 'adjust' "
        'AND doc_type = ? AND doc_id = ?',
        ['warehouse_task', EXCEPTION_TASK_ID]).fetchone()[0]
    assert adjust == 2
