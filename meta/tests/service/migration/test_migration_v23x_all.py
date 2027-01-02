# ALLOW_RAW_SQL: 本文件含裸 SQL 构造迁移前后数据与 CHECK 约束校验，守卫豁免
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批228 双后端化：v231~v242 迁移合并测试直连 SQLite 临时库，PG 下模块级 skip
"""迁移 v231~v242 合并测试。

覆盖:
  · v231 work_order MTS：NOT NULL 放宽 / 新增列 / 索引保留 / 幂等 / verify / rollback
  · v236 销售发票：建表 / 种子 / 回填 / doc_flow / 权限 / 回滚
  · v237 单据类别：加列 / 回填 / 幂等 / 回滚
  · v238 行改价差额：加列 / 回填 / 幂等 / 回滚
  · v239 权限与菜单：权限补齐 / 菜单挂载 / 幂等 / 回滚
  · v240 贷项反向 doc_flow：插规则 / 幂等 / 回滚
  · v241 计划期次开票：规则 / 索引 / 幂等 / 回滚
  · v242 开票完备性：5 列 / 权限 / 菜单 / doc_flow / 索引 / 回滚
"""

import importlib
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
from meta.tests import test_db_support as _b227_tds

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批228: v231~v242 迁移合并测试直连 SQLite 临时库，PG 下模块级 skip'),
]

from meta.migrations import v236__customer_invoice as v236
from meta.migrations import v237__customer_invoice_document_category as v237
from meta.migrations import v238__customer_invoice_line_price_diff as v238
from meta.migrations import v239__customer_invoice_permissions_menu as v239
from meta.migrations import v240__customer_invoice_credit_doc_flow as v240
from meta.migrations import v241__customer_invoice_billing_plan as v241
from meta.migrations import v242__customer_invoice_wave_c as v242
from meta.services.document_number_service import DocumentNumberService
from meta.tests.factories._customer_invoice_helpers import (
    ORDER_LINE_DELIVERY,
    ORDER_LINE_PLAN,
    build_bare_file,
    build_file,
    build_permission_file,
    doc_flow_rule,
    doc_flow_rule_count,
    drop_column,
    fetch_all,
    fetch_one,
    index_names,
    insert_invoice_without_category,
    insert_line_without_price_diff,
    invoice_categories,
    line_price_diffs,
    make_ds,
    permission_exists,
    permission_grant_set_codes,
    seed_permission_sets,
    set_billing_plan_fields,
    set_doc_flow_rule_status,
    table_columns,
)

_MODULE = importlib.import_module('meta.migrations.v231__work_order_mts')

#: 迁移前的严格表：order_id / order_line_id NOT NULL
_STRICT_DDL = """
CREATE TABLE work_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_no TEXT NOT NULL,
    order_type TEXT NOT NULL,
    schedule_id INTEGER,
    order_id INTEGER NOT NULL,
    order_line_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    source_demand_type TEXT,
    source_demand_id INTEGER,
    created_at TEXT
);
CREATE INDEX idx_work_order_source_demand
    ON work_orders(source_demand_type, source_demand_id);
"""


def _make_db(path):
    conn = sqlite3.connect(str(path))
    conn.executescript(_STRICT_DDL)
    conn.execute(
        "INSERT INTO work_orders (work_order_no, order_type, order_id, "
        "order_line_id, status) VALUES ('WO-1', 'production', 10, 100, 'New')")
    conn.commit()
    conn.close()


def _columns(path):
    conn = sqlite3.connect(str(path))
    try:
        return {row[1]: row[3] for row in
                conn.execute('PRAGMA table_info(work_orders)').fetchall()}
    finally:
        conn.close()


def test_migration_relaxes_notnull_and_adds_columns(tmp_path):
    db = tmp_path / 'migrate_v231.db'
    _make_db(db)

    assert _MODULE.migrate(db, skip_backup=True) is True
    assert _MODULE.verify(db) is True

    columns = _columns(db)
    assert columns['order_id'] == 0
    assert columns['order_line_id'] == 0
    assert 'item_id' in columns and columns['item_id'] == 0
    assert 'planned_qty' in columns and columns['planned_qty'] == 0

    conn = sqlite3.connect(str(db))
    try:
        # 存量数据保留
        row = conn.execute(
            'SELECT work_order_no, order_id, order_line_id FROM work_orders'
        ).fetchone()
        assert row == ('WO-1', 10, 100)
        # 索引保留
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='work_orders'").fetchall()}
        assert 'idx_work_order_source_demand' in names
        # MTS 行（NULL 订单 / 订单行）可写入
        conn.execute(
            "INSERT INTO work_orders (work_order_no, order_type, order_id, "
            "order_line_id, status, source_demand_type, item_id, planned_qty) "
            "VALUES ('WO-2', 'production', NULL, NULL, 'New', 'manual', 500, 5)")
        conn.commit()
    finally:
        conn.close()


def test_migration_is_idempotent(tmp_path):
    db = tmp_path / 'migrate_v231_twice.db'
    _make_db(db)

    assert _MODULE.migrate(db, skip_backup=True) is True
    assert _MODULE.migrate(db, skip_backup=True) is True
    assert _MODULE.verify(db) is True


def test_rollback_drops_new_columns_but_keeps_relaxed_notnull(tmp_path):
    db = tmp_path / 'rollback_v231.db'
    _make_db(db)
    assert _MODULE.migrate(db, skip_backup=True) is True

    assert _MODULE.rollback(db) is True

    columns = _columns(db)
    assert 'item_id' not in columns
    assert 'planned_qty' not in columns
    # 回滚不恢复 NOT NULL（存量数据可能为 NULL）
    assert columns['order_id'] == 0
    assert columns['order_line_id'] == 0
    assert _MODULE.verify(db) is False


# ── v236 销售发票（S8 Wave A） ──────────────────────────────────────────────

def _v236_db_file(tmp_path):
    path = tmp_path / 'app.db'
    conn = build_bare_file(path)
    conn.close()
    return path


def test_migrate_creates_tables_indexes_and_verify_passes(tmp_path):
    path = _v236_db_file(tmp_path)

    assert v236.migrate(path, skip_backup=True) is True
    assert v236.verify(path) is True

    import sqlite3
    conn = sqlite3.connect(str(path))
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {'customer_invoices', 'customer_invoice_lines',
                'customer_invoice_schedules'} <= tables
    finally:
        conn.close()


def test_migrate_seeds_types_sequences_and_numbering_works(tmp_path):
    path = _v236_db_file(tmp_path)
    v236.migrate(path, skip_backup=True)

    import sqlite3
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        service = DocumentNumberService(make_ds(conn))
        sinv = fetch_one(
            conn,
            "SELECT id FROM type_definitions WHERE code='SINV' AND level='header'")
        scr = fetch_one(
            conn,
            "SELECT id FROM type_definitions WHERE code='SCR' AND level='header'")
        assert service.allocate_for(
            'customer_invoice',
            {'invoice_date': '2026-11-09',
             'document_type_id': sinv['id']}, required=True) \
            == 'SINV-202611-00001'
        assert service.allocate_for(
            'customer_invoice',
            {'invoice_date': '2026-11-09',
             'document_type_id': scr['id']}, required=True) \
            == 'SCR-202611-00001'
    finally:
        conn.close()


def test_backfill_marks_milestone_with_billing_plan_as_plan(tmp_path):
    path = _v236_db_file(tmp_path)
    v236.migrate(path, skip_backup=True)

    import sqlite3
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        rows = {
            row['id']: row['billing_relevance']
            for row in fetch_all(
                conn, 'SELECT id, billing_relevance FROM sales_order_lines')
        }
        assert rows[ORDER_LINE_DELIVERY] == 'plan'
        assert rows[ORDER_LINE_PLAN] == 'delivery'
    finally:
        conn.close()


def test_migrate_seeds_doc_flow_rule_permissions_and_grants(tmp_path):
    path = _v236_db_file(tmp_path)
    v236.migrate(path, skip_backup=True)

    import sqlite3
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        rule = fetch_one(
            conn, 'SELECT * FROM doc_flow_rule WHERE rule_id = ?',
            ['shipment_to_customer_invoice'])
        assert rule['source_bo'] == 'shipment_line'
        assert rule['target_bo'] == 'customer_invoice_line'
        permissions = fetch_all(
            conn, "SELECT code FROM permissions WHERE code LIKE 'customer_invoice:%'")
        assert len(permissions) == 7
        assert {row['code'] for row in permissions} >= {
            'customer_invoice:customer_invoice_print',
            'customer_invoice:customer_invoice_credit_memo',
        }
        granted = fetch_all(
            conn,
            "SELECT permission_code FROM permission_set_permissions "
            "WHERE permission_code LIKE 'customer_invoice:%'")
        assert len(granted) == 14
    finally:
        conn.close()


def test_verify_fails_before_migrate(tmp_path):
    path = _v236_db_file(tmp_path)

    assert v236.verify(path) is False


def test_rollback_removes_invoice_tables(tmp_path):
    path = _v236_db_file(tmp_path)
    v236.migrate(path, skip_backup=True)

    assert v236.rollback(path) is True

    import sqlite3
    conn = sqlite3.connect(str(path))
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert not ({'customer_invoices', 'customer_invoice_lines',
                     'customer_invoice_schedules'} & tables)
    finally:
        conn.close()


# ── v237 销售发票单据类别 ──────────────────────────────────────────────────

def _v237_db_file(tmp_path):
    path = tmp_path / 'app.db'
    conn = build_bare_file(path)
    conn.close()
    return path


def test_adds_column_and_backfills_by_type(tmp_path):
    path = _v237_db_file(tmp_path)
    v236.migrate(path, skip_backup=True)

    # 模拟 v236 之后、v237 之前的旧库
    drop_column(path, 'customer_invoices', 'document_category')
    insert_invoice_without_category(path, 'INV-OLD-1', 'SINV')
    insert_invoice_without_category(path, 'RED-OLD-1', 'SCR')

    assert 'document_category' not in table_columns(path, 'customer_invoices')
    assert v237.migrate(path, skip_backup=True) is True

    assert invoice_categories(path) == {
        'INV-OLD-1': 'invoice', 'RED-OLD-1': 'credit_memo'}
    assert v237.verify(path) is True


def test_v237_migrate_is_idempotent(tmp_path):
    path = _v237_db_file(tmp_path)
    v236.migrate(path, skip_backup=True)

    assert v237.migrate(path, skip_backup=True) is True
    assert v237.migrate(path, skip_backup=True) is True
    assert 'document_category' in table_columns(path, 'customer_invoices')
    assert v237.verify(path) is True


def test_v237_rollback_drops_column(tmp_path):
    path = _v237_db_file(tmp_path)
    v236.migrate(path, skip_backup=True)
    v237.migrate(path, skip_backup=True)

    assert v237.rollback(path) is True
    assert 'document_category' not in table_columns(path, 'customer_invoices')


# ── v238 发票行改价差额 ────────────────────────────────────────────────────

def _v238_db_file(tmp_path):
    path = tmp_path / 'app.db'
    conn = build_bare_file(path)
    conn.close()
    return path


def test_adds_column_and_backfills_diff(tmp_path):
    path = _v238_db_file(tmp_path)
    v236.migrate(path, skip_backup=True)

    # 模拟 v236 之后、v238 之前的旧库
    drop_column(path, 'customer_invoice_lines', 'price_diff_amount')
    insert_line_without_price_diff(path, 'INV-OLD-1', 5, 12, 10)
    insert_line_without_price_diff(path, 'INV-OLD-2', 2, 7)

    assert 'price_diff_amount' not in table_columns(
        path, 'customer_invoice_lines')
    assert v238.migrate(path, skip_backup=True) is True

    diffs = line_price_diffs(path)
    assert diffs == [10.0, 0.0]
    assert v238.verify(path) is True


def test_v238_migrate_is_idempotent(tmp_path):
    path = _v238_db_file(tmp_path)
    v236.migrate(path, skip_backup=True)

    assert v238.migrate(path, skip_backup=True) is True
    assert v238.migrate(path, skip_backup=True) is True
    assert 'price_diff_amount' in table_columns(path, 'customer_invoice_lines')
    assert v238.verify(path) is True


def test_v238_rollback_drops_column(tmp_path):
    path = _v238_db_file(tmp_path)
    v236.migrate(path, skip_backup=True)
    v238.migrate(path, skip_backup=True)

    assert v238.rollback(path) is True
    assert 'price_diff_amount' not in table_columns(
        path, 'customer_invoice_lines')


# ── v239 销售发票权限补齐 / 菜单分组 ───────────────────────────────────────

V239_MENU_CODE = 'customer_invoice-list'
V239_PARENT_CODE = 'ar-management'


def _v239_db_file(tmp_path, with_parent=True):
    path = tmp_path / 'app.db'
    rows = [(V239_MENU_CODE, '销售发票管理', '', 99)]
    if with_parent:
        rows.append((V239_PARENT_CODE, '应收管理', '', 10))
    conn = build_permission_file(path, rows)
    conn.close()
    return path


def _v239_rows(path, sql, params=None):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql, list(params or ())).fetchall()
    finally:
        conn.close()


def test_adds_permissions_and_attaches_menu(tmp_path):
    path = _v239_db_file(tmp_path)

    assert v239.migrate(path, skip_backup=True) is True
    assert v239.verify(path) is True

    codes = {row[0] for row in _v239_rows(path, 'SELECT code FROM permissions')}
    assert set(v239.PERMISSION_CODES) <= codes

    parent = _v239_rows(
        path, 'SELECT parent_menu FROM menus WHERE menu_code = ?', [V239_MENU_CODE])
    assert parent[0][0] == V239_PARENT_CODE

    granted = _v239_rows(
        path,
        'SELECT COUNT(*) FROM permission_set_permissions '
        'WHERE permission_code IN (?, ?)', list(v239.PERMISSION_CODES))
    assert granted[0][0] == 4


def test_without_parent_menu_keeps_top_level(tmp_path):
    path = _v239_db_file(tmp_path, with_parent=False)

    assert v239.migrate(path, skip_backup=True) is True
    assert v239.verify(path) is True

    parent = _v239_rows(
        path, 'SELECT parent_menu FROM menus WHERE menu_code = ?', [V239_MENU_CODE])
    assert parent[0][0] == ''


def test_inserts_missing_menu_row(tmp_path):
    """全新库：迁移须先补插菜单行（应用启动后 auto_generator 才 INSERT OR IGNORE）。"""
    path = tmp_path / 'app.db'
    conn = build_permission_file(path, [(V239_PARENT_CODE, '应收管理', '', 10)])
    conn.close()
    assert _v239_rows(path, 'SELECT 1 FROM menus WHERE menu_code = ?',
                      [V239_MENU_CODE]) == []

    assert v239.migrate(path, skip_backup=True) is True
    assert v239.verify(path) is True

    row = _v239_rows(
        path,
        'SELECT menu_name, menu_path, parent_menu, sort_order FROM menus '
        'WHERE menu_code = ?', [V239_MENU_CODE])
    assert row
    assert row[0][0] == '销售发票管理'
    assert row[0][1] == '/customer-invoice'
    assert row[0][2] == V239_PARENT_CODE
    assert row[0][3] == v239.MENU_SORT_ORDER


def test_migrate_is_idempotent_and_rollback(tmp_path):
    path = _v239_db_file(tmp_path)

    assert v239.migrate(path, skip_backup=True) is True
    assert v239.migrate(path, skip_backup=True) is True
    assert len(_v239_rows(path, 'SELECT code FROM permissions')) == 7
    assert v239.verify(path) is True

    assert v239.rollback(path) is True
    codes = {row[0] for row in _v239_rows(path, 'SELECT code FROM permissions')}
    assert not (set(v239.PERMISSION_CODES) & codes)
    parent = _v239_rows(
        path, 'SELECT parent_menu FROM menus WHERE menu_code = ?', [V239_MENU_CODE])
    assert parent[0][0] == ''


# ── v240 贷项反向 doc_flow 规则 ────────────────────────────────────────────

def _v240_db_file(tmp_path):
    path = tmp_path / 'app.db'
    conn = build_bare_file(path)
    conn.close()
    return path


def test_upgrade_inserts_credit_doc_flow_rule(tmp_path):
    path = _v240_db_file(tmp_path)

    assert v240.migrate(path, skip_backup=True) is True
    assert v240.verify(path) is True

    assert doc_flow_rule(path, v240.RULE_ID) == {
        'source_bo': 'customer_invoice_line',
        'target_bo': 'customer_invoice_line',
        'source_qty_field': 'qty',
        'pool': 'billing',
        'status': 'active',
    }


def test_v240_migrate_is_idempotent(tmp_path):
    path = _v240_db_file(tmp_path)

    assert v240.migrate(path, skip_backup=True) is True
    assert v240.migrate(path, skip_backup=True) is True
    assert doc_flow_rule_count(path, v240.RULE_ID) == 1

    # 二次执行把已停用规则恢复 active
    set_doc_flow_rule_status(path, v240.RULE_ID, 'deprecated')
    assert v240.verify(path) is False
    assert v240.migrate(path, skip_backup=True) is True
    assert v240.verify(path) is True


def test_rollback_removes_rule(tmp_path):
    path = _v240_db_file(tmp_path)
    assert v240.migrate(path, skip_backup=True) is True

    assert v240.rollback(path) is True
    assert doc_flow_rule_count(path, v240.RULE_ID) == 0
    assert v240.verify(path) is False


# ── v241 计划期次开票 ──────────────────────────────────────────────────────

def _v241_db_file(tmp_path):
    path = tmp_path / 'app.db'
    conn = build_bare_file(path)
    conn.close()
    return path


def test_upgrade_inserts_plan_doc_flow_rule_and_index(tmp_path):
    path = _v241_db_file(tmp_path)

    assert v241.migrate(path, skip_backup=True) is True
    assert v241.verify(path) is True

    assert doc_flow_rule(path, v241.RULE_ID) == {
        'source_bo': 'sales_order_schedule',
        'target_bo': 'customer_invoice_line',
        'source_qty_field': 'billing_percent',
        'pool': 'billing',
        'status': 'active',
    }


def test_v241_migrate_is_idempotent(tmp_path):
    path = _v241_db_file(tmp_path)

    assert v241.migrate(path, skip_backup=True) is True
    assert v241.migrate(path, skip_backup=True) is True
    assert doc_flow_rule_count(path, v241.RULE_ID) == 1

    # 二次执行把已停用规则恢复 active
    set_doc_flow_rule_status(path, v241.RULE_ID, 'deprecated')
    assert v241.verify(path) is False
    assert v241.migrate(path, skip_backup=True) is True
    assert v241.verify(path) is True


def test_rollback_removes_rule_and_index(tmp_path):
    path = _v241_db_file(tmp_path)
    assert v241.migrate(path, skip_backup=True) is True

    assert v241.rollback(path) is True
    assert doc_flow_rule_count(path, v241.RULE_ID) == 0
    assert v241.verify(path) is False


# ── v242 开票完备性（Wave C） ──────────────────────────────────────────────

V242_NEW_COLUMNS = {name for name, _ddl in v242.NEW_COLUMNS}


def _v242_db_file(tmp_path):
    path = tmp_path / 'app.db'
    conn = build_file(path, with_return_source=False)
    seed_permission_sets(conn)
    conn.close()
    return path


def _v242_insert_line(conn, source_doc_type, line_no=1):
    """最小发票行：只填 NOT NULL 列，来源类型由参数控制。"""
    conn.execute(
        'INSERT INTO customer_invoice_lines (invoice_id, line_no, line_type_id, '
        'source_doc_type, shipment_line_id, description, uom_id, qty, '
        'unit_price, tax_code_id, tax_rate_percent) '
        "VALUES (1, ?, 4, ?, 81, '退货', 21, -5, 10, 31, 13)",
        [line_no, source_doc_type])


def test_upgrade_adds_columns_permission_rule_indexes(tmp_path):
    path = _v242_db_file(tmp_path)

    assert v242.migrate(path, skip_backup=True) is True
    assert v242.verify(path) is True

    assert V242_NEW_COLUMNS <= table_columns(path, 'sales_order_lines')

    assert permission_exists(path, v242.SUBMIT_PERMISSION) is True
    assert permission_grant_set_codes(
        path, v242.SUBMIT_PERMISSION) == {'admin', 'default'}

    assert doc_flow_rule(path, v242.RULE_ID) == {
        'source_bo': 'shipment_line',
        'target_bo': 'customer_invoice_line',
        'source_qty_field': 'qty',
        'pool': 'billing',
        'status': 'active',
    }

    indexes = index_names(path)
    assert 'idx_sol_billing_plan' in indexes
    assert 'idx_cil_original_line' in indexes


def test_v242_migrate_is_idempotent(tmp_path):
    path = _v242_db_file(tmp_path)

    assert v242.migrate(path, skip_backup=True) is True
    assert v242.migrate(path, skip_backup=True) is True

    assert permission_exists(path, v242.SUBMIT_PERMISSION) is True
    assert doc_flow_rule_count(path, v242.RULE_ID) == 1
    assert v242.verify(path) is True


def test_verify_rejects_invalid_values(tmp_path):
    path = _v242_db_file(tmp_path)
    assert v242.migrate(path, skip_backup=True) is True

    set_billing_plan_fields(path, ORDER_LINE_DELIVERY,
                            billing_proration='monthly')
    assert v242.verify(path) is False

    set_billing_plan_fields(path, ORDER_LINE_DELIVERY,
                            billing_proration='daily',
                            billing_period_count=61)
    assert v242.verify(path) is False

    set_billing_plan_fields(path, ORDER_LINE_DELIVERY,
                            billing_period_count=12)
    assert v242.verify(path) is True


def test_rollback_removes_all(tmp_path):
    path = _v242_db_file(tmp_path)
    assert v242.migrate(path, skip_backup=True) is True

    assert v242.rollback(path) is True

    assert not (V242_NEW_COLUMNS & table_columns(path, 'sales_order_lines'))
    assert permission_exists(path, v242.SUBMIT_PERMISSION) is False
    assert doc_flow_rule_count(path, v242.RULE_ID) == 0
    indexes = index_names(path)
    assert 'idx_sol_billing_plan' not in indexes
    assert 'idx_cil_original_line' not in indexes
    assert v242.verify(path) is False

    # 回滚幂等
    assert v242.rollback(path) is True


def test_upgrade_rebuilds_line_table_for_return_shipment_source(tmp_path):
    """v236 的 CHECK 不含 return_shipment：升级重建表并保留既有行。"""
    path = _v242_db_file(tmp_path)

    conn = sqlite3.connect(str(path))
    _v242_insert_line(conn, 'shipment')
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        _v242_insert_line(conn, 'return_shipment')
    conn.rollback()
    conn.close()

    assert v242.migrate(path, skip_backup=True) is True
    assert v242.verify(path) is True

    conn = sqlite3.connect(str(path))
    _v242_insert_line(conn, 'return_shipment', line_no=2)
    conn.commit()
    rows = conn.execute(
        'SELECT source_doc_type FROM customer_invoice_lines ORDER BY id'
    ).fetchall()
    conn.close()
    assert [row[0] for row in rows] == ['shipment', 'return_shipment']