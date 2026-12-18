# ALLOW_RAW_SQL: 本文件含裸 SQL 读取保管段余额 / 事务 / 进度聚合，守卫豁免
# -*- coding: utf-8 -*-
"""工序委外运营合并测试（保管段 / 进度 / 取价 / 结算 / 停用）。

覆盖:
  · 供应商保管段事实聚合（spec §26.3 R1/R5）
  · 数量投影事实流覆盖写（spec §21 / GAP-04）
  · 工序委外对账（R-OS-12 / GAP-12）
  · 返工委外责任方与取价（R-OS-21 / §19.3 / GAP-10）
  · 委外结算：超耗扣款 / 发票匹配（GAP-14 / GAP-02）
  · 供应商停用影响清单（GAP-15）
  · 委外加工费取价（spec §15.7）
  · 委外进度七态（GAP-03）
种子数据集中在 meta/tests/shared/subcontract_fixtures.py。
"""

import os

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core import aggregate_projection
from meta.services.computation_service import ComputationService
from meta.services.stock_segment_service import SEGMENT_SUPPLIER_CUSTODY
from meta.services.subcontract_pricing_service import SubcontractPricingService
from meta.services.subcontract_service import SubcontractError, SubcontractService
from meta.services.vendor_invoice_match_service import (
    VendorInvoiceError,
    VendorInvoiceMatchService,
)
from meta.tests.shared import subcontract_fixtures as F
from meta.tests.shared.subcontract_fixtures import (
    COMPONENT_ID,
    COMPONENT_ITEM_ID,
    OPERATION_ID,
    ORG_ID,
    PLANT_LOCATION_ID,
    PO_ID,
    PO_LINE_ID,
    SERVICE_ITEM_ID,
    SUPPLIER_ID,
    SUPPLIER_LOCATION_ID,
    UOM_ID,
    WORK_ORDER_ID,
    build,
    build_pricing,
    seed_invoice_line,
    seed_pricing,
)


def _custody_service(ds):
    return SubcontractService(ds)


def _balance(ds, location_id, segment, custodian=0):
    rows = ds.query(
        'SELECT qty_on_hand FROM inventory_balances WHERE location_id = ? '
        'AND item_id = ? AND COALESCE(batch_id, 0) = 0 '
        "AND stock_status = 'unrestricted' AND stock_segment_type = ? "
        'AND custodian_party_id = ?',
        [location_id, COMPONENT_ITEM_ID, segment, custodian])
    return rows[0]['qty_on_hand'] if rows else 0.0


def test_custody_facts_empty_is_all_zero():
    conn, ds = build()
    try:
        facts = _custody_service(ds)._custody_facts(operation_id=OPERATION_ID)
        assert facts == {'issued_qty': 0.0, 'consumed_qty': 0.0,
                         'returned_qty': 0.0, 'scrapped_qty': 0.0,
                         'adjusted_qty': 0.0, 'net_qty': 0.0}
    finally:
        conn.close()


def test_custody_facts_issue_only():
    conn, ds = build()
    try:
        svc = _custody_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        facts = svc._custody_facts(operation_id=OPERATION_ID)
        assert facts['issued_qty'] == pytest.approx(20)
        assert facts['net_qty'] == pytest.approx(20)
        assert svc.operation_custody_net(OPERATION_ID) == pytest.approx(20)
    finally:
        conn.close()


def test_custody_facts_consume_scrap_return():
    conn, ds = build()
    try:
        svc = _custody_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        svc.receive_and_consume([
            {'work_order_operation_id': OPERATION_ID, 'qty_received': 3},
            {'work_order_operation_id': OPERATION_ID, 'qty_received': 1,
             'defect_type': 'process_defect', 'qty_rejected': 1,
             'rejection_disposition': 'scrap'}])
        svc.return_materials(OPERATION_ID,
                             [{'component_id': COMPONENT_ID, 'qty': 6}])

        facts = svc.operation_custody_breakdown(OPERATION_ID)
        assert facts['operation_id'] == OPERATION_ID
        assert facts['issued_qty'] == pytest.approx(20)
        assert facts['consumed_qty'] == pytest.approx(6)
        assert facts['scrapped_qty'] == pytest.approx(2)
        assert facts['returned_qty'] == pytest.approx(6)
        assert facts['adjusted_qty'] == pytest.approx(0)
        assert facts['net_qty'] == pytest.approx(6)
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(6)
    finally:
        conn.close()


def test_custody_facts_adjust_is_net_outflow():
    conn, ds = build()
    try:
        svc = _custody_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        svc.adjust_custody(
            OPERATION_ID,
            [{'component_id': COMPONENT_ID, 'qty': 3, 'direction': 'out'},
             {'component_id': COMPONENT_ID, 'qty': 1, 'direction': 'in'}],
            reason='月末盘点差异')

        facts = svc._custody_facts(operation_id=OPERATION_ID)
        assert facts['adjusted_qty'] == pytest.approx(2)
        assert facts['net_qty'] == pytest.approx(18)
        assert svc.operation_custody_net(OPERATION_ID) == pytest.approx(18)
    finally:
        conn.close()


def test_work_order_net_equals_sum_of_operations_with_adjust():
    conn, ds = build()
    try:
        svc = _custody_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        svc.adjust_custody(
            OPERATION_ID,
            [{'component_id': COMPONENT_ID, 'qty': 3, 'direction': 'out'},
             {'component_id': COMPONENT_ID, 'qty': 1, 'direction': 'in'}],
            reason='月末盘点差异')

        operation_net = svc.operation_custody_net(OPERATION_ID)
        assert svc.work_order_custody_net(WORK_ORDER_ID) == pytest.approx(
            operation_net)
        assert svc.work_order_custody_net(WORK_ORDER_ID) == pytest.approx(18)
    finally:
        conn.close()


def test_custody_facts_group_by_matches_balance_projection():
    conn, ds = build()
    try:
        svc = _custody_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        svc.receive_and_consume(
            [{'work_order_operation_id': OPERATION_ID, 'qty_received': 4}])
        svc.return_materials(OPERATION_ID,
                             [{'component_id': COMPONENT_ID, 'qty': 2}])

        result = svc._custody_facts(
            group_by=('location', 'item', 'party'),
            party_id=SUPPLIER_ID)
        rows = {(row['location_id'], row['item_id'],
                 row['custodian_party_id']): row['net_qty']
                for row in result['rows']}
        assert rows[(SUPPLIER_LOCATION_ID, COMPONENT_ITEM_ID,
                     SUPPLIER_ID)] == pytest.approx(10)
        assert result['net_qty'] == pytest.approx(10)
        assert _balance(ds, SUPPLIER_LOCATION_ID, SEGMENT_SUPPLIER_CUSTODY,
                        SUPPLIER_ID) == pytest.approx(10)
        # 发料腿在 owned 段，不进入保管段台账
        assert not [key for key in rows if key[0] == PLANT_LOCATION_ID]
    finally:
        conn.close()


# ── 数量投影事实流覆盖写（spec §21 / GAP-04） ──────────────────────────────

def _projection_service(ds):
    return SubcontractService(ds)


def _component(ds):
    return ds.find_by_id('work_order_components', COMPONENT_ID)


def _operation(ds):
    return ds.find_by_id('work_order_operations', OPERATION_ID)


def _tx_by_code(ds, code):
    return ds.query(
        'SELECT t.* FROM inventory_transactions t '
        'JOIN inventory_transaction_types ty ON ty.id = t.transaction_type_id '
        'WHERE ty.code = ? ORDER BY t.id', [code])


def test_operation_qty_projection_is_overwrite():
    """qty_subcontracted 取开放 PO 行，qty_sent 覆盖写为发料事实净额（§21.5）。"""
    conn, ds = build()
    try:
        svc = _projection_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        operation = _operation(ds)
        assert operation['qty_subcontracted'] == pytest.approx(10)
        assert operation['qty_sent'] == pytest.approx(20)

        # 收货重算不累加 qty_sent：结果仍等于发料事实净额
        svc.receive_and_consume(
            [{'work_order_operation_id': OPERATION_ID, 'qty_received': 4}])
        assert _operation(ds)['qty_sent'] == pytest.approx(20)
    finally:
        conn.close()


def test_issue_reversal_refreshes_qty_sent():
    """发料红冲后 qty_sent 按事实净额归零。"""
    conn, ds = build()
    try:
        svc = _projection_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        issue_tx = _tx_by_code(ds, 'ISSUE_TO_SUBCONTRACTOR')[0]
        svc.reverse_transaction(issue_tx['id'])
        operation = _operation(ds)
        assert operation['qty_sent'] == pytest.approx(0)
        assert operation['qty_subcontracted'] == pytest.approx(10)
    finally:
        conn.close()


def test_component_projection_counts_scrap_and_reversal():
    """qty_consumed = CONSUME + SCRAP 净额；红冲后按事实重算（§21.5）。"""
    conn, ds = build()
    try:
        svc = _projection_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        svc.receive_and_consume([
            {'work_order_operation_id': OPERATION_ID, 'qty_received': 3},
            {'work_order_operation_id': OPERATION_ID, 'qty_received': 1,
             'defect_type': 'process_defect', 'qty_rejected': 1,
             'rejection_disposition': 'scrap'}])
        assert _component(ds)['qty_consumed'] == pytest.approx(8)

        scrap = _tx_by_code(ds, 'SCRAP_AT_SUPPLIER')[0]
        svc.reverse_transaction(scrap['id'])
        assert _component(ds)['qty_consumed'] == pytest.approx(6)
    finally:
        conn.close()


def test_return_reversal_refreshes_qty_returned():
    """退料红冲后 qty_returned 由事实流回到原值（旧增量写遗漏的路径）。"""
    conn, ds = build()
    try:
        svc = _projection_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        svc.return_materials(OPERATION_ID,
                             [{'component_id': COMPONENT_ID, 'qty': 6}])
        assert _component(ds)['qty_returned'] == pytest.approx(6)

        custody_out = _tx_by_code(ds, 'ISSUE_TO_SHIP')[0]
        svc.reverse_transaction(custody_out['id'])
        assert _component(ds)['qty_returned'] == pytest.approx(0)
    finally:
        conn.close()


def test_projection_failure_does_not_block_posting(monkeypatch):
    """§21 验收 4：派生列失败仅告警，事实照常落账。"""
    conn, ds = build()
    try:
        def _boom(_ds, _ids):
            raise RuntimeError('stream down')

        monkeypatch.setitem(
            aggregate_projection._PROJECTIONS['subcontract_component_qty'],
            '_stream', _boom)
        svc = _projection_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        receipt = svc.receive_and_consume(
            [{'work_order_operation_id': OPERATION_ID, 'qty_received': 4}])

        assert receipt['lines'][0]['qty_good'] == pytest.approx(4)
        assert len(_tx_by_code(ds, 'CONSUME')) == 1
        assert _component(ds)['qty_consumed'] == pytest.approx(0)
    finally:
        conn.close()


# ── 工序委外对账（R-OS-12 / GAP-12） ───────────────────────────────────────

def _reconcile_service(ds):
    return SubcontractService(ds)


def _custody_balance(ds):
    rows = ds.query(
        'SELECT qty_on_hand FROM inventory_balances WHERE location_id = ? '
        'AND item_id = ? AND stock_segment_type = ? AND custodian_party_id = ?',
        [SUPPLIER_LOCATION_ID, COMPONENT_ITEM_ID, SEGMENT_SUPPLIER_CUSTODY,
         SUPPLIER_ID])
    return rows[0]['qty_on_hand'] if rows else 0.0


def _rec_issue(svc, qty=20):
    return svc.issue_materials(
        OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': qty}])


def test_breakdown_zero_before_any_fact():
    conn, ds = build()
    try:
        breakdown = _reconcile_service(ds).operation_custody_breakdown(OPERATION_ID)

        assert breakdown['operation_id'] == OPERATION_ID
        assert breakdown['issued_qty'] == 0
        assert breakdown['consumed_qty'] == 0
        assert breakdown['returned_qty'] == 0
        assert breakdown['scrapped_qty'] == 0
        assert breakdown['adjusted_qty'] == 0
        assert breakdown['net_qty'] == 0
    finally:
        conn.close()


def test_breakdown_tracks_issue_consume_scrap_return_and_adjust():
    conn, ds = build()
    try:
        svc = _reconcile_service(ds)
        _rec_issue(svc, 20)
        svc.receive_and_consume(
            [{'work_order_operation_id': OPERATION_ID, 'qty_received': 2}])
        svc.receive_and_consume([{
            'work_order_operation_id': OPERATION_ID, 'qty_received': 1,
            'defect_type': 'process_defect', 'qty_rejected': 1,
            'rejection_disposition': 'scrap'}])
        svc.return_materials(
            OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': 3}])
        svc.adjust_custody(
            OPERATION_ID,
            [{'component_id': COMPONENT_ID, 'qty': 1, 'direction': 'in'},
             {'component_id': COMPONENT_ID, 'qty': 2, 'direction': 'out'}],
            reason='盘点差异')

        breakdown = svc.operation_custody_breakdown(OPERATION_ID)
        # 用料行 qty_per = 2：收货 2 → 耗用 4；报废行拒收 1 → 报废 2
        assert breakdown['issued_qty'] == pytest.approx(20)
        assert breakdown['consumed_qty'] == pytest.approx(4)
        assert breakdown['scrapped_qty'] == pytest.approx(2)
        assert breakdown['returned_qty'] == pytest.approx(3)
        assert breakdown['adjusted_qty'] == pytest.approx(1)  # 盘亏2 − 盘盈1
        assert breakdown['net_qty'] == pytest.approx(10)
        assert _custody_balance(ds) == pytest.approx(10)

        report = svc.reconcile_custody()
        assert report['ok'] is True
        assert report['checked_groups'] == 1
        assert report['rows'][0]['ledger_qty'] == pytest.approx(10)
        assert report['rows'][0]['balance_qty'] == pytest.approx(10)
        assert report['rows'][0]['diff_qty'] == 0
    finally:
        conn.close()


def test_reconcile_matches_after_issue():
    conn, ds = build()
    try:
        svc = _reconcile_service(ds)
        _rec_issue(svc, 20)

        report = svc.reconcile_custody()

        assert report['ok'] is True
        assert report['checked_groups'] == 1
        row = report['rows'][0]
        assert row['location_id'] == SUPPLIER_LOCATION_ID
        assert row['item_id'] == COMPONENT_ITEM_ID
        assert row['custodian_party_id'] == SUPPLIER_ID
        assert row['ledger_qty'] == pytest.approx(20)
        assert row['balance_qty'] == pytest.approx(20)
        assert row['diff_qty'] == pytest.approx(0)
        assert row['ok'] is True
    finally:
        conn.close()


def test_reconcile_flags_balance_drift():
    conn, ds = build()
    try:
        svc = _reconcile_service(ds)
        _rec_issue(svc, 20)
        rows = ds.find('inventory_balances', {
            'location_id': SUPPLIER_LOCATION_ID,
            'item_id': COMPONENT_ITEM_ID,
            'stock_segment_type': SEGMENT_SUPPLIER_CUSTODY,
            'custodian_party_id': SUPPLIER_ID})
        ds.update('inventory_balances', rows[0]['id'], {'qty_on_hand': 18})

        report = svc.reconcile_custody()

        assert report['ok'] is False
        row = report['rows'][0]
        assert row['ledger_qty'] == pytest.approx(20)
        assert row['balance_qty'] == pytest.approx(18)
        assert row['diff_qty'] == pytest.approx(2)
        assert row['ok'] is False
    finally:
        conn.close()


def test_reconcile_filters_by_supplier_location_and_custodian():
    conn, ds = build()
    try:
        svc = _reconcile_service(ds)
        _rec_issue(svc, 20)

        hit = svc.reconcile_custody(
            supplier_location_id=SUPPLIER_LOCATION_ID,
            custodian_party_id=SUPPLIER_ID)
        assert hit['ok'] is True
        assert hit['checked_groups'] == 1

        miss_location = svc.reconcile_custody(
            supplier_location_id=PLANT_LOCATION_ID)
        assert miss_location['checked_groups'] == 0
        assert miss_location['rows'] == []
        assert miss_location['ok'] is True

        miss_custodian = svc.reconcile_custody(
            custodian_party_id=SUPPLIER_ID + 1)
        assert miss_custodian['checked_groups'] == 0
        assert miss_custodian['ok'] is True
    finally:
        conn.close()


def test_reconcile_stays_balanced_after_reversal():
    conn, ds = build()
    try:
        svc = _reconcile_service(ds)
        _rec_issue(svc, 20)
        base = ds.query(
            'SELECT t.id FROM inventory_transactions t '
            'JOIN inventory_transaction_types ty '
            'ON ty.id = t.transaction_type_id '
            'WHERE ty.code = ? ORDER BY t.id LIMIT 1',
            ['ISSUE_TO_SUBCONTRACTOR'])
        svc.reverse_transaction(base[0]['id'])

        report = svc.reconcile_custody()

        assert report['ok'] is True
        assert report['rows'][0]['ledger_qty'] == pytest.approx(0)
        assert report['rows'][0]['balance_qty'] == pytest.approx(0)
        assert svc.operation_custody_breakdown(OPERATION_ID)['net_qty'] == 0
        assert _custody_balance(ds) == pytest.approx(0)
    finally:
        conn.close()


# ── 返工委外责任方与取价（R-OS-21 / §19.3 / GAP-10） ───────────────────────

SOURCE_WO = 900


def _mark_rework(ds):
    ds.update('work_orders', WORK_ORDER_ID,
              {'source_demand_type': 'rework', 'source_demand_id': SOURCE_WO})


def _rework_service(ds):
    return SubcontractService(ds)


def _line(ds, line_id):
    return ds.find_by_id('purchase_order_lines', line_id)


def _create(ds, **kwargs):
    return _rework_service(ds).create_po_line(
        PO_ID, OPERATION_ID, SERVICE_ITEM_ID, qty=10, **kwargs)


@pytest.mark.parametrize('responsibility', [None, '', 'unknown'])
def test_rework_po_line_requires_responsibility(responsibility):
    conn, ds = build(seed_po_line=False)
    try:
        _mark_rework(ds)
        with pytest.raises(SubcontractError) as err:
            _create(ds, rework_responsibility=responsibility)
        assert err.value.rule == 'OS_REWORK_RESPONSIBILITY_REQUIRED'
    finally:
        conn.close()


def test_supplier_responsibility_forces_zero_price():
    conn, ds = build(seed_po_line=False)
    try:
        _mark_rework(ds)
        result = _create(ds, unit_price=99, rework_responsibility='supplier')

        assert result['unit_price'] == pytest.approx(0)
        line = _line(ds, result['po_line_id'])
        assert line['rework_responsibility'] == 'supplier'
        assert line['unit_price'] == pytest.approx(0)
        assert line['price_source'] == 'manual'
        assert line['price_trace'] is None
    finally:
        conn.close()


def test_internal_responsibility_missing_rate_raises():
    conn, ds = build(seed_po_line=False)
    try:
        _mark_rework(ds)
        with pytest.raises(SubcontractError) as err:
            _create(ds, rework_responsibility='internal')
        assert err.value.rule == 'OS_PRICE_MISSING'
    finally:
        conn.close()


def test_internal_responsibility_falls_back_to_processing_fee():
    conn, ds = build(seed_po_line=False)
    try:
        seed_pricing(ds)
        _mark_rework(ds)
        result = _create(ds, rework_responsibility='internal')

        assert result['unit_price'] == pytest.approx(8.5)
        assert result['price_source'] == 'rate_table'
    finally:
        conn.close()


def test_customer_responsibility_without_rework_rate_raises():
    conn, ds = build(seed_po_line=False)
    try:
        seed_pricing(ds)  # 只有正常加工费，不回落
        _mark_rework(ds)
        with pytest.raises(SubcontractError) as err:
            _create(ds, rework_responsibility='customer')
        assert err.value.rule == 'OS_PRICE_MISSING'
    finally:
        conn.close()


def test_customer_responsibility_uses_rework_rate():
    conn, ds = build(seed_po_line=False)
    try:
        seed_pricing(ds)
        rework_type = ds.query(
            "SELECT id FROM rate_types WHERE code = 'subcontract_rework_fee'"
        )[0]['id']
        table_id = ds.query(
            "SELECT id FROM rate_tables WHERE code = 'RT-SUP'")[0]['id']
        ds.insert('rate_records', {
            'code': 'RR-REWORK', 'rate_table_id': table_id,
            'key_schema_id': 1,
            'keys': '{"supplier_party_id": %d, "item_id": %d, '
                    '"defect_type": "good"}' % (SUPPLIER_ID, SERVICE_ITEM_ID),
            'rate_type_id': rework_type, 'rate': 3.2, 'priority': 10,
            'currency': 'CNY', 'valid_from': None, 'valid_to': None,
            'status': 'active', 'tenant_id': 1})
        _mark_rework(ds)

        result = _create(ds, rework_responsibility='customer')

        assert result['unit_price'] == pytest.approx(3.2)
        assert result['price_source'] == 'rate_table'
        line = _line(ds, result['po_line_id'])
        assert line['rework_responsibility'] == 'customer'
    finally:
        conn.close()


def test_non_rework_po_line_does_not_require_responsibility():
    conn, ds = build(seed_po_line=False)
    try:
        seed_pricing(ds)
        result = _create(ds)

        assert result['unit_price'] == pytest.approx(8.5)
        line = _line(ds, result['po_line_id'])
        assert line['rework_responsibility'] is None
    finally:
        conn.close()


# ── 委外结算：超耗扣款 / 发票匹配（GAP-14 / GAP-02） ───────────────────────

#: 发票行类型种子（v264 生产种子同码；测试库需自备）
VI_LINE_DISCOUNT_ID = 7203


def _stl_build(**overrides):
    overrides.setdefault('component_qty_required', 60)
    return build(**overrides)


def _stl_issue(svc, qty=20):
    return svc.issue_materials(OPERATION_ID,
                               [{'component_id': COMPONENT_ID, 'qty': qty}])


def _stl_receive(svc, qty=4, **extra):
    line = {'work_order_operation_id': OPERATION_ID, 'qty_received': qty}
    line.update(extra)
    return svc.receive_and_consume([line])


def _delivery_line_id(receipt):
    return receipt['lines'][0]['delivery_line_id']


def _seed_discount_type(ds):
    ds.insert('type_definitions', {
        'id': VI_LINE_DISCOUNT_ID, 'code': 'VI_LINE_DISCOUNT',
        'name': '采购发票扣款', 'scope_bo': 'vendor_invoice', 'level': 'line',
        'line_category': 'misc', 'status': 'active'})


def _invoice_line_id(ds, invoice_id):
    rows = ds.query('SELECT id FROM vendor_invoice_lines WHERE invoice_id = ? '
                    'ORDER BY id', [invoice_id])
    return rows[0]['id']


def test_over_issue_counts_issued_minus_consumed_scrapped_returned():
    conn, ds = _stl_build(component_issue_unit_cost='2')
    try:
        svc = SubcontractService(ds)
        _stl_issue(svc, 20)
        _stl_receive(svc, 4)                      # 耗用 4 × qty_per 2 = 8
        svc.return_materials(OPERATION_ID,
                             [{'component_id': COMPONENT_ID, 'qty': 4}])

        result = svc.resolve_over_issue(OPERATION_ID)

        assert result['order_line_id'] == PO_LINE_ID
        assert len(result['lines']) == 1
        line = result['lines'][0]
        assert line['issued_qty'] == pytest.approx(20)
        assert line['consumed_qty'] == pytest.approx(8)
        assert line['returned_qty'] == pytest.approx(4)
        assert line['over_qty'] == pytest.approx(8)
        assert line['qty'] == pytest.approx(-8)
        assert line['unit_price'] == pytest.approx(2)
        assert line['net_amount'] == pytest.approx(-16)
        assert result['total_amount'] == pytest.approx(-16)
    finally:
        conn.close()


def test_over_issue_skips_supplement_component():
    """R-OS-16：补料（over_issue_task_id 非空）不参与超耗扣款。"""
    conn, ds = _stl_build(component_issue_unit_cost='2')
    try:
        svc = SubcontractService(ds)
        ds.update('work_order_components', COMPONENT_ID,
                  {'over_issue_task_id': 8801})
        _stl_issue(svc, 20)

        assert svc.resolve_over_issue(OPERATION_ID)['lines'] == []
    finally:
        conn.close()


def test_create_over_issue_deduction_writes_negative_invoice_line():
    conn, ds = _stl_build(component_issue_unit_cost='2')
    try:
        _seed_discount_type(ds)
        svc = SubcontractService(ds)
        _stl_issue(svc, 20)
        _stl_receive(svc, 4)
        svc.return_materials(OPERATION_ID,
                             [{'component_id': COMPONENT_ID, 'qty': 4}])
        invoice_id = seed_invoice_line(ds, None)

        created = svc.create_over_issue_deduction_lines(invoice_id, OPERATION_ID)

        assert created['total_amount'] == pytest.approx(-16)
        assert len(created['line_ids']) == 1
        row = ds.find_by_id('vendor_invoice_lines', created['line_ids'][0])
        assert row['qty'] == pytest.approx(-8)
        assert row['net_amount'] == pytest.approx(-16)
        assert row['unit_price'] == pytest.approx(2)
        assert row['match_status'] == 'matched'
        header = ds.find_by_id('vendor_invoices', invoice_id)
        assert header['net_amount'] == pytest.approx(-16)
    finally:
        conn.close()


def test_create_over_issue_deduction_requires_draft_invoice():
    conn, ds = _stl_build(component_issue_unit_cost='2')
    try:
        svc = SubcontractService(ds)
        invoice_id = seed_invoice_line(ds, None, status='submitted')
        with pytest.raises(SubcontractError) as exc:
            svc.create_over_issue_deduction_lines(invoice_id, OPERATION_ID)
        assert exc.value.rule == 'OS_INVOICE_NOT_DRAFT'
    finally:
        conn.close()


def _setup_invoice(ds, qty, unit_price, receive_qty=None, **receive_extra):
    svc = SubcontractService(ds)
    _stl_issue(svc, 20)
    receipt = _stl_receive(svc, qty if receive_qty is None else receive_qty,
                           **receive_extra)
    delivery_line_id = _delivery_line_id(receipt)
    invoice_id = seed_invoice_line(ds, delivery_line_id)
    line_id = _invoice_line_id(ds, invoice_id)
    ds.update('vendor_invoice_lines', line_id,
              {'qty': qty, 'unit_price': unit_price, 'uom_id': UOM_ID})
    return invoice_id, line_id


def test_subcontract_invoice_matches_within_settle_qty():
    conn, ds = _stl_build(subcontract_fee='5')
    try:
        seed_pricing(ds)
        invoice_id, line_id = _setup_invoice(ds, 4, 5)

        result = VendorInvoiceMatchService(ds).match(invoice_id)

        assert result['match_status'] == 'matched'
        line = result['lines'][0]
        assert line['qty'] == pytest.approx(4)
        assert line['open_qty'] == pytest.approx(4)
        assert line['order_line_id'] == PO_LINE_ID
        assert ds.find_by_id('vendor_invoice_lines', line_id)['match_status'] \
            == 'matched'
    finally:
        conn.close()


def test_subcontract_invoice_rejects_qty_over_settlement():
    conn, ds = _stl_build(subcontract_fee='5')
    try:
        seed_pricing(ds)
        invoice_id, _ = _setup_invoice(ds, 5, 5, receive_qty=4)

        with pytest.raises(VendorInvoiceError) as exc:
            VendorInvoiceMatchService(ds).match(invoice_id)
        assert exc.value.rule == 'OS_SETTLE_QTY_EXCEEDED'
    finally:
        conn.close()


def test_subcontract_defect_tier_price_must_equal_tier_price():
    conn, ds = _stl_build(subcontract_fee='5')
    try:
        seed_pricing(ds)
        invoice_id, line_id = _setup_invoice(
            ds, 4, 5, defect_type='process_defect', qty_rejected=4)

        with pytest.raises(VendorInvoiceError) as exc:
            VendorInvoiceMatchService(ds).match(invoice_id)
        assert exc.value.rule == 'OS_PRICE_MISMATCH'

        # 改为档位价（good 费率兜底 8.5）后应匹配成功
        ds.update('vendor_invoice_lines', line_id, {'unit_price': 8.5})
        result = VendorInvoiceMatchService(ds).match(invoice_id)
        assert result['match_status'] == 'matched'
    finally:
        conn.close()


# ── 供应商停用影响清单（GAP-15：只读告警，不阻断、不改数据） ───────────────

def _deactivation_service(ds):
    return SubcontractService(ds)


def test_impact_lists_open_lines_and_custody():
    conn, ds = build()
    try:
        svc = _deactivation_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])

        impact = svc.supplier_deactivation_impact(SUPPLIER_ID)

        assert impact['has_impact'] is True
        assert [line['line_id'] for line in impact['open_po_lines']] == [
            PO_LINE_ID]
        assert impact['open_po_lines'][0]['qty'] == pytest.approx(10)
        assert impact['open_po_lines'][0]['status'] == 'open'
        assert impact['custody_balances'] == [{
            'item_id': COMPONENT_ITEM_ID, 'item_code': 'C001',
            'item_name': '组件A', 'qty': pytest.approx(20)}]
        assert len(impact['warnings']) == 2
    finally:
        conn.close()


def test_impact_is_read_only():
    conn, ds = build()
    try:
        svc = _deactivation_service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        before_line = ds.find_by_id('purchase_order_lines', PO_LINE_ID)
        before_balances = ds.query('SELECT * FROM inventory_balances ORDER BY id')

        svc.supplier_deactivation_impact(SUPPLIER_ID)

        assert ds.find_by_id('purchase_order_lines', PO_LINE_ID) == before_line
        assert ds.query('SELECT * FROM inventory_balances ORDER BY id') == \
            before_balances
        assert ds.find_by_id('parties', SUPPLIER_ID)['status'] == 'active'
    finally:
        conn.close()


def test_no_impact_when_lines_closed_and_no_custody():
    conn, ds = build()
    try:
        svc = _deactivation_service(ds)
        ds.update('purchase_order_lines', PO_LINE_ID, {'status': 'cancelled'})

        impact = svc.supplier_deactivation_impact(SUPPLIER_ID)

        assert impact['has_impact'] is False
        assert impact['open_po_lines'] == []
        assert impact['custody_balances'] == []
        assert impact['warnings'] == []
    finally:
        conn.close()


def test_unknown_party_returns_empty_impact():
    conn, ds = build()
    try:
        impact = _deactivation_service(ds).supplier_deactivation_impact(None)

        assert impact == {'party_id': 0, 'open_po_lines': [],
                          'custody_balances': [], 'warnings': [],
                          'has_impact': False}
    finally:
        conn.close()


# ── 委外加工费取价（spec §15.7） ───────────────────────────────────────────

def test_hit_supplier_specific_rate():
    conn, ds, ids = build_pricing()
    try:
        result = SubcontractPricingService(ds).resolve(
            SUPPLIER_ID, SERVICE_ITEM_ID, 'good', on_date='2026-11-28')
        assert result['matched'] is True
        assert result['unit_price'] == pytest.approx(8.5)
        assert result['rate_record_id'] == ids['good_id']
        assert result['defect_type'] == 'good'
        assert result['fallback'] is False
        assert result['currency'] == 'CNY'
    finally:
        conn.close()


def test_defect_type_falls_back_to_good():
    conn, ds, ids = build_pricing()
    try:
        result = SubcontractPricingService(ds).resolve(
            SUPPLIER_ID, SERVICE_ITEM_ID, 'process_defect',
            on_date='2026-11-28')
        assert result['matched'] is True
        assert result['defect_type'] == 'good'
        assert result['fallback'] is True
        assert result['unit_price'] == pytest.approx(8.5)
    finally:
        conn.close()


def test_rework_without_rate_is_zero():
    conn, ds, _ = build_pricing()
    try:
        result = SubcontractPricingService(ds).resolve(
            SUPPLIER_ID, SERVICE_ITEM_ID, 'good',
            on_date='2026-11-28', is_rework=True)
        assert result['matched'] is False
        assert result['unit_price'] == 0.0
    finally:
        conn.close()


def test_out_of_window_rate_not_matched():
    conn, ds, _ = build_pricing(valid_to='2020-01-01')
    try:
        result = SubcontractPricingService(ds).resolve(
            SUPPLIER_ID, SERVICE_ITEM_ID, 'good', on_date='2026-11-28')
        assert result['matched'] is False
        assert result['unit_price'] is None
    finally:
        conn.close()


def test_other_supplier_not_matched():
    conn, ds, _ = build_pricing()
    try:
        result = SubcontractPricingService(ds).resolve(
            9999, SERVICE_ITEM_ID, 'good', on_date='2026-11-28')
        assert result['matched'] is False
        assert result['unit_price'] is None
    finally:
        conn.close()


# ── GAP-03：委外进度七态（work_order_operation.subcontract_progress） ──────

_receipt_seq = [0]


def _progress(ds, status='running', qty_sent=0, outside=True):
    records = [{'id': OPERATION_ID, 'status': status, 'qty_sent': qty_sent,
                'is_outside_processing': 1 if outside else 0}]
    out = ComputationService().compute_by_semantics(
        'work_order_operation', records, data_source=ds)
    return out[0]['subcontract_progress']


def _progress_receive(conn, ds, qty, rejected=0.0, status='posted'):
    """种入一张委外收货（deliveries + delivery_lines）。"""
    _receipt_seq[0] += 1
    delivery_id = ds.insert('deliveries', {
        'delivery_no': 'SUB-RCV-%s' % _receipt_seq[0],
        'doc_type': 'subcontract_receipt', 'direction': 'inbound',
        'status': status, 'inventory_org_id': ORG_ID})
    line_id = ds.insert('delivery_lines', {
        'delivery_id': delivery_id, 'line_no': 1,
        'item_id': SERVICE_ITEM_ID, 'order_id': PO_ID,
        'order_line_id': PO_LINE_ID, 'uom_id': UOM_ID,
        'planned_qty': qty, 'arrived_qty': qty, 'rejected_qty': rejected,
        'status': status})
    return line_id


def _settle(conn, ds, receipt_line_id, status='posted',
            reversal_of_invoice_id=None):
    invoice_id = seed_invoice_line(
        ds, receipt_line_id=receipt_line_id, status=status,
        reversal_of_invoice_id=reversal_of_invoice_id)
    conn.execute(
        'UPDATE vendor_invoice_lines SET order_line_id = ? '
        'WHERE invoice_id = ?', [PO_LINE_ID, invoice_id])
    return invoice_id


@pytest.fixture
def make_env():
    opened = []

    def _make(**kwargs):
        conn, ds = build(**kwargs)
        opened.append(conn)
        return conn, ds

    yield _make
    for conn in opened:
        conn.close()


def test_pending_po_when_no_operation_po_line(make_env):
    conn, ds = make_env(seed_po_line=False)
    assert _progress(ds) == 'pending_po'


def test_po_open_after_subcontract_po_created(make_env):
    conn, ds = make_env()
    assert _progress(ds) == 'po_open'


def test_material_sent_before_any_receipt(make_env):
    conn, ds = make_env()
    assert _progress(ds, qty_sent=4) == 'material_sent'


def test_partially_received(make_env):
    conn, ds = make_env()
    _progress_receive(conn, ds, 4)
    assert _progress(ds, qty_sent=4) == 'partially_received'


def test_received_when_cumulative_reaches_po_qty(make_env):
    conn, ds = make_env()
    _progress_receive(conn, ds, 6)
    _progress_receive(conn, ds, 4)
    assert _progress(ds, qty_sent=10) == 'received'


def test_settled_by_valid_invoice(make_env):
    conn, ds = make_env()
    receipt_line_id = _progress_receive(conn, ds, 10)
    _settle(conn, ds, receipt_line_id)
    assert _progress(ds, qty_sent=10) == 'settled'


def test_cancelled_invoice_does_not_settle(make_env):
    conn, ds = make_env()
    receipt_line_id = _progress_receive(conn, ds, 10)
    _settle(conn, ds, receipt_line_id, status='cancelled')
    assert _progress(ds, qty_sent=10) == 'received'


def test_reversal_invoice_does_not_settle(make_env):
    conn, ds = make_env()
    receipt_line_id = _progress_receive(conn, ds, 10)
    _settle(conn, ds, receipt_line_id, reversal_of_invoice_id=999)
    assert _progress(ds, qty_sent=10) == 'received'


def test_completed_operation_is_closed(make_env):
    conn, ds = make_env()
    assert _progress(ds, status='completed') == 'closed'


def test_cancelled_operation_is_cancelled(make_env):
    conn, ds = make_env()
    assert _progress(ds, status='cancelled') == 'cancelled'


def test_non_outside_operation_has_no_progress(make_env):
    conn, ds = make_env(seed_po_line=False)
    assert _progress(ds, outside=False) is None