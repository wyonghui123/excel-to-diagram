# -*- coding: utf-8 -*-
"""采购退货写路径（契约驱动）。

依据: docs/specs/spec-purchase-return-2026-11-19.md §3.1 / §3.2 / §10.2
覆盖：
  · 种子启用 ⇒ 建单 / 过账全链路：
    方向 out、事务 RETURN_TO_VENDOR、边 delivery_line_to_return_out_txn
  · 契约关闭 ⇒ 建单直接拒绝 RV_CONTRACT_DISABLED（不落旧路径）
  · 可退量口径 limit.basis=posted：草稿不占额度，过账时才校验累计
  · 原因 reason.required_when=doc_type=purchase_return 必填
  · 退货行可挂退货 PO 计划行，过账后 returned_qty 投影更新
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

import meta.services.reverse_policy_service as rps
from meta.migrations import v227__purchase_return_object as v227
from meta.services.receipt_service import ReceiptError, ReceiptService
from meta.tests import inventory_test_doubles as inv
from meta.tests import receipt_test_doubles as rt

PURCHASE_RETURN = 'purchase_return'
DELIVERY_LINE = 'delivery_line'

VENDOR_RETURN_TYPE_ID = 4      # rt.add_types()：收款类别 return，序列 RTV
RETURN_PO_ID = 2               # 退货采购单（document_type_id=3 → RETURN_PO）
RETURN_ORDER_LINE_ID = 200     # 退货 PO 行
RETURN_SCHEDULE_ID = 2         # 退货 PO 计划行（returned_qty 投影落点）
ORIGIN_DELIVERY_ID = 100       # 原到货（蓝字 inbound、已过账）
ORIGIN_LINE_ID = 1000          # 原到货行：净到货 10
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
