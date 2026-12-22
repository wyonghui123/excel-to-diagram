# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: L25 S3 迁移/存储契约测试需直接建临时表并校验 v672 物理主键与租户屏蔽。
"""L25 S3：doc_flow_lookup schema 元数据 + 租户覆盖/屏蔽 + v672 迁移。"""
from __future__ import annotations

import sqlite3

import pytest

from meta.core import doc_flow_lookup_store as store
from meta.core import schema_metadata as sm
from meta.migrations import v672__doc_flow_lookup_tenant_overrides as mig

pytestmark = pytest.mark.unit


def _db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    store.ensure_doc_flow_lookup_table(conn)
    return conn


def test_schema_metadata_matches_lookup_store_columns():
    fields = set(sm.schema_field_names("doc_flow_lookup"))
    # store 物理列与 schema 声明一致
    conn = _db()
    cols = {row[1] for row in conn.execute("PRAGMA table_info(doc_flow_lookup)")}
    conn.close()
    assert fields == cols == {
        "tenant_id", "lookup_code", "source_value", "target_value",
        "description", "is_active", "created_at", "updated_at",
    }


def test_lookup_tenant_override_and_inactive_shield():
    conn = _db()
    store.upsert_lookup_values(conn, [
        {"lookup_code": "unit", "source_value": "kg", "target_value": "KG"},
        {"lookup_code": "unit", "source_value": "box", "target_value": "BOX"},
    ], tenant_id=0)
    store.upsert_lookup_values(conn, [
        {"lookup_code": "unit", "source_value": "kg", "target_value": "KILOGRAM"},
        {"lookup_code": "unit", "source_value": "box", "target_value": "BOX",
         "is_active": 0},
    ], tenant_id=5)
    # 直接写 tenant inactive 行以模拟屏蔽
    conn.execute(
        "UPDATE doc_flow_lookup SET is_active = 0 "
        "WHERE tenant_id = 5 AND lookup_code = 'unit' AND source_value = 'box'")
    conn.commit()

    assert store.resolve_lookup(conn, "unit", "kg", tenant_id=0) == "KG"
    assert store.resolve_lookup(conn, "unit", "kg", tenant_id=5) == "KILOGRAM"
    assert store.resolve_lookup(conn, "unit", "kg", tenant_id=9) == "KG"
    # 租户行 is_active=0 屏蔽平台值
    assert store.resolve_lookup(conn, "unit", "box", tenant_id=0) == "BOX"
    assert store.resolve_lookup(conn, "unit", "box", tenant_id=5) is None
    assert store.resolve_lookup(conn, "unit", "box", tenant_id=9) == "BOX"

    assert store.load_lookup_map(conn, "unit", tenant_id=5) == {"kg": "KILOGRAM"}
    assert store.load_lookup_map(conn, "unit", tenant_id=9) == {
        "kg": "KG", "box": "BOX"}

    listed = store.list_lookup_values(conn, "unit", tenant_id=5)
    assert {row["source_value"] for row in listed} == {"kg", "box"}
    assert all(row["tenant_id"] == 5 for row in listed)
    assert store.list_lookup_codes(conn) == ["unit"]
    assert store.list_lookup_codes(conn, tenant_id=9) == ["unit"]
    assert store.list_lookup_codes(conn, tenant_id=5) == ["unit"]
    assert store.get_lookup_map(conn, "unit", tenant_id=5) == {"kg": "KILOGRAM"}
    # 整表替换某租户码表行：只替换租户覆盖层，平台底表仍生效
    store.replace_lookup_code(conn, "unit", [
        {"source_value": "pcs", "target_value": "PIECE"},
    ], tenant_id=5)
    assert store.load_lookup_map(conn, "unit", tenant_id=5) == {
        "kg": "KG", "box": "BOX", "pcs": "PIECE"}
    assert store.load_lookup_map(conn, "unit", tenant_id=9) == {
        "kg": "KG", "box": "BOX"}
    # upsert 保留 is_active=0 的租户屏蔽行
    store.upsert_lookup_values(conn, [
        {"lookup_code": "unit", "source_value": "kg", "target_value": "KG",
         "is_active": 0},
    ], tenant_id=7)
    assert store.resolve_lookup(conn, "unit", "kg", tenant_id=7) is None
    assert store.resolve_lookup(conn, "unit", "kg", tenant_id=9) == "KG"
    conn.close()


def test_hooks_lookup_map_uses_tenant_override_and_cache_key():
    from meta.core.doc_flow_mapping_hooks import DocFlowMappingHooks
    from meta.core.tenant_context import tenant_scope

    conn = _db()
    store.upsert_lookup_values(conn, [
        {"lookup_code": "unit", "source_value": "kg", "target_value": "KG"},
    ], tenant_id=0)
    store.upsert_lookup_values(conn, [
        {"lookup_code": "unit", "source_value": "kg", "target_value": "KILOGRAM"},
    ], tenant_id=5)
    hooks = DocFlowMappingHooks(conn)
    with tenant_scope(9):
        assert hooks.apply_lookup("unit", "unit", "kg") == ("KG", None)
    with tenant_scope(5):
        assert hooks.apply_lookup("unit", "unit", "kg") == ("KILOGRAM", None)
        value, err = hooks.apply_lookup("unit", "unit", "missing")
        assert value is None
        assert err["code"] == "DOC_FLOW_LOOKUP_MISSING"
        assert err["details"]["lookup_code"] == "unit"
        assert err["details"]["source_value"] == "missing"
    assert (5, "unit") in hooks._lookup_cache
    assert (9, "unit") in hooks._lookup_cache
    conn.close()


def test_derive_row_data_uses_tenant_override_and_reports_missing_lookup():
    from meta.core.doc_flow_derive_engine import build_row_data
    from meta.core.doc_flow_mapping_hooks import DocFlowMappingHooks
    from meta.core.tenant_context import tenant_scope

    class _Field:
        def __init__(self, db_column):
            self.db_column = db_column

    class _Target:
        def get_field(self, field_id):
            return _Field(field_id)

    conn = _db()
    store.upsert_lookup_values(conn, [
        {"lookup_code": "unit", "source_value": "kg", "target_value": "KG"},
    ], tenant_id=0)
    store.upsert_lookup_values(conn, [
        {"lookup_code": "unit", "source_value": "kg", "target_value": "KILOGRAM"},
    ], tenant_id=5)
    hooks = DocFlowMappingHooks(conn)
    rule = {"lookup_ref": {"source_doc_type": "unit"}, "transform": {}}
    plan = {
        "target_qty_field": None, "target_field_ids": [],
        "copy_field_ids": [], "rename_pairs": [],
        "hook_targets": {"transform": [], "lookup_ref": ["source_doc_type"]},
    }
    with tenant_scope(5):
        errors = []
        row = build_row_data(
            rule, plan, {"source_doc_type": "kg"}, _Target(), 1, {},
            hooks, {}, errors)
        assert row == {"source_doc_type": "KILOGRAM"}
        assert errors == []
        errors = []
        row = build_row_data(
            rule, plan, {"source_doc_type": "missing"}, _Target(), 1, {},
            hooks, {}, errors)
        assert row == {"source_doc_type": "missing"}
        assert errors[0]["code"] == "DOC_FLOW_LOOKUP_MISSING"
        assert errors[0]["details"] == {
            "lookup_code": "unit", "source_value": "missing"}
    with tenant_scope(9):
        errors = []
        row = build_row_data(
            rule, plan, {"source_doc_type": "kg"}, _Target(), 1, {},
            hooks, {}, errors)
        assert row == {"source_doc_type": "KG"}
        assert errors == []
    conn.close()


def test_v672_migration_rebuilds_key_and_rolls_back(tmp_path):
    db=tmp_path / "lookup_mig.db"
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE doc_flow_lookup ("
        "lookup_code TEXT NOT NULL, source_value TEXT NOT NULL, target_value TEXT,"
        " description TEXT NOT NULL DEFAULT '', is_active INTEGER NOT NULL DEFAULT 1,"
        " created_at TEXT, updated_at TEXT, PRIMARY KEY (lookup_code, source_value))")
    conn.execute(
        "INSERT INTO doc_flow_lookup (lookup_code, source_value, target_value) "
        "VALUES ('unit', 'kg', 'KG')")
    conn.commit()
    conn.close()

    assert mig.migrate(str(db)) is True
    assert mig.verify(str(db)) is True
    conn = sqlite3.connect(str(db))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(doc_flow_lookup)")}
    assert "tenant_id" in cols
    row = conn.execute(
        "SELECT tenant_id, target_value FROM doc_flow_lookup").fetchone()
    assert row == (0, "KG")
    # 复合主键允许同 code/source 的租户覆盖行
    conn.execute(
        "INSERT INTO doc_flow_lookup (tenant_id, lookup_code, source_value, "
        "target_value) VALUES (5, 'unit', 'kg', 'KILOGRAM')")
    conn.commit()
    conn.close()

    assert mig.rollback(str(db)) is True
    conn = sqlite3.connect(str(db))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(doc_flow_lookup)")}
    assert "tenant_id" not in cols
    rows = conn.execute(
        "SELECT lookup_code, source_value, target_value FROM doc_flow_lookup").fetchall()
    assert rows == [("unit", "kg", "KG")]
    conn.close()


def test_customizing_component_includes_lookup_before_rule():
    from meta.core import customizing_package as cp
    spec = cp.component_spec("doc_conversion")
    assert list(spec["entities"].keys()) == ["doc_flow_lookup", "doc_flow_rule"]
    fields = cp.derive_export_fields("doc_flow_lookup")
    assert "tenant_id" not in fields
    assert {"lookup_code", "source_value", "target_value"} <= set(fields)


# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
