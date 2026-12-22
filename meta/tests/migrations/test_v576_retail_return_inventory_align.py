# ALLOW_RAW_SQL: 迁移用例在临时库自建最小视图 / 表夹具验证 v576 修复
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
    path = tmp_path / 'retail_r5_fix.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in PARENT_DDL:
            conn.execute(ddl)
        # 旧版视图（v575）：receipts / receipt_lines 不纳入 retail_return
        conn.execute(
            'CREATE VIEW receipts AS SELECT d.id, d.delivery_no AS receipt_no '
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
    finally:
        conn.close()
    return str(path)


def _columns(path, table):
    conn = sqlite3.connect(path)
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA table_info("%s")' % table).fetchall()}
    finally:
        conn.close()


def _view_sql(path, view):
    conn = sqlite3.connect(path)
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
            (view,)).fetchone()
        return row[0] if row else ''
    finally:
        conn.close()


def test_migrate_adds_columns_and_rebuilds_views(tmp_path):
    path = _db(tmp_path)
    assert v576.migrate(path) is True
    assert v576.verify(path) is True
    assert {'target_stock_status'} <= _columns(path, 'delivery_lines')
    assert {'source_line_id', 'target_stock_status'} <= _columns(
        path, 'inventory_issue_lines')
    assert 'retail_return' in _view_sql(path, 'receipts')
    assert 'retail_return' in _view_sql(path, 'receipt_lines')
    assert 'target_stock_status' in _view_sql(path, 'receipt_lines')
    assert 'price_adjust_window_ok' in _view_sql(path, 'v_retail_returnable_lines')
    # 幂等：二次迁移不报错
    assert v576.migrate(path) is True


def test_receipts_view_projects_retail_return_and_is_readonly(tmp_path):
    path = _db(tmp_path)
    v576.migrate(path)
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO deliveries (delivery_no, doc_type, source_doc_type, "
            "source_doc_id, status, tenant_id) VALUES "
            "('RTIN-1-1', 'retail_return', 'retail_return', 77, 'draft', 1)")
        row = conn.execute(
            "SELECT receipt_no FROM receipts WHERE source_doc_id = 77").fetchone()
        assert row == ('RTIN-1-1',)
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(
                "INSERT INTO receipts (receipt_no) VALUES ('DIRECT-WRITE')")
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
