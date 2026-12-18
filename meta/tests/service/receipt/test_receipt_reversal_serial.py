# -*- coding: utf-8 -*-
"""收货红冲的序列号回退（M4 T-19 / T-20）。

口径：
  · 标准收货红冲：receive 事件回退为 defined，清空库位与批次，保留原 link；
  · 序列已被后续单据占用（状态非 in_stores）：整单阻断
    （rule=SERIAL_NOT_AVAILABLE），无部分回滚；
  · 未启用序列号台账：红冲照常执行，序列面为空操作。
"""

import importlib
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.receipt_service import ReceiptError, ReceiptService
from meta.services.serial_number_service import SerialNumberService
from meta.tests import inventory_test_doubles as inv
from meta.tests import receipt_test_doubles as rt


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

DOC_TYPE_STD = 1
RECEIPT_QTY = 10.0
SERIAL_NO = 'SN-RCV-1'

_SERIAL_MIGRATION = importlib.import_module(
    'meta.migrations.v202__serial_number_model')


def _svc(conn):
    return ReceiptService(rt.MemDS(conn))


def _seeded():
    conn = rt.seeded_db()
    inv.install_inventory(conn, enable=True)
    rt.add_item(conn, item_id=inv.ITEM_ID, base_uom=inv.UOM_ID)
    rt.add_uom(conn, uom_id=inv.UOM_ID)
    conn.commit()
    return conn


def _posted(conn):
    receipt = _svc(conn).create_receipt(
        {'document_type_id': DOC_TYPE_STD, 'receipt_date': '2026-11-01',
         'source_doc_id': 1, 'inventory_org_id': inv.OTHER_ORG_ID,
         'deliver_to_location_id': inv.OTHER_LOCATION_ID},
        [{'schedule_id': 1, 'qty_received': RECEIPT_QTY}])
    _svc(conn).post(receipt['id'])
    return receipt


def _seed_receive_serial(conn, receipt_id, usage_status='in_stores'):
    """补序列号台账：一条 in_stores 序列 + 收货 receive 事件（挂入库事务）。"""
    for _table, ddl in _SERIAL_MIGRATION.TABLES:
        conn.executescript(ddl)
    for column in ('serial_tracked', 'require_on_receipt', 'require_on_issue'):
        conn.execute('ALTER TABLE items ADD COLUMN %s INTEGER DEFAULT 0'
                     % column)
    conn.execute('UPDATE items SET serial_tracked = 1 WHERE id = ?',
                 [inv.ITEM_ID])
    txn = conn.execute(
        'SELECT id FROM inventory_transactions WHERE source_event_key = ?',
        ['receipt:%s:post' % receipt_id]).fetchone()
    line_id = conn.execute(
        'SELECT id FROM receipt_lines WHERE receipt_id = ?',
        [receipt_id]).fetchone()[0]
    conn.execute(
        'INSERT INTO serial_numbers (item_id, org_id, serial_no, batch_id, '
        'usage_status, quality_status, source_type, source_doc_type, '
        'source_doc_id, current_location_id) '
        "VALUES (?, ?, ?, ?, ?, 'unrestricted', 'received', 'receipt', ?, ?)",
        [inv.ITEM_ID, inv.OTHER_ORG_ID, SERIAL_NO, inv.BATCH_ID, usage_status,
         receipt_id, inv.OTHER_LOCATION_ID])
    serial_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
    conn.execute(
        'INSERT INTO document_serial_links (doc_type, doc_id, line_id, '
        "serial_id, direction) VALUES ('receipt', ?, ?, ?, 'in')",
        [receipt_id, line_id, serial_id])
    conn.execute(
        'INSERT INTO serial_transactions (serial_id, inventory_transaction_id, '
        'txn_type, txn_date, org_to_id, location_to_id, batch_to_id, '
        'usage_from, usage_to, doc_type, doc_id, line_id, created_at) '
        "VALUES (?, ?, 'receive', '2026-11-01 09:00:00', ?, ?, ?, 'defined', "
        "'in_stores', 'receipt', ?, ?, '2026-11-01 09:00:00')",
        [serial_id, txn[0], inv.OTHER_ORG_ID, inv.OTHER_LOCATION_ID,
         inv.BATCH_ID, receipt_id, line_id])
    conn.commit()
    return serial_id


def _serial(conn, serial_id):
    return rt.MemDS(conn).query(
        'SELECT * FROM serial_numbers WHERE id = ?', [serial_id])[0]


def test_reverse_receipt_returns_serial_to_defined():
    conn = _seeded()
    receipt = _posted(conn)
    serial_id = _seed_receive_serial(conn, receipt['id'])

    _svc(conn).reverse(receipt['id'])

    serial = _serial(conn, serial_id)
    assert serial['usage_status'] == 'defined'
    assert serial['current_location_id'] is None
    assert serial['batch_id'] is None
    links = rt.MemDS(conn).query(
        "SELECT * FROM document_serial_links WHERE serial_id = ? "
        "AND doc_type = 'receipt'", [serial_id])
    assert len(links) == 1  # 原 link 不删除（D13）
    adjust = rt.MemDS(conn).query(
        'SELECT * FROM serial_transactions WHERE serial_id = ? '
        "AND txn_type = 'adjust'", [serial_id])
    assert len(adjust) == 1
    assert adjust[0]['usage_from'] == 'in_stores'
    assert adjust[0]['usage_to'] == 'defined'


def test_receive_reversal_blocks_when_serial_already_shipped():
    conn = _seeded()
    receipt = _posted(conn)
    serial_id = _seed_receive_serial(conn, receipt['id'],
                                     usage_status='shipped')

    with pytest.raises(ReceiptError) as exc:
        _svc(conn).reverse(receipt['id'])
    assert getattr(exc.value, 'rule', None) == 'SERIAL_NOT_AVAILABLE'

    # 整单回滚：原单未被置 reversed、未生成红字单、序列状态不变
    header = rt.MemDS(conn).query(
        'SELECT * FROM receipts WHERE id = ?', [receipt['id']])[0]
    assert header['status'] == 'posted'
    reds = rt.MemDS(conn).query(
        'SELECT * FROM deliveries WHERE reversal_of_id = ?', [receipt['id']])
    assert reds == []
    assert _serial(conn, serial_id)['usage_status'] == 'shipped'


def test_receive_reversal_direct_service_clears_location_and_batch():
    conn = _seeded()
    receipt = _posted(conn)
    serial_id = _seed_receive_serial(conn, receipt['id'])
    txn_id = conn.execute(
        'SELECT id FROM inventory_transactions WHERE source_event_key = ?',
        ['receipt:%s:post' % receipt['id']]).fetchone()[0]

    result = SerialNumberService(rt.MemDS(conn)).reverse_serial_event(txn_id)

    assert result['reversed'] == 1
    serial = _serial(conn, serial_id)
    assert serial['usage_status'] == 'defined'
    assert serial['current_location_id'] is None
    assert serial['batch_id'] is None


def test_reverse_receipt_without_serial_ledger_keeps_working():
    conn = _seeded()  # 不建序列号三表
    receipt = _posted(conn)

    result = _svc(conn).reverse(receipt['id'])

    assert result['status'] == 'reversed'
    assert result['reversal_receipt_id']