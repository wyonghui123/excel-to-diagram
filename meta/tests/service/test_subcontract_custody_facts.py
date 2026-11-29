# -*- coding: utf-8 -*-
"""供应商保管段事实聚合（spec §26.3 R1/R5）。

覆盖:
  · `_custody_facts` 五分量与净额口径：发料 − 耗用 − 退料 − 报废 − 调整
  · 工单级 = Σ 工序级（R-OS-24 / R-OS-27），且工单净额计入盘点调整
  · group_by 台账侧与 `inventory_balances` 投影一致
种子数据集中在 meta/tests/shared/subcontract_fixtures.py；本文件只用 SELECT。
"""

import pytest

from meta.services.stock_segment_service import SEGMENT_SUPPLIER_CUSTODY
from meta.services.subcontract_service import SubcontractService
from meta.tests.shared.subcontract_fixtures import (
    COMPONENT_ID, COMPONENT_ITEM_ID, OPERATION_ID, PLANT_LOCATION_ID,
    SUPPLIER_ID, SUPPLIER_LOCATION_ID, WORK_ORDER_ID, build,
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


def test_custody_facts_empty_is_all_zero():
    conn, ds = build()
    try:
        facts = _service(ds)._custody_facts(operation_id=OPERATION_ID)
        assert facts == {'issued_qty': 0.0, 'consumed_qty': 0.0,
                         'returned_qty': 0.0, 'scrapped_qty': 0.0,
                         'adjusted_qty': 0.0, 'net_qty': 0.0}
    finally:
        conn.close()


def test_custody_facts_issue_only():
    conn, ds = build()
    try:
        svc = _service(ds)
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
        svc = _service(ds)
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
        svc = _service(ds)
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
        svc = _service(ds)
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
        svc = _service(ds)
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