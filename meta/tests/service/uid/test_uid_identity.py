# -*- coding: utf-8 -*-
"""uid 身份：格式 / 解析 / 唯一性 / 写路径盖章（S1）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §4.1 uid 格式 / §5.1 生成与写入 / §13 S1
"""
# ALLOW_DATA_VOLUME: 同毫秒高频生成唯一性用例，1000 次调用就是断言口径本身
import re
import pytest

from meta.core import tenant_sql_guard
from meta.core import uid as uid_module
from meta.core.sql_adapters import SQLDataSource
from meta.core.table_name_validator import register_table_name
from meta.core.uid import UidError, is_valid_uid, new_uid, parse_uid, type_code_for_table
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

UID_RE = re.compile(r"^[A-Z0-9]{2,8}-[A-Z0-9]{2,6}-[0-9A-HJKMNP-TV-Z]{26}$")
TEST_TABLE = "uid_probe_objects"

register_table_name(TEST_TABLE)


@pytest.fixture(autouse=True)
def _env_and_guard_cache(monkeypatch):
    monkeypatch.setenv("INSTANCE_CODE", "SZ01")
    tenant_sql_guard.reset_tenant_column_cache()
    yield
    tenant_sql_guard.reset_tenant_column_cache()


@pytest.fixture
def probe_registry(monkeypatch):
    """把测试表登记进类型码注册表（不改仓库里的 yaml）。"""
    monkeypatch.setattr(uid_module, "_registry_cache", {TEST_TABLE: "UP"})


class _StubDataSource:
    """最小 sqlite 数据源桩：复用适配器写路径的真实实现，只替换连接与方言。"""

    # 写路径真实实现（insert / batch_insert / update / uid 盖章）
    _stamp_uid = SQLDataSource._stamp_uid
    _stamp_source_uid = SQLDataSource._stamp_source_uid
    _tenant_write_value = SQLDataSource._tenant_write_value
    _tenant_sql_rewrite_mode = SQLDataSource._tenant_sql_rewrite_mode
    _get_scalar_columns = SQLDataSource._get_scalar_columns
    _insert_returning_clause = SQLDataSource._insert_returning_clause
    insert = SQLDataSource.insert
    batch_insert = SQLDataSource.batch_insert
    update = SQLDataSource.update
    update_with_version = SQLDataSource.update_with_version

    def __init__(self, conn, db_path):
        self._conn = conn
        self._cursor = conn
        self._db_path = db_path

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
def adapter(tmp_path):
    conn = _p2_mem_conn()
    conn.execute(
        "CREATE TABLE %s (id INTEGER PRIMARY KEY, name TEXT, tenant_id INTEGER, uid TEXT)"
        % TEST_TABLE
    )
    conn.commit()
    yield _StubDataSource(conn, str(tmp_path / "uid_probe.db")), conn
    conn.close()


# ----------------------------------------------------------------------
# 1. 格式 / 解析
# ----------------------------------------------------------------------

def test_new_uid_format_and_parse_roundtrip():
    type_code = type_code_for_table("sales_orders")
    value = new_uid(type_code)

    assert UID_RE.match(value), value
    instance_code, parsed_type, body = parse_uid(value)
    assert instance_code == "SZ01"
    assert parsed_type == type_code
    assert len(body) == 26
    assert is_valid_uid(value)


@pytest.mark.parametrize("bad", [
    "",
    "SZ01-SO",
    "SZ01-SO-SHORT",
    "SZ01-SO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W-EXTRA",
    "sz01-SO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W",
    "SZ01-so-01J8ZQ7K3M4N5P6Q7R8S9T0V1W",
    "SZ01-SO-01J8ZQ7K3M4N5P6Q7R8S9T0V1I",
    "SZ01-SO-01J8ZQ7K3M4N5P6Q7R8S9T0V1",
    None,
])
def test_invalid_uid_rejected(bad):
    with pytest.raises(UidError):
        parse_uid(bad)
    assert not is_valid_uid(bad)


# ----------------------------------------------------------------------
# 2. INSTANCE_CODE
# ----------------------------------------------------------------------

def test_instance_code_missing_raises(monkeypatch):
    type_code = type_code_for_table("sales_orders")
    monkeypatch.delenv("INSTANCE_CODE", raising=False)
    with pytest.raises(UidError):
        new_uid(type_code)

    monkeypatch.setenv("INSTANCE_CODE", "sz01")
    with pytest.raises(UidError):
        new_uid(type_code)

    monkeypatch.setenv("INSTANCE_CODE", "TOOLONGCODE")
    with pytest.raises(UidError):
        new_uid(type_code)


# ----------------------------------------------------------------------
# 3. 同毫秒不重复
# ----------------------------------------------------------------------

def test_same_millisecond_thousand_calls_unique(monkeypatch):
    monkeypatch.setattr(uid_module.time, "time", lambda: 1700000000.0)
    type_code = type_code_for_table("sales_orders")

    values = [new_uid(type_code) for _ in range(1000)]
    bodies = [parse_uid(value)[2] for value in values]

    assert len(set(values)) == 1000
    assert len(set(bodies)) == 1000
    # 同毫秒内单调递增（Crockford 字母序可字典序比较）
    assert bodies == sorted(bodies)


# ----------------------------------------------------------------------
# 4. 注册表
# ----------------------------------------------------------------------

def test_unregistered_type_code_rejected():
    with pytest.raises(UidError):
        new_uid("QZQZQZ")
    with pytest.raises(UidError):
        new_uid("so")  # 小写非法
    with pytest.raises(UidError):
        type_code_for_table("no_such_table_for_uid")


def test_registry_has_no_reserved_codes():
    from meta.core.uid import _load_registry

    used = set(_load_registry().values())
    assert not (used & {"SY", "ST", "TS"})


# ----------------------------------------------------------------------
# 5. 写路径：批量盖章 / 显式 uid / update 拒绝
# ----------------------------------------------------------------------

def test_batch_insert_stamps_uid(adapter, probe_registry):
    ds, conn = adapter
    count = ds.batch_insert(TEST_TABLE, [
        {"name": "a", "tenant_id": 1},
        {"name": "b", "tenant_id": 1},
        {"name": "c", "tenant_id": 1},
    ])
    assert count == 3

    uids = [row[0] for row in conn.execute(
        "SELECT uid FROM %s ORDER BY id" % TEST_TABLE).fetchall()]
    assert len(uids) == 3
    assert all(value and is_valid_uid(value) for value in uids)
    assert len(set(uids)) == 3
    assert all(parse_uid(value)[0] == "SZ01" for value in uids)
    assert all(parse_uid(value)[1] == "UP" for value in uids)


def test_insert_stamps_uid_and_preserves_explicit(adapter, probe_registry):
    ds, conn = adapter
    ds.insert(TEST_TABLE, {"name": "auto", "tenant_id": 1})

    explicit = "SZ01-UP-01J8ZQ7K3M4N5P6Q7R8S9T0V1W"
    ds.insert(TEST_TABLE, {"name": "import", "tenant_id": 1, "uid": explicit})

    rows = conn.execute(
        "SELECT name, uid FROM %s ORDER BY id" % TEST_TABLE).fetchall()
    assert is_valid_uid(rows[0][1])
    assert rows[1][1] == explicit


def test_insert_invalid_explicit_uid_rejected(adapter, probe_registry):
    ds, conn = adapter
    with pytest.raises(UidError):
        ds.insert(TEST_TABLE, {"name": "bad", "tenant_id": 1, "uid": "not-a-uid"})
    assert conn.execute("SELECT COUNT(*) FROM %s" % TEST_TABLE).fetchone()[0] == 0


def test_update_rejects_uid(adapter, probe_registry):
    ds, _conn = adapter
    with pytest.raises(ValueError):
        ds.update(TEST_TABLE, 1, {"uid": "SZ01-UP-01J8ZQ7K3M4N5P6Q7R8S9T0V1W"})
    with pytest.raises(ValueError):
        ds.update_with_version(TEST_TABLE, 1, {"uid": "SZ01-UP-01J8ZQ7K3M4N5P6Q7R8S9T0V1W"})


def test_has_uid_column_probe(adapter, probe_registry):
    ds, _conn = adapter
    assert tenant_sql_guard.has_uid_column(ds, TEST_TABLE) is True
    assert tenant_sql_guard.has_uid_column(ds, "no_such_table") is False
