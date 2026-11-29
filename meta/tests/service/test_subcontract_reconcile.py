# -*- coding: utf-8 -*-
"""工序委外对账（R-OS-12 / GAP-12）服务测试。

覆盖 `operation_custody_breakdown` 的五项分解与 `reconcile_custody`
的「台账净额 = 供应商处库存余额」对账报表；种子数据集中在
meta/tests/shared/subcontract_fixtures.py。
"""

import pytest

from meta.services.stock_segment_service import SEGMENT_SUPPLIER_CUSTODY
from meta.services.subcontract_service import SubcontractService
from meta.tests.shared.subcontract_fixtures import (
    COMPONENT_ID, COMPONENT_ITEM_ID, OPERATION_ID, PLANT_LOCATION_ID,
    SUPPLIER_ID, SUPPLIER_LOCATION_ID, build,
)


def _service(ds):
    return SubcontractService(ds)


def _custody_balance(ds):
    rows = ds.query(
        'SELECT qty_on_hand FROM inventory_balances WHERE location_id = ? '
        'AND item_id = ? AND stock_segment_type = ? AND custodian_party_id = ?',
        [SUPPLIER_LOCATION_ID, COMPONENT_ITEM_ID, SEGMENT_SUPPLIER_CUSTODY,
         SUPPLIER_ID])
    return rows[0]['qty_on_hand'] if rows else 0.0


def _issue(svc, qty=20):
    return svc.issue_materials(
        OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': qty}])


# ----------------------------------------------------------------------
# 五项分解
# ----------------------------------------------------------------------
def test_breakdown_zero_before_any_fact():
    conn, ds = build()
    try:
        breakdown = _service(ds).operation_custody_breakdown(OPERATION_ID)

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
        svc = _service(ds)
        _issue(svc, 20)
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


# ----------------------------------------------------------------------
# 台账 vs 余额对账
# ----------------------------------------------------------------------
def test_reconcile_matches_after_issue():
    conn, ds = build()
    try:
        svc = _service(ds)
        _issue(svc, 20)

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
        svc = _service(ds)
        _issue(svc, 20)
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
        svc = _service(ds)
        _issue(svc, 20)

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
        svc = _service(ds)
        _issue(svc, 20)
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