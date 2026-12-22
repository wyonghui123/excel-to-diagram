# ALLOW_RAW_SQL: 迁移用例在临时库自建 permissions / enum / pricing 最小表
# -*- coding: utf-8 -*-
"""零售 R3 迁移 v566：5 张表 + 7 枚举 + 3 权限 + 门店价种子。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.7（B）
"""

import json
import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v566__retail_pricing_promotion as v566  # noqa: E402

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
    'CREATE TABLE IF NOT EXISTS factor_catalogs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, object_type TEXT, field_id TEXT, '
    'source_type TEXT, is_price_relevant INTEGER, description TEXT, '
    'created_at TEXT, updated_at TEXT)',
    'CREATE TABLE IF NOT EXISTS key_schemas ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, '
    'key_fields TEXT, description TEXT, created_at TEXT, updated_at TEXT)',
    'CREATE TABLE IF NOT EXISTS lookup_sequences ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, steps TEXT, '
    'description TEXT, created_at TEXT, updated_at TEXT)',
)


def _db(tmp_path):
    path = tmp_path / 'retail_r3.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in PARENT_DDL:
            conn.execute(ddl)
        # 门店价查找序列的第二槽位依赖既有物料键
        conn.execute(
            "INSERT INTO key_schemas (code, name, key_fields) "
            "VALUES ('KS_ITEM', '物料匹配键', '[\"item_id\"]')")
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


def test_migrate_creates_five_tables_with_indexes(tmp_path):
    path = _db(tmp_path)
    assert v566.migrate(path) is True
    assert v566.verify(path) is True
    for table, columns in v566.REQUIRED_COLUMNS.items():
        assert set(columns) <= _columns(path, table), table

    conn = sqlite3.connect(path)
    try:
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list("promotion_scopes")').fetchall()}
    finally:
        conn.close()
    assert {'uq_promotion_scopes_scope',
            'ix_promotion_scopes_store_promotion'} <= indexes


def test_migrate_seeds_seven_enums(tmp_path):
    path = _db(tmp_path)
    v566.migrate(path)
    conn = sqlite3.connect(path)
    try:
        for enum_type_id, _, _, values in v566.NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?',
                (enum_type_id,)).fetchall()}
            assert codes == {value[0] for value in values}, enum_type_id
    finally:
        conn.close()
    assert len(v566.NEW_ENUMS) == 7


def test_migrate_seeds_permissions(tmp_path):
    path = _db(tmp_path)
    v566.migrate(path)
    conn = sqlite3.connect(path)
    try:
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM permissions').fetchall()}
    finally:
        conn.close()
    assert codes == {'retail:publish_promotion', 'retail:revoke_promotion',
                     'retail:apply_clearance'}


def test_migrate_seeds_store_price_metamodel(tmp_path):
    path = _db(tmp_path)
    v566.migrate(path)
    conn = sqlite3.connect(path)
    try:
        factor = conn.execute(
            "SELECT source_type, is_price_relevant FROM factor_catalogs "
            "WHERE object_type='location' AND field_id='location_id'"
        ).fetchone()
        key_fields = conn.execute(
            "SELECT key_fields FROM key_schemas WHERE code='store_item'"
        ).fetchone()[0]
        steps = json.loads(conn.execute(
            "SELECT steps FROM lookup_sequences WHERE code='LK_STORE_ITEM'"
        ).fetchone()[0])
        item_schema_id = conn.execute(
            "SELECT id FROM key_schemas WHERE code='KS_ITEM'").fetchone()[0]
        store_schema_id = conn.execute(
            "SELECT id FROM key_schemas WHERE code='store_item'").fetchone()[0]
    finally:
        conn.close()
    assert factor == ('master', 1)
    assert json.loads(key_fields) == ['location_id', 'item_id']
    assert [step['seq'] for step in steps] == [10, 20]
    assert [step['key_schema_id'] for step in steps] == [
        store_schema_id, item_schema_id]


def test_migrate_is_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v566.migrate(path) is True
    before = _counts(path)
    assert v566.migrate(path) is True
    assert _counts(path) == before
    assert before['permissions'] == len(v566.PERMISSION_SEED)
    assert before['key_schemas'] == 2  # KS_ITEM + store_item
    assert before['lookup_sequences'] == 1


def _counts(path):
    conn = sqlite3.connect(path)
    try:
        return {
            'permissions': conn.execute(
                'SELECT COUNT(*) FROM permissions').fetchone()[0],
            'key_schemas': conn.execute(
                'SELECT COUNT(*) FROM key_schemas').fetchone()[0],
            'lookup_sequences': conn.execute(
                'SELECT COUNT(*) FROM lookup_sequences').fetchone()[0],
            'factor_catalogs': conn.execute(
                'SELECT COUNT(*) FROM factor_catalogs').fetchone()[0],
            'enum_values': conn.execute(
                'SELECT COUNT(*) FROM enum_values').fetchone()[0],
        }
    finally:
        conn.close()


def test_rollback_removes_tables_and_seed_rows(tmp_path):
    path = _db(tmp_path)
    v566.migrate(path)
    assert v566.rollback(path) is True
    conn = sqlite3.connect(path)
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert not ({'promotions', 'promotion_rules', 'promotion_scopes',
                     'store_stock_clearances', 'store_stock_clearance_lines'}
                    & tables)
        assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM factor_catalogs').fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM key_schemas WHERE code='store_item'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM lookup_sequences WHERE code='LK_STORE_ITEM'"
        ).fetchone()[0] == 0
        # 既有物料键不受影响
        assert conn.execute(
            "SELECT COUNT(*) FROM key_schemas WHERE code='KS_ITEM'"
        ).fetchone()[0] == 1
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
