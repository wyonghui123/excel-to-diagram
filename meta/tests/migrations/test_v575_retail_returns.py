# ALLOW_RAW_SQL: 迁移用例在临时库自建 permissions / enum / 控制参数 / ALTER 目标最小表
# -*- coding: utf-8 -*-
"""零售 R5 迁移 v575：2 表 + 4 枚举 + 8 权限码 + 4 参数 + 3 视图 + ALTER 3 表。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.13（D-R80–D-R90）
"""

import re
import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v575__retail_returns as v575  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT = REPO_ROOT / 'meta' / 'schemas' / 'generated_schema.sql'

PARENT_DDL = (
    'CREATE TABLE IF NOT EXISTS permissions ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, '
    'resource_type TEXT, action TEXT)',
    'CREATE TABLE IF NOT EXISTS enum_types ('
    'id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT, '
    'dimension_schema TEXT, description TEXT, created_at TEXT)',
    'CREATE TABLE IF NOT EXISTS enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id TEXT, code TEXT, '
    'name TEXT, name_en TEXT, sort_order INTEGER, is_active INTEGER, '
    'is_system INTEGER, created_at TEXT)',
    'CREATE TABLE IF NOT EXISTS control_parameter_defs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, domain TEXT, '
    'value_type TEXT, default_value TEXT, description TEXT, status TEXT, '
    'tenant_id INTEGER, created_at TEXT, UNIQUE (tenant_id, code))',
    'CREATE TABLE IF NOT EXISTS control_parameter_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, control_parameter_id INTEGER, '
    'org_id INTEGER, specificity_rank INTEGER DEFAULT 100, value TEXT, '
    'status TEXT, tenant_id INTEGER, created_at TEXT)',
    'CREATE TABLE IF NOT EXISTS retail_payments ('
    'created_at DATETIME, created_by VARCHAR(200), updated_by VARCHAR(200), '
    'id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER NOT NULL, '
    'line_no INTEGER NOT NULL, '
    "direction VARCHAR(20) NOT NULL DEFAULT 'in', tender_type VARCHAR(20) NOT NULL, "
    'amount REAL NOT NULL, external_ref VARCHAR(128), '
    "status VARCHAR(20) NOT NULL DEFAULT 'registered', authorized_at DATETIME, "
    'captured_at DATETIME, original_payment_id INTEGER, '
    'tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT(40))',
    'CREATE TABLE IF NOT EXISTS items ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE IF NOT EXISTS store_profiles ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, location_id INTEGER, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE IF NOT EXISTS retail_transactions ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, store_id INTEGER, receipt_no TEXT, '
    'business_date DATETIME, status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE IF NOT EXISTS retail_transaction_lines ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER, '
    'line_no INTEGER, item_id INTEGER, uom_id INTEGER, quantity REAL, '
    'unit_price REAL, line_net REAL, tax_code_id INTEGER, '
    'tax_amount REAL, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE IF NOT EXISTS store_day_closes ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, store_id INTEGER, '
    'business_date DATETIME, status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE IF NOT EXISTS store_day_close_lines ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, store_day_close_id INTEGER, '
    'tender_type TEXT, expected_amount REAL, declared_amount REAL, '
    'diff_amount REAL, diff_type TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
)


def _db(tmp_path):
    path = tmp_path / 'retail_r5.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in PARENT_DDL:
            conn.execute(ddl)
        conn.execute(
            'INSERT INTO retail_payments (transaction_id, line_no, direction, '
            "tender_type, amount, status, tenant_id) "
            "VALUES (1, 1, 'in', 'cash', 10, 'registered', 1)")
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


def _indexes(path, table):
    conn = sqlite3.connect(path)
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA index_list("%s")' % table).fetchall()}
    finally:
        conn.close()


def _views(path):
    conn = sqlite3.connect(path)
    try:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='view'").fetchall()}
    finally:
        conn.close()


def _normalize(block):
    return '\n'.join(line.rstrip() for line in block.strip().splitlines())


def test_migrate_creates_tables_views_and_indexes(tmp_path):
    path = _db(tmp_path)
    assert v575.migrate(path) is True
    assert v575.verify(path) is True
    for table, columns in v575.REQUIRED_COLUMNS.items():
        assert set(columns) <= _columns(path, table), table
    assert {'uq_retail_return_offline_key',
            'uq_retail_return_exchange_txn'} <= _indexes(path, 'retail_returns')
    assert {'uq_retail_return_line_no',
            'ix_retail_return_line_original'} <= _indexes(
                path, 'retail_return_lines')
    assert 'ix_retail_payment_retail_return' in _indexes(
        path, 'retail_payments')
    assert {v575.VIEW_RETURNABLE, v575.VIEW_PAYMENT_SUMMARY,
            v575.VIEW_DAY_CLOSE_DETAIL} <= _views(path)


def test_table_ddl_matches_snapshot(tmp_path):
    """两表 + v575 形态 retail_payments DDL 与 generated_schema.sql 逐字一致。"""
    snapshot = SNAPSHOT.read_text(encoding='utf-8')
    blocks = {
        match.group(1): match.group(0)
        for match in re.finditer(
            r'CREATE TABLE IF NOT EXISTS (\w+) \(\n.*?\n\)', snapshot, re.S)}
    statements = list(v575.TABLE_SQLS) + [v575.PAYMENTS_V575_SQL]
    for statement in statements:
        table = re.search(r'EXISTS (\w+) \(', statement).group(1)
        assert table in blocks, table
        assert _normalize(statement) == _normalize(blocks[table]), table
    for statement in list(v575.INDEX_SQLS) + list(v575.PAYMENT_INDEX_SQLS):
        assert ' '.join(statement.split()) in ' '.join(snapshot.split())


def test_alter_tables_and_rebuild_preserves_rows(tmp_path):
    path = _db(tmp_path)
    v575.migrate(path)
    conn = sqlite3.connect(path)
    try:
        columns = {row[1]: row for row in conn.execute(
            'PRAGMA table_info("retail_payments")').fetchall()}
        assert 'retail_return_id' in columns
        assert columns['transaction_id'][3] == 0  # notnull=0
        assert 'is_returnable' in {row[1] for row in conn.execute(
            'PRAGMA table_info("items")').fetchall()}
        profile_cols = {row[1] for row in conn.execute(
            'PRAGMA table_info("store_profiles")').fetchall()}
        assert {'return_window_days', 'price_adjust_window_days'} <= profile_cols
        row = conn.execute(
            'SELECT amount, direction FROM retail_payments WHERE id = 1'
        ).fetchone()
        assert row == (10, 'in')
    finally:
        conn.close()


def test_payment_direction_triggers(tmp_path):
    path = _db(tmp_path)
    v575.migrate(path)
    conn = sqlite3.connect(path)
    try:
        # in 行带 retail_return_id → 拒绝
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO retail_payments (transaction_id, line_no, direction, "
                "tender_type, amount, status, retail_return_id, tenant_id) "
                "VALUES (1, 2, 'in', 'cash', 5, 'registered', 1, 1)")
        # out 行既无 retail_return_id 也无 transaction_id → 拒绝
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO retail_payments (transaction_id, line_no, direction, "
                "tender_type, amount, status, retail_return_id, tenant_id) "
                "VALUES (NULL, 3, 'out', 'cash', 5, 'registered', NULL, 1)")
    finally:
        conn.close()


def test_migrate_seeds_four_locked_enums(tmp_path):
    path = _db(tmp_path)
    v575.migrate(path)
    conn = sqlite3.connect(path)
    try:
        for enum_type_id, _, _, values in v575.NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?',
                (enum_type_id,)).fetchall()}
            assert codes == {value[0] for value in values}, enum_type_id
            mutability = conn.execute(
                'SELECT mutability FROM enum_types WHERE id=?',
                (enum_type_id,)).fetchone()[0]
            assert mutability == 'locked'
    finally:
        conn.close()
    assert len(v575.NEW_ENUMS) == 4


def test_migrate_seeds_permissions_and_params(tmp_path):
    path = _db(tmp_path)
    v575.migrate(path)
    conn = sqlite3.connect(path)
    try:
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM permissions').fetchall()}
        params = {row[0] for row in conn.execute(
            'SELECT code FROM control_parameter_defs').fetchall()}
    finally:
        conn.close()
    assert codes == {row[0] for row in v575.PERMISSION_SEED}
    assert len(codes) == 8
    assert params == {row[0] for row in v575.PARAMS}
    assert 'retail.return.cross_store' in params


def _counts(path):
    conn = sqlite3.connect(path)
    try:
        return {
            'returns': conn.execute(
                'SELECT COUNT(*) FROM retail_returns').fetchone()[0],
            'lines': conn.execute(
                'SELECT COUNT(*) FROM retail_return_lines').fetchone()[0],
            'permissions': conn.execute(
                'SELECT COUNT(*) FROM permissions').fetchone()[0],
            'enums': conn.execute(
                'SELECT COUNT(*) FROM enum_types').fetchone()[0],
            'enum_values': conn.execute(
                'SELECT COUNT(*) FROM enum_values').fetchone()[0],
            'params': conn.execute(
                'SELECT COUNT(*) FROM control_parameter_defs').fetchone()[0],
        }
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v575.migrate(path) is True
    before = _counts(path)
    assert v575.migrate(path) is True
    assert _counts(path) == before
    assert before['permissions'] == len(v575.PERMISSION_SEED)
    assert before['params'] == len(v575.PARAMS)


def test_rollback_restores_shape(tmp_path):
    path = _db(tmp_path)
    assert v575.migrate(path) is True
    assert v575.rollback(path) is True
    conn = sqlite3.connect(path)
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert 'retail_returns' not in tables
        assert 'retail_return_lines' not in tables
        payment_cols = {row[1] for row in conn.execute(
            'PRAGMA table_info("retail_payments")').fetchall()}
        assert 'retail_return_id' not in payment_cols
        assert 'is_returnable' not in {row[1] for row in conn.execute(
            'PRAGMA table_info("items")').fetchall()}
        assert conn.execute(
            'SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
    finally:
        conn.close()
    views = _views(path)
    assert v575.VIEW_RETURNABLE not in views
    assert v575.VIEW_PAYMENT_SUMMARY not in views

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
