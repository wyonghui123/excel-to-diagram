# -*- coding: utf-8 -*-
"""采购退货（RTV）全链路测试 —— 契约 / 写路径 / 收货验收

合并自:
  · test_purchase_return.py（退货收货契约语义：出库过账、类别一致性、
    可退量上限、returned_qty 投影、红冲回退、原 PO 不重开、审批维度、序列号）
  · test_purchase_return_contract.py（逆向契约 lint / 种子字段 / 启用装配 /
    与销售退货镜像 / 可退量口径 / 契约额度解释器）
  · test_purchase_return_write_path.py（契约驱动写路径：建单 / 过账 / 关闭拒绝 /
    草稿不占额度 / 原因必填 / 方向校验）

依据: docs/specs/spec-purchase-return-2026-11-19.md §3 / §8 / §10
"""

import importlib
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

import meta.services.reverse_policy_service as rps
from meta.migrations import v227__purchase_return_object as v227
from meta.services.document_approval_service import DocumentApprovalResolver
from meta.services.receipt_service import ReceiptError, ReceiptService
from meta.services.reverse_consumption import (
    consumed_qty_for_source_line, statuses_for_basis)
from meta.services.serial_number_service import SerialNumberService
from meta.tests import inventory_test_doubles as inv
from meta.tests import receipt_test_doubles as rt
from meta.tests.receipt_test_doubles import (MemDS, add_order, add_order_line,
                                             add_schedule, seeded_db)

RETURN_PO_TYPE = 3
VENDOR_RETURN_TYPE = 4
RED_RECEIPT_TYPE = 2

ORIGIN_DELIVERY_ID = 100
ORIGIN_LINE_ID = 1000


def _svc(conn):
    return ReceiptService(MemDS(conn))


def _row(conn, table, row_id):
    return MemDS(conn).query(
        'SELECT * FROM %s WHERE id = ?' % table, [row_id])[0]


def _add_origin_delivery(conn, qty=30.0, line_id=ORIGIN_LINE_ID,
                         delivery_id=ORIGIN_DELIVERY_ID):
    """蓝字到货（inbound、已过账），退货的唯一可退来源。"""
    conn.execute(
        "INSERT INTO deliveries (id, delivery_no, doc_type, direction, "
        "planned_date, source_doc_type, source_doc_id, status, document_type_id) "
        "VALUES (?, ?, 'purchase_delivery', 'inbound', '2026-11-01', "
        "'purchase_order', 1, 'posted', 1)",
        [delivery_id, 'RCV-%s' % delivery_id])
    conn.execute(
        'INSERT INTO delivery_lines (id, delivery_id, line_no, item_id, uom_id, '
        'planned_qty, arrived_qty, posted_qty, status) '
        "VALUES (?, ?, 1, 900, 3, ?, ?, ?, 'posted')",
        [line_id, delivery_id, qty, qty, qty])
    conn.commit()


def _return_setup(conn, qty=30.0, origin_delivery_id=ORIGIN_DELIVERY_ID):
    """在标准种子之上追加一张退货采购单 + 计划行。"""
    add_order(conn, oid=2, order_no='RPO-0001',
              document_type_id=RETURN_PO_TYPE,
              origin_purchase_order_id=1,
              origin_delivery_id=origin_delivery_id,
              return_reason='质量不合格')
    add_order_line(conn, lid=200, oid=2, qty=qty)
    add_schedule(conn, sid=2, oid=2, lid=200,
                 promised_qty=qty, status='confirmed')
    return {
        'document_type_id': VENDOR_RETURN_TYPE,
        'receipt_date': '2026-11-05',
        'source_doc_id': 2,
        'reason_code': '质量不合格',
    }


def _return_receipt(svc, conn, qty=30.0, origin_delivery_id=ORIGIN_DELIVERY_ID,
                    **overrides):
    header = _return_setup(conn, qty=qty,
                           origin_delivery_id=origin_delivery_id)
    header.update(overrides)
    return svc.create_receipt(
        header, [{'source_line_id': ORIGIN_LINE_ID, 'schedule_id': 2,
                  'qty_received': qty}])


# ---------------- AC-RP-11 / 13 / 14 ----------------

def test_return_receipt_posts_outbound_and_updates_returned_qty(monkeypatch):
    conn = seeded_db()
    _add_origin_delivery(conn, qty=30)
    svc = _svc(conn)
    receipt = _return_receipt(svc, conn, qty=30)

    captured = {}

    def fake_inventory(header, checked, transaction_type, direction='in'):
        captured['txn_type'] = transaction_type
        captured['direction'] = direction
        return {checked[0]['line']['id']: 501}

    def fake_edges(checked, txns, rule_id='receipt_line_to_inventory_txn'):
        captured['rule_id'] = rule_id

    monkeypatch.setattr(svc, '_post_receipt_inventory', fake_inventory)
    monkeypatch.setattr(svc, '_write_receipt_inbound_edges', fake_edges)

    result = svc.post(receipt['id'])

    assert result['status'] == 'posted'
    assert captured['txn_type'] == 'RETURN_TO_VENDOR'
    assert captured['direction'] == 'out'
    assert captured['rule_id'] == 'delivery_line_to_return_out_txn'

    schedule = _row(conn, 'purchase_order_schedules', 2)
    assert schedule['returned_qty'] == pytest.approx(30.0)
    assert schedule['received_qty'] == pytest.approx(0.0)

    allocations = MemDS(conn).query(
        "SELECT * FROM demand_allocations WHERE target_bo = 'receipt'")
    assert allocations == []


def test_return_receipt_with_standard_po_is_rejected():
    conn = seeded_db()
    _add_origin_delivery(conn)
    svc = _svc(conn)
    with pytest.raises(ReceiptError) as exc:
        svc.create_receipt(
            {'document_type_id': VENDOR_RETURN_TYPE,
             'receipt_date': '2026-11-05', 'source_doc_id': 1,
             'reason_code': '质量不合格'},
            [{'source_line_id': ORIGIN_LINE_ID, 'qty_received': 10}])
    assert exc.value.rule == 'RC_CATEGORY_MISMATCH'


def test_return_receipt_rejects_rejected_qty():
    conn = seeded_db()
    _add_origin_delivery(conn, qty=10)
    svc = _svc(conn)
    header = _return_setup(conn, qty=10)
    with pytest.raises(ReceiptError) as exc:
        svc.create_receipt(
            header, [{'source_line_id': ORIGIN_LINE_ID, 'schedule_id': 2,
                      'qty_received': 10, 'qty_rejected': 1,
                      'rejection_reason_code': 'DMG',
                      'rejection_disposition': 'return_to_supplier'}])
    assert exc.value.rule == 'RC_RETURN_REJECTED_NOT_ALLOWED'


# ---------------- AC-RP-15 ----------------

def test_return_over_original_receipt_limit_is_rejected():
    conn = seeded_db()
    _add_origin_delivery(conn, qty=10)
    svc = _svc(conn)
    header = _return_setup(conn, qty=12)
    with pytest.raises(ReceiptError) as exc:
        svc.create_receipt(
            header, [{'source_line_id': ORIGIN_LINE_ID, 'schedule_id': 2,
                      'qty_received': 12}])
    assert exc.value.rule == 'RV_RETURN_OVER_LIMIT'


# ---------------- 红字单语义 ----------------

def test_red_receipt_cannot_be_posted_directly():
    conn = seeded_db()
    svc = _svc(conn)
    receipt = svc.create_receipt(
        {'document_type_id': RED_RECEIPT_TYPE, 'receipt_date': '2026-11-05',
         'source_doc_id': 1, 'reversal_of_receipt_id': 1},
        [{'schedule_id': 1, 'qty_received': 10}])
    with pytest.raises(ReceiptError) as exc:
        svc.post(receipt['id'])
    assert exc.value.rule == 'RC_CATEGORY_INVALID'


# ---------------- AC-RP-17 ----------------

def test_return_receipt_reversal_restores_returned_qty():
    conn = seeded_db()
    _add_origin_delivery(conn, qty=30)
    svc = _svc(conn)
    receipt = _return_receipt(svc, conn, qty=30)
    svc.post(receipt['id'])
    assert _row(conn, 'purchase_order_schedules', 2)['returned_qty'] \
        == pytest.approx(30.0)

    result = svc.reverse(receipt['id'])

    assert result['reversal_receipt_id']
    assert _row(conn, 'purchase_order_schedules', 2)['returned_qty'] \
        == pytest.approx(0.0)
    line = MemDS(conn).query(
        'SELECT * FROM receipt_lines WHERE receipt_id = ?', [receipt['id']])[0]
    assert line['status'] == 'reversed'
    red = _row(conn, 'receipts', result['reversal_receipt_id'])
    assert red['document_type_id'] == RED_RECEIPT_TYPE
    assert red['reversal_of_receipt_id'] == receipt['id']


# ---------------- AC-RP-18 ----------------

def test_return_does_not_reopen_original_order():
    conn = seeded_db()
    _add_origin_delivery(conn, qty=30)
    svc = _svc(conn)
    receipt = _return_receipt(svc, conn, qty=30)
    svc.post(receipt['id'])

    original_order = _row(conn, 'purchase_orders', 1)
    original_schedule = _row(conn, 'purchase_order_schedules', 1)
    assert original_order['status'] == 'confirmed'
    assert original_schedule['received_qty'] == pytest.approx(0.0)
    assert original_schedule['returned_qty'] == pytest.approx(0.0)

    return_order = _row(conn, 'purchase_orders', 2)
    assert return_order['origin_purchase_order_id'] == 1
    assert return_order['return_reason'] == '质量不合格'


# ---------------- AC-RP-16 ----------------

def test_approval_record_exposes_document_category():
    conn = seeded_db()
    _add_origin_delivery(conn, qty=10)
    svc = _svc(conn)
    receipt = _return_receipt(svc, conn, qty=10)
    resolver = DocumentApprovalResolver(MemDS(conn))

    record = resolver._load_record('receipts', receipt['id'])
    assert record['document_category'] == 'return'

    standard = svc.create_receipt(
        {'document_type_id': 1, 'receipt_date': '2026-11-01',
         'source_doc_id': 1}, [{'schedule_id': 1, 'qty_received': 1}])
    assert resolver._load_record('receipts', standard['id'])[
        'document_category'] == 'standard'


# ---------------- AC-RP-19 ----------------

_ITEMS_DDL = """
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    serial_tracked INTEGER DEFAULT 0,
    require_on_receipt INTEGER DEFAULT 0,
    require_on_issue INTEGER DEFAULT 0
);
"""

_INV_TX_DDL = """
CREATE TABLE inventory_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_event_key TEXT,
    source_line_id INTEGER
);
"""


def _serial_conn():
    migration = importlib.import_module('meta.migrations.v202__serial_number_model')
    return_migration = importlib.import_module(
        'meta.migrations.v227__purchase_return_object')
    conn = seeded_db()
    conn.executescript(_ITEMS_DDL)
    conn.executescript(_INV_TX_DDL)
    for table, ddl in migration.TABLES:
        if table == migration.TX_TABLE:
            # v227 重建后的 CHECK 含 return_to_vendor
            conn.executescript(return_migration.SERIAL_TX_DDL)
            continue
        conn.executescript(ddl)
    conn.execute(
        'INSERT INTO items (id, serial_tracked, require_on_receipt, '
        'require_on_issue) VALUES (900, 1, 1, 1)')
    conn.execute(
        'INSERT INTO serial_numbers (id, item_id, org_id, serial_no, '
        "usage_status, current_location_id, source_type, created_at, updated_at) "
        "VALUES (1, 900, 1, 'SN-1', 'in_stores', 7, 'received', "
        "'2026-11-01 00:00:00', '2026-11-01 00:00:00')")
    conn.commit()
    return conn


def test_return_serial_outbound_event_and_reversal():
    conn = _serial_conn()
    _add_origin_delivery(conn, qty=1)
    svc = _svc(conn)
    receipt = _return_receipt(svc, conn, qty=1)
    line = MemDS(conn).query(
        'SELECT * FROM receipt_lines WHERE receipt_id = ?', [receipt['id']])[0]
    conn.execute(
        'INSERT INTO document_serial_links (doc_type, doc_id, line_id, '
        "serial_id, direction) VALUES ('receipt', ?, ?, 1, 'out')",
        [receipt['id'], line['id']])
    conn.commit()

    serial_svc = SerialNumberService(MemDS(conn))
    serial_svc.precheck_receipt_return(receipt['id'])
    serial_svc.register_receipt_return(receipt['id'], {line['id']: 501})

    serial = _row(conn, 'serial_numbers', 1)
    assert serial['usage_status'] == 'shipped'
    txn = MemDS(conn).query(
        'SELECT * FROM serial_transactions WHERE serial_id = 1')[0]
    assert txn['txn_type'] == 'return_to_vendor'
    assert txn['inventory_transaction_id'] == 501

    serial_svc.reverse_serial_event(501)
    serial = _row(conn, 'serial_numbers', 1)
    assert serial['usage_status'] == 'in_stores'
    assert serial['current_location_id'] == 7


# ---------------- 规则字段守卫 ----------------

def test_return_rule_qty_fields_exist_in_schema():
    """规则声明的源/目标数量字段必须在对应 BO schema 中真实存在。"""
    import yaml

    migration = importlib.import_module(
        'meta.migrations.v227__purchase_return_object')
    rule = migration.RETURN_RULE
    schema_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), 'schemas')

    def _field_ids(bo):
        path = os.path.join(schema_dir, bo + '.yaml')
        with open(path, encoding='utf-8') as f:
            meta = yaml.safe_load(f)
        return {fld['id'] for fld in meta['fields']}

    assert rule['source_qty_field'] in _field_ids(rule['source_bo'])
    assert rule['target_qty_field'] in _field_ids(rule['target_bo'])


# ================================================================ 逆向契约
# 来源 test_purchase_return_contract.py（spec-purchase-return §3 / §8 / §10.1）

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


# ================================================================ 写路径
# 来源 test_purchase_return_write_path.py（spec-purchase-return §3.1 / §3.2 / §10.2）
#   种子启用 ⇒ 建单 / 过账全链路；关闭 ⇒ RV_CONTRACT_DISABLED
#   可退量 limit.basis=posted：草稿不占额度，过账时才校验累计
#   原因 reason.required_when=doc_type=purchase_return 必填
#   退货行可挂退货 PO 计划行，过账后 returned_qty 投影更新

VENDOR_RETURN_TYPE_ID = 4      # rt.add_types()：收款类别 return，序列 RTV
RETURN_PO_ID = 2               # 退货采购单（document_type_id=3 → RETURN_PO）
RETURN_ORDER_LINE_ID = 200     # 退货 PO 行
RETURN_SCHEDULE_ID = 2         # 退货 PO 计划行（returned_qty 投影落点）
INVENTORY_ORG_ID = 2
LOCATION_ID = 8


def _db():
    """标准收货替身 + 库存表 + 原到货（蓝字）+ 退货采购单 + 出库余额。"""
    conn = rt.seeded_db()
    inv.install_inventory(conn)
    rt.add_item(conn)
    rt.add_uom(conn)
    conn.execute(
        "INSERT INTO deliveries (id, delivery_no, doc_type, direction, "
        "planned_date, source_doc_type, status, document_type_id) "
        "VALUES (?, 'RCV-OLD', 'purchase_delivery', 'inbound', '2026-11-01', "
        "'purchase_order', 'posted', 1)", [ORIGIN_DELIVERY_ID])
    conn.execute(
        'INSERT INTO delivery_lines (id, delivery_id, line_no, item_id, uom_id, '
        'planned_qty, arrived_qty, posted_qty, status) '
        "VALUES (?, ?, 1, 900, 3, 10, 10, 10, 'posted')",
        [ORIGIN_LINE_ID, ORIGIN_DELIVERY_ID])
    rt.add_order(conn, oid=RETURN_PO_ID, order_no='RPO-0001',
                 document_type_id=3, origin_delivery_id=ORIGIN_DELIVERY_ID)
    rt.add_order_line(conn, lid=RETURN_ORDER_LINE_ID, oid=RETURN_PO_ID)
    rt.add_schedule(conn, sid=RETURN_SCHEDULE_ID, oid=RETURN_PO_ID,
                    lid=RETURN_ORDER_LINE_ID, promised_qty=100.0,
                    status='confirmed')
    conn.execute(
        'INSERT INTO inventory_transaction_types (code, name, category, '
        'direction, affects_on_hand, status, sort_order) '
        "VALUES (?, ?, ?, ?, ?, 'active', ?)",
        [v227.RETURN_OUT[0], v227.RETURN_OUT[1], v227.RETURN_OUT[2],
         v227.RETURN_OUT[3], v227.RETURN_OUT[4], v227.RETURN_OUT[5]])
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, batch_id, '
        "stock_status, qty_on_hand, qty_reserved) "
        "VALUES (?, ?, 900, 0, 'unrestricted', 100, 0)",
        [INVENTORY_ORG_ID, LOCATION_ID])
    conn.commit()
    return conn


def _header(**overrides):
    header = {
        'document_type_id': VENDOR_RETURN_TYPE_ID,
        'receipt_date': '2026-11-19',
        'source_doc_type': 'purchase_order',
        'source_doc_id': RETURN_PO_ID,
        'reason_code': '质量不合格',
        'org_id': 1,
        'inventory_org_id': INVENTORY_ORG_ID,
        'deliver_to_location_id': LOCATION_ID,
    }
    header.update(overrides)
    return header


def _create(service, lines=None, **overrides):
    prepared, _order, _doc_type = service.prepare_header(_header(**overrides))
    return prepared, service.create_receipt(
        prepared, lines or [{'source_line_id': ORIGIN_LINE_ID,
                             'schedule_id': RETURN_SCHEDULE_ID,
                             'qty_received': 4}])


def _posted_return_qty(conn, source_line_id=ORIGIN_LINE_ID):
    return conn.execute(
        'SELECT COALESCE(SUM(arrived_qty), 0) FROM delivery_lines '
        "WHERE source_line_id = ? AND status = 'posted'",
        [source_line_id]).fetchone()[0]


def _returned_qty(conn, schedule_id=RETURN_SCHEDULE_ID):
    return conn.execute(
        'SELECT COALESCE(returned_qty, 0) FROM purchase_order_schedules '
        'WHERE id = ?', [schedule_id]).fetchone()[0]


# ------------------------------------------------------------- 种子启用

def test_seed_enables_purchase_return_contract():
    contract = rps.resolve_reverse_contract(DELIVERY_LINE, PURCHASE_RETURN)
    assert contract is not None
    assert contract['enabled'] is True
    assert contract['direction'] == 'outbound'
    assert rps.lint_reverse_policies() == []

    service = ReceiptService(rt.MemDS(rt.seeded_db()))
    # 类别 → 统一交付 (doc_type, direction, point) 单一映射
    assert service._delivery_fields({'document_type_id': VENDOR_RETURN_TYPE_ID}) \
        == ('purchase_return', 'outbound', 'departure')


def test_disabled_contract_rejects_create(monkeypatch):
    """R-RV-15：契约关闭时不得落旧路径。"""
    policies = [dict(item, enabled=False) if item.get('id') == PURCHASE_RETURN
                else item for item in rps.load_reverse_policies()]
    monkeypatch.setattr(rps, 'load_reverse_policies', lambda path=None: policies)

    service = ReceiptService(rt.MemDS(_db()))
    with pytest.raises(ReceiptError) as error:
        service.prepare_header(_header())
    assert error.value.rule == 'RV_CONTRACT_DISABLED'


# ------------------------------------------------------------- 启用后写路径

def test_create_builds_outbound_delivery():
    conn = _db()
    service = ReceiptService(rt.MemDS(conn))

    prepared, result = _create(service)

    row = service.ds.query('SELECT * FROM deliveries WHERE id = ?',
                           [result['id']])[0]
    assert row['doc_type'] == PURCHASE_RETURN
    assert row['direction'] == 'outbound'
    assert row['title_transfer_point'] == 'departure'
    assert row['to_party_id'] == 500          # 契约 party.field=to_party_id
    assert row['from_party_id'] is None       # 本组织出库，不挂供应商为来源方
    assert row['reason_code'] == '质量不合格'
    assert row['source_doc_id'] == RETURN_PO_ID
    assert result['status'] == 'draft'
    assert prepared['receipt_no'].startswith('RTV-')


def test_post_writes_return_out_txn_and_returned_qty():
    conn = _db()
    service = ReceiptService(rt.MemDS(conn))
    edge_rules = []
    service._write_receipt_inbound_edges = (
        lambda checked, txns, rule_id=None: edge_rules.append(rule_id))

    _prepared, created = _create(service)
    service.post(created['id'], actual_arrival_date='2026-11-19')

    txn = conn.execute(
        'SELECT t.direction, ty.code, t.qty FROM inventory_transactions t '
        'JOIN inventory_transaction_types ty ON ty.id = t.transaction_type_id '
        'WHERE t.source_doc_type = ? AND t.source_doc_id = ?',
        ['receipt', created['id']]).fetchone()
    assert txn is not None
    assert txn[0] == 'out'
    assert txn[1] == 'RETURN_TO_VENDOR'
    assert float(txn[2]) == 4.0
    assert edge_rules == ['delivery_line_to_return_out_txn']

    balance = conn.execute(
        'SELECT qty_on_hand FROM inventory_balances '
        'WHERE org_id = ? AND location_id = ? AND item_id = 900',
        [INVENTORY_ORG_ID, LOCATION_ID]).fetchone()[0]
    assert float(balance) == 96.0
    assert _posted_return_qty(conn) == 4.0
    # R-RV-22：projections.run 回写计划行 returned_qty
    assert _returned_qty(conn) == 4.0
    status = conn.execute('SELECT status FROM deliveries WHERE id = ?',
                          [created['id']]).fetchone()[0]
    assert status == 'posted'


def test_drafts_do_not_consume_limit_but_post_checks_cumulative():
    conn = _db()
    service = ReceiptService(rt.MemDS(conn))

    # 两张 6 的草稿都允许（basis=posted，草稿不占额度）
    _p1, first = _create(service, lines=[{'source_line_id': ORIGIN_LINE_ID,
                                          'schedule_id': RETURN_SCHEDULE_ID,
                                          'qty_received': 6}])
    _p2, second = _create(service, lines=[{'source_line_id': ORIGIN_LINE_ID,
                                           'schedule_id': RETURN_SCHEDULE_ID,
                                           'qty_received': 6}])
    service.post(first['id'])

    with pytest.raises(ReceiptError) as error:
        service.post(second['id'])
    assert error.value.rule == 'RV_RETURN_OVER_LIMIT'
    # 第二次过账失败 ⇒ 本单仍为草稿，已退量只记第一张
    assert conn.execute('SELECT status FROM deliveries WHERE id = ?',
                        [second['id']]).fetchone()[0] == 'draft'
    assert _posted_return_qty(conn) == 6.0
    assert _returned_qty(conn) == 6.0


def test_over_limit_rejected_on_create():
    conn = _db()
    service = ReceiptService(rt.MemDS(conn))

    prepared, _created = _create(service, lines=[{'source_line_id': ORIGIN_LINE_ID,
                                                  'schedule_id': RETURN_SCHEDULE_ID,
                                                  'qty_received': 8}])
    service.post(_created['id'])
    assert _posted_return_qty(conn) == 8.0

    prepared, _order, _doc_type = service.prepare_header(_header())
    with pytest.raises(ReceiptError) as error:
        service.create_receipt(
            prepared, [{'source_line_id': ORIGIN_LINE_ID,
                        'schedule_id': RETURN_SCHEDULE_ID,
                        'qty_received': 4}])
    assert error.value.rule == 'RV_RETURN_OVER_LIMIT'


def test_reason_required_when_contract_enabled():
    service = ReceiptService(rt.MemDS(_db()))

    with pytest.raises(ReceiptError) as error:
        service.prepare_header(_header(reason_code=''))
    assert error.value.rule == 'RV_REASON_REQUIRED'


def test_source_delivery_must_be_opposite_direction():
    conn = _db()
    conn.execute("UPDATE deliveries SET direction = 'outbound' WHERE id = ?",
                 [ORIGIN_DELIVERY_ID])
    service = ReceiptService(rt.MemDS(conn))

    with pytest.raises(ReceiptError) as error:
        _create(service)
    assert error.value.rule == 'RV_SOURCE_DIRECTION_INVALID'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
