# ALLOW_RAW_SQL: CD-3 契约与迁移测试自建最小临时库验证覆盖解析/拒绝/回填
# ALLOW_SQLITE_SYNTAX: 迁移 v621 表重建契约经 new_compat_conn 翻译，双后端已验证
# -*- coding: utf-8 -*-
"""CD-3：doc_flow_rule 元数据声明 + 租户覆盖 + doc_conversion 契约测试。

对应 spec-rule-model-evolution §15.15.3 / §15.15.4（CD-3）:
  · doc_flow_rule 元数据声明（meta/schemas/doc_flow_rule.yaml，含 tenant_id）；
  · 方向/过滤/公式/映射/分拆/合并声明式校验（复用表达式 owner）；
  · hook 引用解析到 rule_extensions 注册项；
  · 平台默认（tenant_id=0）+ 租户覆盖（tenant_id>0）解析/发布/状态；
  · 不建平行 doc_type_copy_control 表；不进 DECISION_TYPES / RULE_ACTION_TARGETS。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

from meta.core.doc_conversion_contract import (
    DIRECTIONS,
    MERGE_STRATEGIES,
    DocConversionConfigError,
    ensure_builtin_hooks,
    is_registered_hook,
    list_effective_rules,
    publish_rule,
    resolve_rule,
    validate_rule_definition,
)

from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv("TENANT_GUARD_STRICT", raising=False)
    monkeypatch.delenv("TENANT_REQUIRE_CONTEXT", raising=False)

_META_DIR = Path(__file__).resolve().parents[3]
_SCHEMA_DIR = _META_DIR / "schemas"
_MIGRATION = _META_DIR / "migrations" / "v621__doc_flow_rule_tenant_overrides.py"


def _base_rule(**overrides):
    rule = {
        "rule_id": "shipment_line_to_issue_txn",
        "source_bo": "shipment_line",
        "target_bo": "inventory_transaction",
        "source_qty_field": "qty",
        "target_qty_field": "qty",
        "pool": "inventory_issue",
        "direction": "push",
        "condition": "qty > 0",
        "field_map": {},
        "copied_fields": [],
        "transform": {},
        "lookup_ref": {},
        "split_key": [],
        "merge_key": [],
        "merge_strategy": "sum",
    }
    rule.update(overrides)
    return rule


def _codes(errors):
    return {item["code"] for item in errors}


# ─────────────────────────────────────────────────────────────────────────────
# A. 元数据声明 / 边界
# ─────────────────────────────────────────────────────────────────────────────

class TestMetadataDeclaration:
    def test_schema_declares_tenant_and_conversion_fields(self):
        schema = yaml.safe_load(
            (_SCHEMA_DIR / "doc_flow_rule.yaml").read_text(encoding="utf-8"))
        assert schema["table_name"] == "doc_flow_rule"
        assert schema["tenancy"] == "exempt"
        fields = {f["id"]: f for f in schema["fields"]}
        assert fields["tenant_id"]["default"] == 0
        for name in ("direction", "source_doc_type", "target_doc_type",
                     "source_line_type", "target_line_type",
                     "merge_key", "merge_strategy", "condition", "transform",
                     "field_map", "split_key", "check_hook", "map_hook", "create_hook"):
            assert name in fields, name
        index_names = [i["name"] for i in schema["indexes"]]
        assert "uq_doc_flow_rule_tenant_rule" in index_names

    def test_metadata_readable_by_schema_metadata(self):
        from meta.core import schema_metadata as sm
        assert "tenant_id" in sm.schema_field_names("doc_flow_rule")
        assert "direction" in sm.schema_field_names("doc_flow_rule")

    def test_not_in_decision_types_or_rule_targets(self):
        from meta.core import rule_decisions, rule_targets
        assert "doc_flow_rule" not in rule_decisions.DECISION_TYPES
        assert "doc_conversion" not in rule_decisions.DECISION_TYPES
        assert "doc_flow_rule" not in rule_targets.RULE_TARGETS
        assert "doc_conversion" not in rule_targets.RULE_TARGETS

    def test_no_parallel_copy_control_table(self):
        from meta.core import tenancy
        assert "doc_type_copy_control" not in tenancy.ALL_TABLES
        assert not (_SCHEMA_DIR / "doc_type_copy_control.yaml").exists()


# ─────────────────────────────────────────────────────────────────────────────
# B. hook 注册 / 校验契约
# ─────────────────────────────────────────────────────────────────────────────

class TestContractValidation:
    def test_valid_rule_passes(self):
        assert validate_rule_definition(_base_rule()) == []

    def test_direction_and_merge_strategy_are_owned_vocab(self):
        assert 'push' in DIRECTIONS and 'pull' in DIRECTIONS
        assert set(MERGE_STRATEGIES) == {'sum', 'first', 'last', 'max', 'min', 'count'}
        errs = validate_rule_definition(_base_rule(
            direction="sideways", merge_strategy="median"), check_schema=False)
        assert 'DOC_CONVERSION_DIRECTION_INVALID' in _codes(errs)
        assert 'DOC_CONVERSION_MERGE_STRATEGY_INVALID' in _codes(errs)

    def test_invalid_condition_and_transform_rejected(self):
        errs = validate_rule_definition(_base_rule(
            condition="qty >", transform={"qty": "1 +"}), check_schema=False)
        assert 'DOC_CONVERSION_CONDITION_INVALID' in _codes(errs)
        assert 'DOC_CONVERSION_TRANSFORM_EXPRESSION_INVALID' in _codes(errs)

    def test_mapping_and_split_merge_fields_checked(self):
        errs = validate_rule_definition(_base_rule(
            source_qty_field="no_such_qty",
            field_map={"qty": "no_such_target"},
            split_key=["no_such_split"],
            merge_key=["no_such_merge"],
        ))
        codes = _codes(errs)
        assert 'DOC_CONVERSION_QTY_FIELD_MISSING' in codes
        assert 'DOC_CONVERSION_FIELD_MAP_TARGET_MISSING' in codes
        assert 'DOC_CONVERSION_SPLIT_FIELD_MISSING' in codes
        assert 'DOC_CONVERSION_MERGE_FIELD_MISSING' in codes

    def test_hooks_must_resolve_to_rule_extensions(self):
        ensure_builtin_hooks()
        assert is_registered_hook('doc_flow.hook.check') is True
        assert is_registered_hook('doc_flow.hook.map') is True
        assert is_registered_hook('doc_flow.hook.create') is True
        assert is_registered_hook('any.arbitrary.script') is False
        assert is_registered_hook('') is True

        ok = _base_rule(check_hook='doc_flow.hook.check',
                        map_hook='doc_flow.hook.map',
                        create_hook='doc_flow.hook.create')
        assert validate_rule_definition(ok) == []
        bad = _base_rule(check_hook='shipment_line_check',
                         map_hook='os.system("x")')
        codes = _codes(validate_rule_definition(bad))
        assert 'DOC_FLOW_HOOK_UNAVAILABLE' in codes
        # [L25 S5] stage 不匹配（check_hook 指向 map 内置 hook）也拒绝
        wrong_stage = _base_rule(check_hook='doc_flow.hook.map')
        assert 'DOC_FLOW_HOOK_UNAVAILABLE' in _codes(
            validate_rule_definition(wrong_stage))

    def test_hook_extension_kind_registered(self):
        from meta.core import rule_extensions as rex
        ensure_builtin_hooks()
        spec = rex.DEFAULT_EXTENSION_REGISTRY.get('doc_flow.hook.check')
        assert spec is not None and spec.kind == 'doc_flow_hook'
        with pytest.raises(rex.RuleExtensionError):
            rex.DEFAULT_EXTENSION_REGISTRY.register({
                'extension_id': 'doc_flow.hook.bad',
                'kind': 'doc_flow_hook',
                'version': '1.0.0',
                'owner': 'test',
                'capabilities': ('x',),
                'contract': {},
            })

    def test_type_constraints_resolve_tenant_types(self, tmp_path):
        conn = new_compat_conn("doc_conv_types.db", tmp_path=tmp_path)
        try:
            conn.execute(
                "CREATE TABLE type_definitions ("
                "id INTEGER PRIMARY KEY, tenant_id INTEGER, code TEXT, name TEXT, "
                "scope_bo TEXT, level TEXT, status TEXT DEFAULT 'active')")
            conn.execute(
                "INSERT INTO type_definitions (id, tenant_id, code, name, scope_bo, level, status) "
                "VALUES (1, 1, 'STD_SHIP', '标准发运行', 'shipment_line', 'line', 'active')")
            conn.execute(
                "INSERT INTO type_definitions (id, tenant_id, code, name, scope_bo, level, status) "
                "VALUES (2, 2, 'TXN_T2', '租户2出库', 'inventory_transaction', 'header', 'active')")
            conn.execute(
                "INSERT INTO type_definitions (id, tenant_id, code, name, scope_bo, level, status) "
                "VALUES (3, 1, 'OLD_SHIP', '停用行', 'shipment_line', 'line', 'deprecated')")
            conn.commit()

            rule = _base_rule(source_line_type='STD_SHIP',
                              target_doc_type='TXN_T2')
            assert validate_rule_definition(
                rule, data_source=conn, tenant_id=1) and \
                'DOC_CONVERSION_TYPE_NOT_FOUND' in _codes(validate_rule_definition(
                    rule, data_source=conn, tenant_id=1))
            assert validate_rule_definition(
                _base_rule(target_doc_type='TXN_T2'),
                data_source=conn, tenant_id=2) == []
            bad_tenant = _base_rule(source_line_type='STD_SHIP')
            assert 'DOC_CONVERSION_TYPE_NOT_FOUND' in _codes(
                validate_rule_definition(bad_tenant, data_source=conn, tenant_id=2))
            inactive = _base_rule(source_line_type='OLD_SHIP')
            assert 'DOC_CONVERSION_TYPE_NOT_FOUND' in _codes(
                validate_rule_definition(inactive, data_source=conn, tenant_id=1))
        finally:
            conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# C. 租户覆盖解析 / 发布拒绝 / 状态隔离
# ─────────────────────────────────────────────────────────────────────────────

class TestTenantOverrideAndPublish:
    def _store_db(self, tmp_path):
        from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table
        conn = new_compat_conn("doc_conv_store.db", tmp_path=tmp_path)
        ensure_doc_flow_rule_table(conn)
        return conn

    def test_publish_tenant_override_resolution(self, tmp_path):
        from meta.core.doc_flow_rule_store import set_rule_status, upsert_rules
        conn = self._store_db(tmp_path)
        try:
            platform = _base_rule()
            upsert_rules(conn, [platform])
            conn.commit()
            assert resolve_rule(conn, platform['rule_id'], tenant_id=1)['condition'] == 'qty > 0'

            # 租户 1 覆盖：条件改为 qty > 10
            override = _base_rule(condition='qty > 10', condition_note='')
            override.pop('condition_note', None)
            publish_rule(conn, override, tenant_id=1)
            conn.commit()

            r1 = resolve_rule(conn, platform['rule_id'], tenant_id=1)
            r2 = resolve_rule(conn, platform['rule_id'], tenant_id=2)
            assert r1['tenant_id'] == 1 and r1['condition'] == 'qty > 10'
            assert r2['tenant_id'] == 0 and r2['condition'] == 'qty > 0'

            effective1 = list_effective_rules(conn, tenant_id=1)
            assert len(effective1) == 1
            assert effective1[0]['condition'] == 'qty > 10'

            # 运行态隔离：租户覆盖 deprecated 不影响平台默认/其他租户
            assert set_rule_status(conn, platform['rule_id'], 'deprecated', tenant_id=1)
            conn.commit()
            assert resolve_rule(conn, platform['rule_id'], tenant_id=1)['status'] == 'deprecated'
            assert resolve_rule(conn, platform['rule_id'], tenant_id=2)['status'] == 'active'
            assert list_effective_rules(conn, status='active', tenant_id=2)
            assert list_effective_rules(conn, status='active', tenant_id=1) == []
        finally:
            conn.close()

    def test_publish_rejects_invalid_rule_and_writes_nothing(self, tmp_path):
        conn = self._store_db(tmp_path)
        try:
            with pytest.raises(DocConversionConfigError) as exc:
                publish_rule(conn, _base_rule(direction='sideways'), tenant_id=1)
            assert exc.value.code == 'DOC_CONVERSION_DIRECTION_INVALID'
            with pytest.raises(DocConversionConfigError):
                publish_rule(conn, _base_rule(check_hook='unknown.hook'), tenant_id=1)
            rows = conn.execute("SELECT COUNT(*) FROM doc_flow_rule").fetchone()[0]
            assert rows == 0
        finally:
            conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# D. 迁移 v621
# ─────────────────────────────────────────────────────────────────────────────

_OLD_RULE_DDL = """
CREATE TABLE doc_flow_rule (
    rule_id          TEXT PRIMARY KEY,
    source_bo        TEXT NOT NULL,
    target_bo        TEXT NOT NULL,
    source_qty_field TEXT NOT NULL DEFAULT 'quantity',
    target_qty_field TEXT NOT NULL DEFAULT '',
    pool             TEXT NOT NULL DEFAULT 'default',
    status           TEXT NOT NULL DEFAULT 'active',
    check_hook       TEXT,
    map_hook         TEXT,
    create_hook      TEXT,
    field_map        TEXT NOT NULL DEFAULT '{}',
    copied_fields    TEXT NOT NULL DEFAULT '[]',
    condition        TEXT NOT NULL DEFAULT '',
    transform        TEXT NOT NULL DEFAULT '{}',
    lookup_ref       TEXT NOT NULL DEFAULT '{}',
    split_key        TEXT NOT NULL DEFAULT '[]',
    target_line_bo   TEXT NOT NULL DEFAULT '',
    head_fk_field    TEXT NOT NULL DEFAULT '',
    display_fields   TEXT NOT NULL DEFAULT '[]',
    created_at       TEXT,
    updated_at       TEXT
)
"""


def _load_migration():
    spec = importlib.util.spec_from_file_location("v621_doc_flow_rule", str(_MIGRATION))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestMigrationV621:
    def test_migrate_rebuild_and_idempotent(self, tmp_path):
        conn = new_compat_conn("v621.db", tmp_path=tmp_path)
        try:
            conn.executescript(_OLD_RULE_DDL)
            conn.execute(
                "INSERT INTO doc_flow_rule (rule_id, source_bo, target_bo, pool) "
                "VALUES ('shipment_line_to_issue_txn', 'shipment_line', "
                "'inventory_transaction', 'inventory_issue')")
            conn.commit()

            module = _load_migration()
            assert module.migrate_conn(conn) is True
            conn.commit()
            assert module.migrate_conn(conn) is True
            conn.commit()
            assert module.verify_conn(conn) is True

            row = conn.execute(
                "SELECT tenant_id, rule_id, direction, merge_strategy, source_doc_type "
                "FROM doc_flow_rule").fetchone()
            assert tuple(row) == (0, 'shipment_line_to_issue_txn', 'push', 'sum', '')
            # 租户覆盖可同 rule_id 共存
            conn.execute(
                "INSERT INTO doc_flow_rule (tenant_id, rule_id, source_bo, target_bo, "
                "direction, merge_strategy) VALUES (1, 'shipment_line_to_issue_txn', "
                "'shipment_line', 'inventory_transaction', 'pull', 'first')")
            conn.commit()
            try:
                conn.execute(
                    "INSERT INTO doc_flow_rule (tenant_id, rule_id, source_bo, target_bo, "
                    "direction, merge_strategy) VALUES (1, 'shipment_line_to_issue_txn', "
                    "'shipment_line', 'inventory_transaction', 'push', 'sum')")
                conn.commit()
            except Exception:
                conn.rollback()
            else:
                raise AssertionError('复合唯一键未生效')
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
