# -*- coding: utf-8 -*-
"""P2-4：内部购销匹配重算与三类清单（只读派生）。"""

import pytest

from meta.services.internal_iso_match_service import InternalIsoMatchService


class _DS:
    def __init__(self, so=None, invoice_ids=None, line_rows=None):
        self.so = so
        self.invoice_ids = invoice_ids or []
        self.line_rows = line_rows or []

    def query(self, sql, params=None):
        if 'source_purchase_order_id = ? LIMIT 1' in sql:
            return [dict(self.so)] if self.so else []
        if 'DISTINCT' in sql and 'shipment_lines' in sql:
            return [{'id': i} for i in self.invoice_ids]
        if 'DISTINCT' in sql:
            return []
        if 'FROM sales_order_lines sl' in sql:
            return [dict(r) for r in self.line_rows]
        return []


class _Match:
    def __init__(self, fail_ids=()):
        self.fail_ids = set(fail_ids)
        self.calls = []

    def match(self, invoice_id):
        self.calls.append(invoice_id)
        if invoice_id in self.fail_ids:
            raise ValueError('boom')
        return {'invoice_id': invoice_id, 'match_status': 'matched'}


def _service(ds, match=None):
    svc = InternalIsoMatchService(data_source=ds, match_service=match or _Match())
    svc._is_arrival = lambda _pair: False
    return svc


def test_recompute_calls_match_and_collects_failures():
    match = _Match(fail_ids={2})
    svc = _service(_DS(so={'id': 30, 'org_id': 2}, invoice_ids=[1, 2]), match)

    result = svc.recompute(11)

    assert match.calls == [1, 2]
    assert [r['invoice_id'] for r in result['invoices']] == [1]
    assert result['failed'][0]['invoice_id'] == 2
    assert result['sales_order_id'] == 30


def test_list_exceptions_flags_three_categories():
    svc = _service(_DS(
        so={'id': 30, 'org_id': 2},
        line_rows=[
            # 在途：发货 10 > 收货 6
            {'sales_order_line_id': 41, 'line_no': '0001', 'so_status': 'confirmed',
             'shipped_qty': 10, 'received_qty': 6,
             'invoiced_po_qty': 0, 'invoiced_shipment_qty': 0},
            # 短收：已完结且收货 < 发货
            {'sales_order_line_id': 42, 'line_no': '0002', 'so_status': 'closed',
             'shipped_qty': 8, 'received_qty': 5,
             'invoiced_po_qty': 0, 'invoiced_shipment_qty': 0},
            # 超开：开票 6 > 发货 5
            {'sales_order_line_id': 43, 'line_no': '0003', 'so_status': 'confirmed',
             'shipped_qty': 5, 'received_qty': 5,
             'invoiced_po_qty': 4, 'invoiced_shipment_qty': 2},
        ]))

    result = svc.list_exceptions(11)

    assert [r['sales_order_line_id'] for r in result['in_transit']] == [41, 42]
    assert [r['sales_order_line_id'] for r in result['short_received']] == [42]
    over = result['over_invoiced']
    assert [r['sales_order_line_id'] for r in over] == [43]
    assert over[0]['delta'] == pytest.approx(1.0)


def test_existing_rows_without_pair_are_ignored():
    svc = _service(_DS(so=None, line_rows=[]))

    result = svc.recompute(11)

    assert result['sales_order_id'] is None
    assert result['invoices'] == []
    assert svc.list_exceptions(11)['in_transit'] == []
