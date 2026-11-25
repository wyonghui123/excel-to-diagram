"""采购退货逆向契约（purchase_return）—— 前置项，不涉写路径。

依据: docs/specs/spec-purchase-return-2026-11-19.md §3 / §8 / §10.1
覆盖：契约 lint、种子字段、enabled=false 不装配、与销售退货镜像、
      limit.basis 的口径（posted 不算草稿）。
"""

import os

# 与 test_sales_return_receipt.py 一致：收货测试用内存 sqlite 直插样例行
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

import meta.services.reverse_policy_service as rps
from meta.services.reverse_consumption import (
    consumed_qty_for_source_line, statuses_for_basis)
from meta.tests import receipt_test_doubles as rt

PURCHASE_RETURN = 'purchase_return'
DELIVERY_LINE = 'delivery_line'


def _contract(contract_id):
    for item in rps.load_reverse_policies():
        if item.get('id') == contract_id:
            return item
    return None


# ---------------------------------------------------------------- 契约字段

def test_purchase_return_contract_lint_passes():
    assert rps.lint_reverse_policies() == []


def test_purchase_return_seed_fields():
    contract = _contract(PURCHASE_RETURN)
    assert contract is not None, '缺少 purchase_return 契约种子'

    # §0 实现契约摘要 / §3.1 字段
    assert contract['mode'] == 'return'
    assert contract['role'] == 'vendor_return'
    assert (contract['bo'], contract['line_bo']) == ('delivery', DELIVERY_LINE)
    assert contract['doc_type'] == PURCHASE_RETURN
    assert contract['direction'] == 'outbound'
    assert contract['txn_type'] == 'RETURN_TO_VENDOR'
    assert contract['reference'] == {
        'required': True, 'header_field': 'source_doc_id',
        'line_field': 'source_line_id'}
    assert contract['limit'] == {
        'source': 'delivery_line.net_arrived_qty',
        'basis': 'posted',
        'group_by': ['source_line_id', 'item_id']}
    assert contract['posting'] == 'independent'
    assert contract['numbering'] == 'own'
    assert contract['idempotency'] == 'repeatable'
    assert contract['edge'] == {
        'kind': 'normal', 'rule': 'delivery_line_to_return_out_txn'}
    assert contract['single_source'] is True
    assert contract['consistency'] == ['item_id', 'uom_id']
    assert contract['projections'] == {
        'run': ['recompute_schedule_returned', 'recompute_purchase_fulfillment']}
    assert contract['party'] == {'field': 'to_party_id'}
    assert contract['reason'] == {
        'scope': 'header', 'field': 'reason_code',
        'required_when': 'doc_type=purchase_return'}


def test_purchase_return_enabled_in_step2():
    contract = _contract(PURCHASE_RETURN)
    assert contract['enabled'] is True
    # Step 2：启用后 resolve 正常装配（R-RV-15 关闭分支由写路径用例覆盖）
    assert rps.resolve_reverse_contract(
        DELIVERY_LINE, PURCHASE_RETURN) is contract
    assert rps.get_contract_by_role('vendor_return') is contract


def test_purchase_return_resolves_when_enabled(monkeypatch):
    enabled = [dict(item, enabled=True) if item.get('id') == PURCHASE_RETURN
               else item for item in rps.load_reverse_policies()]
    monkeypatch.setattr(rps, 'load_reverse_policies', lambda path=None: enabled)

    contract = rps.resolve_reverse_contract(DELIVERY_LINE, PURCHASE_RETURN)
    assert contract is not None and contract['id'] == PURCHASE_RETURN
    # doc_type 优先于 source_doc_type：蓝字采购到货不会被退货契约吃掉
    assert rps.resolve_reverse_contract(DELIVERY_LINE, 'purchase_order') is None
    assert rps.resolve_reverse_contract(DELIVERY_LINE, 'purchase_delivery') is None
    assert rps.resolve_reverse_contract('sales_order_line', PURCHASE_RETURN) is None


# ------------------------------------------------- 销售退货交货（spec 2026-11-19）

def test_return_delivery_contract_enabled_and_resolves():
    contract = _contract('return_delivery')
    assert contract is not None, '缺少 return_delivery 契约种子'

    assert contract['mode'] == 'return'
    assert contract['role'] == 'return_delivery'
    assert (contract['bo'], contract['line_bo']) == ('shipment', 'shipment_line')
    assert contract['doc_type'] == 'sales_return'
    assert contract['source_doc_type'] == 'sales_return_order'
    assert contract['direction'] == 'inbound'
    assert contract['txn_type'] == 'RETURN_IN'
    assert contract['reference'] == {
        'required': True, 'line_field': 'order_line_id'}
    assert contract['limit']['source'] == 'reference_line.qty'
    assert contract['edge'] == {
        'kind': 'normal', 'rule': 'shipment_line_to_return_in_txn'}
    assert contract['enabled'] is True

    assert rps.resolve_reverse_contract(
        'shipment_line', 'sales_return') is contract
    # 蓝字交货不会被退货契约吃掉
    assert rps.resolve_reverse_contract('shipment_line', 'sales_delivery') is None


def test_return_order_contract_stays_registered_only():
    contract = _contract('return_order')
    assert contract is not None, 'return_order 必须保留登记（订单段规则锚点）'
    assert contract['enabled'] is False
    assert rps.resolve_reverse_contract(
        'sales_order_line', 'sales_return_order') is None


def test_purchase_return_mirrors_sales_return():
    """§5.3 / §8-10：两实例除方向、事务、对手方外同构。"""
    sales = rps.get_contract_by_role('return_receipt')
    vendor = rps.get_contract_by_role('vendor_return')
    assert sales is not None and vendor is not None

    assert vendor['mode'] == sales['mode'] == 'return'
    assert (vendor['direction'], sales['direction']) == ('outbound', 'inbound')
    assert (vendor['txn_type'], sales['txn_type']) == (
        'RETURN_TO_VENDOR', 'RETURN_IN')
    assert vendor['reference']['header_field'] == \
        sales['reference']['header_field'] == 'source_doc_id'
    assert vendor['reference']['line_field'] == \
        sales['reference']['line_field'] == 'source_line_id'

    for key in ('posting', 'numbering', 'idempotency', 'consistency',
                'single_source'):
        assert vendor[key] == sales[key], key

    assert vendor['edge']['kind'] == sales['edge']['kind'] == 'normal'
    assert vendor['edge']['rule'] == 'delivery_line_to_return_out_txn'
    assert sales['edge']['rule'] == 'receipt_line_to_inventory_txn'

    assert vendor['party']['field'] == 'to_party_id'
    assert vendor['reason']['scope'] == 'header'


# ---------------------------------------------------------------- 可退量口径

def _consumption_db():
    conn = rt.build_db()
    conn.execute(
        "INSERT INTO deliveries (id, delivery_no, doc_type, direction, "
        "planned_date, source_doc_type, status) VALUES (1, 'R-DRAFT', "
        "'sales_return', 'inbound', '2026-11-19', 'sales_return', 'draft')")
    conn.execute(
        "INSERT INTO deliveries (id, delivery_no, doc_type, direction, "
        "planned_date, source_doc_type, status) VALUES (2, 'R-POSTED', "
        "'sales_return', 'inbound', '2026-11-19', 'sales_return', 'posted')")
    conn.execute(
        'INSERT INTO delivery_lines (id, delivery_id, line_no, source_line_id, '
        'item_id, arrived_qty) VALUES (1, 1, 1, 500, 900, 4.0)')
    conn.execute(
        'INSERT INTO delivery_lines (id, delivery_id, line_no, source_line_id, '
        'item_id, arrived_qty) VALUES (2, 2, 1, 500, 900, 6.0)')
    return rt.MemDS(conn)


def test_consumption_basis_posted_ignores_draft():
    ds = _consumption_db()
    assert consumed_qty_for_source_line(ds, 500, basis='posted') == 6.0
    assert consumed_qty_for_source_line(ds, 500, basis='posted+draft') == 10.0
    # 模块缺省按契约口径 posted；receipt_service 包装层显式传 posted+draft
    assert consumed_qty_for_source_line(ds, 500) == 6.0


def test_consumption_filters_doc_type_and_excludes_line():
    ds = _consumption_db()
    assert consumed_qty_for_source_line(
        ds, 500, 'sales_return', basis='posted') == 6.0
    assert consumed_qty_for_source_line(
        ds, 500, 'purchase_order', basis='posted') == 0.0
    assert consumed_qty_for_source_line(
        ds, 500, basis='posted', exclude_line_id=2) == 0.0


def test_statuses_for_basis_mapping():
    assert statuses_for_basis('posted') == ('posted',)
    assert statuses_for_basis('posted+draft') == ('draft', 'posted')
    assert statuses_for_basis(None) == ('posted',)


# ------------------------------------------------------ 契约额度解释器（R3d-C）

def test_limit_decision_line_qty_boundary_allows_equal():
    contract = {'limit': {'source': 'reference_line.qty'}}
    decision = rps.evaluate_line_limit(
        contract, source_line={'qty': 10}, used=6, increment=4)
    assert decision.applicable is True
    assert decision.allowed is True
    assert (decision.cap, decision.total) == (10.0, 10.0)


def test_limit_decision_line_qty_rejects_overflow():
    contract = {'limit': {'source': 'shipment_line.qty'}}
    decision = rps.evaluate_line_limit(
        contract, source_line={'qty': 10}, used=9, increment=2)
    assert decision.allowed is False
    assert decision.total == 11.0


def test_limit_decision_net_arrived_subtracts_rejected():
    contract = {'limit': {'source': 'delivery_line.net_arrived_qty'}}
    decision = rps.evaluate_line_limit(
        contract, source_line={'arrived_qty': 10, 'rejected_qty': 3},
        used=7, increment=0.5, epsilon=1e-9)
    assert decision.cap == 7.0
    assert decision.allowed is False


def test_limit_decision_skips_when_source_not_line_level():
    assert rps.evaluate_line_limit(
        {'limit': {'source': 'posted_qty'}},
        source_line={'qty': 1}, used=99, increment=99).applicable is False
    assert rps.evaluate_line_limit(
        {}, source_line={'qty': 1}, used=99, increment=99).applicable is False
    assert rps.evaluate_line_limit(
        None, source_line={}, used=0, increment=0).allowed is True
