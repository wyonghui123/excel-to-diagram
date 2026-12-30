# -*- coding: utf-8 -*-
"""跨实例来源引用：source_doc_no 统一存 uid（S3）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §4.4 来源引用口径 / §13 S3
"""

import pytest

from meta.core import tenant_sql_guard
from meta.core import uid as uid_module
from meta.core.collab_ref import (
    normalize_source_ref,
    resolve_source_uid,
    table_for_object,
)
from meta.core.sql_adapters import SQLDataSource
from meta.core.table_name_validator import register_table_name
from meta.core.uid import is_valid_uid
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit

TEST_TABLE = "collab_ref_probe"
SOURCE_TABLE = "purchase_orders"
SOURCE_UID = "SZ01-PO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W"

register_table_name(TEST_TABLE)


@pytest.fixture(autouse=True)
def _env_and_guard_cache(monkeypatch):
    monkeypatch.setenv("INSTANCE_CODE", "SZ01")
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    tenant_sql_guard.reset_tenant_column_cache()
    yield
    tenant_sql_guard.reset_tenant_column_cache()


@pytest.fixture
def probe_registry(monkeypatch):
    """在真实注册表基础上追加测试表（不改仓库 yaml）。"""
    real = dict(uid_module._load_registry())
    real[TEST_TABLE] = "RB"
    monkeypatch.setattr(uid_module, "_registry_cache", real)


class _StubDataSource:
    """最小 sqlite 数据源桩：复用适配器写路径真实实现，只替换连接与方言。"""

    _stamp_uid = SQLDataSource._stamp_uid
    _stamp_source_uid = SQLDataSource._stamp_source_uid
    _tenant_write_value = SQLDataSource._tenant_write_value
    _tenant_sql_rewrite_mode = SQLDataSource._tenant_sql_rewrite_mode
    _get_scalar_columns = SQLDataSource._get_scalar_columns
    _insert_returning_clause = SQLDataSource._insert_returning_clause
    insert = SQLDataSource.insert
    batch_insert = SQLDataSource.batch_insert

    def __init__(self, conn):
        self._conn = conn
        self._cursor = conn

    @property
    def in_transaction(self):
        return False

    def _placeholders(self, count):
        return ", ".join(["?"] * count)

    def _placeholder(self):
        return "?"

    def execute(self, sql, params=None):
        if params is None:
            return self._conn.execute(sql)
        return self._conn.execute(sql, tuple(params))

    def commit(self):
        self._conn.commit()


@pytest.fixture
def adapter():
    conn = new_compat_conn('collab_source_uid.db')
    conn.execute(
        "CREATE TABLE %s (id INTEGER PRIMARY KEY, uid TEXT)" % SOURCE_TABLE
    )
    conn.execute(
        "CREATE TABLE %s (id INTEGER PRIMARY KEY, uid TEXT, name TEXT, "
        "source_doc_type TEXT, source_doc_id INTEGER, source_doc_no TEXT)"
        % TEST_TABLE
    )
    conn.commit()
    ds = _StubDataSource(conn)
    # 种子行走适配器写入（显式 uid 保留），避免测试文件出现 raw INSERT
    ds.insert(SOURCE_TABLE, {"id": 1, "uid": SOURCE_UID})
    yield ds, conn
    conn.close()


# ----------------------------------------------------------------------
# 1. 对象 → 物理表
# ----------------------------------------------------------------------

def test_table_for_object_known_and_unknown():
    assert table_for_object("purchase_order") == SOURCE_TABLE
    assert table_for_object("") is None
    assert table_for_object(None) is None
    assert table_for_object("no_such_object_for_collab") is None


# ----------------------------------------------------------------------
# 2. 解析来源 uid
# ----------------------------------------------------------------------

def test_resolve_source_uid(adapter, probe_registry):
    ds, _conn = adapter
    assert resolve_source_uid(ds, "purchase_order", 1) == SOURCE_UID
    # 不存在的行 / 空 id / 未登记对象 → None
    assert resolve_source_uid(ds, "purchase_order", 999) is None
    assert resolve_source_uid(ds, "purchase_order", None) is None
    assert resolve_source_uid(ds, "no_such_object_for_collab", 1) is None


# ----------------------------------------------------------------------
# 3. 规范化
# ----------------------------------------------------------------------

def test_normalize_fills_uid_from_type_and_id(adapter, probe_registry):
    ds, _conn = adapter
    data = normalize_source_ref(ds, {
        "source_doc_type": "purchase_order",
        "source_doc_id": 1,
        "source_doc_no": "PO-0001",
    })
    assert data["source_doc_no"] == SOURCE_UID


def test_normalize_keeps_valid_uid(adapter, probe_registry):
    ds, _conn = adapter
    data = normalize_source_ref(ds, {
        "source_doc_type": "purchase_order",
        "source_doc_id": 1,
        "source_doc_no": SOURCE_UID,
    })
    assert data["source_doc_no"] == SOURCE_UID


def test_normalize_keeps_original_when_unresolvable(adapter, probe_registry):
    ds, _conn = adapter
    data = normalize_source_ref(ds, {
        "source_doc_type": "purchase_order",
        "source_doc_id": 999,
        "source_doc_no": "PO-0001",
    })
    assert data["source_doc_no"] == "PO-0001"
    # 缺 id：原样返回
    data = normalize_source_ref(ds, {"source_doc_no": "PO-0001"})
    assert data["source_doc_no"] == "PO-0001"


# ----------------------------------------------------------------------
# 4. 写路径接线
# ----------------------------------------------------------------------

def test_insert_stamps_source_uid(adapter, probe_registry):
    ds, conn = adapter
    ds.insert(TEST_TABLE, {
        "name": "ref",
        "source_doc_type": "purchase_order",
        "source_doc_id": 1,
        "source_doc_no": "PO-0001",
    })
    uid, source_no = conn.execute(
        "SELECT uid, source_doc_no FROM %s ORDER BY id" % TEST_TABLE
    ).fetchone()
    assert is_valid_uid(uid)
    assert source_no == SOURCE_UID


def test_batch_insert_stamps_source_uid(adapter, probe_registry):
    ds, conn = adapter
    ds.batch_insert(TEST_TABLE, [
        {"name": "a", "source_doc_type": "purchase_order",
         "source_doc_id": 1, "source_doc_no": "PO-0001"},
        {"name": "b"},
    ])
    rows = dict(conn.execute(
        "SELECT name, source_doc_no FROM %s ORDER BY id" % TEST_TABLE
    ).fetchall())
    assert rows["a"] == SOURCE_UID
    assert rows["b"] is None


def test_insert_without_source_columns_untouched(adapter, probe_registry):
    ds, conn = adapter
    ds.insert(TEST_TABLE, {"name": "plain"})
    _uid, source_no = conn.execute(
        "SELECT uid, source_doc_no FROM %s ORDER BY id" % TEST_TABLE
    ).fetchone()
    assert source_no is None
