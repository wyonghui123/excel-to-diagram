# -*- coding: utf-8 -*-
"""批次 B：客户寄售消耗确认（spec §7 / §8 / §9 / §19.4）。

覆盖:
  · confirm 成功：自有段库存减少 + 状态 + 价格快照
  · 库存不足 → CC_STOCK_INSUFFICIENT（草稿保持，库存不回滚半截）
  · draft 之外状态拒绝 confirm / reverse
  · 幂等重复 confirm 不重复扣减
  · reverse 成功还原库存；已开票行 → CC_INVOICED_LOCKED
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.migrations.v328__customer_consignment_core import (
    INDEX_DDL, TABLE_DDL)
from meta.services.customer_consignment_service import (
    CC_CUSTOMER_MISMATCH,
    CC_INVOICED_LOCKED,
    CC_PRICE_MISSING,
    CC_STATE_INVALID,
    CC_STOCK_INSUFFICIENT,
    CustomerConsignmentError,
    CustomerConsignmentService,
)
from meta.services.inventory_posting_service import InventoryPostingService
from meta.tests.inventory_test_doubles import (
    BATCH_ID,
    ITEM_ID,
    LOCATION_ID,
    ORG_ID,
    UOM_ID,
    MemDS,
    build_db,
    seed,
)

CUSTOMER_ID = 501
OTHER_CUSTOMER_ID = 502
SITE_ID = 21
DAY = '2026-11-20'
PRICE = 15.0
OPENING_QTY = 10


# ----------------------------------------------------------------------
# 夹具
# ----------------------------------------------------------------------
def _env(posting_qty=OPENING_QTY):
    conn = seed(build_db())
    for _table, ddl in TABLE_DDL:
        conn.execute(ddl)
    for ddl in INDEX_DDL:
        conn.execute(ddl)
    conn.execute(
        'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT, scope_bo TEXT, level TEXT, number_sequence_id INTEGER)')
    conn.execute(
        "INSERT INTO number_sequences (code, name, pattern, date_field, "
        "start_value, on_exhaust, status) VALUES ('CCC', '客户寄售消耗单', "
        "'CCC-{DATE:yyyymm}-{SEQ:6}', 'consumption_date', 1, 'error', 'active')")
    seq_id = conn.execute(
        "SELECT id FROM number_sequences WHERE code = 'CCC'").fetchone()[0]
    conn.execute(
        'INSERT INTO type_definitions (code, scope_bo, level, '
        'number_sequence_id) '
        "VALUES ('CCC_STD', 'customer_consignment_consumption', 'header', ?)",
        [seq_id])
    conn.execute(
        'CREATE TABLE rate_tables (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT, name TEXT, status TEXT)')
    conn.execute(
        'CREATE TABLE rate_records (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'rate_table_id INTEGER, keys TEXT, rate REAL, rate_qty REAL, '
        'valid_from TEXT, valid_to TEXT, status TEXT, priority INTEGER)')
    conn.execute(
        "INSERT INTO rate_tables (id, code, name, status) "
        "VALUES (1, 'CP_CUSTOMER_2026', '客户寄售价', 'approved')")
    conn.execute(
        "INSERT INTO rate_records (id, rate_table_id, keys, rate, rate_qty, "
        "valid_from, status, priority) VALUES (1, 1, ?, ?, 1, "
        "'2026-01-01', 'active', 10)",
        ['{"customer_account_id": %d, "item_id": %d, "uom_id": %d, '
         '"org_id": %d}' % (CUSTOMER_ID, ITEM_ID, UOM_ID, ORG_ID), PRICE])
    conn.execute(
        'INSERT INTO customer_consignment_sites (id, code, org_id, '
        'customer_account_id, location_id, effective_from, is_active) '
        "VALUES (?, 'SITE-A', ?, ?, ?, '2026-01-01', 1)",
        [SITE_ID, ORG_ID, CUSTOMER_ID, LOCATION_ID])
    conn.execute(
        'INSERT OR IGNORE INTO inventory_transaction_types '
        '(code, name, category, direction, affects_on_hand, status, '
        "sort_order, created_at) VALUES ('CONSIGN_CONSUME', '寄售直接消耗', "
        "'issue', 'out', 1, 'active', 912, datetime('now'))")
    conn.commit()
    if posting_qty:
        _receive_owned(conn, posting_qty)
    return conn


def _receive_owned(conn, qty):
    posting = InventoryPostingService(MemDS(conn))
    posting.post_entries([{
        'transaction_type': 'RCV_PO',
        'transaction_date': '2026-11-01',
        'org_id': ORG_ID,
        'location_id': LOCATION_ID,
        'item_id': ITEM_ID,
        'uom_id': UOM_ID,
        'qty': qty,
        'batch_id': BATCH_ID,
        'stock_status': 'unrestricted',
        'stock_segment_type': 'owned',
        'source_line_id': 1,
    }], {
        'source_doc_type': 'receipt',
        'source_doc_id': 99,
        'source_event_key': 'rcv:consign:%s' % qty,
        'transaction_date': '2026-11-01',
    })
    conn.commit()


def _service(conn):
    ds = MemDS(conn)
    return CustomerConsignmentService(
        ds, posting_service=InventoryPostingService(ds))


def _payload(qty=4, idem='ccc-1', unit_price=None,
             customer_id=CUSTOMER_ID, site_id=SITE_ID):
    line = {
        'item_id': ITEM_ID,
        'uom_id': UOM_ID,
        'qty': qty,
        'lot_no': 'B001',
    }
    if unit_price is not None:
        line['unit_price'] = unit_price
    return {
        'org_id': ORG_ID,
        'customer_account_id': customer_id,
        'site_id': site_id,
        'consumption_date': DAY,
        'source_type': 'manual',
        'idempotency_key': idem,
        'lines': [line],
    }


def _owned_balance(conn):
    row = conn.execute(
        'SELECT COALESCE(SUM(qty_on_hand), 0) FROM inventory_balances '
        'WHERE org_id = ? AND item_id = ? AND location_id = ? '
        "AND stock_segment_type = 'owned' AND stock_status = 'unrestricted'",
        [ORG_ID, ITEM_ID, LOCATION_ID]).fetchone()
    return float(row[0] or 0)


def _txn_count(conn, event_key):
    row = conn.execute(
        'SELECT COUNT(*) FROM inventory_transactions WHERE source_event_key = ?',
        [event_key]).fetchone()
    return int(row[0] or 0)


# ----------------------------------------------------------------------
# confirm
# ----------------------------------------------------------------------
def test_confirm_writes_stock_and_snapshots_price():
    conn = _env()
    service = _service(conn)

    created = service.create_draft(_payload(qty=4))
    assert created['status'] == 'draft'
    assert created['consumption_no'].startswith('CCC-')
    assert created['lines'][0]['amount'] == 0

    result = service.confirm(created['id'], operator=7)

    assert result['status'] == 'confirmed'
    assert result['idempotent'] is False
    line = result['lines'][0]
    assert line['unit_price'] == PRICE
    assert line['price_source'] == 'rate_record'
    assert line['amount'] == pytest.approx(4 * PRICE)
    assert line['transaction_ids']
    assert _owned_balance(conn) == pytest.approx(OPENING_QTY - 4)
    header = conn.execute(
        'SELECT status, confirmed_by, total_qty, total_amount FROM '
        'customer_consignment_consumptions WHERE id = ?',
        [created['id']]).fetchone()
    assert header[0] == 'confirmed'
    assert header[1] == 7
    assert float(header[2]) == pytest.approx(4)
    assert float(header[3]) == pytest.approx(4 * PRICE)


def test_confirm_uses_line_unit_price_when_present():
    conn = _env()
    service = _service(conn)
    created = service.create_draft(_payload(qty=2, idem='ccc-manual',
                                            unit_price=9.5))
    result = service.confirm(created['id'])
    assert result['lines'][0]['unit_price'] == pytest.approx(9.5)
    assert result['lines'][0]['price_source'] == 'manual'
    assert _owned_balance(conn) == pytest.approx(OPENING_QTY - 2)


def test_confirm_rejects_insufficient_stock():
    conn = _env()
    service = _service(conn)
    created = service.create_draft(_payload(qty=OPENING_QTY + 1,
                                            idem='ccc-short'))
    with pytest.raises(CustomerConsignmentError) as error:
        service.confirm(created['id'])
    assert error.value.rule == CC_STOCK_INSUFFICIENT
    assert _owned_balance(conn) == pytest.approx(OPENING_QTY)
    header = conn.execute(
        'SELECT status FROM customer_consignment_consumptions WHERE id = ?',
        [created['id']]).fetchone()
    assert header[0] == 'draft'


def test_confirm_rejects_price_missing():
    conn = _env()
    conn.execute('DELETE FROM rate_records')
    conn.commit()
    service = _service(conn)
    created = service.create_draft(_payload(qty=1, idem='ccc-noprice'))
    with pytest.raises(CustomerConsignmentError) as error:
        service.confirm(created['id'])
    assert error.value.rule == CC_PRICE_MISSING
    assert _owned_balance(conn) == pytest.approx(OPENING_QTY)


def test_confirm_rollback_keeps_price_snapshot_unwritten():
    """[TP-13] 过账失败整体回滚：header 仍 draft、库存不变、行价格未落库。"""
    conn = _env()
    service = _service(conn)
    created = service.create_draft(_payload(qty=OPENING_QTY + 1,
                                            idem='ccc-rollback'))
    with pytest.raises(CustomerConsignmentError) as error:
        service.confirm(created['id'])
    assert error.value.rule == CC_STOCK_INSUFFICIENT
    header = conn.execute(
        'SELECT status, confirmed_at FROM customer_consignment_consumptions '
        'WHERE id = ?', [created['id']]).fetchone()
    assert header[0] == 'draft'
    assert header[1] is None
    line = conn.execute(
        'SELECT unit_price, price_source, amount FROM '
        'customer_consignment_consumption_lines WHERE consumption_id = ?',
        [created['id']]).fetchone()
    assert not line[0]
    assert line[1] is None
    assert float(line[2] or 0) == pytest.approx(0)
    assert _owned_balance(conn) == pytest.approx(OPENING_QTY)


def test_confirm_rejects_customer_site_mismatch():
    conn = _env()
    service = _service(conn)
    created = service.create_draft(_payload(qty=1, idem='ccc-mismatch',
                                            customer_id=OTHER_CUSTOMER_ID))
    with pytest.raises(CustomerConsignmentError) as error:
        service.confirm(created['id'])
    assert error.value.rule == CC_CUSTOMER_MISMATCH


def test_confirm_is_idempotent():
    conn = _env()
    service = _service(conn)
    created = service.create_draft(_payload(qty=3, idem='ccc-idem'))

    first = service.confirm(created['id'])
    second = service.confirm(created['id'])

    assert first['idempotent'] is False
    assert second['idempotent'] is True
    assert _owned_balance(conn) == pytest.approx(OPENING_QTY - 3)
    event_key = 'ccc:%s:1' % created['id']
    assert _txn_count(conn, event_key) == 1


# ----------------------------------------------------------------------
# reverse
# ----------------------------------------------------------------------
def test_reverse_restores_stock():
    conn = _env()
    service = _service(conn)
    created = service.create_draft(_payload(qty=4, idem='ccc-rev'))
    service.confirm(created['id'])

    result = service.reverse(created['id'], '客户拒收', operator=9)

    assert result['status'] == 'reversed'
    assert _owned_balance(conn) == pytest.approx(OPENING_QTY)
    header = conn.execute(
        'SELECT reversed_by, reverse_reason FROM '
        'customer_consignment_consumptions WHERE id = ?',
        [created['id']]).fetchone()
    assert header[0] == 9
    assert header[1] == '客户拒收'
    rev_key = 'ccc:%s:1:rev' % created['id']
    assert _txn_count(conn, rev_key) == 1


def test_reverse_rejects_draft():
    conn = _env()
    service = _service(conn)
    created = service.create_draft(_payload(qty=1, idem='ccc-rev-draft'))
    with pytest.raises(CustomerConsignmentError) as error:
        service.reverse(created['id'], '草稿冲销')
    assert error.value.rule == CC_STATE_INVALID


def test_reverse_locked_when_invoiced():
    conn = _env()
    service = _service(conn)
    created = service.create_draft(_payload(qty=2, idem='ccc-invoiced'))
    service.confirm(created['id'])
    conn.execute(
        'CREATE TABLE doc_flow_edges (id TEXT, source_bo TEXT, source_id TEXT, '
        'source_item TEXT, target_bo TEXT, target_id TEXT, target_item TEXT, '
        'quantity REAL, amount REAL, rule_id TEXT, status TEXT)')
    line = conn.execute(
        'SELECT id FROM customer_consignment_consumption_lines '
        'WHERE consumption_id = ?', [created['id']]).fetchone()
    conn.execute(
        "INSERT INTO doc_flow_edges (id, source_bo, source_id, target_bo, "
        "target_id, quantity, rule_id, status) VALUES ('e1', ?, ?, "
        "'customer_invoice_line', '901', 2, "
        "'consignment_consumption_line_to_customer_invoice_line', 'active')",
        ['customer_consignment_consumption_line', str(line[0])])
    conn.commit()

    with pytest.raises(CustomerConsignmentError) as error:
        service.reverse(created['id'], '已开票')
    assert error.value.rule == CC_INVOICED_LOCKED
    assert _owned_balance(conn) == pytest.approx(OPENING_QTY - 2)


# ----------------------------------------------------------------------
# balance / create_draft 幂等
# ----------------------------------------------------------------------
def test_balance_aggregates_owned_stock_by_site():
    conn = _env()
    service = _service(conn)
    rows = service.balance(customer_id=CUSTOMER_ID)
    assert len(rows) == 1
    row = rows[0]
    assert row['customer_account_id'] == CUSTOMER_ID
    assert row['site_id'] == SITE_ID
    assert row['location_id'] == LOCATION_ID
    assert row['item_id'] == ITEM_ID
    assert row['qty'] == pytest.approx(OPENING_QTY)
    assert row['amount'] == 0.0


def test_create_draft_is_idempotent_by_key():
    conn = _env()
    service = _service(conn)
    first = service.create_draft(_payload(qty=1, idem='ccc-dup'))
    second = service.create_draft(_payload(qty=1, idem='ccc-dup'))
    assert first['id'] == second['id']
    assert second['idempotent'] is True
    total = conn.execute(
        'SELECT COUNT(*) FROM customer_consignment_consumptions').fetchone()[0]
    assert total == 1

    # 同一 source_ref 但不同幂等键由服务按 org:customer:type:ref 构造
    payload = _payload(qty=1, idem=None)
    payload['source_ref'] = 'DELIV-1'
    one = service.create_draft(payload)
    two = service.create_draft(payload)
    assert one['id'] == two['id']
    assert two['idempotent'] is True


# ----------------------------------------------------------------------
# 动作注册
# ----------------------------------------------------------------------
def test_register_actions_exposes_three_actions():
    from meta.services.customer_consignment_actions import (
        register_customer_consignment_actions)

    class _Registry:
        def __init__(self):
            self.calls = []

        def register(self, name, handler, **kwargs):
            self.calls.append((name, handler, kwargs))

    registry = _Registry()
    register_customer_consignment_actions(registry)
    by_name = {name: kwargs for name, _handler, kwargs in registry.calls}
    assert set(by_name) == {
        'customer_consignment_consumption.create',
        'customer_consignment_consumption.confirm',
        'customer_consignment_consumption.reverse',
        'customer_invoice.create_from_consumption',
    }
    assert by_name['customer_consignment_consumption.create'][
        'permission_required'] == 'customer_consignment_consumption:create'
    assert by_name['customer_consignment_consumption.confirm'][
        'permission_required'] == 'customer_consignment_consumption:confirm'
    assert by_name['customer_consignment_consumption.reverse'][
        'permission_required'] == 'customer_consignment_consumption:reverse'
    assert by_name['customer_consignment_consumption.confirm'][
        'object_type'] == 'customer_consignment_consumption'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
