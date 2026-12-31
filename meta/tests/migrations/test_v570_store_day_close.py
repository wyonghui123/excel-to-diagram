# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具经 new_compat_conn 翻译（AUTOINCREMENT→PG IDENTITY 等），双后端已验证。
# ALLOW_RAW_SQL: 迁移测试在用例级最小库直写父表 DDL，验证建表/视图/种子/幂等/回滚。
"""零售 R6 迁移 v570：2 张表 + 2 枚举 + 3 权限码 + 参数 + 2 视图。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.11 B / §12.7.12
"""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v570__retail_day_close as v570  # noqa: E402
from meta.tests import test_db_support as _tds  # noqa: E402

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
    'CREATE TABLE IF NOT EXISTS retail_transactions ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, store_id INTEGER, receipt_no TEXT, '
    'business_date DATETIME, submitted_at DATETIME, occurred_at DATETIME, '
    'rounding_amount REAL, net_amount REAL, status TEXT, posting_state TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE IF NOT EXISTS retail_payments ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER, '
    'tender_type TEXT, direction TEXT, amount REAL, external_ref TEXT, '
    'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
)


def _db(tmp_path):
    conn = _tds.new_compat_conn('retail_r6.db', tmp_path=tmp_path)
    for ddl in PARENT_DDL:
        conn.execute(ddl)
    conn.commit()
    return conn


def _columns(conn, table):
    return {row[1] for row in conn.execute(
        'PRAGMA table_info(%s)' % table).fetchall()}


def _indexes(conn, table):
    return {row[1] for row in conn.execute(
        'PRAGMA index_list(%s)' % table).fetchall()}


def _views(conn):
    return {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='view'").fetchall()}


def _normalize(block):
    return '\n'.join(line.rstrip() for line in block.strip().splitlines())


def test_migrate_creates_tables_views_and_indexes(tmp_path):
    conn = _db(tmp_path)
    assert v570.migrate_conn(conn) is True
    conn.commit()
    assert v570.verify_conn(conn) is True
    for table, columns in v570.REQUIRED_COLUMNS.items():
        assert set(columns) <= _columns(conn, table), table
    assert {'uq_store_day_close_store_date',
            'ix_store_day_close_status'} <= _indexes(conn, 'store_day_closes')
    assert {'uq_store_day_close_line_tender',
            'ix_store_day_close_line_diff_type'} <= _indexes(
                conn, 'store_day_close_lines')
    assert {v570.VIEW_LATE, v570.VIEW_DETAIL} <= _views(conn)


def test_table_ddl_matches_snapshot(tmp_path):
    """两表 DDL 与 generated_schema.sql 逐字一致（单一来源 = YAML + 生成器）。"""
    snapshot = SNAPSHOT.read_text(encoding='utf-8')
    blocks = {
        match.group(1): match.group(0)
        for match in re.finditer(
            r'CREATE TABLE IF NOT EXISTS (\w+) \(\n.*?\n\)', snapshot, re.S)}
    for statement in v570.TABLE_SQLS:
        table = re.search(r'EXISTS (\w+) \(', statement).group(1)
        assert table in blocks, table
        assert _normalize(statement) == _normalize(blocks[table]), table
    for statement in v570.INDEX_SQLS:
        assert ' '.join(statement.split()) in ' '.join(snapshot.split())


def test_migrate_seeds_two_locked_enums(tmp_path):
    conn = _db(tmp_path)
    v570.migrate_conn(conn)
    conn.commit()
    for enum_type_id, _, _, values in v570.NEW_ENUMS:
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=?',
            (enum_type_id,)).fetchall()}
        assert codes == {value[0] for value in values}, enum_type_id
        mutability = conn.execute(
            'SELECT mutability FROM enum_types WHERE id=?',
            (enum_type_id,)).fetchone()[0]
        assert mutability == 'locked'
    assert len(v570.NEW_ENUMS) == 2


def test_migrate_seeds_permissions_and_parameter(tmp_path):
    conn = _db(tmp_path)
    v570.migrate_conn(conn)
    conn.commit()
    codes = {row[0] for row in conn.execute(
        'SELECT code FROM permissions').fetchall()}
    params = {row[0] for row in conn.execute(
        'SELECT code FROM control_parameter_defs').fetchall()}
    assert codes == {'retail:reconcile_day_close', 'retail:close_day',
                     'retail:approve_day_close_variance'}
    assert params == {'retail.cash_variance_threshold'}


def test_migrate_is_idempotent(tmp_path):
    conn = _db(tmp_path)
    assert v570.migrate_conn(conn) is True
    conn.commit()
    before = _counts(conn)
    assert v570.migrate_conn(conn) is True
    conn.commit()
    assert _counts(conn) == before
    assert before['permissions'] == len(v570.PERMISSION_SEED)
    assert before['params'] == len(v570.PARAMS)


def _counts(conn):
    return {
        'permissions': conn.execute(
            'SELECT COUNT(*) FROM permissions').fetchone()[0],
        'enum_values': conn.execute(
            'SELECT COUNT(*) FROM enum_values').fetchone()[0],
        'params': conn.execute(
            'SELECT COUNT(*) FROM control_parameter_defs').fetchone()[0],
        'tables': conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name IN ('store_day_closes', 'store_day_close_lines')"
        ).fetchone()[0],
    }


def test_rollback_removes_tables_views_and_seeds(tmp_path):
    conn = _db(tmp_path)
    v570.migrate_conn(conn)
    conn.commit()
    assert v570.rollback_conn(conn) is True
    tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    views = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='view'").fetchall()}
    assert not {'store_day_closes', 'store_day_close_lines'} & tables
    assert not {v570.VIEW_LATE, v570.VIEW_DETAIL} & views
    assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0] == 0
    assert conn.execute(
        'SELECT COUNT(*) FROM control_parameter_defs').fetchone()[0] == 0
