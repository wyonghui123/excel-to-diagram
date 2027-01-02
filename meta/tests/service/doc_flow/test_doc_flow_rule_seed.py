# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema，SQLite 分支保留临时文件库
# ALLOW_RAW_SQL: 规则种子用例直接建表并读写测试数据
"""L25 S1：DocFlow 声明规则目录 loader / seed CLI / 租户覆盖保护测试。"""
from __future__ import annotations

import sqlite3

import pytest
import yaml

from meta.core.doc_conversion_contract import (
    DocConversionConfigError,
    load_declared_rule_catalog,
    normalize_rule_declaration,
    rule_content_hash,
)
from meta.core.doc_flow_rule_store import (
    ensure_doc_flow_rule_table,
    get_rule,
    upsert_rules,
)
from meta.tools.doc_flow_rule_seed import main as seed_main
from meta.tools.doc_flow_rule_seed import run_seed

pytestmark = pytest.mark.unit


def _new_conn(tmp_path):
    """每例独立连接：PG 隔离 schema / SQLite 临时文件库。"""
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() == _db.BACKEND_PG:
        from meta.tests.test_db_support import new_compat_conn
        conn = new_compat_conn('doc_flow_seed.db', tmp_path=tmp_path)
    else:
        conn = sqlite3.connect(str(tmp_path / 'doc_flow_seed.db'))
    conn.row_factory = sqlite3.Row
    ensure_doc_flow_rule_table(conn)
    conn.commit()
    return conn


def _seed_result(rule_id, condition="qty > 0", tenant_id=0):
    return {
        "rule_id": rule_id,
        "source_bo": "shipment_line",
        "target_bo": "inventory_transaction",
        "source_qty_field": "qty",
        "target_qty_field": "qty",
        "pool": "inventory_issue",
        "condition": condition,
        "tenant_id": tenant_id,
    }


def test_catalog_loads_complete_platform_baseline():
    rules = load_declared_rule_catalog()
    ids = [rule["rule_id"] for rule in rules]
    assert len(ids) == len(set(ids)) == 24
    assert "shipment_line_to_issue_txn" in ids
    assert "issue_line_to_asset_card" in ids
    assert all(rule["source_bo"] and rule["target_bo"] for rule in rules)
    hashes = {rule["rule_id"]: rule_content_hash(rule) for rule in rules}
    assert len(set(hashes.values())) == len(hashes)


def test_catalog_loader_rejects_duplicate_rule_id(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump({
        "version": 1,
        "rules": [
            {"rule_id": "dup", "source_bo": "shipment_line",
             "target_bo": "inventory_transaction"},
            {"rule_id": "dup", "source_bo": "shipment_line",
             "target_bo": "inventory_transaction"},
        ],
    }), encoding="utf-8")
    with pytest.raises(DocConversionConfigError, match="DOC_FLOW_CATALOG_DUPLICATE_RULE"):
        load_declared_rule_catalog(str(bad))


def test_seed_check_apply_idempotent_and_sync_drift(tmp_path):
    conn = _new_conn(tmp_path)

    checked = run_seed(conn=conn)
    assert checked["ok"] is False
    assert checked["summary"]["declared"] == 24
    assert checked["summary"]["missing"] == 24

    applied = run_seed(conn=conn, apply=True)
    assert applied["ok"] is True
    assert applied["summary"]["applied"] == 24
    assert applied["summary"]["missing_after"] == 0
    assert applied["summary"]["drift_after"] == 0

    again = run_seed(conn=conn, apply=True)
    assert again["ok"] is True
    assert again["summary"]["applied"] == 0

    # 漂移：直接改平台基线字段 + 写租户覆盖
    upsert_rules(conn, [_seed_result("shipment_line_to_issue_txn", condition="qty > 1")])
    upsert_rules(conn, [_seed_result("shipment_line_to_issue_txn",
                                     condition="qty > 99", tenant_id=7)])
    conn.commit()

    drift = run_seed(conn=conn)
    assert drift["ok"] is False
    assert drift["summary"]["drift"] == 1
    issue = [i for i in drift["issues"] if i["code"] == "DOC_FLOW_RULE_DRIFT"][0]
    assert issue["rule_id"] == "shipment_line_to_issue_txn"
    assert "condition" in issue["message"]

    # 默认 apply 不覆盖 drift；显式 sync 才收敛，并保留租户覆盖
    apply_only = run_seed(conn=conn, apply=True)
    assert apply_only["ok"] is False
    assert apply_only["summary"]["applied"] == 0
    assert apply_only["summary"]["drift"] == 1

    synced = run_seed(conn=conn, apply=True, sync=True)
    assert synced["ok"] is True
    assert synced["summary"]["synced"] == 1
    assert synced["summary"]["drift_after"] == 0

    platform_rule = get_rule(conn, "shipment_line_to_issue_txn", tenant_id=0)
    tenant_rule = get_rule(conn, "shipment_line_to_issue_txn", tenant_id=7)
    assert platform_rule["condition"] == ""
    assert tenant_rule["condition"] == "qty > 99"


def test_seed_cli_json_exit_codes(tmp_path, capsys):
    conn = _new_conn(tmp_path)
    code = seed_main(["--check", "--json"], conn=conn)
    assert code == 1
    out = yaml.safe_load(capsys.readouterr().out)
    assert out["ok"] is False and out["mode"] == "check"

    code = seed_main(["--apply", "--json"], conn=conn)
    assert code == 0
    code = seed_main(["--apply", "--sync", "--json"], conn=conn)
    assert code == 0


def test_normalize_rule_declaration_defaults():
    normalized = normalize_rule_declaration({
        "rule_id": "r1", "source_bo": "a", "target_bo": "b",
        "field_map": '{"a": "b"}',
    })
    assert normalized["direction"] == "push"
    assert normalized["merge_strategy"] == "sum"
    assert normalized["pool"] == "default"
    assert normalized["field_map"] == {"a": "b"}
    assert normalized["copied_fields"] == []
    assert normalized["source_qty_field"] == "quantity"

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
