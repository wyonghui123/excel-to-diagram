# -*- coding: utf-8 -*-
"""v323 供应商寄售核心迁移测试（幂等 + 终态一致）。

覆盖: 4 张表 / vendor_invoice_lines 新增锚点列 / 类型-序列绑定 /
      移动类型 / 参数 / 取价链 / doc_flow_rule / 权限码。
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest  # noqa: E402

pytestmark = pytest.mark.unit

from meta.migrations import v323__consignment_core as migration  # noqa: E402

SCHEMA = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    scope_bo TEXT,
    level TEXT,
    document_category TEXT,
    default_type_id INTEGER,
    number_sequence_id INTEGER,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    pattern TEXT,
    scope_fields TEXT,
    date_field TEXT,
    start_value INTEGER,
    on_exhaust TEXT,
    preview TEXT,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE inventory_transaction_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'receipt',
    direction TEXT NOT NULL DEFAULT 'in',
    affects_on_hand INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active',
    sort_order INTEGER NOT NULL DEFAULT 0,
    description TEXT,
    created_at TEXT
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    domain TEXT NOT NULL DEFAULT 'sales',
    value_type TEXT NOT NULL DEFAULT 'string',
    target_bo TEXT,
    default_value TEXT,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE key_schemas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    key_fields TEXT,
    description TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE rate_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    rate_class TEXT NOT NULL,
    calc_type TEXT NOT NULL DEFAULT 'percent',
    rate_source TEXT NOT NULL DEFAULT 'rate_record',
    sign TEXT NOT NULL DEFAULT '+',
    rounding TEXT,
    numeric_field TEXT,
    display_scale TEXT,
    exclusion_group_id INTEGER,
    manual_allowed INTEGER NOT NULL DEFAULT 0,
    mandatory INTEGER NOT NULL DEFAULT 0,
    statistical INTEGER NOT NULL DEFAULT 0,
    lookup_sequence_id INTEGER,
    description TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE rate_tables (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    type TEXT,
    currency TEXT NOT NULL,
    owner_org_id INTEGER,
    status TEXT NOT NULL DEFAULT 'draft',
    description TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE doc_flow_rule (
    rule_id TEXT PRIMARY KEY,
    source_bo TEXT,
    target_bo TEXT,
    source_qty_field TEXT,
    target_qty_field TEXT,
    pool TEXT,
    status TEXT,
    field_map TEXT,
    split_key TEXT,
    target_line_bo TEXT,
    head_fk_field TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT,
    resource_type TEXT,
    action TEXT
);
CREATE TABLE vendor_invoice_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER,
    item_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def _make_db(tmp_path):
    db = tmp_path / 'consignment.db'
    conn = sqlite3.connect(str(db))
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    return db


def _snapshot(db):
    conn = sqlite3.connect(str(db))
    try:
        def count(sql):
            return conn.execute(sql).fetchone()[0]
        return {
            'tables': count(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                "AND name LIKE 'consignment%'"),
            'types': count("SELECT COUNT(*) FROM type_definitions"),
            'seqs': count('SELECT COUNT(*) FROM number_sequences'),
            'bindings': count(
                'SELECT COUNT(*) FROM type_definitions '
                'WHERE number_sequence_id IS NOT NULL'),
            'txn': count(
                "SELECT COUNT(*) FROM inventory_transaction_types "
                "WHERE code = 'CONSIGN_CONSUME'"),
            'params': count(
                "SELECT COUNT(*) FROM control_parameter_defs "
                "WHERE code LIKE 'inventory.consignment_%'"),
            'rate_types': count(
                "SELECT COUNT(*) FROM rate_types WHERE code = 'CP_CONSIGN_PRICE'"),
            'rate_tables': count(
                "SELECT COUNT(*) FROM rate_tables WHERE code = 'CP_CONSIGN_2026'"),
            'rules': count("SELECT COUNT(*) FROM doc_flow_rule"),
            'perms': count('SELECT COUNT(*) FROM permissions'),
        }
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    db = _make_db(tmp_path)
    assert migration.migrate(db) is True
    first = _snapshot(db)
    assert migration.migrate(db) is True
    second = _snapshot(db)

    assert first == second
    assert first['tables'] == 4
    assert first['types'] == 3
    assert first['seqs'] == 3
    assert first['bindings'] == 3
    assert first['txn'] == 1
    assert first['params'] == 5
    assert first['rate_types'] == 1
    assert first['rate_tables'] == 1
    assert first['rules'] == 1
    assert first['perms'] == 5


def test_vendor_invoice_line_column_and_verify(tmp_path):
    db = _make_db(tmp_path)
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(vendor_invoice_lines)')}
    finally:
        conn.close()
    assert 'consignment_settlement_line_id' in cols
    assert migration.verify(db) is True


def test_po_consign_type_is_consignment_category(tmp_path):
    db = _make_db(tmp_path)
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        row = conn.execute(
            "SELECT document_category FROM type_definitions "
            "WHERE code = 'PO_CONSIGN'").fetchone()
    finally:
        conn.close()
    assert row == ('consignment',)


def test_v324_fills_missing_action_permissions(tmp_path):
    """v324 补齐 create / generate / confirm_supplier 三条权限码且幂等。"""
    from meta.migrations import v324__consignment_permissions_fill as m324

    db = _make_db(tmp_path)
    assert migration.migrate(db) is True
    assert m324.migrate(db) is True
    assert m324.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        codes = {row[0] for row in conn.execute(
            "SELECT code FROM permissions WHERE code LIKE 'consignment_%'")}
    finally:
        conn.close()
    assert codes == {
        'consignment_consumption:create',
        'consignment_consumption:confirm',
        'consignment_consumption:reverse',
        'consignment_settlement:generate',
        'consignment_settlement:issue',
        'consignment_settlement:reverse',
        'consignment_settlement:close',
        'consignment_settlement:confirm_supplier',
    }
    assert m324.verify(db) is True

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
