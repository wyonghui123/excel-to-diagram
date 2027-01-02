# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 方言翻译矩阵测试，需在字符串中保留 SQLite 专有语法作为被测输入
# ALLOW_BROAD_RAISES: 类型严格性边界在 SQLite / PG 抛不同驱动异常类，统一兜底 Exception 断言存在性
"""DIALECT_DIFFS 双后端行为矩阵（Phase 1.5 P0 / G1.5）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.10 #16、§3.11、§3.12

约束:
- 本文件必须能在 ``TEST_DB_BACKEND=sqlite`` 与 ``TEST_DB_BACKEND=pg`` 下都通过；
- 每个用例对应 ``meta/core/db_backends.py::DIALECT_DIFFS`` 的一项；
- 不直接调用 sqlite3.connect / psycopg2，只经 pg_test_support.make_ds 取得数据源。

本文件声明 ALLOW_RAW_SQL：矩阵必须用原始 SQL 触发方言翻译规则本身。
"""

from __future__ import annotations

# ALLOW_RAW_SQL=1（本文件即方言矩阵，需直接执行 raw SQL 触发 adapter 翻译）

import uuid

import pytest

from meta.core.table_name_validator import register_table_name
from meta.tests.pg_test_support import is_pg_backend, make_ds

pytestmark = pytest.mark.unit


def _ds(tmp_path, label):
    name = "dialect_%s_%s" % (label, uuid.uuid4().hex[:8])
    register_table_name(name)
    return make_ds(tmp_path, name + ".db"), name


def _one(ds, sql, params=None):
    row = ds.execute(sql, params).fetchone()
    return row[0] if row else None


def _query_one(ds, sql, params=None, column="v"):
    rows = ds.query(sql, params)
    return rows[0][column] if rows else None


# --------------------------------------------------------------------------
# 占位符 / 函数翻译
# --------------------------------------------------------------------------

def test_placeholder_qmark_both_backends(tmp_path):
    ds, _ = _ds(tmp_path, "qmark")
    assert _one(ds, "SELECT ? AS v", [42]) == 42
    assert _one(ds, "SELECT ? + ? AS v", [2, 3]) == 5


def test_placeholder_literal_percent_both_backends(tmp_path):
    ds, _ = _ds(tmp_path, "pct")
    assert _one(ds, "SELECT 'x' || '%' AS v") == "x%"
    assert _one(ds, "SELECT ? AS v WHERE ? LIKE '%a%'", ["a", "abc"]) == "a"


def test_ifnull_coalesce_both_backends(tmp_path):
    ds, _ = _ds(tmp_path, "ifnull")
    assert _one(ds, "SELECT IFNULL(NULL, ?) AS v", [7]) == 7
    assert _one(ds, "SELECT IFNULL(?, 9) AS v", [3]) == 3


def test_datetime_now_both_backends(tmp_path):
    ds, _ = _ds(tmp_path, "now")
    val = _query_one(ds, "SELECT datetime('now') AS v")
    assert isinstance(val, str) and len(val) >= 19


def test_group_concat_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "gcat")
    with ds.transaction():
        ds.execute("CREATE TABLE %s (id INTEGER PRIMARY KEY, name TEXT)" % table)
        ds.execute("INSERT INTO %s (id, name) VALUES (?, ?)" % table, [1, "a"])
        ds.execute("INSERT INTO %s (id, name) VALUES (?, ?)" % table, [2, "b"])
    values = _one(ds, "SELECT GROUP_CONCAT(name) FROM %s" % table)
    assert values is not None and set(values.split(",")) == {"a", "b"}


def test_scalar_min_max_both_backends(tmp_path):
    ds, _ = _ds(tmp_path, "minmax")
    assert _one(ds, "SELECT MIN(?, ?) AS v", [9, 4]) == 4
    assert _one(ds, "SELECT MAX(?, ?) AS v", [9, 4]) == 9


def test_julianday_both_backends(tmp_path):
    ds, _ = _ds(tmp_path, "julian")
    # PG 翻译为 epoch 天数（与 SQLite Julian Day 相差固定偏移），差值语义等价
    diff = _one(ds, "SELECT JULIANDAY('2026-01-02') - JULIANDAY('2026-01-01') AS v")
    assert diff is not None and abs(float(diff) - 1.0) < 1e-6


def test_rowid_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "rowid")
    with ds.transaction():
        ds.execute("CREATE TABLE %s (id INTEGER PRIMARY KEY, name TEXT)" % table)
        ds.execute("INSERT INTO %s (id, name) VALUES (?, ?)" % table, [10, "a"])
    assert _one(ds, "SELECT rowid FROM %s WHERE id = ?" % table, [10]) == 10


# --------------------------------------------------------------------------
# INSERT OR IGNORE / REPLACE / ON CONFLICT / PRAGMA / 自增 / lastrowid
# --------------------------------------------------------------------------

def test_insert_or_ignore_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "orign")
    with ds.transaction():
        ds.execute(
            "CREATE TABLE %s (id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT)" % table
        )
        ds.execute(
            "INSERT INTO %s (id, code, name) VALUES (?, ?, ?)" % table, [1, "c1", "v1"]
        )
        ds.execute(
            "INSERT OR IGNORE INTO %s (id, code, name) VALUES (?, ?, ?)" % table,
            [2, "c1", "v2"],
        )
    assert _one(ds, "SELECT COUNT(*) FROM %s" % table) == 1
    assert _one(ds, "SELECT name FROM %s WHERE code = ?" % table, ["c1"]) == "v1"


def test_insert_or_replace_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "orrep")
    with ds.transaction():
        ds.execute(
            "CREATE TABLE %s (id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT)" % table
        )
        ds.execute(
            "INSERT INTO %s (id, code, name) VALUES (?, ?, ?)" % table, [1, "c1", "v1"]
        )
        ds.execute(
            "INSERT OR REPLACE INTO %s (id, code, name) VALUES (?, ?, ?)" % table,
            [1, "c1", "v2"],
        )
    assert _one(ds, "SELECT COUNT(*) FROM %s" % table) == 1
    assert _one(ds, "SELECT name FROM %s WHERE code = ?" % table, ["c1"]) == "v2"


def test_on_conflict_do_update_columns_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "conflict")
    with ds.transaction():
        ds.execute(
            "CREATE TABLE %s (id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, "
            "hits INTEGER DEFAULT 0)" % table
        )
        ds.execute(
            "INSERT INTO %s (id, code, name, hits) VALUES (?, ?, ?, ?)" % table,
            [1, "c1", "v1", 1],
        )
        ds.execute(
            "INSERT INTO %s (id, code, name, hits) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (code) DO UPDATE SET name = excluded.name, hits = hits + 1"
            % table,
            [2, "c1", "v2", 10],
        )
    row = ds.execute(
        "SELECT name, hits FROM %s WHERE code = ?" % table, ["c1"]
    ).fetchone()
    assert tuple(row) == ("v2", 2)


def test_pragma_table_info_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "pragma")
    with ds.transaction():
        ds.execute("CREATE TABLE %s (id INTEGER PRIMARY KEY, name TEXT)" % table)
    rows = ds.execute("PRAGMA table_info(%s)" % table).fetchall()
    names = {row[1] for row in rows}
    assert {"id", "name"}.issubset(names)


def test_ddl_autoincrement_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "autoinc")
    with ds.transaction():
        ds.execute(
            "CREATE TABLE %s (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)" % table
        )
        ds.execute("INSERT INTO %s (name) VALUES (?)" % table, ["a"])
        ds.execute("INSERT INTO %s (name) VALUES (?)" % table, ["b"])
    ids = [r[0] for r in ds.execute("SELECT id FROM %s ORDER BY id" % table).fetchall()]
    assert ids == [1, 2]


def test_insert_lastrowid_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "lastid")
    with ds.transaction():
        ds.execute(
            "CREATE TABLE %s (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)" % table
        )
        cur = ds.execute("INSERT INTO %s (name) VALUES (?)" % table, ["a"])
    assert cur.lastrowid == 1


# --------------------------------------------------------------------------
# 值归一 / 事务错误隔离 / 严格性边界
# --------------------------------------------------------------------------

def test_datetime_value_normalized_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "dtval")
    with ds.transaction():
        ds.execute(
            "CREATE TABLE %s (id INTEGER PRIMARY KEY, created_at TIMESTAMP)" % table
        )
        ds.execute(
            "INSERT INTO %s (id, created_at) VALUES (?, ?)" % table,
            [1, "2026-01-02 03:04:05"],
        )
    val = _query_one(
        ds, "SELECT created_at AS v FROM %s WHERE id = ?" % table, [1]
    )
    assert isinstance(val, str)
    assert val.startswith("2026-01-02")


def test_savepoint_error_isolation_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "savepoint")
    with ds.transaction():
        ds.execute("CREATE TABLE %s (id INTEGER PRIMARY KEY, name TEXT)" % table)
        try:
            ds.execute("SELECT * FROM %s_not_exists_%s" % (table, "x"))
        except Exception:
            pass
        ds.execute("INSERT INTO %s (id, name) VALUES (?, ?)" % table, [1, "ok"])
    assert _one(ds, "SELECT name FROM %s WHERE id = ?" % table, [1]) == "ok"


def test_explicit_id_identity_sync_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "identity_sync")
    with ds.transaction():
        ds.execute("CREATE TABLE %s (id INTEGER PRIMARY KEY, name TEXT)" % table)
        ds.execute(
            "INSERT INTO %s (id, name) VALUES (?, ?)" % table, [100, "a"])
        ds.execute("INSERT INTO %s (name) VALUES (?)" % table, ["b"])
    rows = ds.query("SELECT id, name FROM %s ORDER BY id" % table)
    assert [row["id"] for row in rows] == [100, 101]


def test_strict_type_comparison_boundary_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "stricttype")
    with ds.transaction():
        ds.execute("CREATE TABLE %s (id INTEGER PRIMARY KEY, code TEXT)" % table)
        ds.execute("INSERT INTO %s (id, code) VALUES (?, ?)" % table, [1, "1"])
    if is_pg_backend():
        with pytest.raises(Exception):
            ds.execute("SELECT COUNT(*) FROM %s WHERE code = ?" % table, [1]).fetchone()
    else:
        assert _one(ds, "SELECT COUNT(*) FROM %s WHERE code = ?" % table, [1]) == 1


def test_grouping_strictness_boundary_both_backends(tmp_path):
    ds, table = _ds(tmp_path, "grouping")
    with ds.transaction():
        ds.execute(
            "CREATE TABLE %s (id INTEGER PRIMARY KEY, tenant_id INTEGER, name TEXT)" % table
        )
        ds.execute(
            "INSERT INTO %s (id, tenant_id, name) VALUES (?, ?, ?)" % table,
            [1, 1, "a"],
        )
    if is_pg_backend():
        with pytest.raises(Exception):
            ds.execute(
                "SELECT tenant_id, name FROM %s GROUP BY tenant_id" % table
            ).fetchone()
    else:
        row = ds.execute(
            "SELECT tenant_id, name FROM %s GROUP BY tenant_id" % table
        ).fetchone()
        assert tuple(row) == (1, "a")
