# -*- coding: utf-8 -*-
"""身份语义单一解析器 + 唯一索引（spec-business-key-identity-2026-11-20）。

覆盖：
1. 解析优先级：alternative_keys → canonical business_key；字段级 legacy 仅无 canonical 时兜底；
   conflict_key 退出身份组（仅 import_conflict_key 显式 API）；
2. 支配消解：更宽组生效（version 的 (product_id,name) 覆盖窄组 name）；
3. 运行期校验按组裁决（含 alternative_key_duplicate 文案）；
4. 生成器：产出组合唯一索引并抑制窄索引；
5. 迁移 v318：重复预检中止 / 干净库建索引 / 幂等；
6. lint --keys：结构、字段存在性、重复字段集合、primary 约束。
"""

import os
import sqlite3
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, PROJECT_ROOT)

from meta.core.business_key_resolver import (
    BusinessKeyGroup,
    SOURCE_ALTERNATIVE,
    SOURCE_BUSINESS,
    SOURCE_CONFLICT,
    group_db_columns,
    import_conflict_key,
    resolve_business_keys,
    resolve_index_keys,
    resolve_lookup_keys,
    resolve_primary_key,
    resolve_unique_keys,
    split_conflict_key,
    unique_index_name,
)
from meta.core.metadata_driven_validator import MetadataDrivenValidator
from meta.core.yaml_loader import parse_alternative_keys
from meta.core.models import (
    FieldStorage, FieldType, ImportExportConfig, MetaAlternativeKey, MetaField,
    MetaIndex, MetaObject,
)
from meta.core.models_annotations import SemanticAnnotation
from meta.core.schema_generator import SchemaGenerator
from meta.tools.lint_metamodel import lint_business_keys
from meta.tests.factories._raw_sql_bridge import insert


def _make_field(field_id, business_key=False, storage=FieldStorage.STORED, meaning=""):
    return MetaField(
        id=field_id,
        name=field_id,
        field_type=FieldType.STRING,
        db_column=field_id,
        semantics=SemanticAnnotation(business_key=business_key, meaning=meaning),
        storage=storage,
    )


def _make_object(object_id, table_name, fields, conflict_key="", alternative_keys=None,
                 canonical=None):
    obj = MetaObject(id=object_id, name=object_id, table_name=table_name, fields=fields)
    obj.import_export = ImportExportConfig(conflict_key=conflict_key)
    obj.alternative_keys = list(alternative_keys or [])
    if canonical is not None:
        obj.semantics = SemanticAnnotation(business_key=list(canonical))
    return obj


def _version_like():
    return _make_object(
        "ver", "versions",
        [_make_field("product_id"), _make_field("name", business_key=True)],
        conflict_key="product_id,name",
        canonical=["product_id", "name"],
    )


class _FakeCursor:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeDS:
    def __init__(self, hit=False):
        self.hit = hit
        self.queries = []

    def execute(self, sql, params=()):
        self.queries.append((sql, params))
        return _FakeCursor((1,) if self.hit else None)


class TestResolver:
    def test_conflict_key_exits_identity_groups(self):
        """conflict_key 退出身份裁决（仅导入策略），canonical 组接管身份。"""
        obj = _version_like()
        groups = resolve_unique_keys(obj)
        assert [g.field_ids for g in groups] == [("product_id", "name")]
        assert groups[0].source == SOURCE_BUSINESS
        assert all(g.source != SOURCE_CONFLICT for g in resolve_business_keys(obj))
        imported = import_conflict_key(obj)
        assert imported is not None
        assert imported.source == SOURCE_CONFLICT
        assert imported.field_ids == ("product_id", "name")

    def test_canonical_group_suppresses_legacy_field(self):
        """canonical 顶层声明进入身份组；字段级 legacy 不再参与（避免双写漂移）。"""
        obj = _make_object(
            "ver", "versions",
            [_make_field("product_id"), _make_field("name", business_key=True)],
            canonical=["product_id", "name"],
        )
        assert [(g.field_ids, g.source) for g in resolve_unique_keys(obj)] == [
            (("product_id", "name"), SOURCE_BUSINESS)]
        assert all(g.field_ids != ("name",) for g in resolve_business_keys(obj))

    def test_legacy_field_fallback_only_without_canonical(self):
        """字段级 business_key 仅在无 canonical 顶层声明时兜底。"""
        legacy = _make_object(
            "user", "users", [_make_field("username", business_key=True)])
        assert [g.field_ids for g in resolve_unique_keys(legacy)] == [("username",)]
        canonical = _make_object(
            "user", "users",
            [_make_field("username", business_key=True), _make_field("email")],
            canonical=["username", "email"],
        )
        assert [g.field_ids for g in resolve_unique_keys(canonical)] == [
            ("username", "email")]

    def test_alternative_key_first_and_primary_first(self):
        obj = _make_object(
            "item", "items", [_make_field("code", business_key=True), _make_field("barcode")],
            alternative_keys=[
                MetaAlternativeKey(id="lookup_only", fields=["code"], unique=False),
                MetaAlternativeKey(id="barcode_key", fields=["barcode"], primary=True),
            ],
        )
        groups = resolve_business_keys(obj)
        assert groups[0].source == SOURCE_ALTERNATIVE
        assert groups[0].key_id == "barcode_key"
        assert resolve_primary_key(obj).key_id == "barcode_key"
        # 唯一组：barcode 与 code（code 由 lookuppy 非唯一声明 + business_key 归一为唯一）
        assert {g.field_ids for g in resolve_unique_keys(obj)} == {("barcode",), ("code",)}

    def test_same_tuple_prefers_unique_declaration(self):
        obj = _make_object(
            "item", "items", [_make_field("code", business_key=True)],
            alternative_keys=[MetaAlternativeKey(id="code_lookup", fields=["code"], unique=False)],
        )
        groups = resolve_unique_keys(obj)
        assert len(groups) == 1 and groups[0].unique
        assert groups[0].source == SOURCE_BUSINESS

    def test_missing_or_virtual_field_group_skipped(self):
        obj = _make_object(
            "x", "xs",
            [_make_field("code"), _make_field("shadow", storage=FieldStorage.VIRTUAL)],
            alternative_keys=[
                MetaAlternativeKey(id="missing", fields=["nope"]),
                MetaAlternativeKey(id="virtual", fields=["shadow"]),
            ],
        )
        assert resolve_business_keys(obj) == []

    def test_index_keys_excludes_business_key(self):
        obj = _make_object(
            "x", "xs", [_make_field("code", business_key=True)],
            alternative_keys=[MetaAlternativeKey(id="code_alt", fields=["code"])],
        )
        assert [g.source for g in resolve_index_keys(obj)] == [SOURCE_ALTERNATIVE]
        assert resolve_unique_keys(obj)[0].source == SOURCE_ALTERNATIVE

    def test_index_keys_includes_canonical_and_excludes_conflict(self):
        """[I3] 唯一索引规划与运行期身份同源：canonical 进入、conflict 退出、legacy 仅在无 canonical 兜底。"""
        obj = _make_object(
            "x", "xs", [_make_field("code"), _make_field("org"), _make_field("batch")],
            conflict_key="code", canonical=["org", "batch"],
        )
        assert [(g.source, g.field_ids) for g in resolve_index_keys(obj)] == [
            (SOURCE_BUSINESS, ("org", "batch"))]
        assert import_conflict_key(obj).field_ids == ("code",)

        alt = _make_object(
            "x", "xs", [_make_field("code"), _make_field("barcode")],
            alternative_keys=[MetaAlternativeKey(id="barcode_key", fields=["barcode"], lookup=True)],
            canonical=["code"],
        )
        assert {(g.source, g.field_ids) for g in resolve_index_keys(alt)} == {
            (SOURCE_ALTERNATIVE, ("barcode",)), (SOURCE_BUSINESS, ("code",))}

    def test_identity_field_ids_covers_alt_and_canonical(self):
        """[W6] 身份字段集合 accessor：alt + canonical（排除 conflict）。"""
        from meta.core.identity_contract import identity_field_ids

        obj = _make_object(
            "x", "xs", [_make_field("code"), _make_field("barcode"), _make_field("legacy")],
            alternative_keys=[MetaAlternativeKey(id="barcode_key", fields=["barcode"], lookup=True)],
            canonical=["code"], conflict_key="legacy",
        )
        assert set(identity_field_ids(obj)) == {"barcode", "code"}

    def test_import_conflict_key_falls_back_to_canonical_group(self):
        """[tenant-bo M3] conflict_key 缺省时按 policy 回落 canonical/primary 唯一组。"""
        obj = _make_object(
            "domain", "domains",
            [_make_field("version_id"), _make_field("code")],
            canonical=["version_id", "code"],
            conflict_key="",
        )
        imported = import_conflict_key(obj)
        assert imported is not None
        assert imported.field_ids == ("version_id", "code")
        assert imported.unique is True

    def test_split_conflict_key_supports_chinese_comma(self):
        assert split_conflict_key("a, b，c ,,") == ("a", "b", "c")

    def test_group_db_columns_and_index_name(self):
        obj = _version_like()
        group = BusinessKeyGroup(SOURCE_CONFLICT, "conflict_key", ("product_id", "name"))
        assert group_db_columns(obj, group) == ("product_id", "name")
        assert unique_index_name("versions", ("product_id", "name")) == \
            "uidx_versions_product_id_name"


class TestLookupKeys:
    def test_alternative_lookup_flag_and_resolver(self):
        obj = _make_object(
            "item", "items",
            [_make_field("code", business_key=True), _make_field("barcode")],
            alternative_keys=[
                MetaAlternativeKey(id="code", fields=["code"], lookup=True, primary=True),
                MetaAlternativeKey(id="barcode", fields=["barcode"], lookup=True),
            ],
        )
        groups = resolve_lookup_keys(obj)
        assert [g.key_id for g in groups] == ["code", "barcode"]
        assert all(g.lookup for g in groups)

    def test_business_key_group_not_lookup_enabled(self):
        obj = _make_object("user", "users", [_make_field("username", business_key=True)])
        assert resolve_business_keys(obj)[0].lookup is False
        assert resolve_lookup_keys(obj) == []

    def test_lookup_defaults_false_when_omitted(self):
        obj = _make_object(
            "x", "xs", [_make_field("code")],
            alternative_keys=[MetaAlternativeKey(id="k", fields=["code"])],
        )
        assert resolve_lookup_keys(obj) == []

    def test_lookup_preserved_when_fields_equal_business_key(self):
        """同字段的 alternative(lookup) + business_key 去重后仍可反查。"""
        obj = _make_object(
            "x", "xs", [_make_field("code", business_key=True)],
            alternative_keys=[
                MetaAlternativeKey(id="code", fields=["code"], unique=False, lookup=True),
            ],
        )
        assert [g.key_id for g in resolve_lookup_keys(obj)] == ["code"]
        groups = resolve_unique_keys(obj)
        assert len(groups) == 1 and groups[0].unique is True


class TestAlternativeKeyParsing:
    def _fields(self):
        return [_make_field("code", business_key=True), _make_field("name")]

    def test_lookup_defaults_false(self):
        keys = parse_alternative_keys(
            [{"id": "code", "fields": ["code"]}], self._fields())
        assert keys[0].lookup is False

    def test_primary_consistent_with_business_key(self):
        keys = parse_alternative_keys(
            [{"id": "code", "fields": ["code"], "primary": True}], self._fields())
        assert keys[0].primary is True

    def test_primary_inconsistent_with_business_key_raises(self):
        with pytest.raises(ValueError):
            parse_alternative_keys(
                [{"id": "name_key", "fields": ["name"], "primary": True}], self._fields())

    def test_primary_allowed_without_business_key(self):
        keys = parse_alternative_keys(
            [{"id": "name_key", "fields": ["name"], "primary": True}],
            [_make_field("code"), _make_field("name")])
        assert keys[0].primary is True


class TestValidatorUsesResolver:
    def test_composite_group_where_includes_all_components(self):
        ds = _FakeDS(hit=False)
        validator = MetadataDrivenValidator(ds)
        errors = validator._check_business_key_composite(_version_like(), {"product_id": 1, "name": "A"})
        assert errors == []
        query, params = ds.queries[0]
        assert "product_id = ?" in query and "name = ?" in query
        assert params == ("1", "A")

    def test_composite_conflict_keeps_business_key_rule(self):
        validator = MetadataDrivenValidator(_FakeDS(hit=True))
        errors = validator._check_business_key_composite(_version_like(), {"product_id": 1, "name": "A"})
        assert len(errors) == 1
        assert errors[0].rule == "business_key_composite"

    def test_alternative_key_conflict_reports_alternative_key_duplicate(self):
        obj = _make_object(
            "item", "items", [_make_field("barcode")],
            alternative_keys=[MetaAlternativeKey(id="barcode_key", fields=["barcode"])],
        )
        validator = MetadataDrivenValidator(_FakeDS(hit=True))
        errors = validator._check_business_key_composite(obj, {"barcode": "690123"})
        assert len(errors) == 1
        assert errors[0].rule == "alternative_key_duplicate"
        assert errors[0].params["key_name"] == "barcode_key"
        assert "替代键" in errors[0].message

    def test_missing_component_skips_group_without_query(self):
        ds = _FakeDS(hit=True)
        validator = MetadataDrivenValidator(ds)
        errors = validator._check_business_key_composite(_version_like(), {"product_id": 1})
        assert errors == []
        assert ds.queries == []


class TestSchemaGeneratorIndexes:
    def test_composite_unique_index_emitted_and_narrow_suppressed(self):
        sqls = SchemaGenerator().generate_create_index(_version_like())
        joined = "\n".join(sqls)
        assert "uidx_versions_product_id_name" in joined
        unique_lines = [sql for sql in sqls if "CREATE UNIQUE INDEX" in sql]
        assert any("uidx_versions_product_id_name" in sql for sql in unique_lines)
        assert not any(sql.rstrip().endswith("(name)") for sql in unique_lines)

    def test_declared_unique_index_kept_when_resolver_group_matches(self):
        """YAML 显式声明的等价唯一索引必须保留，不能被抑制后两头落空。"""
        obj = _make_object(
            "sales_quotation", "sales_quotations",
            [_make_field("quote_no", business_key=True)],
            alternative_keys=[
                MetaAlternativeKey(id="quote_no", fields=["quote_no"], primary=True),
            ],
        )
        obj.indexes = [
            MetaIndex(fields=["quote_no"], name="uidx_sales_quotation_no", unique=True),
        ]
        sqls = SchemaGenerator().generate_create_index(obj)
        unique_lines = [sql for sql in sqls if "CREATE UNIQUE INDEX" in sql]
        assert len(unique_lines) == 1
        assert "uidx_sales_quotation_no" in unique_lines[0]
        assert "uidx_sales_quotations_quote_no" not in "\n".join(sqls)


class TestMigrationV318:
    @pytest.fixture
    def mod(self):
        import importlib
        module = importlib.import_module("meta.migrations.v318__business_key_unique_indexes")
        return module

    def _setup_db(self, tmp_path, rows):
        db_path = str(tmp_path / "v318.db")
        conn = sqlite3.connect(db_path)
        conn.execute(SchemaGenerator().generate_create_table(_version_like()))
        insert(conn, "versions", rows=rows)
        conn.commit()
        return conn, db_path

    def test_duplicates_abort_without_index(self, tmp_path, mod, monkeypatch):
        monkeypatch.setattr(mod, "_load_objects", lambda: [_version_like()])
        conn, db_path = self._setup_db(tmp_path, [{"product_id": 1, "name": "A"},
                                                  {"product_id": 1, "name": "A"}])
        conn.close()
        assert mod.migrate(db_path) is False
        conn = sqlite3.connect(db_path)
        names = [row[1] for row in conn.execute("PRAGMA index_list(versions)").fetchall()]
        conn.close()
        assert "uidx_versions_product_id_name" not in names
        assert mod.verify(db_path) is False

    def test_clean_db_creates_index_and_is_idempotent(self, tmp_path, mod, monkeypatch):
        monkeypatch.setattr(mod, "_load_objects", lambda: [_version_like()])
        conn, db_path = self._setup_db(tmp_path, [{"product_id": 1, "name": "A"},
                                                  {"product_id": 2, "name": "A"}])
        conn.close()
        assert mod.migrate(db_path) is True
        assert mod.verify(db_path) is True
        assert mod.migrate(db_path) is True
        conn = sqlite3.connect(db_path)
        names = [row[1] for row in conn.execute("PRAGMA index_list(versions)").fetchall()]
        conn.close()
        assert names.count("uidx_versions_product_id_name") == 1

    def test_check_is_read_only_and_detects_duplicates(self, tmp_path, mod, monkeypatch):
        monkeypatch.setattr(mod, "_load_objects", lambda: [_version_like()])
        conn, db_path = self._setup_db(tmp_path, [{"product_id": 1, "name": "A"},
                                                  {"product_id": 1, "name": "A"}])
        conn.close()
        assert mod.check(db_path) is False
        conn = sqlite3.connect(db_path)
        names = [row[1] for row in conn.execute("PRAGMA index_list(versions)").fetchall()]
        conn.close()
        assert names == []

    def test_check_passes_on_clean_db(self, tmp_path, mod, monkeypatch):
        monkeypatch.setattr(mod, "_load_objects", lambda: [_version_like()])
        conn, db_path = self._setup_db(tmp_path, [{"product_id": 1, "name": "A"}])
        conn.close()
        assert mod.check(db_path) is True
        conn = sqlite3.connect(db_path)
        names = [row[1] for row in conn.execute("PRAGMA index_list(versions)").fetchall()]
        conn.close()
        assert "uidx_versions_product_id_name" not in names


class TestLintBusinessKeys:
    def test_conflict_key_missing_field(self):
        violations, scanned = lint_business_keys([("bad.yaml", {
            "id": "bad", "fields": [{"id": "code"}],
            "import_export": {"conflict_key": "code,nope"},
        })])
        assert scanned == 1
        assert any("nope" in reason for _label, _where, reason in violations)

    def test_duplicate_field_sets_and_two_primaries(self):
        violations, _ = lint_business_keys([("bad.yaml", {
            "id": "bad",
            "fields": [{"id": "a"}, {"id": "b"}],
            "alternative_keys": [
                {"id": "k1", "fields": ["a", "b"], "primary": True},
                {"id": "k2", "fields": ["b", "a"], "primary": True, "unique": False},
            ],
        })])
        reasons = " | ".join(reason for _l, _w, reason in violations)
        assert "字段集合完全相同" in reasons
        assert "primary 替代键最多 1 个" in reasons
        assert "primary 必须 unique" in reasons

    def test_valid_alternative_key_passes(self):
        violations, _ = lint_business_keys([("ok.yaml", {
            "id": "ok", "fields": [{"id": "barcode"}],
            "alternative_keys": [{"id": "barcode_key", "fields": ["barcode"], "primary": True}],
        })])
        assert violations == []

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
