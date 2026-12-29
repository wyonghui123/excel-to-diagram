# -*- coding: utf-8 -*-
"""T19 退货生命周期：receive / inspect / post_disposition / cancel。

基于 inventory_test_doubles 的内存 SQLite，走真实库存过账服务：
覆盖收货只写 arrived、检验拒收、部分回库+部分报废、幂等、累计上限、
repair 入 blocked、cancel 释放授权等口径。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import sales_order_return_actions as sar
from meta.tests import inventory_test_doubles as inv
from meta.tests.shared.mocks import MemDataSource

RETURN_TYPE_ID = 501
STANDARD_TYPE_ID = 502
ORDER_ID = 101
STANDARD_ORDER_ID = 102
CREDIT_ONLY_ORDER_ID = 103
LINE_ID = 201
OPEN_LINE_ID = 202
DELIVERY_ID = 301

_SALES_SCHEMA = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    level TEXT,
    scope_bo TEXT,
    document_category TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE sales_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT,
    document_type_id INTEGER,
    status TEXT DEFAULT 'draft',
    refund_mode TEXT,
    org_id INTEGER,
    default_inventory_location_id INTEGER,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    line_no TEXT,
    item_id INTEGER,
    uom_id INTEGER,
    qty REAL,
    qty_authorized REAL,
    status TEXT DEFAULT 'confirmed',
    plant_location_id INTEGER,
    inventory_disposition TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE deliveries (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    doc_type TEXT,
    status TEXT DEFAULT 'open',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE delivery_lines (
    id INTEGER PRIMARY KEY,
    delivery_id INTEGER,
    order_line_id INTEGER,
    arrived_qty REAL DEFAULT 0,
    rejected_qty REAL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""

_RETURN_TYPES = (
    ('RETURN_IN', '退货入库', 'receipt', 'in'),
    ('SCRAP', '报废', 'issue', 'out'),
    ('STATUS_TRANSFER_OUT', '状态转出', 'transfer', 'out'),
    ('STATUS_TRANSFER_IN', '状态转入', 'transfer', 'in'),
    ('RETURN_TO_VENDOR', '退供应商', 'issue', 'out'),
)


def _install_sales_schema(conn):
    conn.executescript(_SALES_SCHEMA)
    for code, name, category, direction in _RETURN_TYPES:
        conn.execute(
            'INSERT OR IGNORE INTO inventory_transaction_types '
            '(code, name, category, direction, affects_on_hand, status, '
            'sort_order, created_at) '
            "VALUES (?, ?, ?, ?, 1, 'active', 0, datetime('now'))",
            [code, name, category, direction])
    conn.executemany(
        'INSERT INTO type_definitions (id, code, name, level, scope_bo, '
        'document_category) VALUES (?, ?, ?, ?, ?, ?)',
        [(RETURN_TYPE_ID, 'RE', '退货订单', 'header', 'sales_order', 'return'),
         (STANDARD_TYPE_ID, 'SO', '标准订单', 'header', 'sales_order',
          'standard')])
    conn.executemany(
        'INSERT INTO sales_orders (id, order_no, document_type_id, status, '
        'refund_mode, org_id, default_inventory_location_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        [(ORDER_ID, 'SO-RET-101', RETURN_TYPE_ID, 'confirmed', 'physical',
          inv.ORG_ID, inv.LOCATION_ID),
         (STANDARD_ORDER_ID, 'SO-102', STANDARD_TYPE_ID, 'confirmed',
          'physical', inv.ORG_ID, inv.LOCATION_ID),
         (CREDIT_ONLY_ORDER_ID, 'SO-RET-103', RETURN_TYPE_ID, 'confirmed',
          'credit_only', inv.ORG_ID, inv.LOCATION_ID)])
    conn.executemany(
        'INSERT INTO sales_order_lines (id, order_id, line_no, item_id, '
        'uom_id, qty, qty_authorized, status, plant_location_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [(LINE_ID, ORDER_ID, '0001', inv.ITEM_ID, inv.UOM_ID, 5, 5,
          'confirmed', inv.LOCATION_ID),
         (OPEN_LINE_ID, ORDER_ID, '0002', inv.ITEM_ID, inv.UOM_ID, 3, None,
          'confirmed', inv.LOCATION_ID)])
    conn.execute(
        "INSERT INTO deliveries (id, order_id, doc_type, status) "
        "VALUES (?, ?, 'sales_return', 'open')", [DELIVERY_ID, ORDER_ID])
    conn.executemany(
        'INSERT INTO delivery_lines (id, delivery_id, order_line_id) '
        'VALUES (?, ?, ?)',
        [(401, DELIVERY_ID, LINE_ID), (402, DELIVERY_ID, OPEN_LINE_ID)])


@pytest.fixture
def conn(monkeypatch):
    db = inv.seed()
    _install_sales_schema(db)
    monkeypatch.setattr(sar, '_get_data_source', lambda: MemDataSource(db))
    monkeypatch.setattr(sar, 'inject_user_context', lambda *a, **k: False)
    monkeypatch.setattr(sar, '_posting_service',
                        lambda ds: inv.posting_service(db))
    return db


def _rows(conn, sql, params=None):
    return MemDataSource(conn).query(sql, params or [])


def _row(conn, sql, params=None):
    return _rows(conn, sql, params)[0]


def _receive(lines=None, **extra):
    params = {'order_id': ORDER_ID,
              'lines': lines or [{'line_id': LINE_ID, 'qty': 5}]}
    params.update(extra)
    return sar.receive_return_handler(params)


def _inspect(lines):
    return sar.inspect_return_handler({'order_id': ORDER_ID, 'lines': lines})


def _post(lines, **extra):
    params = {'order_id': ORDER_ID, 'lines': lines}
    params.update(extra)
    return sar.post_disposition_handler(params)


def _balance(conn, status='unrestricted'):
    rows = _rows(conn, 'SELECT qty_on_hand FROM inventory_balances '
                       'WHERE stock_status = ?', [status])
    return float(rows[0]['qty_on_hand']) if rows else 0.0


def _tx_count(conn):
    return len(_rows(conn, 'SELECT id FROM inventory_transactions'))


# ---------------- receive ----------------

def test_receive_updates_arrived_without_touching_inventory(conn):
    result = _receive()

    assert result['success'] is True
    line = _row(conn, 'SELECT arrived_qty FROM delivery_lines WHERE id = 401')
    assert line['arrived_qty'] == 5.0
    assert _tx_count(conn) == 0
    assert _balance(conn) == 0.0


def test_receive_backfills_null_authorization(conn):
    result = _receive([{'line_id': OPEN_LINE_ID, 'qty': 3}])

    assert result['success'] is True
    line = _row(conn,
                'SELECT qty_authorized FROM sales_order_lines WHERE id = ?',
                [OPEN_LINE_ID])
    assert line['qty_authorized'] == 3.0


def test_receive_rejects_over_authorization(conn):
    result = _receive([{'line_id': LINE_ID, 'qty': 6}])

    assert result['success'] is False
    assert result['code'] == 'RET_RECEIVE_EXCEEDS_AUTHORIZED'
    line = _row(conn, 'SELECT arrived_qty FROM delivery_lines WHERE id = 401')
    assert line['arrived_qty'] == 0.0


def test_receive_rolls_back_all_lines_when_one_fails(conn):
    result = _receive([{'line_id': LINE_ID, 'qty': 5},
                       {'line_id': OPEN_LINE_ID, 'qty': 4}])

    assert result['success'] is False
    assert result['code'] == 'RET_RECEIVE_EXCEEDS_AUTHORIZED'
    rows = _rows(conn, 'SELECT id, arrived_qty FROM delivery_lines '
                       'ORDER BY id')
    assert [row['arrived_qty'] for row in rows] == [0.0, 0.0]


def test_receive_rejects_non_return_order(conn):
    result = sar.receive_return_handler({
        'order_id': STANDARD_ORDER_ID,
        'lines': [{'line_id': LINE_ID, 'qty': 1}]})

    assert result['success'] is False
    assert result['code'] == 'RET_NOT_RETURN_ORDER'


def test_receive_requires_return_delivery(conn):
    result = _receive(delivery_id=999)

    assert result['success'] is False
    assert result['code'] == 'RET_DELIVERY_NOT_FOUND'


def test_receive_rejects_credit_only_order(conn):
    result = sar.receive_return_handler({
        'order_id': CREDIT_ONLY_ORDER_ID,
        'lines': [{'line_id': LINE_ID, 'qty': 1}]})

    assert result['success'] is False
    assert result['code'] == 'RET_CREDIT_ONLY_NO_RECEIVE'


# ---------------- inspect ----------------

def test_inspect_records_rejected_and_derives_accepted(conn):
    _receive()

    result = _inspect([{'line_id': LINE_ID, 'rejected_qty': 2}])

    assert result['success'] is True
    assert result['data']['lines'][0]['accepted_qty'] == 3.0
    line = _row(conn, 'SELECT rejected_qty FROM delivery_lines WHERE id = 401')
    assert line['rejected_qty'] == 2.0
    order_line = _row(conn,
                      'SELECT inventory_disposition FROM sales_order_lines '
                      'WHERE id = ?', [LINE_ID])
    assert order_line['inventory_disposition'] == 'pending'


def test_inspect_accepts_accepted_qty_shape(conn):
    _receive()

    result = _inspect([{'line_id': LINE_ID, 'accepted_qty': 3}])

    assert result['success'] is True
    assert result['data']['lines'][0]['rejected_qty'] == 2.0


def test_inspect_rejects_more_than_received(conn):
    _receive()

    result = _inspect([{'line_id': LINE_ID, 'rejected_qty': 6}])

    assert result['success'] is False
    assert result['code'] == 'RET_INSPECT_QTY_INVALID'
    line = _row(conn, 'SELECT rejected_qty FROM delivery_lines WHERE id = 401')
    assert line['rejected_qty'] == 0.0


# ---------------- post_disposition ----------------

def test_post_partial_restock_and_scrap(conn):
    _receive()
    _inspect([{'line_id': LINE_ID, 'rejected_qty': 1}])

    result = _post([{'line_id': LINE_ID, 'disposition': 'restock', 'qty': 3},
                    {'line_id': LINE_ID, 'disposition': 'scrap', 'qty': 1}])

    assert result['success'] is True, result
    assert result['data']['created'] == 2
    assert _balance(conn) == 2.0
    rows = _rows(conn, 'SELECT remark, direction '
                       'FROM inventory_transactions ORDER BY id')
    assert {row['remark'] for row in rows} == {
        'return_disposition=restock;so_line=201',
        'return_disposition=scrap;so_line=201'}
    assert sorted(row['direction'] for row in rows) == ['in', 'out']


def test_post_rejects_exceeding_accepted(conn):
    _receive()
    _inspect([{'line_id': LINE_ID, 'rejected_qty': 1}])

    result = _post([{'line_id': LINE_ID, 'disposition': 'restock', 'qty': 5}])

    assert result['success'] is False
    assert result['code'] == 'RET_DISPOSITION_EXCEEDED'
    assert _tx_count(conn) == 0


def test_post_requires_accepted_quantity(conn):
    result = _post([{'line_id': LINE_ID, 'disposition': 'restock', 'qty': 1}])

    assert result['success'] is False
    assert result['code'] == 'RET_DISPOSITION_NO_ACCEPTED'


def test_post_rejects_unknown_disposition(conn):
    result = _post([{'line_id': LINE_ID, 'disposition': 'melt', 'qty': 1}])

    assert result['success'] is False
    assert result['code'] == 'RET_DISPOSITION_INVALID'


def test_post_rejects_closed_line(conn):
    conn.execute("UPDATE sales_order_lines SET status = 'closed' WHERE id = ?",
                 [LINE_ID])

    result = _post([{'line_id': LINE_ID, 'disposition': 'restock', 'qty': 1}])

    assert result['success'] is False
    assert result['code'] == 'RET_LINE_CLOSED'


def test_post_is_idempotent_per_event_key(conn):
    _receive()
    _inspect([{'line_id': LINE_ID, 'rejected_qty': 0}])
    lines = [{'line_id': LINE_ID, 'disposition': 'restock', 'qty': 2}]

    first = _post(lines, event_key='evt-1')
    second = _post(lines, event_key='evt-1')

    assert first['success'] is True and first['data']['created'] == 1, first
    assert second['success'] is True
    assert second['data']['created'] == 0
    assert second['data']['existing'] == 1
    assert _balance(conn) == 2.0
    assert _tx_count(conn) == 1


def test_post_return_to_customer_is_net_zero_and_counted(conn):
    # 出库腿要求货物已在库，先预置 2（与 repair 用例同口径）
    svc = inv.posting_service(conn)
    svc.post_entries([{'transaction_type': 'RCV_PO',
               'transaction_date': '2026-12-01',
               'org_id': inv.ORG_ID,
               'location_id': inv.LOCATION_ID,
               'item_id': inv.ITEM_ID,
               'uom_id': inv.UOM_ID,
               'qty': 2.0,
               'source_line_id': 1}],
             {'source_event_key': 'seed:1',
              'source_doc_type': 'receipt',
              'source_doc_id': 1,
              'transaction_date': '2026-12-01'})
    _receive([{'line_id': LINE_ID, 'qty': 2}])
    _inspect([{'line_id': LINE_ID, 'rejected_qty': 0}])

    result = _post([{'line_id': LINE_ID,
                     'disposition': 'return_to_customer', 'qty': 2}])

    assert result['success'] is True, result
    assert result['data']['created'] == 2
    # 退回客户：out 2 + in 2（同为 unrestricted）→ 净零，保持预置量
    assert _balance(conn) == 2.0

    again = _post([{'line_id': LINE_ID,
                    'disposition': 'return_to_customer', 'qty': 1}],
                  event_key='evt-2')
    assert again['success'] is False
    assert again['code'] == 'RET_DISPOSITION_EXCEEDED'


def test_post_repair_moves_to_blocked(conn):
    svc = inv.posting_service(conn)
    svc.post_entries([{'transaction_type': 'RCV_PO',
               'transaction_date': '2026-12-01',
               'org_id': inv.ORG_ID,
               'location_id': inv.LOCATION_ID,
               'item_id': inv.ITEM_ID,
               'uom_id': inv.UOM_ID,
               'qty': 3.0,
               'source_line_id': 1}],
             {'source_event_key': 'seed:1',
              'source_doc_type': 'receipt',
              'source_doc_id': 1,
              'transaction_date': '2026-12-01'})
    _receive([{'line_id': LINE_ID, 'qty': 2}])
    _inspect([{'line_id': LINE_ID, 'rejected_qty': 0}])

    result = _post([{'line_id': LINE_ID, 'disposition': 'repair', 'qty': 2}])

    assert result['success'] is True, result
    assert result['data']['created'] == 2
    assert _balance(conn, 'unrestricted') == 1.0
    assert _balance(conn, 'blocked') == 2.0


# ---------------- cancel ----------------

def test_cancel_releases_open_line(conn):
    result = sar.cancel_return_handler({
        'order_id': ORDER_ID, 'line_ids': [OPEN_LINE_ID]})

    assert result['success'] is True
    assert result['data']['released_qty_total'] == 3.0
    line = _row(conn, 'SELECT qty_authorized, status FROM sales_order_lines '
                      'WHERE id = ?', [OPEN_LINE_ID])
    assert line['qty_authorized'] == 0.0
    assert line['status'] == 'closed'


def test_cancel_all_open_lines(conn):
    result = sar.cancel_return_handler({'order_id': ORDER_ID})

    assert result['success'] is True
    assert result['data']['released_qty_total'] == 8.0
    rows = _rows(conn, 'SELECT status FROM sales_order_lines WHERE order_id = ?',
                 [ORDER_ID])
    assert {row['status'] for row in rows} == {'closed'}


def test_cancel_rejects_received_line(conn):
    _receive([{'line_id': LINE_ID, 'qty': 1}])

    result = sar.cancel_return_handler({
        'order_id': ORDER_ID, 'line_ids': [LINE_ID]})

    assert result['success'] is False
    assert result['code'] == 'RET_LINE_RECEIVED'
    line = _row(conn, 'SELECT status FROM sales_order_lines WHERE id = ?',
                [LINE_ID])
    assert line['status'] == 'confirmed'
# --- P2 PG 兼容（批 61）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
