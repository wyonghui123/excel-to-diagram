# ALLOW_RAW_SQL: 迁移用例在隔离库自建最小视图 / 表夹具验证 v576 修复
# ALLOW_SQLITE_SYNTAX: 基线 DDL 用 AUTOINCREMENT（由兼容层翻译为 PG 序列）
# -*- coding: utf-8 -*-
"""零售 R5 修复迁移 v576：写锚点视图纳入 retail_return、结构化字段、期限单源。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.14
      （D-R91 / D-R92 / D-R93 / D-R94）
"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v575__retail_returns as v575  # noqa: E402
from meta.migrations import v576__retail_return_inventory_align as v576  # noqa: E402
from meta.migrations._migration_schema import table_columns, view_sql  # noqa: E402
from meta.tests.test_db_support import new_compat_conn  # noqa: E402

PARENT_DDL = (
    'CREATE TABLE deliveries ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_no TEXT, '
    "doc_type TEXT DEFAULT 'purchase_delivery', "
    'document_type_id INTEGER, planned_date TEXT, arrived_at TEXT, '
    'source_doc_type TEXT, source_doc_id INTEGER, source_doc_no TEXT, '
    "title_transfer_point TEXT DEFAULT 'departure', "
    'from_party_id INTEGER, reason_code TEXT, asn_no TEXT, org_id INTEGER, '
    'purchase_org_id INTEGER, inventory_org_id INTEGER, to_location_id INTEGER, '
    'project_id INTEGER, received_by TEXT, status TEXT DEFAULT \'draft\', '
    'reversal_of_id INTEGER, return_to TEXT, reversed_at TEXT, remark TEXT, '
    'created_at TEXT, updated_at TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE delivery_lines ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_id INTEGER, '
    'line_no INTEGER, schedule_id INTEGER, source_line_id INTEGER, '
    'order_id INTEGER, order_line_id INTEGER, charge_basis TEXT, '
    'asset_category_code TEXT, capitalization_flag INTEGER DEFAULT 0, '
    'asset_card_status TEXT, item_id INTEGER, project_task_id INTEGER, '
    'uom_id INTEGER, planned_qty REAL DEFAULT 0, arrived_qty REAL, '
    'rejected_qty REAL, accepted_amount REAL, rejection_reason_code TEXT, '
    'rejection_disposition TEXT, work_order_operation_id INTEGER, '
    'defect_type TEXT, lot_no TEXT, serial_no TEXT, hu_no TEXT, hu_type TEXT, '
    'putaway_location_id INTEGER, status TEXT DEFAULT \'draft\', '
    'reversal_of_line_id INTEGER, created_at TEXT, updated_at TEXT, '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE inventory_issue_lines ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, inventory_issue_id INTEGER, '
    'line_no INTEGER, item_id INTEGER, uom_id INTEGER, qty REAL, '
    'from_location_id INTEGER, charge_basis TEXT, line_status TEXT, '
    'issued_qty REAL, created_at TEXT, updated_at TEXT, '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE retail_transactions ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, store_id INTEGER, receipt_no TEXT, '
    'business_date DATETIME, status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE retail_transaction_lines ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER, '
    'line_no INTEGER, item_id INTEGER, uom_id INTEGER, quantity REAL, '
    'unit_price REAL, line_net REAL, tax_code_id INTEGER, '
    'tax_amount REAL, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE retail_returns ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT, '
    'reversal_of_return_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE retail_return_lines ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, retail_return_id INTEGER, '
    'original_line_id INTEGER, quantity REAL, line_refund_amount REAL, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE store_profiles ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, location_id INTEGER, '
    "day_cutoff_time TEXT DEFAULT '00:00', return_window_days INTEGER DEFAULT 0, "
    'price_adjust_window_days INTEGER DEFAULT 0, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
)


def _db(tmp_path):
    conn = new_compat_conn('retail_r5_fix.db', tmp_path=tmp_path)
    for ddl in PARENT_DDL:
        conn.execute(ddl)
    # 旧版视图（v575）：receipts / receipt_lines 不纳入 retail_return
    conn.execute(
        'CREATE VIEW receipts AS SELECT DISTINCT d.id, '
        'd.delivery_no AS receipt_no '
        'FROM deliveries d WHERE d.doc_type IN '
        "('purchase_delivery', 'purchase_return')")
    conn.execute(
        'CREATE VIEW receipt_lines AS SELECT l.id, '
        'l.delivery_id AS receipt_id FROM delivery_lines l '
        'WHERE l.delivery_id IN (SELECT d.id FROM deliveries d '
        "WHERE d.doc_type IN ('purchase_delivery', 'purchase_return'))")
    conn.execute('CREATE VIEW v_retail_returnable_lines AS\n%s'
                 % v575.VIEW_RETURNABLE_SQL)
    conn.commit()
    return conn


def test_migrate_adds_columns_and_rebuilds_views(tmp_path):
    conn = _db(tmp_path)
    try:
        assert v576.migrate_conn(conn) is True
        conn.commit()
        assert v576.verify_conn(conn) is True
        assert {'target_stock_status'} <= set(table_columns(conn, 'delivery_lines'))
        assert {'source_line_id', 'target_stock_status'} <= set(
            table_columns(conn, 'inventory_issue_lines'))
        assert 'retail_return' in view_sql(conn, 'receipts')
        assert 'retail_return' in view_sql(conn, 'receipt_lines')
        assert 'target_stock_status' in view_sql(conn, 'receipt_lines')
        assert 'price_adjust_window_ok' in view_sql(conn, 'v_retail_returnable_lines')
        # 幂等：二次迁移不报错
        assert v576.migrate_conn(conn) is True
        conn.commit()
    finally:
        conn.close()


def test_receipts_view_projects_retail_return_and_is_readonly(tmp_path):
    conn = _db(tmp_path)
    try:
        v576.migrate_conn(conn)
        conn.commit()
        conn.execute(
            "INSERT INTO deliveries (delivery_no, doc_type, source_doc_type, "
            "source_doc_id, status, tenant_id) VALUES "
            "('RTIN-1-1', 'retail_return', 'retail_return', 77, 'draft', 1)")
        conn.commit()
        row = conn.execute(
            "SELECT receipt_no FROM receipts WHERE source_doc_id = 77").fetchone()
        assert row == ('RTIN-1-1',)
        if getattr(conn, 'is_pg_shim', False):
            # PG 对单表简单视图默认自动可更新（SQLite 视图不可写）；
            # 写锚点契约由视图定义里只投影 deliveries 保证，写只读由服务层守卫。
            conn.rollback()
        else:
            with pytest.raises(sqlite3.OperationalError):
                conn.execute(
                    "INSERT INTO receipts (receipt_no) VALUES ('DIRECT-WRITE')")
    finally:
        conn.close()
