# -*- coding: utf-8 -*-
"""P1-c 保修覆盖测试替身：工单成本快照库（含 sla_coverages）与旧库迁移版。

放这里的理由：conftest 对 `test_*.py` 内的 raw SQL 会直接 SKIP，
建表与造数必须留在非测试模块。
"""
import sqlite3

from meta.tests.labor_costing_doubles import DictDS

#: 与生产 work_order_cost_snapshot 同形（v522 起含责任方列）
_SNAPSHOT_DDL = (
    'CREATE TABLE work_order_cost_snapshot ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'work_order_id INTEGER NOT NULL, '
    'material_actual_amount REAL NOT NULL, '
    'labor_actual_amount REAL NOT NULL, '
    'outsourced_actual_amount REAL NOT NULL, '
    'overhead_actual_amount REAL NOT NULL, '
    'total_actual_amount REAL NOT NULL, '
    'coverage_id INTEGER, '
    'covered_labor_amount REAL, '
    'covered_parts_amount REAL, '
    'covered_actual_amount REAL, '
    'billable_actual_amount REAL, '
    'source_hash VARCHAR(200) NOT NULL, '
    'finalized_at DATETIME NOT NULL, '
    'finalized_by VARCHAR(200), '
    'tenant_id INTEGER, '
    'created_at DATETIME)',
)

#: 旧库（v522 前）快照形状：无责任方列
_LEGACY_SNAPSHOT_DDL = (
    'CREATE TABLE work_order_cost_snapshot ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'work_order_id INTEGER NOT NULL, '
    'material_actual_amount REAL NOT NULL, '
    'labor_actual_amount REAL NOT NULL, '
    'outsourced_actual_amount REAL NOT NULL, '
    'overhead_actual_amount REAL NOT NULL, '
    'total_actual_amount REAL NOT NULL, '
    'source_hash VARCHAR(200) NOT NULL, '
    'finalized_at DATETIME NOT NULL, '
    'finalized_by VARCHAR(200), '
    'tenant_id INTEGER, '
    'created_at DATETIME)',
)

_SCHEMA = (
    'CREATE TABLE work_order_components ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, work_order_id INTEGER, '
    'issue_cost_amount REAL)',
    'CREATE TABLE time_entries ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, work_order_id INTEGER, '
    'minutes REAL, cost_amount REAL)',
    'CREATE TABLE work_order_operations ('
    'id INTEGER PRIMARY KEY, work_order_id INTEGER)',
    'CREATE TABLE purchase_order_lines ('
    'id INTEGER PRIMARY KEY, work_order_operation_id INTEGER, '
    'line_type_id INTEGER)',
    'CREATE TABLE receipt_lines ('
    'id INTEGER PRIMARY KEY, order_line_id INTEGER)',
    'CREATE TABLE vendor_invoice_lines ('
    'id INTEGER PRIMARY KEY, invoice_id INTEGER, order_line_id INTEGER, '
    'receipt_line_id INTEGER, line_type_id INTEGER, net_amount REAL)',
    'CREATE TABLE type_definitions ('
    'id INTEGER PRIMARY KEY, code TEXT, scope_bo TEXT, level TEXT, '
    'line_category TEXT)',
    'CREATE TABLE sla_coverages ('
    'id INTEGER PRIMARY KEY, code TEXT, labor_coverage_percent NUMERIC, '
    'parts_coverage_percent NUMERIC, freight_coverage_percent NUMERIC, '
    'coverage_limit_amount NUMERIC, tenant_id INTEGER DEFAULT 1)',
) + _SNAPSHOT_DDL


def _insert(conn, table, row):
    columns = list(row.keys())
    conn.execute('INSERT INTO %s (%s) VALUES (%s)' % (
        table, ', '.join(columns), ', '.join('?' * len(columns))),
        [row[column] for column in columns])


def coverage_db():
    """工单 1（覆盖组 7：人工 100% / 物料 50%）与工单 2（无覆盖）。

    工单 1：物料 1000 + 人工 400 + 外协 250 = 1650；
            覆盖 400 + 500 = 900，可计费 750（外协不在 labor/parts 内）。
    工单 2：物料 300 + 人工 100 = 400，无覆盖。
    """
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn()
    for ddl in _SCHEMA:
        conn.execute(ddl)
    _insert(conn, 'sla_coverages', {
        'id': 7, 'code': 'SLA-WARRANTY', 'labor_coverage_percent': 100,
        'parts_coverage_percent': 50, 'freight_coverage_percent': 0,
        'coverage_limit_amount': 100000})
    _insert(conn, 'work_order_components',
            {'work_order_id': 1, 'issue_cost_amount': 1000})
    _insert(conn, 'work_order_components',
            {'work_order_id': 2, 'issue_cost_amount': 300})
    _insert(conn, 'time_entries',
            {'work_order_id': 1, 'minutes': 240, 'cost_amount': 400})
    _insert(conn, 'time_entries',
            {'work_order_id': 2, 'minutes': 60, 'cost_amount': 100})
    # 工单 1 的工序委外 250（不计入 labor/parts 覆盖）
    _insert(conn, 'work_order_operations', {'id': 401, 'work_order_id': 1})
    _insert(conn, 'type_definitions', {
        'id': 701, 'code': 'PO_SUBCONTRACT', 'scope_bo': 'purchase_order',
        'level': 'line', 'line_category': 'subcontract'})
    _insert(conn, 'purchase_order_lines',
            {'id': 602, 'work_order_operation_id': 401, 'line_type_id': 701})
    _insert(conn, 'vendor_invoice_lines', {
        'id': 900, 'invoice_id': 90, 'order_line_id': 602,
        'receipt_line_id': None, 'line_type_id': 701, 'net_amount': 250})
    conn.commit()
    return DictDS(conn)


def work_order(work_order_id, coverage_id=None, tenant_id=1):
    """构造 `SELECT *` 形态的工单行（缺 coverage_id 列即「旧库」）。"""
    row = {'id': work_order_id, 'tenant_id': tenant_id}
    if coverage_id is not None:
        row['coverage_id'] = coverage_id
    return row


def snapshot_row(ds, work_order_id):
    """读取终算快照（dict 行）。"""
    return ds.query(
        'SELECT * FROM work_order_cost_snapshot WHERE work_order_id = ?',
        [work_order_id])[0]


def legacy_migration_conn(tmp_path):
    """v522 前的库：旧形状快照 + 一行历史终算（总成本 1200）+ 视图依赖表。"""
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn('legacy_work_order.db', tmp_path=tmp_path)
    conn.execute(_LEGACY_SNAPSHOT_DDL[0])
    for ddl in _SCHEMA:
        if ddl not in _SNAPSHOT_DDL:
            conn.execute(ddl)
    conn.execute(
        'CREATE TABLE work_orders (id INTEGER PRIMARY KEY, '
        'work_order_no TEXT, order_type TEXT, status TEXT, '
        'equipment_id INTEGER, cost_finalized_at TIMESTAMP, tenant_id INTEGER)')
    _insert(conn, 'work_order_cost_snapshot', {
        'work_order_id': 88, 'material_actual_amount': 1200,
        'labor_actual_amount': 0, 'outsourced_actual_amount': 0,
        'overhead_actual_amount': 0, 'total_actual_amount': 1200,
        'source_hash': 'legacy', 'finalized_at': '2026-12-01 08:00:00',
        'finalized_by': 'tester', 'tenant_id': 1,
        'created_at': '2026-12-01 08:00:00'})
    conn.commit()
    return conn