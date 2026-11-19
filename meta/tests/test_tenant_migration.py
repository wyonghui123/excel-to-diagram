# -*- coding: utf-8 -*-
"""v286 租户基础迁移测试（P1）

依据: docs/specs/spec-tenant-model-2026-11-17/tasks.md T1.5
覆盖:
  1. 幂等：连跑两遍，第二遍不改 schema、种子不重复
  2. 种子：tenants 0=platform / 1=self，global_id 26 位且唯一
  3. 回填：存量行 tenant_id 落到 1
  4. 复合唯一键：内联 UNIQUE 走重建、命名唯一索引改 (tenant_id, 原列)，
     原部分索引的 WHERE 保留
  5. EXEMPT 例外表：tenant_id 语义（0/N）与值一律不动
  6. 跨租户同 code 可插入、同租户重复被拒（复合键生效的行为验证）

测试隔离: tmp_path 建最小库（users / items / attribute_definitions /
         item_attribute_values / audit_logs / change_events），
         不触碰 architecture.db；其余 TENANT_SCOPED_TABLES 因表缺失自动跳过。
"""
import importlib.util
import os
import sqlite3
from pathlib import Path

# 本文件用 raw SQL 造历史形态的表与数据，按 conftest 约定显式放行。
os.environ.setdefault("ALLOW_RAW_SQL", "1")

import pytest

pytestmark = pytest.mark.unit

_MIGRATION = (
    Path(__file__).resolve().parents[1] / "migrations" / "v286__tenant_foundation.py"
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
        module = _load_module()
        assert module.migrate(tmp_path / "absent.db") is False
