# -*- coding: utf-8 -*-
"""内部 PO → 内部 SO 配对服务测试（P2-2 T1 / T3 / T16 / T18）。

用内存替身覆盖「价格复制 / 快照 / 同法人拒绝 / 幂等」；
真实 BO 框架与 DB 的集成测试留待 T-2-2 完成后补。
"""

import contextlib
import json

import pytest

pytestmark = pytest.mark.unit

from meta.services.internal_iso_actions import create_internal_so_handler
from meta.services.internal_iso_pairing_service import (
    InternalIsoPairingError,
    InternalIsoPairingService,
    build_so_line,
)
from meta.services.sales_order_guard_service import (
    SO_INTERNAL_PAIR_LOCKED,
    SO_INTERNAL_PRICE_READONLY,
    SalesOrderGuardError,
    SalesOrderGuardService,
)

PO = {
    'id': 11,
    'order_no': 'IPO-0001',
    'status': 'confirmed',
    'document_type_id': 71,
    'org_id': 1,
    'supplier_party_id': 500,
    'currency_id': 3,
    'order_date': '2026-11-20',
    'payment_term_id': 9,
    'description': '内部采购',
}

PO_LINES = [
    {'id': 101, 'order_id': 11, 'line_no': '0001', 'line_type_id': 81,
     'line_type_code': 'PO_GOODS', 'item_id': 900, 'description': '货物',
     'qty': 10, 'uom_id': 4, 'unit_price': 12.5, 'tax_code_id': 6,
     'requested_date': '2026-11-25'},
    {'id': 102, 'order_id': 11, 'line_no': '0002', 'line_type_id': 82,
     'line_type_code': 'PO_SERVICE', 'item_id': 901, 'description': '服务',
     'qty': 2, 'uom_id': 5, 'unit_price': 300, 'tax_code_id': 6,
     'requested_date': '2026-11-26'},
]


class _Result:
    def __init__(self, success=True, data=None, message=''):
        self.success = success
        self.data = data or {}
        self.message = message


class _FakeFramework:
    def __init__(self, fail_header=False):
        self.calls = []
        self._next_id = 1000
        self._fail_header = fail_header

    def transaction(self):
        return contextlib.nullcontext()

    def execute(self, object_type, action, data):
        self.calls.append((object_type, action, dict(data)))
        if object_type == 'sales_order' and self._fail_header:
            return _Result(success=False, message='duplicate')
        self._next_id += 1
        return _Result(data={'id': self._next_id})


class _FakeNumberService:
    def allocate_for(self, object_type, fields):
        return 'SO-INT-0001'


def _service(le_map=None, existing=None, framework=None, lines=None):
    svc = InternalIsoPairingService(
        data_source=object(),
        framework=framework or _FakeFramework(),
        number_service=_FakeNumberService())
    svc._load_po = lambda _id: dict(PO)
    svc._assert_internal_po_type = lambda po: None
    svc._enrich_parties = lambda po: {**po, 'buyer_party_id': 900}
    svc._seller_org_id = lambda party_id: 2
    svc._legal_entity = lambda org_id: (le_map or {1: 10, 2: 20}).get(org_id)
    svc._load_po_lines = lambda _id: [
        dict(r) for r in (PO_LINES if lines is None else lines)]
    svc._resolve_type_id = lambda *args: 77
    svc._resolve_customer_account = lambda *args: 501
    svc._resolve_line_type_ids = lambda _lines: {'STD': 114, 'SVC': 115}
    svc._find_existing_sales_order = lambda _id: existing
    return svc


def test_build_so_line_copies_price_and_trace():
    line = build_so_line(
        PO_LINES[0], sales_order_id=1000, sequence=1,
        line_type_id=114, snapshot_at='2026-11-20T10:00:00')

    assert line['unit_price'] == 12.5
    assert line['qty'] == 10
    assert line['uom_id'] == 4
    assert line['tax_code_id'] == 6
    assert line['price_source'] == 'internal_po'
    assert line['source_purchase_order_line_id'] == 101
    assert line['line_no'] == '0001'
    assert line['net_amount'] == 125.0
    trace = json.loads(line['price_trace'])
    assert trace['po_id'] == 11
    assert trace['po_line_id'] == 101
    assert trace['po_unit_price'] == 12.5
    assert trace['snapshot_at'] == '2026-11-20T10:00:00'


def test_create_pairs_header_and_lines():
    framework = _FakeFramework()
    result = _service(framework=framework).create_internal_so(11)

    assert result['created'] is True
    assert result['order_no'] == 'SO-INT-0001'
    assert len(result['lines']) == 2

    object_type, action, header = framework.calls[0]
    assert (object_type, action) == ('sales_order', 'crud_create')
    assert header['source_purchase_order_id'] == 11
    assert header['org_id'] == 2
    assert header['customer_account_id'] == 501
    assert header['currency_id'] == 3
    assert header['document_type_id'] == 77

    goods = framework.calls[1][2]
    service = framework.calls[2][2]
    assert goods['line_type_id'] == 114
    assert service['line_type_id'] == 115
    assert goods['price_source'] == 'internal_po'
    assert service['unit_price'] == 300


def test_same_legal_entity_is_rejected():
    with pytest.raises(InternalIsoPairingError) as exc:
        _service(le_map={1: 10, 2: 10}).create_internal_so(11)
    assert exc.value.code == 'PAIR_SAME_LEGAL_ENTITY'


def test_po_must_be_confirmed():
    svc = _service()
    svc._load_po = lambda _id: {**PO, 'status': 'draft'}
    with pytest.raises(InternalIsoPairingError) as exc:
        svc.create_internal_so(11)
    assert exc.value.code == 'PO_NOT_CONFIRMED'


def test_missing_lines_is_rejected():
    with pytest.raises(InternalIsoPairingError) as exc:
        _service(lines=[]).create_internal_so(11)
    assert exc.value.code == 'PO_LINES_EMPTY'


def test_existing_pair_returns_without_writing():
    framework = _FakeFramework()
    result = _service(existing={'id': 7, 'order_no': 'SO-EXIST'},
                      framework=framework).create_internal_so(11)
    assert result['created'] is False
    assert result['sales_order_id'] == 7
    assert result['order_no'] == 'SO-EXIST'
    assert framework.calls == []


def test_concurrent_create_returns_existing():
    framework = _FakeFramework(fail_header=True)
    svc = _service(framework=framework)
    existing = {'id': 8, 'order_no': 'SO-RACE'}
    calls = {'n': 0}

    def _find(_id):
        calls['n'] += 1
        return None if calls['n'] == 1 else existing

    svc._find_existing_sales_order = _find

    result = svc.create_internal_so(11)
    assert result['created'] is False
    assert result['sales_order_id'] == 8


def test_handler_requires_purchase_order_id():
    response = create_internal_so_handler({})
    assert response['success'] is False
    assert response['code'] == 'INVALID_ARGUMENT'


def test_internal_line_price_is_readonly():
    guard = SalesOrderGuardService(None)
    with pytest.raises(SalesOrderGuardError) as exc:
        guard.validate_internal_price_readonly(
            {'unit_price': 13.0},
            {'unit_price': 12.5, 'price_source': 'internal_po'})
    assert exc.value.rule == SO_INTERNAL_PRICE_READONLY


def test_internal_line_same_price_passes():
    guard = SalesOrderGuardService(None)
    assert guard.validate_internal_price_readonly(
        {'unit_price': 12.5},
        {'unit_price': 12.5, 'price_source': 'internal_po'}) is None


def test_internal_price_source_cannot_change():
    guard = SalesOrderGuardService(None)
    with pytest.raises(SalesOrderGuardError) as exc:
        guard.validate_internal_price_readonly(
            {'price_source': 'manual'},
            {'unit_price': 12.5, 'price_source': 'internal_po'})
    assert exc.value.rule == SO_INTERNAL_PRICE_READONLY


def test_external_line_price_can_change():
    guard = SalesOrderGuardService(None)
    assert guard.validate_internal_price_readonly(
        {'unit_price': 99.0},
        {'unit_price': 12.5, 'price_source': 'manual'}) is None


# ---------------------------------------------------------------- 变更传播

class _PairDS:
    def __init__(self, so, po_lines=None, so_lines=None, delivered=0,
                 so_header=None, shipments=None, schedules=None):
        self.so = so
        self.po_lines = po_lines or []
        self.so_lines = so_lines or []
        self.delivered = delivered
        self.so_header = so_header if so_header is not None else so
        self.shipments = shipments or []
        self.schedules = schedules or []
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, list(params or [])))

    def query(self, sql, params=None):
        if 'shipment_lines' in sql:
            return [dict(r) for r in self.shipments]
        if 'purchase_order_schedules' in sql:
            return [dict(r) for r in self.schedules]
        if 'source_purchase_order_id' in sql and 'sales_orders' not in sql:
            return [dict(self.so)]
        if 'sales_order_lines' in sql:
            return [dict(r) for r in self.so_lines]
        if 'sales_orders' in sql:
            return [dict(self.so_header)] if self.so_header else []
        if 'purchase_order_lines' in sql:
            return [dict(r) for r in self.po_lines]
        if 'deliveries' in sql:
            return [{'n': self.delivered}]
        return []


def _prop_service(ds, framework=None):
    return InternalIsoPairingService(
        data_source=ds, framework=framework or _FakeFramework(),
        number_service=_FakeNumberService())


def test_propagate_cancel_updates_so():
    so = {'id': 30, 'order_no': 'SO-X', 'status': 'confirmed',
          'source_purchase_order_id': 11}
    ds = _PairDS(so)
    result = _prop_service(ds).propagate_po_change(11, 'cancel')

    assert result['changed'] is True
    assert result['status'] == 'cancelled'
    sql, params = ds.calls[0]
    assert 'UPDATE sales_orders' in sql
    assert params[0] == 'cancelled'
    assert params[2] == 30


def test_propagate_cancel_blocked_when_fulfilled():
    so = {'id': 30, 'status': 'confirmed', 'source_purchase_order_id': 11}
    with pytest.raises(InternalIsoPairingError) as exc:
        _prop_service(_PairDS(so, delivered=1)).propagate_po_change(11, 'cancel')
    assert exc.value.code == 'PAIR_ALREADY_FULFILLED'


def test_propagate_reduce_syncs_qty():
    so = {'id': 30, 'status': 'confirmed', 'source_purchase_order_id': 11}
    ds = _PairDS(
        so,
        po_lines=[{'id': 101, 'qty': 8, 'line_type_id': 81}],
        so_lines=[{'id': 41, 'source_purchase_order_line_id': 101, 'qty': 10}])
    framework = _FakeFramework()
    result = _prop_service(ds, framework).propagate_po_change(11, 'reduce')

    assert result['changed'] is True
    assert result['lines'] == [{'sales_order_line_id': 41, 'qty': 8}]
    sql, params = ds.calls[0]
    assert 'UPDATE sales_order_lines' in sql
    assert params[0] == 8
    assert params[2] == 41


def test_propagate_reopen_is_noop():
    so = {'id': 30, 'status': 'closed', 'source_purchase_order_id': 11}
    framework = _FakeFramework()
    result = _prop_service(_PairDS(so), framework).propagate_po_change(11, 'reopen')
    assert result['changed'] is False
    assert framework.calls == []


class _GuardStub(SalesOrderGuardService):
    def __init__(self, order=None):
        super().__init__(None)
        self._order = order

    def _load_order(self, order_id):
        return self._order


def test_internal_pair_blocks_line_create():
    guard = _GuardStub(order={'id': 30, 'source_purchase_order_id': 11})
    with pytest.raises(SalesOrderGuardError) as exc:
        guard.validate_pair_lock({'order_id': 30}, is_create=True)
    assert exc.value.rule == SO_INTERNAL_PAIR_LOCKED


def test_internal_pair_blocks_unilateral_cancel():
    guard = _GuardStub()
    with pytest.raises(SalesOrderGuardError) as exc:
        guard.validate_pair_lock(
            {'status': 'cancelled'},
            {'status': 'confirmed', 'source_purchase_order_id': 11})
    assert exc.value.rule == SO_INTERNAL_PAIR_LOCKED


def test_external_order_can_cancel():
    guard = _GuardStub()
    assert guard.validate_pair_lock(
        {'status': 'cancelled'},
        {'status': 'confirmed', 'source_purchase_order_id': None}) is None


def test_internal_line_qty_cannot_change():
    guard = _GuardStub()
    with pytest.raises(SalesOrderGuardError) as exc:
        guard.validate_pair_lock(
            {'qty': 12},
            {'qty': 10, 'price_source': 'internal_po'})
    assert exc.value.rule == SO_INTERNAL_PAIR_LOCKED


def test_internal_line_qty_unchanged_passes():
    guard = _GuardStub()
    assert guard.validate_pair_lock(
        {'qty': 10},
        {'qty': 10, 'price_source': 'internal_po'}) is None


# ---------------------------------------------------------------- 配对解析

def test_parse_pair_from_shipment_line():
    so_line = {'id': 41, 'order_id': 30, 'source_purchase_order_id': 11,
               'source_purchase_order_line_id': 101}
    ds = _PairDS(
        {'id': 30, 'source_purchase_order_id': 11},
        so_lines=[so_line],
        shipments=[{'id': 700, 'delivery_id': 88, 'order_line_id': 41}])

    pair = _prop_service(ds).parse_pair({'shipment_line_id': 700}, side='ap')

    assert pair == {
        'sales_order_id': 30,
        'sales_order_line_id': 41,
        'purchase_order_id': 11,
        'purchase_order_line_id': 101,
        'shipment_line_id': 700,
        'delivery_id': 88,
    }


def test_parse_pair_from_po_schedule():
    ds = _PairDS(
        {'id': 30, 'source_purchase_order_id': 11},
        po_lines=[{'id': 101, 'order_id': 11}],
        so_lines=[{'id': 41, 'order_id': 30,
                   'source_purchase_order_line_id': 101}],
        schedules=[{'id': 55, 'line_id': 101}])

    pair = _prop_service(ds).parse_pair({'schedule_id': 55}, side='ap')

    assert pair['purchase_order_id'] == 11
    assert pair['sales_order_line_id'] == 41
    assert pair['shipment_line_id'] is None


def test_parse_pair_ar_order_line():
    ds = _PairDS(
        {'id': 30, 'source_purchase_order_id': 11},
        so_lines=[{'id': 41, 'order_id': 30,
                   'source_purchase_order_line_id': 101}])

    pair = _prop_service(ds).parse_pair({'order_line_id': 41}, side='ar')

    assert pair['sales_order_id'] == 30
    assert pair['purchase_order_id'] == 11


def test_parse_pair_returns_none_without_source_po():
    ds = _PairDS(
        {'id': 30, 'source_purchase_order_id': None},
        so_lines=[{'id': 41, 'order_id': 30,
                   'source_purchase_order_line_id': None}])

    assert _prop_service(ds).parse_pair({'order_line_id': 41}, side='ar') is None
