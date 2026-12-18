# -*- coding: utf-8 -*-
"""work_order_cost 视图测试夹具（内存库 + 最小表形状 + 种子）。

测试正文禁止原始 SQL DML（全局 conftest 会整文件 skip），故种子集中在此。
视图 SQL 本身来自 v399 声明，确保被测定义即交付定义。
"""

import sqlite3

from meta.migrations.v399__work_order_cost_outsourced_amount import _view_sql

SCHEMA = """
CREATE TABLE work_orders (
    id INTEGER PRIMARY KEY,
    work_order_no TEXT,
    order_type TEXT,
    status TEXT,
    equipment_id INTEGER,
    cost_finalized_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE work_order_components (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER,
    issue_cost_amount REAL
);
CREATE TABLE time_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER,
    minutes REAL,
    -- v521 起视图按 cost_amount 汇总人工（空 = 未计价）
    cost_amount REAL
);
CREATE TABLE work_order_operations (
    id INTEGER PRIMARY KEY,
    work_order_id INTEGER
);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    code TEXT,
    scope_bo TEXT,
    level TEXT,
    line_category TEXT
);
CREATE TABLE purchase_order_lines (
    id INTEGER PRIMARY KEY,
    work_order_operation_id INTEGER,
    line_type_id INTEGER
);
-- 真实库 receipt_lines 是视图，本夹具只需其列形状
CREATE TABLE receipt_lines (
    id INTEGER PRIMARY KEY,
    order_line_id INTEGER
);
CREATE TABLE vendor_invoice_lines (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER,
    order_line_id INTEGER,
    receipt_line_id INTEGER,
    line_type_id INTEGER,
    net_amount REAL
);
-- v518 起 work_order_cost 视图 LEFT JOIN 终算快照，子集需有该表（列形状与真源一致）
CREATE TABLE work_order_cost_snapshot (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL,
    material_actual_amount REAL NOT NULL,
    labor_actual_amount REAL NOT NULL,
    outsourced_actual_amount REAL NOT NULL,
    overhead_actual_amount REAL NOT NULL,
    total_actual_amount REAL NOT NULL,
    -- v522 起快照带责任方：覆盖金额 + 可计费金额（P1-c）
    coverage_id INTEGER,
    covered_labor_amount REAL,
    covered_parts_amount REAL,
    covered_actual_amount REAL,
    billable_actual_amount REAL,
    source_hash VARCHAR(200) NOT NULL,
    finalized_at DATETIME NOT NULL,
    finalized_by VARCHAR(200),
    tenant_id INTEGER,
    created_at DATETIME
);
"""

#: 真实库中是被视图、但 generated_schema 子集无法建表的引用表（最小列形状占位）
_AUX_TABLES = """
CREATE TABLE IF NOT EXISTS receipt_lines (
    id INTEGER PRIMARY KEY,
    order_line_id INTEGER
);
"""


def create_aux_tables(conn):
    """补齐子集快照里不可用的引用表（receipt_lines 真实库为视图）。"""
    conn.executescript(_AUX_TABLES)


def build():
    """工单 1：物料 1000；委外工序 401；PO 行 602（委外）/604（普通）。"""
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.shared.work_order_cost_fixtures')
    conn = sqlite3.connect(':memory:')
    conn.executescript(SCHEMA)
    conn.execute(_view_sql())
    conn.execute(
        "INSERT INTO work_orders (id, work_order_no, order_type, status, "
        "tenant_id) VALUES (1, 'WO-1', 'standard', 'In Progress', 1)")
    conn.execute(
        'INSERT INTO work_order_components (work_order_id, issue_cost_amount) '
        'VALUES (1, 1000)')
    conn.execute(
        'INSERT INTO work_order_operations (id, work_order_id) VALUES (401, 1)')
    conn.execute(
        "INSERT INTO type_definitions (id, code, scope_bo, level, "
        "line_category) VALUES (701, 'PO_SUBCONTRACT', 'purchase_order', "
        "'line', 'subcontract')")
    conn.execute(
        "INSERT INTO type_definitions (id, code, scope_bo, level, "
        "line_category) VALUES (702, 'PO_STANDARD', 'purchase_order', "
        "'line', 'standard')")
    conn.execute(
        'INSERT INTO purchase_order_lines (id, work_order_operation_id, '
        'line_type_id) VALUES (602, 401, 701)')
    conn.execute(
        'INSERT INTO purchase_order_lines (id, work_order_operation_id, '
        'line_type_id) VALUES (604, NULL, 702)')
    return conn


def add_invoice(conn, invoice_line_id, net_amount, order_line_id=None,
                receipt_line_id=None, line_type_id=701):
    conn.execute(
        'INSERT INTO vendor_invoice_lines (id, invoice_id, order_line_id, '
        'receipt_line_id, line_type_id, net_amount) VALUES (?, 900, ?, ?, ?, ?)',
        [invoice_line_id, order_line_id, receipt_line_id, line_type_id,
         net_amount])


def add_receipt_line(conn, receipt_line_id, order_line_id):
    conn.execute('INSERT INTO receipt_lines (id, order_line_id) VALUES (?, ?)',
                 [receipt_line_id, order_line_id])
