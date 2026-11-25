# -*- coding: utf-8 -*-
"""v329 迁移：customer_invoice_lines.source_doc_type CHECK 放行寄售消耗。

覆盖:
  · 幂等（第二次执行 SKIP）
  · CHECK 放行 consignment_consumption，同时保留原有全部合法值
  · 旧数据 / 索引 / 外键 / 列定义保留
  · verify(db_path) 通过
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v329__customer_invoice_line_source_consignment as v329

LEGACY_DDL = """
CREATE TABLE IF NOT EXISTS customer_invoice_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    line_type_id INTEGER NOT NULL,
    source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN (
        'shipment', 'sales_order', 'manual', 'billing_schedule',
        'service_confirmation', 'return_shipment')),
    source_doc_id INTEGER,
    source_line_id INTEGER,
    shipment_line_id INTEGER,
    schedule_id INTEGER,
    order_line_id INTEGER,
    item_id INTEGER,
    description VARCHAR(512) NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    billing_basis VARCHAR(16) NOT NULL DEFAULT 'quantity'
        CHECK (billing_basis IN ('quantity', 'percent', 'amount')),
    unit_price REAL NOT NULL,
    net_amount REAL NOT NULL DEFAULT 0,
    tax_code_id INTEGER NOT NULL,
    tax_rate_percent REAL NOT NULL,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    project_id INTEGER,
    project_task_id INTEGER,
    billing_percent REAL,
    billing_base_amount REAL,
    price_source VARCHAR(16) NOT NULL DEFAULT 'order'
        CHECK (price_source IN ('order', 'pricing', 'manual')),
    order_unit_price REAL,
    price_change_reason VARCHAR(256),
    price_change_approved_by VARCHAR(64),
    price_diff_amount REAL DEFAULT 0,
    header_discount_amount REAL NOT NULL DEFAULT 0,
    header_surcharge_amount REAL NOT NULL DEFAULT 0,
    calc_result_id INTEGER,
    source_rate_record_id INTEGER,
    price_trace TEXT,
    price_override_reason_code VARCHAR(64)
        CHECK (price_override_reason_code IN (
            'promotion', 'contract', 'compensation', 'freight_adjust', 'other')),
    original_invoice_line_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    CHECK (
        (shipment_line_id IS NULL OR schedule_id IS NULL)
        AND (source_doc_type <> 'shipment' OR shipment_line_id IS NOT NULL)
        AND (source_doc_type <> 'billing_schedule' OR schedule_id IS NOT NULL)
        AND (source_doc_type IN ('shipment', 'billing_schedule')
             OR (shipment_line_id IS NULL AND schedule_id IS NULL))
    ),
    FOREIGN KEY (invoice_id) REFERENCES customer_invoices(id),
    FOREIGN KEY (shipment_line_id) REFERENCES shipment_lines(id),
    FOREIGN KEY (schedule_id) REFERENCES sales_order_schedules(id),
    FOREIGN KEY (order_line_id) REFERENCES sales_order_lines(id)
)
"""

INDEX_DDL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_invoice_line_no '
    'ON customer_invoice_lines(tenant_id, invoice_id, line_no)',
    'CREATE INDEX IF NOT EXISTS idx_customer_invoice_line_shipment '
    'ON customer_invoice_lines(shipment_line_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_invoice_line_schedule '
    'ON customer_invoice_lines(schedule_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_invoice_line_order '
    'ON customer_invoice_lines(order_line_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_invoice_lines_tenant '
    'ON customer_invoice_lines(tenant_id)',
)

_LEGACY_ROWS = (
    (1, 1, 1, 1, 'shipment', 100, 1, 1, None, None, 900, '发货行',
     3, 2.0, 10.0, 2.0, 1, 0.13, 0.26, 2.26),
    (1, 2, 1, 1, 'return_shipment', 200, 2, None, None, None, 900, '退货行',
     3, 1.0, 10.0, 1.0, 1, 0.13, 0.13, 1.13),
)


def _legacy_db(path):
    conn = sqlite3.connect(str(path))
    conn.execute(LEGACY_DDL)
    for ddl in INDEX_DDL:
        conn.execute(ddl)
    for row in _LEGACY_ROWS:
        conn.execute(
            'INSERT INTO customer_invoice_lines '
            '(tenant_id, invoice_id, line_no, line_type_id, source_doc_type, '
            ' source_doc_id, source_line_id, shipment_line_id, schedule_id, '
            ' order_line_id, item_id, description, uom_id, qty, unit_price, '
            ' net_amount, tax_code_id, tax_rate_percent, tax_amount, '
            ' gross_amount) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            row)
    conn.commit()
    conn.close()


def _values(path):
    conn = sqlite3.connect(str(path))
    try:
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='customer_invoice_lines'").fetchone()[0]
        return v329._column_check(sql)
    finally:
        conn.close()


def test_migration_expands_check_and_keeps_data(tmp_path):
    path = tmp_path / 'legacy.db'
    _legacy_db(path)

    assert v329.migrate(path) is True

    values = _values(path)
    for expected in v329.SOURCE_VALUES:
        assert expected in values
    assert 'consignment_consumption' in values

    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute(
            'SELECT tenant_id, invoice_id, line_no, source_doc_type, '
            'shipment_line_id, description FROM customer_invoice_lines '
            'ORDER BY line_no').fetchall()
        assert rows == [
            (1, 1, 1, 'shipment', 1, '发货行'),
            (1, 2, 1, 'return_shipment', None, '退货行'),
        ]
        conn.execute(
            'INSERT INTO customer_invoice_lines '
            '(tenant_id, invoice_id, line_no, line_type_id, source_doc_type, '
            ' item_id, description, uom_id, qty, unit_price, tax_code_id, '
            ' tax_rate_percent) VALUES '
            "(1, 3, 1, 1, 'consignment_consumption', 900, '寄售消耗', 3, 1, 10, "
            '1, 0.13)')
        conn.commit()
        assert conn.execute(
            'SELECT COUNT(*) FROM customer_invoice_lines').fetchone()[0] == 3
        indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='customer_invoice_lines'")}
        assert {name for name in v329.EXPECTED_INDEXES} <= indexes
        fks = conn.execute(
            'PRAGMA foreign_key_list(customer_invoice_lines)').fetchall()
        assert len(fks) == 4
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(customer_invoice_lines)')}
        assert 'header_discount_amount' in columns
        assert 'original_invoice_line_id' in columns
    finally:
        conn.close()

    assert v329.verify(path) is True


def test_migration_is_idempotent(tmp_path):
    path = tmp_path / 'legacy.db'
    _legacy_db(path)

    assert v329.migrate(path) is True
    after_first = _values(path)
    assert v329.migrate(path) is True
    assert _values(path) == after_first
    assert v329.verify(path) is True


def test_verify_rejects_missing_table(tmp_path):
    path = tmp_path / 'empty.db'
    sqlite3.connect(str(path)).close()
    assert v329.verify(path) is False


def test_expanded_ddl_is_stable():
    """重复展开不产生重复枚举值。"""
    once = v329._expanded_ddl(LEGACY_DDL)
    twice = v329._expanded_ddl(once)
    assert once == twice
    assert once.count("'consignment_consumption'") == 1
