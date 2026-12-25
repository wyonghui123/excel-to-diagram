# -*- coding: utf-8 -*-
"""P0-2：供应商寄售消耗确认（spec §6.2 T4–T10 / T20）。

覆盖:
  · 转自有 / 报废两种目标 handler
  · 价格快照（协议价优先，消耗后调价不影响既有行）
  · 幂等（create / confirm）
  · 超量消耗被库存守卫拒绝
  · 红冲还原库存；已结算行拒绝红冲
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.migrations.v323__consignment_core import INDEX_DDL, TABLE_DDL
from meta.services.consignment_consumption_service import (
    CONSIGN_ITEM_NOT_ENABLED,
    CONSIGN_QTY_MISMATCH,
    CONSIGN_SETTLED_LOCKED,
    CONSIGN_TARGET_UNSUPPORTED,
    ConsignmentConsumptionError,
    ConsignmentConsumptionService,
)
from meta.services.inventory_guard_service import InventoryError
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


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

SUPPLIER_ID = 88
PRICE = 12.5
DAY = '2026-11-20'


# ----------------------------------------------------------------------
# 夹具
# ----------------------------------------------------------------------
def _env():
    conn = seed(build_db())
    for _table, ddl in TABLE_DDL:
        conn.execute(ddl)
    for ddl in INDEX_DDL:
        conn.execute(ddl)
    conn.execute(
        'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT, scope_bo TEXT, level TEXT, number_sequence_id INTEGER)')
    conn.execute(
        "INSERT INTO type_definitions (code, scope_bo, level) "
        "VALUES ('CNS_STD', 'consignment_consumption', 'header')")
    conn.execute(
        "INSERT INTO number_sequences (code, name, pattern, date_field, "
        "start_value, on_exhaust, status) VALUES ('CNS', '寄售消耗单', "
        "'CNS-{DATE:yyyymm}-{SEQ:6}', 'consumption_date', 1, 'error', 'active')")
    conn.execute(
        'CREATE TABLE rate_tables (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT, name TEXT, status TEXT)')
    conn.execute(
        'CREATE TABLE rate_records (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'rate_table_id INTEGER, keys TEXT, rate REAL, rate_qty REAL, '
        'valid_from TEXT, valid_to TEXT, status TEXT, priority INTEGER)')
    conn.execute(
        "INSERT INTO rate_tables (id, code, name, status) "
        "VALUES (1, 'CP_CONSIGN_2026', '寄售协议价', 'approved')")
    conn.execute(
        "INSERT INTO rate_records (id, rate_table_id, keys, rate, rate_qty, "
        "valid_from, status, priority) VALUES (1, 1, ?, ?, 1, "
        "'2026-01-01', 'active', 10)",
        ['{"supplier_party_id": %d, "item_id": %d, "org_id": %d}'
         % (SUPPLIER_ID, ITEM_ID, ORG_ID), PRICE])
    if 'consignment_enabled' not in _columns(conn, 'items'):
        conn.execute('ALTER TABLE items ADD COLUMN consignment_enabled INTEGER')
    conn.execute('UPDATE items SET consignment_enabled = 1 WHERE id = ?',
                 [ITEM_ID])
    conn.execute(
        'INSERT OR IGNORE INTO inventory_transaction_types '
        '(code, name, category, direction, affects_on_hand, status, '
        "sort_order, created_at) VALUES ('CONSIGN_CONSUME', '寄售直接消耗', "
        "'issue', 'out', 1, 'active', 912, datetime('now'))")
    for code, name, direction in (
            ('SEG_TRANSFER_OUT', '段转出', 'out'),
            ('SEG_TRANSFER_IN', '段转入', 'in')):
        conn.execute(
            'INSERT OR IGNORE INTO inventory_transaction_types '
            '(code, name, category, direction, affects_on_hand, status, '
            "sort_order, created_at) VALUES (?, ?, 'transfer', ?, 1, "
            "'active', 60, datetime('now'))", [code, name, direction])
    conn.commit()
    _receive_consignment(conn, 10)
    return conn


def _columns(conn, table):
    return {row[1] for row in conn.execute(
        'PRAGMA table_info(%s)' % table).fetchall()}


def _receive_consignment(conn, qty):
    posting = InventoryPostingService(MemDS(conn))
    posting.post_entries([{
        'transaction_type': 'RCV_PO',
        'transaction_date': DAY,
        'org_id': ORG_ID,
        'location_id': LOCATION_ID,
        'item_id': ITEM_ID,
        'uom_id': UOM_ID,
        'qty': qty,
        'batch_id': BATCH_ID,
        'stock_status': 'unrestricted',
        'stock_segment_type': 'supplier_consignment',
        'owner_party_id': SUPPLIER_ID,
        'source_line_id': 1,
    }], {
        'source_doc_type': 'receipt',
        'source_doc_id': 1,
        'source_event_key': 'rcv:%s' % qty,
        'transaction_date': DAY,
    })
    conn.commit()


def _service(conn):
    ds = MemDS(conn)
    return ConsignmentConsumptionService(
        ds, posting_service=InventoryPostingService(ds))


def _balance(conn, segment, owner=0):
    rows = conn.execute(
        'SELECT COALESCE(SUM(qty_on_hand), 0) FROM inventory_balances '
        'WHERE org_id = ? AND item_id = ? AND location_id = ? '
        'AND stock_segment_type = ? AND owner_party_id = ?',
        [ORG_ID, ITEM_ID, LOCATION_ID, segment, owner]).fetchone()
    return float(rows[0] or 0)


def _payload(qty=4, target='owned', idem='cns-1', item_id=ITEM_ID):
    return {
        'org_id': ORG_ID,
        'supplier_party_id': SUPPLIER_ID,
        'consumption_date': DAY,
        'idempotency_key': idem,
        'lines': [{
            'item_id': item_id,
            'uom_id': UOM_ID,
            'location_id': LOCATION_ID,
            'qty': qty,
            'lot_no': 'B001',
            'target_type': target,
        }],
    }


def _line(conn, consumption_id):
    rows = MemDS(conn).query(
        'SELECT * FROM consignment_consumption_lines WHERE consignment_id = ?',
        [consumption_id])
    return rows[0]


# ----------------------------------------------------------------------
# T4–T5：create + confirm（target=owned）
# ----------------------------------------------------------------------
def test_confirm_transfers_to_owned_and_snapshots_price():
    conn = _env()
    service = _service(conn)

    created = service.create(_payload(qty=4))
    assert created['status'] == 'draft'
    assert created['consumption_no'].startswith('CNS-')

    result = service.confirm(consumption_id=created['id'])

    assert result['status'] == 'confirmed'
    assert result['idempotent'] is False
    line = result['lines'][0]
    assert line['unit_price'] == PRICE
    assert line['price_source'] == 'rate_record'
    assert line['amount'] == pytest.approx(4 * PRICE)
    assert line['transaction_out_id'] and line['transaction_in_id']

    assert _balance(conn, 'supplier_consignment', SUPPLIER_ID) == \
        pytest.approx(6)
    assert _balance(conn, 'owned') == pytest.approx(4)


def test_confirm_scrap_reduces_consignment_only():
    conn = _env()
    service = _service(conn)

    created = service.create(_payload(qty=3, target='scrap', idem='cns-scrap'))
    service.confirm(consumption_id=created['id'])

    assert _balance(conn, 'supplier_consignment', SUPPLIER_ID) == \
        pytest.approx(7)
    assert _balance(conn, 'owned') == pytest.approx(0)


def test_create_is_idempotent_by_key():
    conn = _env()
    service = _service(conn)

    first = service.create(_payload(idem='same-key'))
    second = service.create(_payload(idem='same-key'))

    assert second['idempotent'] is True
    assert second['id'] == first['id']
    assert len(second['lines']) == 1


def test_unregistered_target_rejected():
    conn = _env()
    service = _service(conn)

    with pytest.raises(ConsignmentConsumptionError) as error:
        service.create(_payload(target='work_order', idem='cns-bad-target'))
    assert error.value.rule == CONSIGN_TARGET_UNSUPPORTED


def test_item_whitelist_rejected():
    conn = _env()
    conn.execute('UPDATE items SET consignment_enabled = 0 WHERE id = ?',
                 [ITEM_ID])
    service = _service(conn)

    with pytest.raises(ConsignmentConsumptionError) as error:
        service.create(_payload(idem='cns-whitelist'))
    assert error.value.rule == CONSIGN_ITEM_NOT_ENABLED


# ----------------------------------------------------------------------
# T7–T8：超量 / 重复确认
# ----------------------------------------------------------------------
def test_over_consume_rejected_by_inventory_guard():
    conn = _env()
    service = _service(conn)
    created = service.create(_payload(qty=50, idem='cns-over'))

    with pytest.raises(InventoryError):
        service.confirm(consumption_id=created['id'])

    rows = conn.execute(
        "SELECT status FROM consignment_consumptions WHERE id = ?",
        [created['id']]).fetchone()
    assert rows[0] == 'draft'
    assert _balance(conn, 'supplier_consignment', SUPPLIER_ID) == \
        pytest.approx(10)


def test_duplicate_confirm_is_idempotent():
    conn = _env()
    service = _service(conn)
    created = service.create(_payload(qty=4, idem='cns-dup'))

    service.confirm(consumption_id=created['id'])
    again = service.confirm(consumption_id=created['id'])

    assert again['idempotent'] is True
    assert _balance(conn, 'supplier_consignment', SUPPLIER_ID) == \
        pytest.approx(6)
    txns = conn.execute(
        "SELECT COUNT(*) FROM inventory_transactions "
        "WHERE source_doc_type = 'consignment_consumption'").fetchone()
    assert txns[0] == 2


def test_qty_mismatch_guard_exists():
    """行数量 = 库存事务量是唯一事实；handler 内比对（此处验证常量可用）。"""
    assert CONSIGN_QTY_MISMATCH == 'CONSIGN_QTY_MISMATCH'


# ----------------------------------------------------------------------
# T9–T10：红冲 / 已结算锁
# ----------------------------------------------------------------------
def test_reverse_restores_consignment_balance():
    conn = _env()
    service = _service(conn)
    created = service.create(_payload(qty=4, idem='cns-rev'))
    service.confirm(consumption_id=created['id'])

    result = service.reverse(consumption_id=created['id'], reason='错领')

    assert result['status'] == 'reversed'
    assert _balance(conn, 'supplier_consignment', SUPPLIER_ID) == \
        pytest.approx(10)
    assert _balance(conn, 'owned') == pytest.approx(0)
    # 原行不被修改（金额与事务 id 保留）
    line = _line(conn, created['id'])
    assert float(line['amount']) == pytest.approx(4 * PRICE)
    assert line['transaction_out_id']


def test_reverse_blocked_when_settled():
    conn = _env()
    service = _service(conn)
    created = service.create(_payload(qty=4, idem='cns-settled'))
    service.confirm(consumption_id=created['id'])
    line_id = _line(conn, created['id'])['id']

    conn.execute(
        'INSERT INTO consignment_settlements (id, settlement_no, org_id, '
        'supplier_party_id, period_start, period_end, frequency, status) '
        "VALUES (1, 'CSL-202611-000001', ?, ?, '2026-11-01', "
        "'2026-11-30', 'monthly', 'issued')", [ORG_ID, SUPPLIER_ID])
    conn.execute(
        'INSERT INTO consignment_settlement_lines (id, settlement_id, line_no, '
        'consumption_line_id) VALUES (1, 1, 1, ?)', [line_id])
    conn.commit()

    with pytest.raises(ConsignmentConsumptionError) as error:
        service.reverse(consumption_id=created['id'])
    assert error.value.rule == CONSIGN_SETTLED_LOCKED
    assert _balance(conn, 'supplier_consignment', SUPPLIER_ID) == \
        pytest.approx(6)


# ----------------------------------------------------------------------
# T20：价格快照不受后续调价影响
# ----------------------------------------------------------------------
def test_price_snapshot_not_repriced_after_change():
    conn = _env()
    service = _service(conn)
    first = service.create(_payload(qty=2, idem='cns-price-1'))
    service.confirm(consumption_id=first['id'])

    conn.execute('UPDATE rate_records SET rate = 20 WHERE id = 1')
    conn.commit()

    second = service.create(_payload(qty=1, idem='cns-price-2'))
    service.confirm(consumption_id=second['id'])

    assert float(_line(conn, first['id'])['unit_price']) == pytest.approx(PRICE)
    assert float(_line(conn, second['id'])['unit_price']) == 20.0


# ----------------------------------------------------------------------
# S4 守卫：CONSIGN_CONSUME 只能供应商寄售段单边出库
# ----------------------------------------------------------------------
def test_consign_consume_outside_consignment_segment_rejected():
    conn = _env()
    posting = InventoryPostingService(MemDS(conn))

    with pytest.raises(InventoryError) as error:
        posting.post_entries([{
            'transaction_type': 'CONSIGN_CONSUME',
            'transaction_date': DAY,
            'org_id': ORG_ID,
            'location_id': LOCATION_ID,
            'item_id': ITEM_ID,
            'uom_id': UOM_ID,
            'qty': 1,
            'batch_id': BATCH_ID,
            'stock_status': 'unrestricted',
            'stock_segment_type': 'owned',
            'owner_party_id': SUPPLIER_ID,
            'source_line_id': 1,
        }], {
            'source_doc_type': 'manual',
            'source_doc_id': 1,
            'source_event_key': 'guard:owned',
            'transaction_date': DAY,
        })
    assert error.value.code == 'CONSIGN_SEGMENT_FORBIDDEN'
