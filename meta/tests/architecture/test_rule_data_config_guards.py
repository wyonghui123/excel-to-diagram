# -*- coding: utf-8 -*-
"""规则化配置主数据清单守卫（D1 + B21 同口径）

覆盖：
  1. 清单 JSON 与登记/ schema 源一致（漂移即失败）；
  2. 全部已登记配置资产租户隔离且审计开启；
  3. 命中配置域前缀的新 schema 表未登记时校验失败（漂移守卫负向用例）；
  4. 显式豁免的事实/结果表（calc_details / calc_results）不误报；
  5. L3 个人偏好必须登记属主字段；schema 审计关闭 / 字段缺失时校验失败。
"""

import copy

import pytest

from meta.tools import rule_data_config_matrix as matrix_tool

pytestmark = pytest.mark.unit

_BASE_DOCS = None


def _load_docs():
    """全量 tracked schema 只解析一次，后续用例基于缓存做深拷贝。"""
    global _BASE_DOCS
    if _BASE_DOCS is None:
        _BASE_DOCS = list(matrix_tool._base_docs())
    return copy.deepcopy(_BASE_DOCS)


def _docs_with_table(table_name, schema_name="pricing_probe.yaml"):
    """现有 schema docs + 一张合成的配置域前缀表。"""
    docs = _load_docs()
    docs.append((schema_name, {
        "id": "probe_object",
        "table_name": table_name,
        "audit": {"enabled": True},
        "fields": [{"id": "id"}, {"id": "code"}],
    }))
    return docs


def test_matrix_artifact_is_current():
    matrix = matrix_tool.build_matrix()
    assert matrix_tool.validate_registry() == []
    assert matrix_tool.render_matrix_json(matrix) == \
        matrix_tool.OUT_JSON.read_text(encoding="utf-8")


def test_registered_assets_tenant_scoped_and_audited():
    assert matrix_tool.CONFIG_ASSETS, "配置资产登记表不能为空"
    matrix = matrix_tool.build_matrix()
    for asset in matrix["assets"]:
        assert asset["tenant_scoped"] is True, asset["table"]
        assert asset["audit_enabled"] is True, asset["table"]


def test_unregistered_config_table_is_rejected():
    docs = _docs_with_table("pricing_new_experimental")
    issues = matrix_tool.validate_registry(docs)
    assert any("pricing_new_experimental" in i and "未登记" in i for i in issues), issues


def test_excluded_fact_tables_do_not_trigger_drift_issue():
    docs = _docs_with_table("calc_results", "calc_result.yaml")
    issues = matrix_tool.validate_registry(docs)
    assert not any("calc_results" in i for i in issues), issues


def test_validation_fails_when_audit_disabled():
    docs = _load_docs()
    mutated = False
    for _fname, raw in docs:
        if isinstance(raw, dict) and raw.get("table_name") == "pricing_determinations":
            raw["audit"] = {"enabled": False}
            mutated = True
    assert mutated
    issues = matrix_tool.validate_registry(docs)
    assert any("pricing_determinations" in i and "audit" in i for i in issues), issues


def test_validation_fails_when_registered_field_missing():
    docs = _load_docs()
    mutated = False
    for _fname, raw in docs:
        if isinstance(raw, dict) and raw.get("table_name") == "pricing_determinations":
            raw["fields"] = [f for f in raw.get("fields") or []
                             if not (isinstance(f, dict) and f.get("id") == "seq")]
            mutated = True
    assert mutated
    issues = matrix_tool.validate_registry(docs)
    assert any("pricing_determinations" in i and "seq" in i for i in issues), issues


def test_l3_preference_assets_declare_owner():
    l3 = [a for a in matrix_tool.CONFIG_ASSETS if a["layer"] == "L3"]
    assert l3, "至少应登记一项 L3 个人偏好"
    for asset in l3:
        assert asset["owner_field"], asset["table"]
        assert asset["upgrade_policy"] == matrix_tool.TENANT_OWNED_RUNTIME
