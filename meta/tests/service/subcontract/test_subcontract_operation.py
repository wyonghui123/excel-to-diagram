# -*- coding: utf-8 -*-
"""工序委外事务层（spec v1.3 §17）服务测试。

种子数据集中在 meta/tests/shared/subcontract_fixtures.py；本文件只用 SELECT。
"""

import json

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.services.stock_segment_service import (
    SEGMENT_OWNED, SEGMENT_SUPPLIER_CUSTODY,
)
from meta.services.subcontract_service import SubcontractError, SubcontractService
from meta.tests.shared.subcontract_fixtures import (
    COMPONENT_ID, COMPONENT_ITEM_ID, DEFINITION_OP_ID, OPERATION_ID,
    PLANT_LOCATION_ID, PO_ID, SERVICE_ITEM_ID, SUPPLIER_ID,
    SUPPLIER_LOCATION_ID, WORK_ORDER_ID, build, seed_invoice_line,
    seed_pricing, seed_task,
)


def _service(ds):
    return SubcontractService(ds)


def _balance(ds, location_id, segment, custodian=0):
    rows = ds.query(
        'SELECT qty_on_hand FROM inventory_balances WHERE location_id = ? '
        'AND item_id = ? AND COALESCE(batch_id, 0) = 0 '
        "AND stock_status = 'unrestricted' AND stock_segment_type = ? "
        'AND custodian_party_id = ?',
        [location_id, COMPONENT_ITEM_ID, segment, custodian])
    return rows[0]['qty_on_hand'] if rows else 0.0


def _component(ds):
    return ds.find_by_id('work_order_components', COMPONENT_ID)


def _operation(ds):
    return ds.find_by_id('work_order_operations', OPERATION_ID)


def _tx_by_code(ds, code):
    return ds.query(
        'SELECT t.* FROM inventory_transactions t '
        'JOIN inventory_transaction_types ty ON ty.id = t.transaction_type_id '
        'WHERE ty.code = ? ORDER BY t.id', [code])


def _tx_count(ds):
    rows = ds.query('SELECT COUNT(*) AS cnt FROM inventory_transactions')
    return rows[0]['cnt']


# ----------------------------------------------------------------------
# 发料
# ----------------------------------------------------------------------
def test_issue_posts_paired_entries_and_projection():
    conn, ds = build()
    try:
        result = _service(ds).issue_materials(
            OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': 20}])

        assert len(result['transactions']) == 2
        assert _balance(ds, PLANT_LOCATION_ID, SEGMENT_OWNED) == pytest.approx(80)
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(20)
        assert len(_tx_by_code(ds, 'ISSUE_TO_SUBCONTRACTOR')) == 1
        assert len(_tx_by_code(ds, 'RCV_TO')) == 1
        assert _component(ds)['qty_issued'] == pytest.approx(20)
        assert _operation(ds)['qty_sent'] == pytest.approx(20)
    finally:
        conn.close()


def test_issue_over_limit_requires_task():
    conn, ds = build()
    try:
        with pytest.raises(SubcontractError) as exc:
            _service(ds).issue_materials(
                OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': 21}])
        assert exc.value.rule == 'OS_ISSUE_OVER_LIMIT'
        assert _tx_count(ds) == 0
        assert _balance(ds, PLANT_LOCATION_ID, SEGMENT_OWNED) == pytest.approx(100)
        assert _operation(ds)['qty_sent'] == pytest.approx(0)
    finally:
        conn.close()


def test_issue_over_limit_allowed_with_tolerance_and_task():
    conn, ds = build(over_issue_tolerance_pct='10')
    try:
        task_id = seed_task(ds)
        svc = _service(ds)
        result = svc.issue_materials(
            OPERATION_ID,
            [{'component_id': COMPONENT_ID, 'qty': 21,
              'over_issue_task_id': task_id}])
        assert result['issue_id']
        assert _balance(ds, PLANT_LOCATION_ID, SEGMENT_OWNED) == pytest.approx(79)
        assert _operation(ds)['qty_sent'] == pytest.approx(21)
    finally:
        conn.close()


def test_issue_insufficient_stock_rolls_back():
    conn, ds = build(seed_stock=5.0)
    try:
        with pytest.raises(SubcontractError) as exc:
            _service(ds).issue_materials(
                OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': 20}])
        assert exc.value.rule == 'OS_CUSTODY_NEGATIVE'
        assert _tx_count(ds) == 0
        assert _balance(ds, PLANT_LOCATION_ID, SEGMENT_OWNED) == pytest.approx(5)
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(0)
    finally:
        conn.close()


def test_supplier_location_must_be_supplier_site():
    conn, ds = build(supplier_location_type='warehouse')
    try:
        with pytest.raises(SubcontractError) as exc:
            _service(ds).issue_materials(
                OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': 1}])
        assert exc.value.rule == 'OS_ISSUE_LOCATION_INVALID'
    finally:
        conn.close()


# ----------------------------------------------------------------------
# 收货回冲 / 报废
# ----------------------------------------------------------------------
def test_receive_consumes_materials():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        result = svc.receive_and_consume(
            [{'work_order_operation_id': OPERATION_ID, 'qty_received': 4}])

        assert result['lines'][0]['qty_good'] == pytest.approx(4)
        assert result['lines'][0]['consumed'][0]['qty'] == pytest.approx(8)
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(12)
        assert len(_tx_by_code(ds, 'CONSUME')) == 1
        assert _component(ds)['qty_consumed'] == pytest.approx(8)
    finally:
        conn.close()


def test_receive_scrap_posts_scrap_entry():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        svc.receive_and_consume([
            {'work_order_operation_id': OPERATION_ID, 'qty_received': 3},
            {'work_order_operation_id': OPERATION_ID, 'qty_received': 1,
             'defect_type': 'process_defect', 'qty_rejected': 1,
             'rejection_disposition': 'scrap'}])

        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(12)
        assert len(_tx_by_code(ds, 'CONSUME')) == 1
        scrap = _tx_by_code(ds, 'SCRAP_AT_SUPPLIER')
        assert len(scrap) == 1
        assert scrap[0]['qty'] == pytest.approx(2)
        # spec §21.5：qty_consumed = CONSUME + SCRAP_AT_SUPPLIER 的有符号净额
        assert _component(ds)['qty_consumed'] == pytest.approx(8)
    finally:
        conn.close()


# ----------------------------------------------------------------------
# 退料
# ----------------------------------------------------------------------
def test_return_moves_materials_back_to_plant():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        svc.return_materials(OPERATION_ID,
                             [{'component_id': COMPONENT_ID, 'qty': 6}])

        assert _balance(ds, PLANT_LOCATION_ID, SEGMENT_OWNED) == pytest.approx(86)
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(14)
        assert _component(ds)['qty_returned'] == pytest.approx(6)
        assert len(_tx_by_code(ds, 'RETURN_FROM_SUBCONTRACTOR')) == 1
    finally:
        conn.close()


def test_return_exceeding_custody_balance_rejected():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                           'qty': 20}])
        with pytest.raises(SubcontractError) as exc:
            svc.return_materials(OPERATION_ID,
                                 [{'component_id': COMPONENT_ID, 'qty': 21}])
        assert exc.value.rule == 'OS_RETURN_EXCEEDS_BALANCE'
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(20)
    finally:
        conn.close()


# ----------------------------------------------------------------------
# 冲销
# ----------------------------------------------------------------------
def test_reverse_issue_restores_balances_and_projection():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        base = _tx_by_code(ds, 'ISSUE_TO_SUBCONTRACTOR')[0]
        result = svc.reverse_transaction(base['id'])

        assert len(result['targets']) == 2
        assert len(result['reversed']) == 2
        assert _balance(ds, PLANT_LOCATION_ID, SEGMENT_OWNED) == pytest.approx(100)
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(0)
        assert _operation(ds)['qty_sent'] == pytest.approx(0)
    finally:
        conn.close()


def test_reverse_consumption_cascades_to_custody():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        svc.receive_and_consume(
            [{'work_order_operation_id': OPERATION_ID, 'qty_received': 4}])
        consume = _tx_by_code(ds, 'CONSUME')[0]
        result = svc.reverse_transaction(consume['id'])

        assert len(result['targets']) == 1
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(20)
        assert _component(ds)['qty_consumed'] == pytest.approx(0)
    finally:
        conn.close()


def test_reverse_blocked_when_invoiced():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        receipt = svc.receive_and_consume(
            [{'work_order_operation_id': OPERATION_ID, 'qty_received': 4}])
        seed_invoice_line(ds, receipt['lines'][0]['delivery_line_id'])
        consume = _tx_by_code(ds, 'CONSUME')[0]

        with pytest.raises(SubcontractError) as exc:
            svc.reverse_transaction(consume['id'])
        assert exc.value.rule == 'OS_INVOICE_LINKED'
        assert _tx_count(ds) == 3
    finally:
        conn.close()


@pytest.mark.parametrize('invoice_kwargs', [
    {'status': 'cancelled'},
    {'status': 'reversed'},
    {'status': 'posted', 'reversal_of_invoice_id': 1, 'direction': -1},
])
def test_reverse_unblocked_when_invoice_invalid(invoice_kwargs):
    """R-OS-17：发票作废 / 已红冲 / 红冲单本身 → 收货行解锁可冲销。"""
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        receipt = svc.receive_and_consume(
            [{'work_order_operation_id': OPERATION_ID, 'qty_received': 4}])
        seed_invoice_line(ds, receipt['lines'][0]['delivery_line_id'],
                          **invoice_kwargs)
        consume = _tx_by_code(ds, 'CONSUME')[0]

        result = svc.reverse_transaction(consume['id'])

        assert result['reversed']
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(20)
        assert _component(ds)['qty_consumed'] == pytest.approx(0)
    finally:
        conn.close()


# ----------------------------------------------------------------------
# PO 行取价快照
# ----------------------------------------------------------------------
def test_create_po_line_snapshots_rate_price():
    conn, ds = build(seed_po_line=False)
    try:
        ids = seed_pricing(ds)
        result = _service(ds).create_po_line(
            PO_ID, OPERATION_ID, SERVICE_ITEM_ID, qty=10)

        assert result['price_source'] == 'rate_table'
        assert result['unit_price'] == pytest.approx(8.5)
        line = ds.find_by_id('purchase_order_lines', result['po_line_id'])
        raw_trace = line['price_trace']
        trace = (json.loads(raw_trace) if isinstance(raw_trace, (str, bytes, bytearray))
                 else raw_trace)
        assert trace['rate_record_id'] == ids['good_id']
        assert line['line_no'] == '10'
        assert line['status'] == 'open'
        assert line['subcontract_scope'] == 'operation'
        assert _operation(ds)['qty_subcontracted'] == pytest.approx(10)
    finally:
        conn.close()


# ----------------------------------------------------------------------
# GAP-01：工单下达外协快照（R-OS-01 / §6.1-1）
# ----------------------------------------------------------------------
def test_operation_snapshot_backfills_from_definition_operation():
    conn, ds = build(snapshot_source=True)
    try:
        before = _operation(ds)
        assert before['is_outside_processing'] == 0
        assert not before['planned_subcontractor_party_id']

        result = _service(ds).ensure_operation_snapshot(OPERATION_ID)

        assert result['is_outside_processing'] == 1
        assert result['planned_subcontractor_party_id'] == SUPPLIER_ID
        assert result['changed'] == [
            'is_outside_processing', 'planned_subcontractor_party_id']
        after = _operation(ds)
        assert after['is_outside_processing'] == 1
        assert after['planned_subcontractor_party_id'] == SUPPLIER_ID
    finally:
        conn.close()


def test_operation_snapshot_is_idempotent_and_keeps_existing_values():
    conn, ds = build(snapshot_source=True)
    try:
        svc = _service(ds)
        svc.ensure_operation_snapshot(OPERATION_ID)

        again = svc.ensure_operation_snapshot(OPERATION_ID)
        assert again['changed'] == []

        # 快照为准：源后续变更不得覆盖已落地的工单工序值
        ds.update('work_definition_operations', DEFINITION_OP_ID,
                  {'default_subcontractor_party_id': 99999})
        third = svc.ensure_operation_snapshot(OPERATION_ID)
        assert third['planned_subcontractor_party_id'] == SUPPLIER_ID
    finally:
        conn.close()


def test_create_po_line_backfills_snapshot_when_order_skipped_it():
    conn, ds = build(snapshot_source=True, seed_po_line=False)
    try:
        result = _service(ds).create_po_line(
            PO_ID, OPERATION_ID, SERVICE_ITEM_ID, qty=10, unit_price=5)

        assert result['qty'] == pytest.approx(10)
        operation = _operation(ds)
        assert operation['is_outside_processing'] == 1
        assert operation['planned_subcontractor_party_id'] == SUPPLIER_ID
    finally:
        conn.close()


# ----------------------------------------------------------------------
# R-OS-24：工单级委外事实净额（关单守卫判据）
# ----------------------------------------------------------------------
def test_work_order_custody_net_positive_when_material_left():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])

        assert svc.work_order_custody_net(WORK_ORDER_ID) == pytest.approx(20)
    finally:
        conn.close()


def test_work_order_custody_net_zero_after_receive_and_return():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        # 单耗 2 × 收货 4 = 耗用 8，供应商处余 12
        svc.receive_and_consume(
            [{'work_order_operation_id': OPERATION_ID, 'qty_received': 4}])
        assert svc.work_order_custody_net(WORK_ORDER_ID) == pytest.approx(12)

        svc.return_materials(OPERATION_ID,
                             [{'component_id': COMPONENT_ID, 'qty': 12}])
        assert svc.work_order_custody_net(WORK_ORDER_ID) == pytest.approx(0)
    finally:
        conn.close()


# ----------------------------------------------------------------------
# GAP-11 / R-OS-25：供应商处盘盈盘亏调整
# ----------------------------------------------------------------------
def test_adjust_custody_posts_in_and_out_entries():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        result = svc.adjust_custody(
            OPERATION_ID,
            [{'component_id': COMPONENT_ID, 'qty': 3, 'direction': 'out'},
             {'component_id': COMPONENT_ID, 'qty': 1, 'direction': 'in'}],
            reason='月末盘点差异')

        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(18)
        out_tx = _tx_by_code(ds, 'CUSTODY_ADJUST_OUT')
        in_tx = _tx_by_code(ds, 'CUSTODY_ADJUST_IN')
        assert out_tx[0]['qty'] == pytest.approx(3)
        assert in_tx[0]['qty'] == pytest.approx(1)
        assert out_tx[0]['stock_segment_type'] == SEGMENT_SUPPLIER_CUSTODY
        assert out_tx[0]['custodian_party_id'] == SUPPLIER_ID

        issue = ds.find_by_id('inventory_issues', result['issue_id'])
        assert issue['issue_type'] == 'subcontract_issue'
        assert issue['remark'] == '月末盘点差异'
        lines = ds.query(
            'SELECT * FROM inventory_issue_lines WHERE inventory_issue_id = ? '
            'ORDER BY id', [result['issue_id']])
        assert len(lines) == 2
        assert lines[0]['from_location_id'] == SUPPLIER_LOCATION_ID
        assert lines[1]['to_location_id'] == SUPPLIER_LOCATION_ID
    finally:
        conn.close()


def test_adjust_custody_requires_reason():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        with pytest.raises(SubcontractError) as exc:
            svc.adjust_custody(
                OPERATION_ID,
                [{'component_id': COMPONENT_ID, 'qty': 1, 'direction': 'in'}],
                reason='  ')
        assert exc.value.rule == 'OS_CUSTODY_ADJUST_INVALID'
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(20)
    finally:
        conn.close()


def test_adjust_custody_rejects_invalid_direction_and_overdraw():
    conn, ds = build()
    try:
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        with pytest.raises(SubcontractError) as exc:
            svc.adjust_custody(
                OPERATION_ID,
                [{'component_id': COMPONENT_ID, 'qty': 1, 'direction': 'sideways'}],
                reason='盘点差异')
        assert exc.value.rule == 'OS_CUSTODY_ADJUST_INVALID'

        with pytest.raises(SubcontractError) as exc2:
            svc.adjust_custody(
                OPERATION_ID,
                [{'component_id': COMPONENT_ID, 'qty': 21, 'direction': 'out'}],
                reason='盘点差异')
        assert exc2.value.rule == 'OS_CUSTODY_NEGATIVE'
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(20)
    finally:
        conn.close()
