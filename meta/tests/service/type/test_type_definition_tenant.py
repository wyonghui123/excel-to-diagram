# ALLOW_RAW_SQL: CD-2 租户化结构/迁移契约测试自建最小 SQLite 库，不触碰共享库
# ALLOW_SQLITE_SYNTAX: 迁移回填/模板复制契约用内存 SQLite 库直连验证
# -*- coding: utf-8 -*-
"""CD-2：type_definitions 租户化契约测试（spec-rule-model-evolution §15.15.4）。

覆盖:
  A. schema / 视图 / tenancy 声明与生成 DDL（复合唯一键含 tenant_id、视图暴露 tenant_id）
  B. type_dictionary_tenant 平台模板提升 / 租户复制幂等 / 引用与序列同租户绑定
  C. 迁移 v620 回填、幂等、跨租户引用归一
  D. 守卫 / 行类型解析器的租户隔离与缓存失效
"""
from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.core import tenancy
from meta.core.tenant_context import tenant_scope
from meta.core.type_dictionary_tenant import (
    PLATFORM_TEMPLATE_TENANT_ID,
    copy_platform_templates_to_tenant,
    normalize_tenant_references,
    promote_platform_templates,
)

pytestmark = pytest.mark.unit

_META_DIR = Path(__file__).resolve().parents[3]
_SCHEMA_DIR = _META_DIR / "schemas"
_MIGRATION = _META_DIR / "migrations" / "v620__type_definitions_tenant.py"


def _yaml(name: str) -> dict:
    return yaml.safe_load((_SCHEMA_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture
def full_db(tmp_path):
    """按当前 YAML 建 type_definitions / number_sequences 的独立 SQLite 库。"""
    from meta.core.datasource import _clear_data_source_cache_for_testing, get_data_source
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.core.yaml_loader import load_yaml_file, parse_aspects_yaml

    aspects = parse_aspects_yaml(str(_SCHEMA_DIR))
    objs = [
        load_yaml_file(str(_SCHEMA_DIR / name), aspects_defs=aspects)
        for name in ("number_sequence.yaml", "type_definition.yaml")
    ]
    assert all(objs)
    ds = get_data_source("sqlite", database=str(tmp_path / "cd2.db"))
    sync_schema_from_meta(ds, objs)
    yield ds
    _clear_data_source_cache_for_testing()


def _exec(ds, sql, params=()):
    return ds.execute(sql, list(params))


def _rows(ds, sql, params=()):
    return ds.query(sql, list(params))


# ─────────────────────────────────────────────────────────────────────────────
# A. schema / 视图 / tenancy
# ─────────────────────────────────────────────────────────────────────────────

class TestSchemaTenantFace:
    def test_type_definition_declares_tenant(self):
        schema = _yaml("type_definition.yaml")
        assert schema["tenancy"] == "tenant"
        fields = {f["id"]: f for f in schema["fields"]}
        assert fields["tenant_id"]["type"] == "integer"
        assert fields["tenant_id"]["default"] == 1
        names = [i["name"] for i in schema["indexes"]]
        assert "uq_type_default_role" in names
        idx = next(i for i in schema["indexes"] if i["name"] == "uq_type_default_role")
        assert idx["fields"] == ["tenant_id", "scope_bo", "level", "document_role"]
        assert idx["type"] == "partial" and idx["condition"] == "is_default = 1"

    def test_views_follow_tenant_and_expose_tenant_id(self):
        for name, predicate in (("document_type.yaml", "level = 'header'"),
                                ("line_type.yaml", "level = 'line'")):
            view = _yaml(name)
            assert view["tenancy"] == "tenant"
            assert "tenancy_reason" not in view
            assert "tenant_id" in view["view_definition"]
            assert predicate in view["view_definition"]
            field_ids = {f["id"] for f in view["fields"]}
            assert "tenant_id" in field_ids

    def test_tenancy_classification(self):
        assert "type_definitions" not in tenancy.PLATFORM_TABLES
        for table in ("type_definitions", "document_types", "line_types"):
            assert tenancy.is_tenant_scoped(table), table

    def test_generated_ddl_has_tenant_keys(self, tmp_path):
        from meta.core.datasource import (
            _clear_data_source_cache_for_testing, get_data_source,
        )
        gen = tmp_path / "type.db"
        # 用同一 YAML 生成 DDL 并断言索引
        from meta.core.schema_generator import sync_schema_from_meta
        from meta.core.yaml_loader import load_yaml_file, parse_aspects_yaml
        aspects = parse_aspects_yaml(str(_SCHEMA_DIR))
        objs = [load_yaml_file(str(_SCHEMA_DIR / n), aspects_defs=aspects)
                for n in ("number_sequence.yaml", "type_definition.yaml",
                          "document_type.yaml", "line_type.yaml")]
        ds = get_data_source("sqlite", database=str(gen))
        try:
            sync_schema_from_meta(ds, objs)
            cols = [r["name"] for r in _rows(ds, "PRAGMA table_info(type_definitions)")]
            assert "tenant_id" in cols and "uid" in cols
            indexes = {r["name"]: r["sql"] or "" for r in _rows(
                ds,
                "SELECT name, sql FROM sqlite_master WHERE type='index' "
                "AND tbl_name='type_definitions'")}
            assert "(tenant_id, scope_bo, level, code)" in indexes[
                "idx_type_definition_scope_code"]
            assert "(tenant_id, scope_bo, level, document_role)" in indexes[
                "uq_type_default_role"]
            assert "WHERE is_default = 1" in indexes["uq_type_default_role"]
            assert "idx_type_definitions_tenant" in indexes
            # 视图暴露 tenant_id
            for view_name in ("document_types", "line_types"):
                view_cols = [r["name"] for r in _rows(
                    ds, "PRAGMA table_info(%s)" % view_name)]
                assert "tenant_id" in view_cols
        finally:
            _clear_data_source_cache_for_testing()


# ─────────────────────────────────────────────────────────────────────────────
# B. 平台模板 / 租户复制 / 同租户引用
# ─────────────────────────────────────────────────────────────────────────────

class TestTenantTemplateCopy:
    def _seed_tenant1(self, ds):
        _exec(ds, "INSERT INTO number_sequences (id, code, name, pattern, tenant_id) "
                  "VALUES (1, 'SO', '销售订单号', '{SEQ:6}', 1)")
        _exec(ds, "INSERT INTO type_definitions "
                  "(id, tenant_id, code, name, scope_bo, level, line_category, status) "
                  "VALUES (10, 1, 'STD', '标准行', 'sales_order', 'line', 'material', 'active')")
        _exec(ds, "INSERT INTO type_definitions "
                  "(id, tenant_id, code, name, scope_bo, level, document_category, "
                  " is_default, default_type_id, number_sequence_id, status) "
                  "VALUES (11, 1, 'TA', '标准订单', 'sales_order', 'header', 'standard', "
                  " 1, 10, 1, 'active')")

    def test_promote_and_copy_idempotent(self, full_db):
        ds = full_db
        self._seed_tenant1(ds)

        first = promote_platform_templates(ds, source_tenant_id=1)
        assert first["inserted"] == 2
        again = promote_platform_templates(ds, source_tenant_id=1)
        assert again["inserted"] == 0 and again["skipped"] == 2

        platform_rows = _rows(
            ds, "SELECT * FROM type_definitions WHERE tenant_id = ? ORDER BY id",
            (PLATFORM_TEMPLATE_TENANT_ID,))
        assert len(platform_rows) == 2
        by_code = {r["code"]: r for r in platform_rows}
        # 平台模板内部引用重映射，且不绑定租户序列
        assert by_code["TA"]["default_type_id"] == by_code["STD"]["id"]
        assert by_code["TA"]["number_sequence_id"] is None

        _exec(ds, "INSERT INTO number_sequences (id, code, name, pattern, tenant_id) "
                  "VALUES (2, 'SO', '租户2订单号', '{SEQ:6}', 2)")
        result = copy_platform_templates_to_tenant(
            ds, 2, sequence_bindings={("sales_order", "header", "TA"): "SO"})
        assert result["inserted"] == 2
        assert result["skipped"] == 0
        again = copy_platform_templates_to_tenant(
            ds, 2, sequence_bindings={("sales_order", "header", "TA"): "SO"})
        assert again["inserted"] == 0 and again["skipped"] == 2

        t2 = {r["code"]: r for r in _rows(
            ds, "SELECT * FROM type_definitions WHERE tenant_id = 2")}
        assert set(t2) == {"STD", "TA"}
        assert t2["TA"]["default_type_id"] == t2["STD"]["id"]
        assert t2["TA"]["number_sequence_id"] == 2
        # 未绑定序列的行类型不携带跨租户序列
        assert t2["STD"]["number_sequence_id"] is None

        # 租户修改不被后续复制覆盖
        _exec(ds, "UPDATE type_definitions SET name = '客户自定义行' "
                  "WHERE tenant_id = 2 AND code = 'STD'")
        copy_platform_templates_to_tenant(ds, 2)
        row = _rows(ds, "SELECT name FROM type_definitions "
                        "WHERE tenant_id = 2 AND code = 'STD'")[0]
        assert row["name"] == "客户自定义行"

    def test_copy_rejects_platform_target(self, full_db):
        ds = full_db
        with pytest.raises(ValueError):
            copy_platform_templates_to_tenant(ds, 0)

    def test_normalize_rebinds_cross_tenant_refs(self, full_db):
        ds = full_db
        self._seed_tenant1(ds)
        _exec(ds, "INSERT INTO number_sequences (id, code, name, pattern, tenant_id) "
                  "VALUES (2, 'SO', '租户2订单号', '{SEQ:6}', 2)")
        _exec(ds, "INSERT INTO type_definitions "
                  "(id, tenant_id, code, name, scope_bo, level, line_category, status) "
                  "VALUES (20, 2, 'STD', '租户2行', 'sales_order', 'line', 'material', 'active')")
        _exec(ds, "INSERT INTO type_definitions "
                  "(id, tenant_id, code, name, scope_bo, level, document_category, "
                  " default_type_id, number_sequence_id, status) "
                  "VALUES (21, 2, 'TA', '租户2订单', 'sales_order', 'header', 'standard', "
                  " 10, 1, 'active')")
        stats = normalize_tenant_references(ds, tenant_id=2)
        assert stats["repaired"] == 1
        row = _rows(ds, "SELECT default_type_id, number_sequence_id "
                        "FROM type_definitions WHERE id = 21")[0]
        assert row["default_type_id"] == 20
        assert row["number_sequence_id"] == 2


# ─────────────────────────────────────────────────────────────────────────────
# C. 迁移 v620
# ─────────────────────────────────────────────────────────────────────────────

def _load_migration():
    spec = importlib.util.spec_from_file_location("v620_type_tenant", str(_MIGRATION))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_OLD_DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT, name TEXT, scope_bo TEXT, level TEXT,
    document_category TEXT, document_role TEXT, direction INTEGER DEFAULT 1,
    reversal_type_id INTEGER, is_default INTEGER DEFAULT 0,
    default_type_id INTEGER, number_sequence_id INTEGER,
    line_category TEXT, status TEXT DEFAULT 'active', description TEXT,
    created_at TEXT
);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT, tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX idx_type_definition_scope_code
    ON type_definitions(scope_bo, level, code);
CREATE UNIQUE INDEX uq_type_default_role
    ON type_definitions(scope_bo, level, document_role) WHERE is_default = 1;
"""


class TestMigrationV620:
    def test_migrate_backfill_and_idempotent(self, tmp_path):
        db_path = tmp_path / "old.db"
        conn = sqlite3.connect(str(db_path))
        conn.executescript(_OLD_DDL)
        conn.execute("INSERT INTO number_sequences (id, code, tenant_id) VALUES (1, 'SO', 1)")
        conn.execute("INSERT INTO type_definitions (id, code, scope_bo, level, "
                     "line_category, status) VALUES (10, 'STD', 'sales_order', 'line', "
                     "'material', 'active')")
        conn.execute("INSERT INTO type_definitions (id, code, scope_bo, level, "
                     "document_category, document_role, is_default, default_type_id, "
                     "number_sequence_id, status) VALUES (11, 'TA', 'sales_order', 'header', "
                     "'standard', 'invoice', 1, 10, 1, 'active')")
        conn.commit()
        conn.close()

        module = _load_migration()
        assert module.migrate(db_path) is True
        assert module.migrate(db_path) is True
        assert module.verify(db_path) is True

        conn = sqlite3.connect(str(db_path))
        try:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(type_definitions)")]
            assert "tenant_id" in cols and "uid" in cols
            row = conn.execute(
                "SELECT tenant_id, default_type_id, number_sequence_id "
                "FROM type_definitions WHERE id = 11").fetchone()
            assert row == (1, 10, 1)
            # 同租户唯一：跨租户可同码，同租户内冲突
            conn.execute(
                "INSERT INTO type_definitions (tenant_id, code, name, scope_bo, level, "
                "document_category, status) VALUES (2, 'TA', '租户2订单', 'sales_order', "
                "'header', 'standard', 'active')")
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO type_definitions (tenant_id, code, name, scope_bo, level, "
                    "document_category, status) VALUES (1, 'TA', '重复', 'sales_order', "
                    "'header', 'standard', 'active')")
            # 跨租户引用归一：tenant 2 的 default_type_id 指向同租户同编码行
            conn.execute(
                "INSERT INTO type_definitions (tenant_id, code, name, scope_bo, level, "
                "line_category, status) VALUES (2, 'STD_T2', '租户2行', 'sales_order', "
                "'line', 'material', 'active')")
            conn.execute(
                "UPDATE type_definitions SET default_type_id = 10 "
                "WHERE tenant_id = 2 AND code = 'TA'")
            conn.commit()
            normalize_tenant_references(conn, tenant_id=2)
            fixed = conn.execute(
                "SELECT default_type_id FROM type_definitions "
                "WHERE tenant_id = 2 AND code = 'TA'").fetchone()[0]
            assert fixed is None  # 同租户无同 code line（STD 仅租户1有）→ 清理悬空引用
        finally:
            conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# D. 守卫 / 行类型解析器租户隔离
# ─────────────────────────────────────────────────────────────────────────────

class TestGuardAndResolverTenant:
    def test_guard_rejects_cross_tenant_default_type(self):
        from meta.services.type_definition_guard_service import (
            TypeDefinitionGuardError, TypeDefinitionGuardService,
        )

        class _DS:
            def query(self, sql, params=None):
                return [{"id": 1, "tenant_id": 2, "scope_bo": "sales_order",
                         "level": "line", "line_category": "material"}]

        svc = TypeDefinitionGuardService(_DS())
        with pytest.raises(TypeDefinitionGuardError) as exc:
            svc.validate_write({
                "tenant_id": 1, "code": "TA", "name": "订单",
                "scope_bo": "sales_order", "level": "header",
                "document_category": "standard", "default_type_id": 1,
            })
        assert exc.value.rule == "default_type_tenant_mismatch"

    def test_line_type_resolver_filters_by_tenant(self, full_db):
        ds = full_db
        _exec(ds, "INSERT INTO type_definitions (id, tenant_id, code, name, scope_bo, "
                  "level, document_category, status) VALUES "
                  "(1, 1, 'TA', '租户1订单', 'sales_order', 'header', 'standard', 'active')")
        _exec(ds, "INSERT INTO type_definitions (id, tenant_id, code, name, scope_bo, "
                  "level, document_category, status) VALUES "
                  "(2, 2, 'TA', '租户2订单', 'sales_order', 'header', 'standard', 'active')")
        _exec(ds, "INSERT INTO type_definitions (id, tenant_id, code, name, scope_bo, "
                  "level, line_category, status) VALUES "
                  "(3, 2, 'TA2', '租户2行', 'sales_order', 'line', 'material', 'active')")
        _exec(ds, "UPDATE type_definitions SET default_type_id = 3 WHERE id = 2")

        from meta.services.line_type_service import LineTypeResolver

        class _R(LineTypeResolver):
            def _fetch_assignments(self, include_draft=False):
                return []

        resolver = _R(data_source=ds)
        with tenant_scope(1):
            res1 = resolver.resolve(1)
            assert res1["source"] == "missing"  # 租户1 的 TA 未设置默认行类型
            assert resolver.resolve(2)["source"] == "missing"  # 租户2 类型不可见
        with tenant_scope(2):
            res2 = resolver.resolve(2)
            assert res2["line_type_id"] == 3
            assert res2["source"] == "default"
            assert resolver.resolve(1)["source"] == "missing"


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
