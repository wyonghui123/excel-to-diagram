# -*- coding: utf-8 -*-
"""运输执行 C1–C6 测试（AC-16–AC-20 / F1–F4 / R1–R5）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_transport_execution.py
"""
import pytest

from meta.services.transport_appointment_service import (
    AppointmentError, TransportAppointmentService)
from meta.services.transport_execution_service import (
    TransportExecutionError, TransportExecutionService)
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.shared.transport_execution_fixtures import (
    DOC_ID, DOC_TYPE, add_handling_unit, add_receipt_transaction,
    add_reason_code, add_stage_task, add_task, build_transport_db, count_rows,
    set_stage_status)


def _services(conn):
    ds = MemDS(conn)
    return (TransportExecutionService(ds),
            TransportAppointmentService(ds))


def _putaway_lines():
    return [{'item_id': 900, 'uom_id': 3, 'qty': 10,
             'from_location_id': 7, 'to_location_id': 8}]


def test_ac18_blind_arrival_handover_without_appointment():
    """AC-18：无预约到场，appointment_id 为空仍可记录交接。"""
    conn = build_transport_db()
    execution, _appointment = _services(conn)
    row = execution.record_handover(
        DOC_TYPE, DOC_ID, 'unload', 1, {'note': '无预约到场'})
    assert row['appointment_id'] is None
    assert row['note'] == '无预约到场'


def test_c1_appointment_state_machine_and_reschedule_trace():
    """C1：状态机 + 改窗留痕（窗口更新、updated_at 非空）。"""
    conn = build_transport_db()
    _execution, appointment = _services(conn)
    created = appointment.create({
        'appointment_no': 'APT-0001', 'doc_ref_type': DOC_TYPE,
        'doc_ref_id': DOC_ID, 'handover_type': 'unload',
        'scheduled_start_at': '2026-11-25 08:00:00', 'org_id': 1})
    assert created['status'] == 'requested'

    confirmed = appointment.confirm(created['id'])
    assert confirmed['status'] == 'confirmed'

    moved = appointment.reschedule(created['id'], '2026-11-25 10:00:00',
                                  '2026-11-25 11:00:00')
    assert moved['scheduled_start_at'] == '2026-11-25 10:00:00'
    assert moved['updated_at']

    checked_in = appointment.check_in(created['id'])
    assert checked_in['status'] == 'checked_in'
    completed = appointment.complete(created['id'])
    assert completed['status'] == 'completed'
    assert completed['completed_at']

    with pytest.raises(AppointmentError) as error:
        appointment.complete(created['id'])
    assert error.value.code == 'TM_APPOINTMENT_STATE_INVALID'


def test_ac19_external_load_requires_seal_no():
    """AC-19：外协装载缺封条被拒；自带封条 / 自有运力通过。"""
    conn = build_transport_db()
    execution, _appointment = _services(conn)
    add_stage_task(conn, status='done')

    with pytest.raises(TransportExecutionError) as error:
        execution.record_handover(DOC_TYPE, DOC_ID, 'load', 1,
                                  {'carrier_ownership': 'external'})
    assert error.value.code == 'TM_LOAD_SEAL_REQUIRED'

    sealed = execution.record_handover(
        DOC_TYPE, DOC_ID, 'load', 2,
        {'carrier_ownership': 'external', 'seal_no': 'SEAL-001'})
    assert sealed['seal_no'] == 'SEAL-001'

    own = execution.record_handover(
        DOC_TYPE, DOC_ID, 'load', 3, {'carrier_ownership': 'own'})
    assert own['seal_no'] is None


def test_ac20_handover_idempotent_by_doc_type_seq():
    """AC-20：同 (doc, type, seq) 重复提交只落一行。"""
    conn = build_transport_db()
    execution, _appointment = _services(conn)
    first = execution.record_handover(DOC_TYPE, DOC_ID, 'unload', 1,
                                      {'note': '首次'})
    second = execution.record_handover(DOC_TYPE, DOC_ID, 'unload', 1,
                                       {'note': '重试'})
    assert first['id'] == second['id']
    assert count_rows(conn, 'transport_handovers') == 1


def test_ac16_ac17_handover_writes_no_task_no_inventory_and_keeps_hu_location():
    """AC-16 / AC-17：交接不建任务、不写库存、HU 位置不变。"""
    conn = build_transport_db()
    execution, _appointment = _services(conn)
    add_handling_unit(conn, hu_id=1, status='shipped')
    before_task = count_rows(conn, 'tasks')
    before_tx = count_rows(conn, 'inventory_transactions')
    hu_before = conn.execute(
        'SELECT location_id, status FROM handling_units WHERE id = 1').fetchone()

    execution.record_handover(DOC_TYPE, DOC_ID, 'unload', 1,
                              {'hu_id': 1, 'plate_no': '沪A12345'})

    hu_after = conn.execute(
        'SELECT location_id, status FROM handling_units WHERE id = 1').fetchone()
    assert count_rows(conn, 'tasks') == before_task
    assert count_rows(conn, 'inventory_transactions') == before_tx
    assert hu_after[0] == hu_before[0]
    assert hu_after[1] == hu_before[1]


def test_c2_putaway_requires_unload_and_receipt_posting():
    """C2：卸货 + 收货过账后才建上架任务，且按 origin_key 幂等。"""
    conn = build_transport_db()
    execution, _appointment = _services(conn)

    with pytest.raises(TransportExecutionError) as error:
        execution.create_putaway_tasks(DOC_TYPE, DOC_ID, _putaway_lines())
    assert error.value.code == 'INBOUND_UNLOAD_REQUIRED'

    execution.record_handover(DOC_TYPE, DOC_ID, 'unload', 1,
                              {'actual_start_at': '2026-11-25 08:00:00'})
    with pytest.raises(TransportExecutionError) as error:
        execution.create_putaway_tasks(DOC_TYPE, DOC_ID, _putaway_lines())
    assert error.value.code == 'PUTAWAY_BEFORE_RECEIPT'

    add_receipt_transaction(conn, created_at='2026-11-25 09:00:00')
    first = execution.create_putaway_tasks(DOC_TYPE, DOC_ID, _putaway_lines())
    second = execution.create_putaway_tasks(DOC_TYPE, DOC_ID, _putaway_lines())
    assert first['created'] == 1
    assert second['created'] == 0
    assert first['task_ids'] == second['task_ids']
    kinds = conn.execute(
        "SELECT task_kind FROM tasks WHERE id = ?", [first['task_ids'][0]]).fetchone()
    assert kinds[0] == 'wms_putaway'


def test_c2_unload_must_precede_receipt_posting():
    """C2：卸货晚于收货过账被拒（§12.2 顺序约束）。"""
    conn = build_transport_db()
    execution, _appointment = _services(conn)
    execution.record_handover(DOC_TYPE, DOC_ID, 'unload', 1,
                              {'actual_start_at': '2026-11-25 10:00:00'})
    add_receipt_transaction(conn, created_at='2026-11-25 09:00:00')

    with pytest.raises(TransportExecutionError) as error:
        execution.create_putaway_tasks(DOC_TYPE, DOC_ID, _putaway_lines())
    assert error.value.code == 'INBOUND_ORDER_INVALID'


def test_c3_load_rejected_when_stage_incomplete():
    """C3：wms_stage 未完成禁止装车（§12.6-3）。"""
    conn = build_transport_db()
    execution, _appointment = _services(conn)
    add_stage_task(conn, status='ready')

    with pytest.raises(TransportExecutionError) as error:
        execution.record_handover(DOC_TYPE, DOC_ID, 'load', 1, {})
    assert error.value.code == 'TM_LOAD_STAGE_INCOMPLETE'

    set_stage_status(conn, status='done')
    row = execution.record_handover(DOC_TYPE, DOC_ID, 'load', 1, {})
    assert row['handover_type'] == 'load'


def test_c4_transport_trip_multi_stop_sequence_and_no_resource():
    """C4：停靠顺序按 group_seq；趟次组不写执行资源；交接不产账。"""
    conn = build_transport_db()
    execution, _appointment = _services(conn)
    add_task(conn, 't-stop-a', doc_id=1)
    add_task(conn, 't-stop-b', doc_id=2)
    add_task(conn, 't-stop-c', doc_id=3)
    add_task(conn, 't-stop-d', doc_id=4)

    trip = execution.create_transport_trip(
        'TRIP-0001', [{'task_id': 't-stop-b', 'seq': 2},
                      {'task_id': 't-stop-a', 'seq': 1}], org_id=1)
    stops = execution.trip_stops(trip['group_id'])
    assert [row['group_seq'] for row in stops] == [1, 2]

    group = conn.execute(
        'SELECT group_type, executor_resource_id FROM task_groups WHERE id = ?',
        [trip['group_id']]).fetchone()
    assert group[0] == 'transport_trip'
    assert group[1] is None

    before_tx = count_rows(conn, 'inventory_transactions')
    execution.record_handover(DOC_TYPE, DOC_ID, 'unload', 1, {})
    assert count_rows(conn, 'inventory_transactions') == before_tx

    with pytest.raises(TransportExecutionError) as error:
        execution.create_transport_trip(
            'TRIP-0002', [{'task_id': 't-stop-c', 'seq': 1},
                          {'task_id': 't-stop-d', 'seq': 1}], org_id=1)
    assert error.value.code == 'TRIP_STOP_INVALID'


def test_c5_reverse_r4_return_only_hu_status():
    """C5 / R4：容器回收只改 HU 状态，0 数量事务。"""
    conn = build_transport_db()
    execution, _appointment = _services(conn)
    add_handling_unit(conn, hu_id=1, status='shipped')
    before_tx = count_rows(conn, 'inventory_transactions')

    execution.record_handover(DOC_TYPE, DOC_ID, 'return', 1, {'hu_id': 1})

    status = conn.execute(
        'SELECT status FROM handling_units WHERE id = 1').fetchone()[0]
    assert status == 'open'
    assert count_rows(conn, 'inventory_transactions') == before_tx
    assert execution.reverse_flow('R4')['inventory_effect'] == 'none'


def test_c6_discrepancy_scope_and_reconcile():
    """C6：差异码受控域名 + 本表内对账（计数差异可解释）。"""
    conn = build_transport_db()
    execution, _appointment = _services(conn)
    add_reason_code(conn, code='DISCREPANCY_QTY', scope='transport')
    add_reason_code(conn, code='WMS_ONLY', scope='wms')

    row = execution.record_handover(
        DOC_TYPE, DOC_ID, 'unload', 1, {'discrepancy_code': 'DISCREPANCY_QTY'})
    assert row['discrepancy_code'] == 'DISCREPANCY_QTY'

    with pytest.raises(TransportExecutionError) as error:
        execution.record_handover(
            DOC_TYPE, DOC_ID, 'unload', 2, {'discrepancy_code': 'WMS_ONLY'})
    assert error.value.code == 'TM_HANDOVER_DISCREPANCY_INVALID'

    ok = execution.reconcile_handovers(DOC_TYPE, DOC_ID, {'unload': 1})
    assert ok['ok'] is True
    bad = execution.reconcile_handovers(DOC_TYPE, DOC_ID, {'unload': 2})
    assert bad['ok'] is False
    assert bad['issues'][0]['code'] == 'HANDOVER_COUNT_MISMATCH'
