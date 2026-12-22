# ALLOW_RAW_SQL: 迁移测试需播种发票/发货数据并对照旧 SQL 口径
"""v420 销售待开票台账视图：结构与旧口径逐单等价。

覆盖：
  - S1 订单行直开（draft / submitted / posted / cancelled）
  - S3 发货行归因（shipment_line_id）
  - S2 计划行（billing_schedule）不污染订单行口径
  - 退货贷项（posted 冲减 / reversed 只计 returned）与 ABS 口径
  - S4 寄售消耗行 order_line_id 必须为 NULL
"""

import sqlite3

from meta.migrations import v420__sales_uninvoiced_view as v420
from meta.tests.factories import _customer_invoice_helpers as h

#: 生产环境已有、夹具未建的旁支表（按被视图引用的列最小化）
_EXTRA_DDL = """
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY,
    delivery_no VARCHAR(30),
    order_id INTEGER,
    doc_type VARCHAR(20),
    status VARCHAR(20),
    org_id INTEGER,
    planned_date DATE,
    shipped_at DATETIME,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS customer_consignment_consumptions (
    id INTEGER PRIMARY KEY,
    consumption_no VARCHAR(30),
    customer_account_id INTEGER,
    org_id INTEGER,
    tenant_id INTEGER DEFAULT 1,
    status VARCHAR(20) DEFAULT 'confirmed',
    consumption_date DATE
);
CREATE TABLE IF NOT EXISTS customer_consignment_consumption_lines (
    id INTEGER PRIMARY KEY,
    consumption_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    qty NUMERIC(18,4),
    unit_price NUMERIC(18,6),
    price_source VARCHAR(16) DEFAULT 'manual'
);
"""


def _add_invoice(conn, invoice_id, invoice_no, status):
    conn.execute(
        'INSERT INTO customer_invoices '
        '(id, invoice_no, document_type_id, invoice_date, status, '
        ' customer_account_id, currency_id, org_id) '
        'VALUES (?, ?, 1, ?, ?, ?, ?, ?)',
        [invoice_id, invoice_no, h.INVOICE_DATE, status,
         h.CUSTOMER_ID, h.CURRENCY_ID, h.ORG_ID])


def _add_line(conn, invoice_id, line_no, source_doc_type, qty, *,
              shipment_line_id=None, schedule_id=None, order_line_id=None,
              source_doc_id=None, source_line_id=None):
    conn.execute(
        'INSERT INTO customer_invoice_lines '
        '(invoice_id, line_no, line_type_id, source_doc_type, source_doc_id, '
        ' source_line_id, shipment_line_id, schedule_id, order_line_id, '
        ' item_id, description, uom_id, qty, unit_price, tax_code_id, '
        ' tax_rate_percent) '
        'VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, 511, ?, 21, ?, 100, 31, 13.0)',
        [invoice_id, line_no, source_doc_type, source_doc_id, source_line_id,
         shipment_line_id, schedule_id, order_line_id, 'L%d' % line_no, qty])


def _seed(conn):
    conn.executescript(_EXTRA_DDL)
    conn.execute(
        'INSERT INTO deliveries (id, delivery_no, order_id, doc_type, status, '
        "org_id, planned_date, shipped_at) VALUES (1, 'DN-0001', ?, "
        "'sales_delivery', 'posted', ?, '2026-11-08', '2026-11-09')",
        [h.ORDER_ID, h.ORG_ID])
    conn.execute(
        'INSERT INTO customer_consignment_consumptions '
        '(id, consumption_no, customer_account_id, org_id, status, '
        "consumption_date) VALUES (1, 'CC-0001', ?, ?, 'confirmed', "
        "'2026-11-06')", [h.CUSTOMER_ID, h.ORG_ID])
    conn.execute(
        'INSERT INTO customer_consignment_consumption_lines '
        '(id, consumption_id, item_id, uom_id, qty, unit_price, price_source) '
        "VALUES (300, 1, 502, 21, 2, 50, 'manual')")

    # 1 posted：发货行 4 件
    _add_invoice(conn, 1, 'SI-001', 'posted')
    _add_line(conn, 1, 1, 'shipment', 4, shipment_line_id=h.SHIP_LINE_ID,
              order_line_id=h.ORDER_LINE_DELIVERY,
              source_doc_id=h.SHIPMENT_ID, source_line_id=h.SHIP_LINE_ID)
    # 2 draft：订单行直开 5 件
    _add_invoice(conn, 2, 'SI-002', 'draft')
    _add_line(conn, 2, 1, 'sales_order', 5,
              order_line_id=h.ORDER_LINE_DELIVERY)
    # 3 submitted：订单行直开 1 件
    _add_invoice(conn, 3, 'SI-003', 'submitted')
    _add_line(conn, 3, 1, 'sales_order', 1,
              order_line_id=h.ORDER_LINE_DELIVERY)
    # 4 posted 退货贷项：-2（冲减已开票，同时计入 returned）
    _add_invoice(conn, 4, 'SI-004', 'posted')
    _add_line(conn, 4, 1, 'return_shipment', -2,
              order_line_id=h.ORDER_LINE_DELIVERY)
    # 5 reversed 退货贷项：-3（不计已开票，但 status<>cancelled 计入 returned）
    _add_invoice(conn, 5, 'SI-005', 'reversed')
    _add_line(conn, 5, 1, 'return_shipment', -3,
              order_line_id=h.ORDER_LINE_DELIVERY)
    # 6 cancelled：不计已开票也不计 returned
    _add_invoice(conn, 6, 'SI-006', 'cancelled')
    _add_line(conn, 6, 1, 'sales_order', 2,
              order_line_id=h.ORDER_LINE_DELIVERY)
    # 7 draft 计划行：order_line_id 为 NULL，不得计入订单行口径
    _add_invoice(conn, 7, 'SI-007', 'draft')
    _add_line(conn, 7, 1, 'billing_schedule', 10,
              schedule_id=h.BILLING_SCHEDULE_ID)
    conn.commit()


def _legacy_invoiced(conn, order_line_id):
    return conn.execute(
        'SELECT COALESCE(SUM(l.qty), 0) FROM customer_invoice_lines l '
        'JOIN customer_invoices h ON h.id = l.invoice_id '
        "WHERE l.order_line_id = ? AND h.status IN ('draft', 'submitted', 'posted')",
        [order_line_id]).fetchone()[0]


def _legacy_returned(conn, order_line_id):
    return conn.execute(
        'SELECT COALESCE(SUM(ABS(l.qty)), 0) FROM customer_invoice_lines l '
        'JOIN customer_invoices h ON h.id = l.invoice_id '
        "WHERE l.order_line_id = ? AND l.source_doc_type = 'return_shipment' "
        "AND h.status <> 'cancelled'", [order_line_id]).fetchone()[0]


def _view_sum(conn, column, order_line_id):
    return conn.execute(
        'SELECT COALESCE(SUM(%s), 0) FROM %s WHERE order_line_id = ? '
        "AND basis IN ('order', 'shipment')" % (column, v420.LEDGER_VIEW),
        [order_line_id]).fetchone()[0]


def _row(conn, source_object, source_line_id):
    return conn.execute(
        'SELECT * FROM %s WHERE source_object = ? AND source_line_id = ?'
        % v420.LEDGER_VIEW, [source_object, source_line_id]).fetchone()


def _column_index(conn):
    return {row[1]: index for index, row in
            enumerate(conn.execute('PRAGMA table_info(%s)' % v420.LEDGER_VIEW))}


def test_migrate_verify_rollback(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = h.build_file(db_path)
    _seed(conn)
    conn.close()

    assert v420.migrate(db_path) is True
    assert v420.verify(db_path) is True

    assert v420.rollback(db_path) is True
    conn = sqlite3.connect(str(db_path))
    exists = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'view' AND name = ?",
        [v420.LEDGER_VIEW]).fetchone()[0]
    conn.close()
    assert exists == 0


def test_view_matches_legacy_per_order_line(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = h.build_file(db_path)
    _seed(conn)
    conn.close()
    v420.migrate(db_path)

    conn = sqlite3.connect(str(db_path))
    try:
        for order_line_id in (h.ORDER_LINE_DELIVERY, h.ORDER_LINE_PLAN,
                              h.ORDER_LINE_NONE):
            invoiced = _view_sum(conn, 'consumed_qty + draft_qty', order_line_id)
            returned = _view_sum(conn, 'returned_qty', order_line_id)
            assert abs(invoiced - _legacy_invoiced(conn, order_line_id)) < 1e-6
            assert abs(returned - _legacy_returned(conn, order_line_id)) < 1e-6

        # 具体数字：posted 4 + draft 5 + submitted 1 - posted 退货 2 = 8
        assert abs(_view_sum(conn, 'consumed_qty + draft_qty',
                             h.ORDER_LINE_DELIVERY) - 8) < 1e-6
        # returned：posted 2 + reversed 3（cancelled 不计）
        assert abs(_view_sum(conn, 'returned_qty',
                             h.ORDER_LINE_DELIVERY) - 5) < 1e-6
        # 计划行开票不计入订单行已开票量
        assert abs(_view_sum(conn, 'consumed_qty + draft_qty',
                             h.ORDER_LINE_PLAN)) < 1e-6
    finally:
        conn.close()


def test_anchor_rows_and_columns(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = h.build_file(db_path)
    _seed(conn)
    conn.close()
    v420.migrate(db_path)

    conn = sqlite3.connect(str(db_path))
    try:
        columns = tuple(row[1] for row in
                        conn.execute('PRAGMA table_info(%s)' % v420.LEDGER_VIEW))
        assert columns == v420.EXPECTED_COLUMNS

        # S3 发货行：按发货行归因，发货日作为会计时点
        index = _column_index(conn)
        row = _row(conn, 'shipment_line', h.SHIP_LINE_ID)
        row = dict(zip(index, row))
        assert row['id'] == 'shipment_line:%d' % h.SHIP_LINE_ID
        assert row['order_line_id'] == h.ORDER_LINE_DELIVERY
        assert abs(row['base_qty'] - 40) < 1e-6
        assert abs(row['consumed_qty'] - 4) < 1e-6
        assert abs(row['open_qty'] - 36) < 1e-6
        assert row['posting_date'] == '2026-11-09'

        # S2 计划行：保留锚点上下文，但聚合走 basis 过滤
        row = dict(zip(index, _row(conn, 'sales_order_schedule',
                                   h.BILLING_SCHEDULE_ID)))
        assert row['order_line_id'] == h.ORDER_LINE_PLAN
        assert abs(row['base_qty']) < 1e-6       # 金额型计划 promised_qty 为 NULL
        assert abs(row['draft_qty'] - 10) < 1e-6

        # S4 寄售消耗行：order_line_id 必须为 NULL
        row = dict(zip(index, _row(conn, 'consignment_consumption_line', 300)))
        assert row['order_line_id'] is None
        assert abs(row['base_qty'] - 2) < 1e-6
        assert abs(row['consumed_qty']) < 1e-6
    finally:
        conn.close()

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
