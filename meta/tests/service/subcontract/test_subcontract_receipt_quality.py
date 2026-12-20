# -*- coding: utf-8 -*-
"""委外收货质量（G6）+ 超收容差（G7）验收测试。

依据: docs/specs/spec-outsourcing-operation-2026-11-28.md §18 / SS25–SS31
种子数据集中在 meta/tests/shared/subcontract_fixtures.py；本文件只用 SELECT。
"""

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.services.quality_inspection_service import QualityInspectionService
from meta.services.subcontract_service import SubcontractError, SubcontractService
from meta.tests.shared.subcontract_fixtures import (
    BATCH_ID, COMPONENT_ID, COMPONENT_ITEM_ID, DELIVERY_TYPE_ID,
    OPERATION_ID, ORG_ID, SUPPLIER_ID, SUPPLIER_LOCATION_ID, build,
    seed_batch, seed_inspection_plan, seed_pricing,
)


def _build(**overrides):
    """收货场景：放宽发料上限，保证回冲不会先撞保管段余额。"""
    overrides.setdefault('component_qty_required', 60)
    return build(**overrides)


def _service(ds):
    return SubcontractService(ds)


def _receive(svc, lines):
    """首次收货前先发料，保证供应商保管段有余额可回冲。

    收货行带批次时，发料同步落批次，否则回冲按批次取余额会命中 0。
    """
    if not getattr(svc, '_stock_prepared', False):
        batch_id = next((row.get('batch_id') for row in lines
                         if row.get('batch_id')), None)
        svc.issue_materials(OPERATION_ID, [{
            'component_id': COMPONENT_ID, 'qty': 60,
            'batch_id': batch_id}])
        svc._stock_prepared = True
    return svc.receive_and_consume(lines)


def _line(**extra):
    row = {'work_order_operation_id': OPERATION_ID, 'qty_received': 4}
    row.update(extra)
    return row


def _delivery_line(ds, delivery_line_id):
    return ds.find_by_id('delivery_lines', delivery_line_id)


def _inspection_id(ds, delivery_line_id):
    rows = ds.query(
        'SELECT id FROM inspections WHERE source_doc_type = ? '
        'AND source_line_id = ?', ['receipt', delivery_line_id])
    return rows[0]['id'] if rows else None


def _complete_ud(ds, inspection_id, code, result_value='50', defect_type=None):
    inspector = QualityInspectionService(ds)
    inspector.start(inspection_id)
    line = ds.query(
        'SELECT id FROM inspection_lines WHERE inspection_id = ? '
        'ORDER BY id LIMIT 1', [inspection_id])[0]
    inspector.save_results(inspection_id,
                           [{'id': line['id'], 'result_value': result_value}])
    return inspector.complete(inspection_id, code, note='质量判定理由充分',
                              defect_type=defect_type)


# ----------------------------------------------------------------------
# G7 超收容差 + 单据类型（SS28/SS29/R-OS-20）
# ----------------------------------------------------------------------
def test_receive_writes_delivery_document_type():
    conn, ds = _build(receipt_tolerance_pct='0')
    try:
        result = _receive(_service(ds), [_line()])
        delivery = ds.find_by_id('deliveries', result['delivery_id'])

        assert delivery['doc_type'] == 'subcontract_receipt'
        assert delivery['document_type_id'] == DELIVERY_TYPE_ID
        assert delivery['org_id'] == ORG_ID
    finally:
        conn.close()


def test_receipt_tolerance_within_limit_passes():
    conn, ds = _build(receipt_tolerance_pct='10')
    try:
        result = _receive(_service(ds), [_line(qty_received=11)])
        assert result['lines'][0]['qty_good'] == pytest.approx(11)
    finally:
        conn.close()


def test_receipt_tolerance_over_limit_rejected_and_rolled_back():
    conn, ds = _build(receipt_tolerance_pct='10')
    try:
        with pytest.raises(SubcontractError) as exc:
            _receive(_service(ds), [_line(qty_received=12)])
        assert exc.value.rule == 'RC_OVER_RECEIPT'
        assert exc.value.details['order_qty'] == pytest.approx(10)
        assert exc.value.details['limit_qty'] == pytest.approx(11)
        rows = ds.query('SELECT COUNT(*) AS cnt FROM deliveries')
        assert rows[0]['cnt'] == 0
    finally:
        conn.close()


def test_receipt_without_tolerance_rejects_any_over_receipt():
    conn, ds = _build()
    try:
        with pytest.raises(SubcontractError) as exc:
            _receive(_service(ds), [_line(qty_received=11)])
        assert exc.value.rule == 'RC_OVER_RECEIPT'
    finally:
        conn.close()


def test_receipt_net_qty_excludes_rejected_qty():
    """SS28：拒收量不计入累计净收，容差按净收判定。"""
    conn, ds = _build()
    try:
        svc = _service(ds)
        _receive(svc, [
            _line(qty_received=8),
            _line(qty_received=2, defect_type='process_defect',
                  qty_rejected=2),
        ])
        result = _receive(svc, [_line(qty_received=2)])

        assert result['lines'][0]['qty_good'] == pytest.approx(2)
        with pytest.raises(SubcontractError) as exc:
            _receive(svc, [_line(qty_received=1)])
        assert exc.value.rule == 'RC_OVER_RECEIPT'
    finally:
        conn.close()


# ----------------------------------------------------------------------
# G6 收货同事务建检（SS27/SS31）
# ----------------------------------------------------------------------
def test_receipt_creates_inspection_with_prefixed_source_key():
    conn, ds = _build(inspection_required_items={COMPONENT_ITEM_ID})
    try:
        seed_batch(ds)
        seed_inspection_plan(ds)
        result = _receive(_service(ds), [
            _line(item_id=COMPONENT_ITEM_ID, batch_id=BATCH_ID)])
        delivery_line_id = result['lines'][0]['delivery_line_id']

        assert len(result['lines'][0]['inspections']) == 1
        inspection = ds.find_by_id(
            'inspections', result['lines'][0]['inspections'][0])
        assert inspection['source_doc_type'] == 'receipt'
        assert inspection['source_key'] == (
            'subcontract_receipt_line:%s' % delivery_line_id)
        assert inspection['batch_id'] == BATCH_ID
    finally:
        conn.close()


def test_receipt_without_batch_skips_inspection():
    """SS31：需检验但无批次/序列落点 -> 免检，不冻结、不阻断。"""
    conn, ds = _build(inspection_required_items={COMPONENT_ITEM_ID})
    try:
        seed_inspection_plan(ds)
        result = _receive(_service(ds), [_line(item_id=COMPONENT_ITEM_ID)])

        assert result['lines'][0]['inspections'] == []
        rows = ds.query('SELECT COUNT(*) AS cnt FROM inspections')
        assert rows[0]['cnt'] == 0
    finally:
        conn.close()


def test_receipt_skips_inspection_when_item_not_required():
    conn, ds = _build()
    try:
        seed_batch(ds)
        seed_inspection_plan(ds)
        result = _receive(_service(ds), [
            _line(item_id=COMPONENT_ITEM_ID, batch_id=BATCH_ID)])
        assert result['lines'][0]['inspections'] == []
    finally:
        conn.close()


def test_mode_force_off_skips_inspection_for_required_item():
    """T-Q10：org 级 force_off 覆盖 items.inspection_required=1（委外一致生效）。"""
    conn, ds = _build(inspection_required_items={COMPONENT_ITEM_ID},
                      inspection_mode='force_off')
    try:
        seed_batch(ds)
        seed_inspection_plan(ds)
        result = _receive(_service(ds), [
            _line(item_id=COMPONENT_ITEM_ID, batch_id=BATCH_ID)])
        assert result['lines'][0]['inspections'] == []
        assert ds.query('SELECT COUNT(*) AS cnt FROM inspections')[0]['cnt'] == 0
    finally:
        conn.close()


def test_mode_force_on_creates_inspection_for_not_required_item():
    """T-Q10：org 级 force_on 覆盖 items.inspection_required=0（委外一致生效）。"""
    conn, ds = _build(inspection_mode='force_on')
    try:
        seed_batch(ds)
        seed_inspection_plan(ds)
        result = _receive(_service(ds), [
            _line(item_id=COMPONENT_ITEM_ID, batch_id=BATCH_ID)])
        assert len(result['lines'][0]['inspections']) == 1
    finally:
        conn.close()


# ----------------------------------------------------------------------
# SS26 一行一档位
# ----------------------------------------------------------------------
def test_receipt_good_line_with_rejected_qty_rejected():
    conn, ds = _build()
    try:
        with pytest.raises(SubcontractError) as exc:
            _receive(_service(ds), [_line(qty_rejected=1)])
        assert exc.value.rule == 'OS_DEFECT_MIXED'
    finally:
        conn.close()


def test_receipt_defect_line_with_partial_rejection_rejected():
    conn, ds = _build()
    try:
        with pytest.raises(SubcontractError) as exc:
            _receive(_service(ds), [
                _line(qty_received=4, defect_type='process_defect',
                      qty_rejected=1)])
        assert exc.value.rule == 'OS_DEFECT_MIXED'
    finally:
        conn.close()


def test_receipt_good_with_concession_is_allowed():
    conn, ds = _build()
    try:
        result = _receive(_service(ds), [
            _line(qty_received=4, qty_rejected=1,
                  rejection_disposition='concession')])
        assert result['lines'][0]['qty_good'] == pytest.approx(3)
    finally:
        conn.close()


# ----------------------------------------------------------------------
# G6 UD 回写（SS30 / R-OS-19）
# ----------------------------------------------------------------------
@pytest.mark.parametrize('receipt_line, code, result_value, expected', [
    ({'qty_received': 4}, 'accept', '50', ('good', None)),
    ({'qty_received': 4}, 'use_as_is', '150', ('good', 'concession')),
    ({'qty_received': 2, 'defect_type': 'process_defect', 'qty_rejected': 2},
     'scrap', '150', ('process_defect', 'scrap')),
    ({'qty_received': 2, 'defect_type': 'material_defect', 'qty_rejected': 2},
     'return', '150', ('material_defect', 'return_to_supplier')),
    ({'qty_received': 2, 'defect_type': 'process_defect', 'qty_rejected': 2},
     'rework', '150', ('process_defect', 'rework')),
])
def test_ud_writeback_updates_receipt_line(receipt_line, code, result_value,
                                          expected):
    conn, ds = _build(inspection_required_items={COMPONENT_ITEM_ID})
    try:
        seed_batch(ds)
        seed_inspection_plan(ds)
        payload = dict(receipt_line, item_id=COMPONENT_ITEM_ID,
                       batch_id=BATCH_ID)
        result = _receive(_service(ds), [_line(**payload)])
        delivery_line_id = result['lines'][0]['delivery_line_id']

        _complete_ud(ds, _inspection_id(ds, delivery_line_id), code,
                     result_value=result_value)

        line = _delivery_line(ds, delivery_line_id)
        assert (line['defect_type'], line['rejection_disposition']) == expected
    finally:
        conn.close()


def test_ud_writeback_twice_rejected():
    conn, ds = _build(inspection_required_items={COMPONENT_ITEM_ID})
    try:
        seed_batch(ds)
        seed_inspection_plan(ds)
        result = _receive(_service(ds), [
            _line(item_id=COMPONENT_ITEM_ID, batch_id=BATCH_ID)])
        delivery_line_id = result['lines'][0]['delivery_line_id']
        inspection_id = _inspection_id(ds, delivery_line_id)
        _complete_ud(ds, inspection_id, 'accept')

        with pytest.raises(SubcontractError) as exc:
            _service(ds).apply_quality_decision(inspection_id, 'scrap',
                                                defect_type='process_defect')
        assert exc.value.rule == 'OS_RECEIPT_QUALITY_DECIDED'
    finally:
        conn.close()


def test_apply_quality_decision_rejects_pending_inspection():
    conn, ds = _build(inspection_required_items={COMPONENT_ITEM_ID})
    try:
        seed_batch(ds)
        seed_inspection_plan(ds)
        result = _receive(_service(ds), [
            _line(item_id=COMPONENT_ITEM_ID, batch_id=BATCH_ID)])
        inspection_id = _inspection_id(
            ds, result['lines'][0]['delivery_line_id'])

        with pytest.raises(SubcontractError) as exc:
            _service(ds).apply_quality_decision(inspection_id, 'accept')
        assert exc.value.rule == 'OS_SETTLE_INSPECTION_PENDING'
    finally:
        conn.close()


# ----------------------------------------------------------------------
# G6 结算门禁与结算口径（R-OS-18 / SS25）
# ----------------------------------------------------------------------
def test_settlement_blocked_before_ud_terminal():
    conn, ds = _build(inspection_required_items={COMPONENT_ITEM_ID})
    try:
        seed_batch(ds)
        seed_inspection_plan(ds)
        result = _receive(_service(ds), [
            _line(item_id=COMPONENT_ITEM_ID, batch_id=BATCH_ID)])
        delivery_line_id = result['lines'][0]['delivery_line_id']

        with pytest.raises(SubcontractError) as exc:
            _service(ds).resolve_settlement(delivery_line_id)
        assert exc.value.rule == 'OS_SETTLE_INSPECTION_PENDING'
    finally:
        conn.close()


def test_settlement_after_accept_uses_arrived_qty_and_good_price():
    conn, ds = _build(inspection_required_items={COMPONENT_ITEM_ID})
    try:
        seed_batch(ds)
        seed_inspection_plan(ds)
        seed_pricing(ds)
        result = _receive(_service(ds), [
            _line(item_id=COMPONENT_ITEM_ID, batch_id=BATCH_ID)])
        delivery_line_id = result['lines'][0]['delivery_line_id']
        _complete_ud(ds, _inspection_id(ds, delivery_line_id), 'accept')

        settled = _service(ds).resolve_settlement(delivery_line_id)
        assert settled['settleable'] is True
        assert settled['qty'] == pytest.approx(4)
        assert settled['defect_type'] == 'good'
        assert settled['unit_price'] == pytest.approx(8.5)
        assert settled['amount'] == pytest.approx(34.0)
    finally:
        conn.close()


def test_settlement_after_return_not_settleable():
    conn, ds = _build(inspection_required_items={COMPONENT_ITEM_ID})
    try:
        seed_batch(ds)
        seed_inspection_plan(ds)
        result = _receive(_service(ds), [
            _line(item_id=COMPONENT_ITEM_ID, batch_id=BATCH_ID,
                  qty_received=2, defect_type='material_defect',
                  qty_rejected=2)])
        delivery_line_id = result['lines'][0]['delivery_line_id']
        _complete_ud(ds, _inspection_id(ds, delivery_line_id), 'return',
                     result_value='150')

        settled = _service(ds).resolve_settlement(delivery_line_id)
        assert settled['settleable'] is False
        assert settled['qty'] == pytest.approx(0)
    finally:
        conn.close()


def test_settlement_without_inspection_uses_manual_grade():
    """SS30：无检验单时人工档位即终值。"""
    conn, ds = _build()
    try:
        result = _receive(_service(ds), [
            _line(qty_received=2, defect_type='process_defect',
                  qty_rejected=2)])
        delivery_line_id = result['lines'][0]['delivery_line_id']

        settled = _service(ds).resolve_settlement(delivery_line_id)
        assert settled['settleable'] is True
        assert settled['qty'] == pytest.approx(2)
        assert settled['defect_type'] == 'process_defect'
    finally:
        conn.close()


# ----------------------------------------------------------------------
# GAP-13 / R-OS-26：拒收退货必须倒冲，否则禁止结算
# ----------------------------------------------------------------------
def _custody_balance(ds):
    rows = ds.query(
        'SELECT COALESCE(SUM(qty_on_hand), 0) AS qty FROM inventory_balances '
        'WHERE location_id = ? AND item_id = ? '
        "AND stock_status = 'unrestricted' "
        "AND stock_segment_type = 'supplier_custody' "
        'AND custodian_party_id = ?',
        [SUPPLIER_LOCATION_ID, COMPONENT_ITEM_ID, SUPPLIER_ID])
    return rows[0]['qty'] if rows else 0.0


def test_returned_good_line_blocks_settlement_until_reversed():
    conn, ds = _build()
    try:
        result = _receive(_service(ds), [_line(qty_received=2)])
        delivery_line_id = result['lines'][0]['delivery_line_id']
        # 收货已按合格消费组件；退货前被改判退回供应商（红字退货待过账）
        ds.update('delivery_lines', delivery_line_id,
                  {'rejection_disposition': 'return_to_supplier'})
        svc = _service(ds)

        with pytest.raises(SubcontractError) as exc:
            svc.resolve_settlement(delivery_line_id)
        assert exc.value.rule == 'OS_REJECT_NOT_REVERSED'
        assert _custody_balance(ds) == pytest.approx(56)

        returned = svc.reject_return(delivery_line_id)
        assert len(returned['reversed']) == 1
        assert _custody_balance(ds) == pytest.approx(60)

        again = svc.reject_return(delivery_line_id)
        assert again['reversed'] == returned['reversed']

        settled = svc.resolve_settlement(delivery_line_id)
        assert settled['settleable'] is False
        assert settled['qty'] == pytest.approx(0)
    finally:
        conn.close()


def test_reject_return_rejects_line_not_marked_return():
    conn, ds = _build()
    try:
        result = _receive(_service(ds), [_line(qty_received=2)])
        delivery_line_id = result['lines'][0]['delivery_line_id']

        with pytest.raises(SubcontractError) as exc:
            _service(ds).reject_return(delivery_line_id)
        assert exc.value.rule == 'OS_REJECT_NOT_REVERSED'
        assert _custody_balance(ds) == pytest.approx(56)
    finally:
        conn.close()
