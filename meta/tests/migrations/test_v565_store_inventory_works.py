# ALLOW_RAW_SQL: 迁移用例在临时库自建 permissions / control_parameter_defs / transfer_orders 最小表
# -*- coding: utf-8 -*-
"""零售 R2 迁移 v565：store_receipt_notes + transfer_orders 扩列 + 权限 / 参数播种。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.1（R2）/ §12.7.4
"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v565__retail_store_inventory_works as v565  # noqa: E402

PARENT_DDL = (
    'CREATE TABLE IF NOT EXISTS permissions ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, '
    'resource_type TEXT, action TEXT)',
    'CREATE TABLE IF NOT EXISTS control_parameter_defs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, name TEXT, '
    'domain TEXT, value_type TEXT, default_value TEXT, status TEXT, '
    'description TEXT, tenant_id INTEGER NOT NULL DEFAULT 1, created_at TEXT)',
    'CREATE TABLE IF NOT EXISTS control_parameter_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, control_parameter_id INTEGER)',
    'CREATE TABLE IF NOT EXISTS transfer_orders ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, transfer_order_no TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS enum_types ('
    'id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT, '
    'dimension_schema TEXT, description TEXT, created_at TEXT)',
    'CREATE TABLE IF NOT EXISTS enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id TEXT, code TEXT, '
    'name TEXT, name_en TEXT, sort_order INTEGER, is_active INTEGER, '
    'is_system INTEGER, created_at TEXT)',
)


def _db(tmp_path):
    path = tmp_path / 'retail_r2.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in PARENT_DDL:
            conn.execute(ddl)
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


def test_migrate_creates_table_columns_and_indexes(tmp_path):
    path = _db(tmp_path)
    assert v565.migrate(path) is True
    assert v565.verify(path) is True
    columns = _columns(path, 'store_receipt_notes')
    assert set(v565.REQUIRED_COLUMNS) <= columns
    assert 'dispute_task_id' in columns

    conn = sqlite3.connect(path)
    try:
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list("store_receipt_notes")').fetchall()}
    finally:
        conn.close()
    assert set(v565.REQUIRED_INDEXES) <= indexes


def test_migrate_adds_transfer_columns(tmp_path):
    path = _db(tmp_path)
    v565.migrate(path)
    columns = _columns(path, 'transfer_orders')
    assert {'source', 'replenishment_request_no'} <= columns

    conn = sqlite3.connect(path)
    try:
        conn.execute("INSERT INTO transfer_orders (transfer_order_no) VALUES ('T1')")
        source = conn.execute(
            "SELECT source FROM transfer_orders WHERE transfer_order_no='T1'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert source == 'manual'


def test_migrate_seeds_permissions_and_params(tmp_path):
    path = _db(tmp_path)
    v565.migrate(path)
    conn = sqlite3.connect(path)
    try:
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM permissions').fetchall()}
        assert {code for code, _, _ in v565.PERMISSION_SEED} <= codes
        param_codes = {row[0] for row in conn.execute(
            'SELECT code FROM control_parameter_defs').fetchall()}
        assert {'retail.restock_lead_days', 'retail.auto_replenish'} <= param_codes
        domains = {row[0] for row in conn.execute(
            "SELECT domain FROM control_parameter_defs WHERE code LIKE 'retail.%'"
        ).fetchall()}
        enum_values = {row[0] for row in conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id='transfer_order_source'"
        ).fetchall()}
    finally:
        conn.close()
    assert domains == {'inventory'}
    assert enum_values == {'manual', 'replenishment'}


def test_migrate_is_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v565.migrate(path) is True
    assert v565.migrate(path) is True
    conn = sqlite3.connect(path)
    try:
        assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == len(
            v565.PERMISSION_SEED)
        assert conn.execute(
            'SELECT COUNT(*) FROM control_parameter_defs').fetchone()[0] == 2
    finally:
        conn.close()


def test_rollback_removes_table_and_seed_rows(tmp_path):
    path = _db(tmp_path)
    v565.migrate(path)
    assert v565.rollback(path) is True
    conn = sqlite3.connect(path)
    try:
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='store_receipt_notes'").fetchone()
        assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
        assert conn.execute(
            'SELECT COUNT(*) FROM control_parameter_defs').fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM enum_values WHERE "
            "enum_type_id='transfer_order_source'").fetchone()[0] == 0
    finally:
        conn.close()
    assert 'source' not in _columns(path, 'transfer_orders')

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
