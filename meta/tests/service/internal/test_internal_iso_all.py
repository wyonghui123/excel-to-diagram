# -*- coding: utf-8 -*-
"""内部购销（PO → SO）测试合并文件。

合并自:
  - meta/tests/service/test_internal_iso_pairing.py
  - meta/tests/service/test_internal_iso_policy.py
  - meta/tests/service/test_internal_iso_match_service.py
  - meta/tests/service/test_internal_iso_return_service.py

覆盖：
  · 配对服务（P2-2 T1 / T3 / T16 / T18）：价格复制 / 快照 / 同法人拒绝 / 幂等、
    变更传播、配对解析、SalesOrder 守卫（内存替身，不连 DB）。
  · 纯策略（P2-0 A/B/C，spec-intercompany-iso-so-po-2026-11-20.md §1.4）：
    所有权转移时点与 AR 数量基准 / 直发判定 / 退货折让双腿与数量金额守卫。
  · 匹配重算与三类清单（P2-4，只读派生）。
  · pair 退货 / 折让双腿编排（P2-0 尾项）。
本文件含裸 SQL 构造测试数据，raw-SQL 守卫豁免: ALLOW_RAW_SQL
"""

import contextlib
import json

import pytest

pytestmark = pytest.mark.unit

from meta.services.internal_iso_actions import create_internal_so_handler
from meta.services.internal_iso_match_service import InternalIsoMatchService
from meta.services.internal_iso_pairing_service import (
    InternalIsoPairingError,
    InternalIsoPairingService,
    build_so_line,
)
from meta.services.internal_iso_return_service import InternalIsoReturnService
from meta.services.internal_trade_policy import (
    DEFAULT_TITLE_TRANSFER_POINT,
    InternalTradePolicyError,
    ReversalAmountError,
    ReturnQuantityError,
    ar_quantity_basis,
    is_drop_ship,
    plan_return,
    resolve_title_transfer_point,
)
from meta.services.sales_order_guard_service import (
    SO_INTERNAL_PAIR_LOCKED,
    SO_INTERNAL_PRICE_READONLY,
    SalesOrderGuardError,
    SalesOrderGuardService,
)

from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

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
    trace = _tds.loads_json(line['price_trace'])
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
        if sql.lstrip().upper().startswith('PRAGMA'):
            return None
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


# ================================================================
# 来源 2: test_internal_iso_policy.py（跨法人内部购销纯策略）
# ================================================================

# ---------- A. 所有权转移时点 ----------

def test_default_title_transfer_point_is_departure():
    assert resolve_title_transfer_point() == DEFAULT_TITLE_TRANSFER_POINT
    assert DEFAULT_TITLE_TRANSFER_POINT == 'departure'
    assert resolve_title_transfer_point({'title_transfer_point': ''}) == 'departure'
    assert resolve_title_transfer_point({'other': 'x'}) == 'departure'


def test_document_type_attribute_overrides():
    assert resolve_title_transfer_point(
        {'title_transfer_point': 'arrival'}) == 'arrival'


def test_invalid_title_transfer_point_raises():
    with pytest.raises(InternalTradePolicyError):
        resolve_title_transfer_point({'title_transfer_point': 'shipping'})


@pytest.mark.parametrize('point,expected', [
    ('pickup', 'shipped'),
    ('departure', 'shipped'),
    ('arrival', 'received'),
    ('acceptance', 'received'),
])
def test_ar_quantity_basis_mapping(point, expected):
    assert ar_quantity_basis(point) == expected


def test_ar_quantity_basis_defaults_to_shipped():
    assert ar_quantity_basis() == 'shipped'
    assert ar_quantity_basis(None) == 'shipped'


def test_ar_quantity_basis_rejects_invalid_point():
    with pytest.raises(InternalTradePolicyError):
        ar_quantity_basis('in_transit')


# ---------- B. 直发判定 ----------

def test_drop_ship_when_consignee_is_not_pair_buyer():
    assert is_drop_ship(to_party_id=501, buyer_party_id=101) is True


def test_not_drop_ship_when_consignee_is_pair_buyer():
    assert is_drop_ship(to_party_id=101, buyer_party_id=101) is False


def test_not_drop_ship_when_consignee_missing():
    assert is_drop_ship(to_party_id=None, buyer_party_id=101) is False


def test_drop_ship_requires_pair_buyer():
    with pytest.raises(InternalTradePolicyError):
        is_drop_ship(to_party_id=501, buyer_party_id=None)


# ---------- C. 退货 / 折让联动 ----------

def test_goods_return_is_buyer_initiated_and_red_on_both_legs():
    plan = plan_return('goods_return', counterpart_doc_id=9001,
                       requested_qty=5, received_qty=10, returned_qty=0)
    assert plan.initiator == 'buyer'
    assert plan.legs == (('ar', 'credit_memo'), ('ap', 'credit_memo'))
    assert plan.status == 'paired'
    assert plan.reason is None


def test_price_adjustment_is_seller_initiated_with_ap_debit():
    plan = plan_return('price_adjustment', counterpart_doc_id=9002,
                       requested_amount='100.00', invoiced_amount='500.00',
                       reversed_amount='0')
    assert plan.initiator == 'seller'
    assert plan.legs == (('ar', 'credit_memo'), ('ap', 'debit_memo'))
    assert plan.status == 'paired'


def test_missing_counterpart_marks_exception_without_raising():
    plan = plan_return('goods_return', counterpart_doc_id=None,
                       requested_qty=1, received_qty=10, returned_qty=0)
    assert plan.status == 'exception'
    assert plan.reason == 'counterpart_not_found'
    assert plan.legs == (('ar', 'credit_memo'), ('ap', 'credit_memo'))


def test_invalid_return_kind_raises():
    with pytest.raises(InternalTradePolicyError):
        plan_return('refund')


def test_return_quantity_guard_allows_exact_remaining():
    plan = plan_return('goods_return', counterpart_doc_id=1,
                       requested_qty='7.5', received_qty='10',
                       returned_qty='2.5')
    assert plan.status == 'paired'


def test_return_quantity_guard_rejects_excess():
    with pytest.raises(ReturnQuantityError):
        plan_return('goods_return', counterpart_doc_id=1,
                    requested_qty='8', received_qty='10', returned_qty='2.5')


def test_return_quantity_guard_rejects_non_positive():
    with pytest.raises(ReturnQuantityError):
        plan_return('goods_return', counterpart_doc_id=1,
                    requested_qty=0, received_qty=10, returned_qty=0)


def test_return_quantity_guard_rejects_inconsistent_base():
    with pytest.raises(ReturnQuantityError):
        plan_return('goods_return', counterpart_doc_id=1,
                    requested_qty=1, received_qty=2, returned_qty=3)


def test_reversal_amount_guard_allows_exact_remaining():
    plan = plan_return('price_adjustment', counterpart_doc_id=1,
                       requested_amount='75.00', invoiced_amount='100.00',
                       reversed_amount='25.00')
    assert plan.status == 'paired'


def test_reversal_amount_guard_rejects_excess():
    with pytest.raises(ReversalAmountError):
        plan_return('price_adjustment', counterpart_doc_id=1,
                    requested_amount='75.01', invoiced_amount='100.00',
                    reversed_amount='25.00')


def test_reversal_amount_guard_rejects_non_positive():
    with pytest.raises(ReversalAmountError):
        plan_return('price_adjustment', counterpart_doc_id=1,
                    requested_amount='-1', invoiced_amount='100.00',
                    reversed_amount='0')


# ================================================================
# 来源 3: test_internal_iso_match_service.py（匹配重算与三类清单）
# 重命名: _service → _match_service
# ================================================================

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


def _match_service(ds, match=None):
    svc = InternalIsoMatchService(data_source=ds, match_service=match or _Match())
    svc._is_arrival = lambda _pair: False
    return svc


def test_recompute_calls_match_and_collects_failures():
    match = _Match(fail_ids={2})
    svc = _match_service(_DS(so={'id': 30, 'org_id': 2}, invoice_ids=[1, 2]), match)

    result = svc.recompute(11)

    assert match.calls == [1, 2]
    assert [r['invoice_id'] for r in result['invoices']] == [1]
    assert result['failed'][0]['invoice_id'] == 2
    assert result['sales_order_id'] == 30


def test_list_exceptions_flags_three_categories():
    svc = _match_service(_DS(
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
    svc = _match_service(_DS(so=None, line_rows=[]))

    result = svc.recompute(11)

    assert result['sales_order_id'] is None
    assert result['invoices'] == []
    assert svc.list_exceptions(11)['in_transit'] == []


# ================================================================
# 来源 4: test_internal_iso_return_service.py（pair 退货 / 折让双腿编排）
# 重命名: _service → _return_service
# ================================================================

class _Invoice:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def reverse(self, invoice_id, reason, invoice_date=None, **kwargs):
        if self.fail:
            raise RuntimeError('reverse failed')
        self.calls.append((invoice_id, reason))
        return {'invoice_id': invoice_id, 'status': 'reversed'}


def _return_service(ar=None, ap=None):
    return InternalIsoReturnService(
        data_source=object(),
        customer_invoice_service=ar or _Invoice(),
        vendor_invoice_service=ap or _Invoice())


def test_goods_return_reverses_both_legs():
    ar, ap = _Invoice(), _Invoice()
    result = _return_service(ar, ap).reverse_pair(
        kind='goods_return', ar_invoice_id=801, ap_invoice_id=901,
        reason='客户退货', requested_qty=2, received_qty=10, returned_qty=3)

    assert result['status'] == 'completed'
    assert ar.calls == [(801, '客户退货')]
    assert ap.calls == [(901, '客户退货')]


def test_missing_counterpart_goes_exception():
    result = _return_service().reverse_pair(kind='goods_return', ap_invoice_id=901)

    assert result['status'] == 'exception'
    assert result['reason'] == 'counterpart_not_found'


def test_leg_failure_goes_exception_without_compensation():
    ar, ap = _Invoice(), _Invoice(fail=True)
    result = _return_service(ar, ap).reverse_pair(
        kind='price_adjustment', ar_invoice_id=801, ap_invoice_id=901,
        reason='价格折让', requested_amount=50, invoiced_amount=100,
        reversed_amount=10)

    assert result['status'] == 'exception'
    assert result['reason'] == 'ap_leg_failed'
    assert result['legs']['ar']['status'] == 'reversed'


def test_quantity_guard_still_applies():
    with pytest.raises(ReturnQuantityError):
        _return_service().reverse_pair(
            kind='goods_return', ar_invoice_id=801, ap_invoice_id=901,
            reason='超退', requested_qty=9, received_qty=10, returned_qty=5)
