# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 DDL 与种子，验证列/索引/枚举与幂等回滚。
"""v493：服务进度口径 + 验收金额 + SLA 权益覆盖比例。"""

import sqlite3

from meta.migrations import v493__service_progress_payment as v493

DDL = [
    '''CREATE TABLE purchase_order_schedules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        line_id INTEGER NOT NULL,
        schedule_no INTEGER NOT NULL,
        schedule_kind VARCHAR(20) NOT NULL DEFAULT 'delivery'
            CHECK (schedule_kind IN ('delivery', 'service')),
        promised_date DATETIME NOT NULL,
        promised_qty REAL NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'planned'
            CHECK (status IN ('planned', 'confirmed', 'completed', 'cancelled')),
        received_qty REAL,
        completion_source VARCHAR(20),
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )''',
    'CREATE INDEX idx_po_sched_line ON purchase_order_schedules(line_id)',
    'CREATE TABLE purchase_order_lines (id INTEGER PRIMARY KEY, net_amount REAL)',
    'CREATE TABLE deliveries (id INTEGER PRIMARY KEY, doc_type VARCHAR(30), '
    'source_doc_type VARCHAR(30), title_transfer_point VARCHAR(20))',
    'CREATE TABLE delivery_lines (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'delivery_id INTEGER NOT NULL, line_no INTEGER NOT NULL, schedule_id INTEGER, '
    'source_line_id INTEGER, order_id INTEGER, order_line_id INTEGER, '
    "charge_basis VARCHAR(20) NOT NULL DEFAULT 'INVENTORY', "
    'asset_category_code VARCHAR(40), capitalization_flag INTEGER NOT NULL DEFAULT 0, '
    "asset_card_status VARCHAR(20) NOT NULL DEFAULT 'PENDING', item_id INTEGER, "
    'project_task_id INTEGER, uom_id INTEGER, arrived_qty REAL, rejected_qty REAL, '
    'rejection_reason_code VARCHAR(32), rejection_disposition VARCHAR(32), '
    'work_order_operation_id INTEGER, defect_type VARCHAR(20), lot_no VARCHAR(60), '
    'serial_no VARCHAR(60), hu_no VARCHAR(60), hu_type VARCHAR(32), '
    'putaway_location_id INTEGER, status VARCHAR(20), reversal_of_line_id INTEGER, '
    'created_at DATETIME, updated_at DATETIME, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE VIEW receipt_lines AS SELECT l.id, l.delivery_id AS receipt_id, '
    'COALESCE(l.arrived_qty, 0) AS qty_received '
    'FROM delivery_lines l',
    'CREATE TABLE sla_coverages (id INTEGER PRIMARY KEY, active INTEGER DEFAULT 1)',
    '''CREATE TABLE enum_types (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT, mutability TEXT,
        dimension_schema TEXT, description TEXT, created_at DATETIME
    )''',
    '''CREATE TABLE enum_values (
        enum_type_id TEXT NOT NULL, code TEXT NOT NULL, name TEXT, name_en TEXT,
        sort_order INTEGER, is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0,
        created_at DATETIME
    )''',
]


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            conn.execute(ddl)
        conn.execute(
            'INSERT INTO purchase_order_schedules '
            '(order_id, line_id, schedule_no, promised_date, promised_qty) '
            "VALUES (1, 1, 1, '2026-12-01', 10)")
        conn.execute('INSERT INTO purchase_order_lines (id, net_amount) VALUES (1, 100)')
        conn.execute('INSERT INTO delivery_lines (id, delivery_id, line_no, arrived_qty) '
                 'VALUES (1, 1, 1, 2)')
        conn.execute('INSERT INTO sla_coverages (id, active) VALUES (1, 1)')
        conn.commit()
    finally:
        conn.close()
    return db_path


def _columns(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[1]: row[3] for row in conn.execute(
            'PRAGMA table_info(%s)' % table)}
    finally:
        conn.close()


def test_迁移加列并放宽_promised_qty(tmp_path):
    db_path = _make_db(tmp_path)
    assert v493.migrate(db_path) is True
    assert v493.verify(db_path) is True

    sched = _columns(db_path, 'purchase_order_schedules')
    assert 'promised_amount' in sched and 'promised_percent' in sched
    assert sched['promised_qty'] == 0, 'promised_qty 应放宽为可空'
    assert _columns(db_path, 'purchase_order_lines')['service_progress_basis'] == 1
    assert 'accepted_amount' in _columns(db_path, 'delivery_lines')
    assert 'accepted_amount' in _columns(db_path, 'receipt_lines'), '视图须投影验收金额'
    sla = _columns(db_path, 'sla_coverages')
    for column in ('labor_coverage_percent', 'parts_coverage_percent',
                   'freight_coverage_percent', 'coverage_limit_amount'):
        assert column in sla

    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            'SELECT id, promised_qty FROM purchase_order_schedules').fetchall()
        assert rows == [(1, 10)], '重建表须保留原数据'
        indexes = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='purchase_order_schedules'")]
        assert 'idx_po_sched_line' in indexes
        count = conn.execute(
            "SELECT COUNT(*) FROM enum_values "
            "WHERE enum_type_id = 'service_progress_basis'").fetchone()[0]
        assert count == 3
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v493.migrate(db_path) is True
    assert v493.migrate(db_path) is True
    assert v493.verify(db_path) is True
    assert _columns(db_path, 'purchase_order_schedules')['promised_qty'] == 0


def test_回滚恢复_非空与删列(tmp_path):
    db_path = _make_db(tmp_path)
    assert v493.migrate(db_path) is True
    assert v493.rollback(db_path) is True
    assert v493.verify(db_path) is False

    sched = _columns(db_path, 'purchase_order_schedules')
    assert 'promised_amount' not in sched and 'promised_percent' not in sched
    assert sched['promised_qty'] == 1, '回滚后 promised_qty 应恢复 NOT NULL'
    assert 'service_progress_basis' not in _columns(db_path, 'purchase_order_lines')
    assert 'accepted_amount' not in _columns(db_path, 'delivery_lines')
    assert 'accepted_amount' not in _columns(db_path, 'receipt_lines')
    assert 'labor_coverage_percent' not in _columns(db_path, 'sla_coverages')

    conn = sqlite3.connect(str(db_path))
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM enum_types "
            "WHERE id = 'service_progress_basis'").fetchone()[0]
        assert count == 0
        rows = conn.execute(
            'SELECT promised_qty FROM purchase_order_schedules').fetchall()
        assert rows == [(10,)]
    finally:
        conn.close()


def test_回滚再迁移(tmp_path):
    db_path = _make_db(tmp_path)
    assert v493.migrate(db_path) is True
    assert v493.rollback(db_path) is True
    assert v493.migrate(db_path) is True
    assert v493.verify(db_path) is True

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
