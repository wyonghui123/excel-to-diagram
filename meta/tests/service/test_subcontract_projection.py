# -*- coding: utf-8 -*-
"""数量投影事实流覆盖写服务测试（spec §21 / GAP-04）。

种子数据见 meta/tests/shared/subcontract_fixtures.py。
"""

import pytest

from meta.core import aggregate_projection
from meta.services.subcontract_service import SubcontractService
from meta.tests.shared.subcontract_fixtures import (
    COMPONENT_ID, OPERATION_ID, build,
)


def _service(ds):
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
        svc = _service(ds)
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
        svc = _service(ds)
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
        svc = _service(ds)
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
        svc = _service(ds)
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
        svc = _service(ds)
        svc.issue_materials(OPERATION_ID, [{'component_id': COMPONENT_ID,
                                            'qty': 20}])
        receipt = svc.receive_and_consume(
            [{'work_order_operation_id': OPERATION_ID, 'qty_received': 4}])

        assert receipt['lines'][0]['qty_good'] == pytest.approx(4)
        assert len(_tx_by_code(ds, 'CONSUME')) == 1
        assert _component(ds)['qty_consumed'] == pytest.approx(0)
    finally:
        conn.close()