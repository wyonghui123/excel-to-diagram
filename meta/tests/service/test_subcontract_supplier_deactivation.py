# -*- coding: utf-8 -*-
"""供应商停用影响清单测试（GAP-15：只读告警，不阻断、不改数据）。"""

import pytest

from meta.services.subcontract_service import SubcontractService
from meta.tests.shared.subcontract_fixtures import (
    COMPONENT_ID, COMPONENT_ITEM_ID, OPERATION_ID, PO_LINE_ID, SUPPLIER_ID,
    build,
)


def _service(ds):
    return SubcontractService(ds)


def test_impact_lists_open_lines_and_custody():
    conn, ds = build()
    try:
        svc = _service(ds)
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
        svc = _service(ds)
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
        svc = _service(ds)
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
        impact = _service(ds).supplier_deactivation_impact(None)

        assert impact == {'party_id': 0, 'open_po_lines': [],
                          'custody_balances': [], 'warnings': [],
                          'has_impact': False}
    finally:
        conn.close()