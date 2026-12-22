# ALLOW_RAW_SQL: 迁移用例在临时库自建 permissions / enum / 控制参数最小表
# -*- coding: utf-8 -*-
"""零售 R6 迁移 v570：2 张表 + 2 枚举 + 3 权限码 + 参数 + 2 视图。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.11 B / §12.7.12
"""

import re
import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v570__retail_day_close as v570  # noqa: E402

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
)


def _db(tmp_path):
    path = tmp_path / 'retail_r6.db'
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
    assert v570.migrate(path) is True
    assert v570.verify(path) is True
    for table, columns in v570.REQUIRED_COLUMNS.items():
        assert set(columns) <= _columns(path, table), table
    assert {'uq_store_day_close_store_date',
            'ix_store_day_close_status'} <= _indexes(path, 'store_day_closes')
    assert {'uq_store_day_close_line_tender',
            'ix_store_day_close_line_diff_type'} <= _indexes(
                path, 'store_day_close_lines')
    assert {v570.VIEW_LATE, v570.VIEW_DETAIL} <= _views(path)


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
    path = _db(tmp_path)
    v570.migrate(path)
    conn = sqlite3.connect(path)
    try:
        for enum_type_id, _, _, values in v570.NEW_ENUMS:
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
    assert len(v570.NEW_ENUMS) == 2


def test_migrate_seeds_permissions_and_parameter(tmp_path):
    path = _db(tmp_path)
    v570.migrate(path)
    conn = sqlite3.connect(path)
    try:
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM permissions').fetchall()}
        params = {row[0] for row in conn.execute(
            'SELECT code FROM control_parameter_defs').fetchall()}
    finally:
        conn.close()
    assert codes == {'retail:reconcile_day_close', 'retail:close_day',
                     'retail:approve_day_close_variance'}
    assert params == {'retail.cash_variance_threshold'}


def test_migrate_is_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v570.migrate(path) is True
    before = _counts(path)
    assert v570.migrate(path) is True
    assert _counts(path) == before
    assert before['permissions'] == len(v570.PERMISSION_SEED)
    assert before['params'] == len(v570.PARAMS)


def _counts(path):
    conn = sqlite3.connect(path)
    try:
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
    finally:
        conn.close()


def test_rollback_removes_tables_views_and_seeds(tmp_path):
    path = _db(tmp_path)
    v570.migrate(path)
    assert v570.rollback(path) is True
    conn = sqlite3.connect(path)
    try:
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
