# ALLOW_RAW_SQL: 用例在 tmp_path 临时库自建表与种子（不触碰共享库）
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 租户核心用例含 SQLite 方言/兼容视图断言（双后端可运行）
"""租户核心契约（分类 / fail-closed 上下文 / 迁移 / 改写器）合并测试

合并来源（断言原样保留，仅共享 import / 常量 / helper / fixture）：
  - test_tenant_classification.py：租户表分类契约冻结（P0）
  - test_tenant_context_failclosed.py：T7.5 改写钩子 fail-closed + system_scope 白名单
  - test_tenant_migration.py：v286 租户基础迁移测试（P1）
  - test_tenant_sql_rewriter.py：TenantSqlRewriter 单测（T5.1）
"""

from __future__ import annotations

import importlib.util
import logging
import os
import re
import sqlite3
from pathlib import Path

os.environ.setdefault("ALLOW_RAW_SQL", "1")

import pytest

pytestmark = pytest.mark.unit

# [P2 批 84] 含「无租户上下文」回退/拒绝用例，P2_SESSION_SEED=1 会话级种子
# 不得预先绑定 tenant_scope(1)。
P2_NO_SESSION_TENANT = True

from meta.core import tenancy
from meta.core.sql_adapters import PostgreSQLAdapter, SQLiteAdapter
from meta.core.tenant_context import (
    current_tenant_id,
    explicit_tenant_id,
    is_system_scope,
    system_scope,
    tenant_scope,
)
from meta.core.tenant_sql_rewriter import (
    TenantContextMissingError,
    TenantRewriteError,
    TenantSqlRewriter,
    get_rewrite_stats,
    reset_rewrite_stats,
)

# ======================================================================
# 1. 租户表分类（test_tenant_classification.py）
# ======================================================================
PROJECT_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = PROJECT_ROOT / "meta" / "schemas" / "generated_schema.sql"


def _schema_tables() -> set:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    return set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+([A-Za-z0-9_]+)", sql))


def test_schema_snapshot_exists():
    assert SCHEMA_PATH.is_file(), f"缺少 schema 快照: {SCHEMA_PATH}"


def test_every_table_is_classified():
    tables = _schema_tables()
    known = tenancy.ALL_TABLES
    missing = sorted(tables - known)
    assert not missing, f"以下表未分类，请加入 meta/core/tenancy.py: {missing}"


def test_sets_are_pairwise_disjoint():
    assert not (tenancy.PLATFORM_TABLES & tenancy.TENANT_SCOPED_TABLES)
    assert not (tenancy.PLATFORM_TABLES & tenancy.EXEMPT_TABLES)
    assert not (tenancy.TENANT_SCOPED_TABLES & tenancy.EXEMPT_TABLES)


def test_exempt_tables_keep_legacy_semantics():
    """豁免集合 = 属性域 5 表（历史语义）+ schema 声明 tenancy: exempt 的表。

    B2 起 schema 是真源（meta/core/tenant_tables_generated.py 由
    tools/gen_tenant_tables.py 生成），手工清单只作历史存量，取并集。
    """
    legacy = {
        "attribute_definitions",
        "attribute_scopes",
        "batch_attribute_values",
        "item_attribute_values",
        "party_attribute_values",
    }
    assert legacy <= tenancy.EXEMPT_TABLES, \
        f"属性域豁免表缺失: {sorted(legacy - tenancy.EXEMPT_TABLES)}"
    # [WP3 2026-12-23] 分类单一真源：不再相减掩盖，四类互斥由生成器不变量保证
    expected = set(tenancy.SCHEMA_EXEMPT_TABLES)
    assert tenancy.EXEMPT_TABLES == expected, \
        f"豁免集合与 schema 声明不一致: 多 {sorted(tenancy.EXEMPT_TABLES - expected)} / " \
        f"缺 {sorted(expected - tenancy.EXEMPT_TABLES)}"


def test_core_business_tables_are_tenant_scoped():
    for table in ("users", "orgs", "sales_orders", "attachments", "audit_logs"):
        assert tenancy.is_tenant_scoped(table), f"{table} 必须参与租户隔离"
    for table in ("menus", "permissions", "business_objects"):
        assert not tenancy.is_tenant_scoped(table), f"{table} 属平台定义表"
    for table in ("attribute_definitions", "item_attribute_values"):
        assert not tenancy.is_tenant_scoped(table), f"{table} 属属性域例外表"


def test_undeclared_table_defaults_to_tenant_scoped():
    """B2 反向默认：未登记的新表按租户表处理，避免新 BO 静默变成跨租户可见。"""
    assert tenancy.is_tenant_scoped('zz_brand_new_bo_table') is True
    assert tenancy.is_tenant_scoped('') is False


def test_schema_declared_tenant_tables_are_registered():
    """schema 默认归类的表必须进入租户集合（平台表与 exempt 由加载时剔除）。"""
    from meta.core.tenant_tables_generated import SCHEMA_TENANT_TABLES

    effective = set(SCHEMA_TENANT_TABLES)
    assert effective <= tenancy.TENANT_SCOPED_TABLES
    assert not (effective & tenancy.PLATFORM_TABLES)
    assert not (effective & tenancy.EXEMPT_TABLES)


def test_global_dictionaries_are_platform():
    """全局标准字典：所有租户共享同一份，不参与行级租户过滤（2026-11-18 复核）。"""
    for table in ("regions", "incoterms"):
        assert not tenancy.is_tenant_scoped(table), f"{table} 属全局标准字典"
        assert table in tenancy.PLATFORM_TABLES


def test_tenant_id_conventions():
    assert tenancy.PLATFORM_TENANT_ID == 0
    assert tenancy.DEFAULT_TENANT_ID == 1
    assert tenancy.TENANT_TYPES == ("platform", "self", "customer")


def test_resolve_tenant_db_returns_main_db_in_pool_mode():
    assert tenancy.resolve_tenant_db(tenancy.DEFAULT_TENANT_ID)
    with pytest.raises(ValueError):
        tenancy.resolve_tenant_db(None)


# ======================================================================
# 2. 改写钩子 fail-closed + system_scope（test_tenant_context_failclosed.py）
# ======================================================================
TABLE = 'users'


@pytest.fixture(autouse=True)
def _reset_state(monkeypatch):
    monkeypatch.delenv('TENANT_SQL_REWRITE', raising=False)
    reset_rewrite_stats()
    yield
    reset_rewrite_stats()


@pytest.fixture()
def ds(tmp_path):
    from meta.tests.pg_test_support import make_ds

    data_source = make_ds(tmp_path, 'tenant_failclosed.db')
    data_source.execute(
        'CREATE TABLE {0} ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'name TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)'.format(TABLE)
    )
    data_source.execute(
        "INSERT INTO {0} (name, tenant_id) VALUES ('t1-row', 1), ('t2-row', 2)".format(TABLE)
    )
    data_source.commit()
    return data_source


def _names(ds):
    return [row[0] for row in ds.execute('SELECT name FROM {0} ORDER BY id'.format(TABLE)).fetchall()]


# ----------------------------------------------------------------------
# 上下文
# ----------------------------------------------------------------------

def test_explicit_tenant_id_is_none_without_context(monkeypatch):
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    assert explicit_tenant_id() is None
    # 兼容：旧调用仍回落默认租户 1
    assert current_tenant_id() == 1


def test_tenant_scope_sets_and_restores_explicit_tenant():
    with tenant_scope(2):
        assert explicit_tenant_id() == 2
        with tenant_scope(3):
            assert explicit_tenant_id() == 3
        assert explicit_tenant_id() == 2
    assert explicit_tenant_id() is None


def test_system_scope_flag_audit_and_restore(caplog):
    caplog.set_level(logging.WARNING, logger='meta.tenant.audit')
    with tenant_scope(2):
        with system_scope('platform_report'):
            assert is_system_scope()
            assert explicit_tenant_id() == 2
    assert not is_system_scope()
    assert any(
        'system_scope enter reason=platform_report' in record.getMessage()
        for record in caplog.records
    )


# ----------------------------------------------------------------------
# 执行入口（SQLiteAdapter）
# ----------------------------------------------------------------------

def test_execute_enforce_without_context_is_rejected(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with pytest.raises(TenantContextMissingError):
        ds.execute('SELECT name FROM {0}'.format(TABLE))


def test_execute_enforce_scopes_to_current_tenant(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with tenant_scope(2):
        assert _names(ds) == ['t2-row']


def test_execute_enforce_system_scope_bypasses_filter(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with system_scope('platform_report'):
        assert _names(ds) == ['t1-row', 't2-row']


def test_execute_shadow_without_context_keeps_original_sql(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'shadow')
    assert _names(ds) == ['t1-row', 't2-row']


def test_insert_enforce_without_context_is_rejected(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with pytest.raises(TenantContextMissingError):
        ds.insert(TABLE, {'name': 'blocked'})


def test_insert_enforce_uses_explicit_tenant(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with tenant_scope(2):
        ds.insert(TABLE, {'name': 't2-new'})
        rows = ds.execute(
            "SELECT tenant_id FROM {0} WHERE name = 't2-new'".format(TABLE)
        ).fetchall()
    assert rows == [(2,)]


def test_batch_insert_enforce_without_context_is_rejected(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with pytest.raises(TenantContextMissingError):
        ds.batch_insert(TABLE, [{'name': 'a'}, {'name': 'b'}])


def test_fallback_probe_records_call_site(monkeypatch):
    """A1a 探针：无上下文回落时记录调用点，行为仍是返回默认租户 1。"""
    from meta.core.tenant_context import get_fallback_stats, reset_fallback_stats

    monkeypatch.delenv('TENANT_FALLBACK_PROBE', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    reset_fallback_stats()
    assert current_tenant_id() == 1
    stats = get_fallback_stats()
    assert stats['count'] >= 1
    assert any(__file__ in site for site in stats['sites'])


def test_require_context_rejects_missing_context(monkeypatch):
    """A1b：TENANT_REQUIRE_CONTEXT=1 时无上下文抛错，有 tenant_scope 则正常。"""
    from meta.core.tenant_context import tenant_scope
    from meta.core.tenant_sql_rewriter import TenantContextMissingError

    monkeypatch.setenv('TENANT_REQUIRE_CONTEXT', '1')
    with pytest.raises(TenantContextMissingError):
        current_tenant_id()
    with tenant_scope(7):
        assert current_tenant_id() == 7


# ----------------------------------------------------------------------
# MySQL / PostgreSQL 适配器共用改写入口
# ----------------------------------------------------------------------

class _ProbeCursor(object):
    """记录 SQL，并对 PRAGMA 探针返回含 tenant_id 的列集。"""

    def __init__(self):
        self.calls = []

    def execute(self, command, params=None):
        self.calls.append((command, params))
        return self

    def fetchall(self):
        return [(0, 'id', 'INTEGER', 0, None, 0), (1, 'tenant_id', 'INTEGER', 1, '1', 0)]


@pytest.mark.parametrize('adapter_cls', [PostgreSQLAdapter])
def test_non_sqlite_adapters_use_rewrite_entry(adapter_cls, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    adapter = adapter_cls()
    adapter._cursor = _ProbeCursor()

    with pytest.raises(TenantContextMissingError):
        adapter.execute('SELECT * FROM users WHERE id = ?', (1,))

    with tenant_scope(2):
        adapter.execute('SELECT * FROM users WHERE id = ?', (1,))

    sql, params = adapter._cursor.calls[-1]
    assert 'tenant_id = 2' in sql
    # PG 适配器按未知类型字面量自适应契约将整型绑定参数转为字符串字面量
    assert list(params) == ['1']


# ======================================================================
# 3. v286 租户基础迁移（test_tenant_migration.py）
# ======================================================================
_MIGRATION = (
    Path(__file__).resolve().parents[3] / "migrations" / "v286__tenant_foundation.py"
)

# 历史形态：users 内联 UNIQUE + 部分唯一索引；items 命名唯一索引；
# 属性表沿用 0/N 语义（EXEMPT）；审计/事件表只验证附加索引不报错。
_DDL = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username VARCHAR(60) UNIQUE NOT NULL,
    email VARCHAR(200),
    created_at DATETIME
);
CREATE UNIQUE INDEX uk_users_email ON users(email) WHERE email IS NOT NULL;
CREATE INDEX idx_users_username ON users(username);

CREATE TABLE items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(60) NOT NULL,
    created_at DATETIME
);
CREATE UNIQUE INDEX uk_items_code ON items(code);

CREATE TABLE attribute_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(100) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE item_attribute_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    value_text VARCHAR(200)
);

CREATE TABLE audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type VARCHAR(100),
    created_at DATETIME
);

CREATE TABLE change_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at DATETIME
);
"""


def _load_module():
    spec = importlib.util.spec_from_file_location("v286_tenant_foundation", _MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _seed(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(_DDL)
        conn.execute(
            "INSERT INTO users (username, email, created_at) VALUES "
            "('alice', 'alice@example.com', '2026-01-01'), "
            "('bob', NULL, '2026-01-02')"
        )
        conn.execute("INSERT INTO items (code) VALUES ('A-001'), ('A-002')")
        # 平台共享定义(0) / 租户私有(2)：迁移不得改写
        conn.execute(
            "INSERT INTO attribute_definitions (code, tenant_id) VALUES "
            "('color', 0), ('size', 2)"
        )
        conn.execute(
            "INSERT INTO item_attribute_values (item_id, value_text) VALUES (1, 'red')"
        )
        conn.commit()
    finally:
        conn.close()


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info("%s")' % table)}


def _unique_indexes(conn, table):
    result = {}
    for name, sql in conn.execute(
        "SELECT name, sql FROM sqlite_master "
        "WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
        (table,),
    ):
        if sql.upper().startswith("CREATE UNIQUE INDEX"):
            result[name] = sql
    return result


def _schema_snapshot(conn):
    return conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
    ).fetchall()


@pytest.fixture()
def migrated_db(tmp_path):
    from meta.tests.pg_test_support import is_pg_backend

    if is_pg_backend():
        pytest.skip('SQLite-only 历史迁移 v286 内部测试；PG 走 __pg_baseline__ 基线')
    db = tmp_path / "tenant.db"
    _seed(db)
    module = _load_module()
    assert module.migrate(db) is True
    return db, module


class TestSeeds:
    def test_platform_and_self_seeded(self, migrated_db):
        db, _ = migrated_db
        conn = sqlite3.connect(str(db))
        try:
            rows = conn.execute(
                "SELECT id, code, name, tenant_type, status, environment, global_id "
                "FROM tenants ORDER BY id"
            ).fetchall()
        finally:
            conn.close()
        assert [(r[0], r[1]) for r in rows] == [(0, "platform"), (1, "self")]
        for row in rows:
            assert row[3] in ("platform", "self")
            assert row[4] == "active"
            assert row[5] == "production"
            assert len(row[6]) == 26
            assert row[6].upper() == row[6]
        assert rows[0][6] != rows[1][6]


class TestBackfill:
    def test_existing_rows_get_default_tenant(self, migrated_db):
        db, _ = migrated_db
        conn = sqlite3.connect(str(db))
        try:
            for table in ("users", "items", "audit_logs", "change_events"):
                assert "tenant_id" in _columns(conn, table), table
                assert conn.execute(
                    "SELECT COUNT(*) FROM %s WHERE tenant_id IS NOT 1" % table
                ).fetchone()[0] == 0, table
        finally:
            conn.close()

    def test_row_count_preserved_after_rebuild(self, migrated_db):
        db, _ = migrated_db
        conn = sqlite3.connect(str(db))
        try:
            assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 2
            assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 2
        finally:
            conn.close()


class TestCompositeUniqueKeys:
    def test_inline_unique_rebuilt_to_composite(self, migrated_db):
        db, _ = migrated_db
        conn = sqlite3.connect(str(db))
        try:
            # 内联 UNIQUE 已从建表语句移除
            create_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='users'"
            ).fetchone()[0]
            assert "UNIQUE" not in create_sql.upper()
            # 只有一条覆盖 (tenant_id, username) 的唯一索引
            unique = _unique_indexes(conn, "users")
            covered = [
                sql for sql in unique.values()
                if "tenant_id" in sql.split("(", 1)[1].split(")", 1)[0].lower()
                and "username" in sql.split("(", 1)[1].split(")", 1)[0].lower()
            ]
            assert len(covered) == 1, unique
        finally:
            conn.close()

    def test_named_unique_index_becomes_composite_and_keeps_where(self, migrated_db):
        db, _ = migrated_db
        conn = sqlite3.connect(str(db))
        try:
            unique = _unique_indexes(conn, "items")
            assert "uk_items_code" in unique
            sql = " ".join(unique["uk_items_code"].split())
            assert "tenant_id" in sql.split("(", 1)[1].split(")", 1)[0].lower()

            partial = _unique_indexes(conn, "users")["uk_users_email"]
            assert "tenant_id" in partial.split("(", 1)[1].split(")", 1)[0].lower()
            assert "WHERE email IS NOT NULL" in " ".join(partial.split())
        finally:
            conn.close()

    def test_tenant_index_created(self, migrated_db):
        db, _ = migrated_db
        conn = sqlite3.connect(str(db))
        try:
            for table in ("users", "items", "audit_logs", "change_events"):
                names = {
                    row[0] for row in conn.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE type='index' AND tbl_name=?", (table,)
                    )
                }
                assert "idx_%s_tenant" % table in names, (table, names)
        finally:
            conn.close()

    def test_cross_tenant_code_allowed_same_tenant_rejected(self, migrated_db):
        db, _ = migrated_db
        conn = sqlite3.connect(str(db))
        try:
            conn.execute(
                "INSERT INTO items (code, tenant_id) VALUES ('A-001', 2)"
            )
            conn.execute(
                "INSERT INTO items (code, tenant_id) VALUES ('A-001', 3)"
            )
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO items (code, tenant_id) VALUES ('A-001', 2)"
                )
        finally:
            conn.close()


class TestExemptTables:
    def test_attribute_tables_untouched(self, migrated_db):
        db, _ = migrated_db
        conn = sqlite3.connect(str(db))
        try:
            # 有 tenant_id 的属性表：值与默认值语义不变
            assert conn.execute(
                "SELECT code, tenant_id FROM attribute_definitions ORDER BY id"
            ).fetchall() == [("color", 0), ("size", 2)]
            create_sql = conn.execute(
                "SELECT sql FROM sqlite_master "
                "WHERE type='table' AND name='attribute_definitions'"
            ).fetchone()[0]
            assert "DEFAULT 0" in " ".join(create_sql.split())
            # 无 tenant_id 的属性表：不得被加列
            assert "tenant_id" not in _columns(conn, "item_attribute_values")
        finally:
            conn.close()


class TestIdempotency:
    def test_second_run_changes_nothing(self, migrated_db):
        db, module = migrated_db
        conn = sqlite3.connect(str(db))
        try:
            before = _schema_snapshot(conn)
            tenants_before = conn.execute(
                "SELECT id, global_id FROM tenants ORDER BY id"
            ).fetchall()
        finally:
            conn.close()

        assert module.migrate(db) is True

        conn = sqlite3.connect(str(db))
        try:
            assert _schema_snapshot(conn) == before
            assert conn.execute(
                "SELECT id, global_id FROM tenants ORDER BY id"
            ).fetchall() == tenants_before
        finally:
            conn.close()

    def test_verify_passes_after_migrate(self, migrated_db):
        db, module = migrated_db
        assert module.verify(db) is True

    def test_migrate_missing_db_returns_false(self, tmp_path):
        from meta.tests.pg_test_support import is_pg_backend

        if is_pg_backend():
            pytest.skip('SQLite-only 历史迁移 v286 内部测试；PG 走 __pg_baseline__ 基线')
        module = _load_module()
        assert module.migrate(tmp_path / "absent.db") is False


# ======================================================================
# 4. TenantSqlRewriter 单测（test_tenant_sql_rewriter.py）
# ======================================================================
rewriter = TenantSqlRewriter()


def _rewrite(sql, params=None, tenant_id=7):
    return rewriter.rewrite(sql, params, tenant_id=tenant_id, mode='enforce')


def test_fast_path_platform_table_unchanged():
    sql = 'SELECT * FROM permission_sets WHERE id = ?'
    assert _rewrite(sql, [1]) == (sql, [1])


def test_global_dictionaries_not_filtered():
    """regions / incoterms 属全局标准字典，enforce 下不追加租户谓词。"""
    for sql in ('SELECT * FROM regions WHERE level = ?', 'SELECT * FROM incoterms'):
        assert _rewrite(sql, [1] if '?' in sql else None)[0] == sql

    sql, params = _rewrite(
        'SELECT a.id FROM addresses a JOIN regions r ON r.id = a.country_id', None
    )
    assert 'a.tenant_id = 7' in sql
    assert 'r.tenant_id' not in sql
    assert params == []


def test_ddl_is_bypassed():
    sql = 'CREATE TABLE users (id INTEGER, tenant_id INTEGER)'
    assert _rewrite(sql) == (sql, [])


def test_single_select_adds_predicate():
    sql, params = _rewrite('SELECT * FROM users WHERE id = ?', [1])
    assert 'tenant_id = 7' in sql
    assert params == [1]


def test_select_without_where():
    sql, params = _rewrite('SELECT * FROM users')
    assert 'WHERE' in sql.upper()
    assert 'tenant_id = 7' in sql
    assert params == []


def test_join_uses_alias_and_injects_both_tables():
    sql, params = _rewrite(
        'SELECT u.id FROM users u JOIN org_members m ON m.user_id = u.id WHERE u.status = ?',
        ['active'],
    )
    assert 'u.tenant_id = 7' in sql
    assert 'm.tenant_id = 7' in sql
    assert params == ['active']


def test_left_join_predicate_goes_to_on_clause():
    """LEFT JOIN 右表谓词必须进 ON：放 WHERE 会把未匹配行也过滤掉。"""
    sql, params = _rewrite(
        'SELECT s.id, d.sequence_id FROM work_order_operations s '
        'LEFT JOIN work_definition_sequences d ON d.id = s.sequence_id '
        'WHERE s.id = ?', [1])
    on_part = sql.split('LEFT JOIN', 1)[1].split('WHERE', 1)[0]
    assert 'd.tenant_id = 7' in on_part
    assert 's.tenant_id = 7' in sql.split('WHERE', 1)[1]
    assert params == [1]


def test_subquery_is_scoped_independently():
    sql, params = _rewrite(
        'SELECT * FROM users WHERE id IN (SELECT user_id FROM org_members WHERE org_id = ?)',
        [3],
    )
    assert sql.count('tenant_id = 7') == 2
    assert params == [3]


def test_subquery_and_limit_params_stay_aligned():
    """子查询 / LIMIT 场景下内联租户值，原占位符参数顺序不得错位。"""
    sql, params = _rewrite(
        'SELECT id FROM users WHERE id IN '
        '(SELECT user_id FROM org_members WHERE org_id = ?) ORDER BY id LIMIT ?',
        [3, 5])
    assert params == [3, 5]
    assert sql.count('tenant_id = 7') == 2


def test_cte_is_scoped():
    sql, params = _rewrite(
        'WITH active AS (SELECT * FROM users WHERE status = ?) SELECT * FROM active',
        ['a'],
    )
    assert sql.count('tenant_id = 7') == 1
    assert params == ['a']


def test_union_scopes_each_branch():
    sql, params = _rewrite('SELECT id FROM users UNION SELECT id FROM projects')
    assert sql.count('tenant_id = 7') == 2
    assert params == []


def test_existing_tenant_predicate_not_duplicated():
    sql = 'SELECT * FROM users WHERE tenant_id = ?'
    assert _rewrite(sql, [3]) == (sql, [3])


def test_update_and_delete():
    update_sql, update_params = _rewrite('UPDATE users SET name = ? WHERE id = ?', ['n', 1])
    assert 'tenant_id = 7' in update_sql
    assert update_params == ['n', 1]

    delete_sql, delete_params = _rewrite('DELETE FROM users WHERE id = ?', [1])
    assert 'tenant_id = 7' in delete_sql
    assert delete_params == [1]


def test_insert_with_columns_adds_tenant():
    sql, params = _rewrite('INSERT INTO users (code, name) VALUES (?, ?)', ['c', 'n'])
    assert 'tenant_id' in sql
    assert params == ['c', 'n']


def test_insert_without_columns_is_rejected():
    with pytest.raises(TenantRewriteError):
        _rewrite('INSERT INTO users VALUES (1, 2)')


def test_multi_statement_is_rejected():
    with pytest.raises(TenantRewriteError):
        _rewrite('SELECT * FROM users; DELETE FROM users')


def test_enforce_requires_tenant_id():
    with pytest.raises(TenantContextMissingError):
        rewriter.rewrite('SELECT * FROM users', mode='enforce')


def test_shadow_keeps_original_sql():
    sql, params = rewriter.rewrite('SELECT * FROM users', [1], tenant_id=7, mode='shadow')
    assert (sql, params) == ('SELECT * FROM users', [1])


def test_off_mode_is_noop():
    sql, params = rewriter.rewrite('SELECT * FROM users', [1], tenant_id=7, mode='off')
    assert (sql, params) == ('SELECT * FROM users', [1])


def test_shadow_stats():
    reset_rewrite_stats()
    rewriter.rewrite('SELECT * FROM users', mode='shadow')
    rewriter.rewrite('SELECT * FROM permission_sets', mode='shadow')
    assert get_rewrite_stats() == {
        'calls': 2,
        'skipped': 1,
        'rewritten': 1,
        'failed': 0,
        'skipped_no_column': 0,
    }


def test_rewritten_sql_executes_and_filters_rows(tmp_path):
    from meta.tests.pg_test_support import make_ds

    ds = make_ds(tmp_path, 'rewrite_exec.db')
    ds.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, tenant_id INTEGER, code TEXT)')
    for row in [(1, 1, 'a'), (2, 2, 'b')]:
        ds.execute('INSERT INTO users (id, tenant_id, code) VALUES (?, ?, ?)', list(row))
    sql, params = _rewrite('SELECT id FROM users ORDER BY id', tenant_id=2)
    rows = ds.execute(sql, params).fetchall()
    assert rows == [(2,)]


def test_insert_rewrite_executes(tmp_path):
    from meta.tests.pg_test_support import make_ds

    ds = make_ds(tmp_path, 'insert_rewrite.db')
    ds.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, tenant_id INTEGER, code TEXT)')
    sql, params = _rewrite('INSERT INTO users (code) VALUES (?)', ['x'])
    ds.execute(sql, params)
    assert ds.execute('SELECT tenant_id FROM users').fetchall() == [(7,)]


def test_adapter_shadow_mode_invokes_rewriter(monkeypatch, tmp_path):
    from meta.tests.pg_test_support import make_ds
    import meta.core.tenant_sql_rewriter as rewriter_module

    # 本用例固定验证 shadow，需排除外部 enforce / require-context 环境干扰
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'shadow')
    ds = make_ds(tmp_path, 'shadow.db')
    ds.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, tenant_id INTEGER)')
    ds.execute('INSERT INTO users (id, tenant_id) VALUES (?, ?)', [1, 1])

    rewriter_module.reset_rewrite_stats()
    ds.execute('SELECT * FROM users')

    stats = rewriter_module.get_rewrite_stats()
    assert stats['calls'] >= 1
    assert stats['rewritten'] >= 1


def test_missing_tenant_column_is_skipped(tmp_path):
    from meta.tests.pg_test_support import make_ds

    ds = make_ds(tmp_path, 'no_tenant_col.db')
    ds.execute('CREATE TABLE users (id INTEGER PRIMARY KEY)')

    sql, params = rewriter.rewrite(
        'SELECT * FROM users', mode='enforce', tenant_id=1, data_source=ds
    )
    assert (sql, params) == ('SELECT * FROM users', [])