# -*- coding: utf-8 -*-
"""S0：doc_flow_rule 字段消费者登记 / DDL 一致性 / 旧迁移死字段基线守卫。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from meta.core import doc_flow_rule_fields as fields
from meta.core import doc_flow_rule_store as store

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA_PATH = _ROOT / "meta" / "schemas" / "doc_flow_rule.yaml"


def _schema_fields():
    schema = yaml.safe_load(_SCHEMA_PATH.read_text(encoding="utf-8"))
    return [str(item["id"]) for item in schema["fields"]]


def test_every_schema_field_has_consumer_or_reserved():
    names = _schema_fields()
    issues = fields.validate_field_registry(names, repo_root=_ROOT)
    assert issues == []
    assert len(names) == len(set(names)) == 35


def test_known_dead_fields_are_explicit_with_target_slice():
    dead = fields.known_dead_inventory()
    # [L25 S7-08] G9/G10 已消除：6 个字段全部转为 consumed
    assert dead == {}
    for name in ("source_doc_type", "target_doc_type", "source_line_type",
                 "target_line_type", "merge_key", "merge_strategy"):
        info = fields.classify_field(name)
        assert info["status"] == "consumed", name
        assert "validation" in info["consumers"], name
    # [L25 S5] 三类 code hook 已接入引擎/服务，不再是死字段
    for hook_field in ("check_hook", "map_hook", "create_hook"):
        info = fields.classify_field(hook_field)
        assert info["status"] == "consumed"
        assert "engine" in info["consumers"] and "hooks" in info["consumers"]


def test_schema_store_columns_and_ddl_are_aligned():
    schema_names = set(_schema_fields())
    store_columns = list(store.RULE_COLUMNS)
    assert len(store_columns) == len(set(store_columns))
    assert set(store_columns) == schema_names

    ddl_columns = set(re.findall(
        r"^\s*([a-z_]+)\s+(?:INTEGER|TEXT)", store.RULE_TABLE_DDL, re.MULTILINE))
    assert ddl_columns == schema_names

    added = {name for name, _ddl in store._ADDED_COLUMNS}
    assert added <= set(store.RULE_COLUMNS)
    assert all(col in ddl_columns for col in added)

    upsert_fields = set(store._UPSERT_DECL_FIELDS)
    assert upsert_fields == schema_names - {
        "tenant_id", "rule_id", "status", "created_at", "updated_at"}
    assert "uq_doc_flow_rule_tenant_rule" in store.RULE_TENANT_UNIQUE_INDEX_DDL


def test_existing_rule_migrations_do_not_seed_known_dead_fields():
    """S0 基线盘点：存量 doc_flow 迁移未写入非默认死字段/旧 hook。"""
    dead = set(fields.KNOWN_DEAD_FIELDS)
    if not dead:
        return
    pattern = re.compile(
        r"['\"](%s)['\"]\s*:" % "|".join(sorted(dead)))
    hits = []
    for path in sorted((_ROOT / "meta" / "migrations").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "doc_flow_rule" not in text:
            continue
        if pattern.search(text):
            hits.append(str(path.relative_to(_ROOT)))
    assert hits == [], "存量迁移出现死字段赋值，需纳入 S5/S7 迁移清单: %s" % hits

# --- P2 PG 兼容（批 71）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
