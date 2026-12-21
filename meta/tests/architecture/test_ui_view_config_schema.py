# -*- coding: utf-8 -*-
"""ui_view_config 结构与字段引用守卫（FR-015 / T7）。

真实语料（meta/schemas/*.yaml）零违规；并验证负向用例确实被拦截：
未知字段引用、非法 widget。校验实现见 meta/tools/validate_ui_view_config.py。
"""

import pytest

from meta.tools.validate_ui_view_config import validate_docs

pytestmark = pytest.mark.unit


def _raw(**overrides):
    raw = {"id": "demo_bo", "fields": [{"id": "code"}, {"id": "amount"}]}
    raw.update(overrides)
    return raw


def test_real_corpus_clean():
    """全部 schema 的 ui_view_config 结构、widget、字段引用均合法。"""
    result = validate_docs()
    assert result["scanned"] > 300
    assert result["schema"] == []
    assert result["widget"] == []
    assert result["field"] == []


def test_unknown_field_reference_blocked():
    raw = _raw(ui_view_config={
        "detail": {"tabs": [{"fields": ["code", "missing_field"]}]},
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert len(result["field"]) == 1
    label, where, message = result["field"][0]
    assert (label, where) == ("demo.yaml", "detail.tabs.fields")
    assert "missing_field" in message


def test_detail_data_source_skips_field_refs():
    """detail.data_source 声明的详情（专用端点/联查派生）不校验本对象字段引用。"""
    raw = _raw(ui_view_config={
        "detail": {
            "data_source": {"url": "/api/v1/demo/{id}"},
            "facets": [{"key": "demo_header", "fields": ["code", "derived_total"]}],
        },
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert result["field"] == []


def test_invalid_widget_blocked():
    raw = _raw(fields=[{"id": "code", "ui": {"widget": "bogus_widget"}}])
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert len(result["widget"]) == 1
    label, where, message = result["widget"][0]
    assert (label, where) == ("demo.yaml", "fields.code.ui.widget")
    assert "bogus_widget" in message


def test_aspect_injected_field_allowed():
    """切面注入字段（document_type_aspect → document_type_id）不算未知字段。"""
    raw = _raw(
        aspects=["document_type_aspect"],
        ui_view_config={"list": {"columns": [{"field": "document_type_id"}]}},
    )
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert result["field"] == []


def test_null_default_sort_allowed():
    """defaultSort: null 表示显式关闭默认排序，不应判为结构违规。"""
    raw = _raw(ui_view_config={"list": {"defaultSort": None}})
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert result["schema"] == []


def test_action_visible_when_must_be_expression_string():
    """[D14-03] 详情动作 visible_when 只允许字符串表达式；对象形态被 evaluateCondition 判恒真。

    列表行动作走 evalCondition，对象形态是合法文法（如 case_action.yaml），不在此收紧。
    """
    object_form = {"field": "status", "in": ["OPEN", "ON_HOLD"]}
    detail_raw = _raw(ui_view_config={
        "detail": {"actions": [{"id": "close", "visible_when": object_form}]},
    })
    result = validate_docs(docs=[("demo.yaml", detail_raw)])
    assert len(result["schema"]) == 1
    list_raw = _raw(ui_view_config={
        "list": {"actions": [{"id": "close", "visible_when": object_form}]},
    })
    assert validate_docs(docs=[("demo.yaml", list_raw)])["schema"] == []
    ok_raw = _raw(ui_view_config={
        "detail": {"actions": [{"id": "close", "visible_when": "status in ['OPEN']"}]},
    })
    assert validate_docs(docs=[("demo.yaml", ok_raw)])["schema"] == []


def test_report_kpi_typo_blocked():
    """report 键名收紧：kpis 拼成 kpi 必须报错，不再静默无指标。"""
    raw = _raw(ui_view_config={
        "report": {"endpoint": "/api/v1/demo/report", "kpi": [{"field": "amount", "label": "金额"}]},
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert len(result["schema"]) == 1
    label, where, message = result["schema"][0]
    assert (label, where) == ("demo.yaml", "report")
    assert "kpi" in message


def test_report_valid_declaration_allowed():
    """完整 report 声明（filters/kpis/chart/table/drilldown）应通过。"""
    raw = _raw(ui_view_config={
        "report": {
            "title": "库存账龄",
            "endpoint": "/api/v1/demo/report",
            "filters": [{"field": "warehouse_id", "type": "value_help", "required": True}],
            "kpis": [{"field": "total_qty", "label": "在手数量", "format": "number"}],
            "chart": {"type": "bar", "data_field": "summary", "value_field": "amount"},
            "table": {"data_field": "rows", "page_size": 20, "row_key": ["id"],
                      "columns": [{"field": "amount", "label": "金额"}]},
            "drilldown": {"endpoint": "/api/v1/demo/detail", "only_when_group_by": "warehouse",
                          "param_map": {"warehouse_id": "warehouse_id"}},
        },
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert result["schema"] == []


def test_stats_typo_blocked():
    """list.stats 只允许 url / items_from / metrics；拼错应报错。"""
    raw = _raw(ui_view_config={
        "list": {"stats": {"url": "/api/v1/demo/stats", "item_from": "by_status"}},
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert len(result["schema"]) == 1
    assert "item_from" in result["schema"][0][2]


def test_stats_metrics_declared():
    """[N1a] stats.metrics 是合法声明：key/label 必填，placement/suffix/title 可选。"""
    raw = _raw(ui_view_config={
        "list": {"stats": {
            "url": "/api/v1/demo/stats",
            "metrics": [
                {"key": "retry_exhausted", "label": "重试耗尽", "title": "终态"},
                {"key": "total", "label": "共", "placement": "hint", "suffix": "条"},
            ],
        }},
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert result["schema"] == []


def test_stats_metrics_typo_blocked():
    """[N1a] metrics 项内拼错键（lable）必须被 schema 拦下。"""
    raw = _raw(ui_view_config={
        "list": {"stats": {"url": "/api/v1/demo/stats",
                           "metrics": [{"key": "total", "lable": "共"}]}},
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    # 缺少必填 label + 未知键 lable，schema 会报多条；只要命中未知键即可
    assert any("lable" in err[2] for err in result["schema"])


def test_column_renderer_enum():
    """[N2] columns[].renderer 必须命中内置白名单，拼错即报错。"""
    ok = _raw(ui_view_config={
        "list": {"columns": [{"key": "progress", "renderer": "progress"}]},
    })
    assert validate_docs(docs=[("demo.yaml", ok)])["schema"] == []

    bad = _raw(ui_view_config={
        "list": {"columns": [{"key": "progress", "renderer": "progressbar"}]},
    })
    result = validate_docs(docs=[("demo.yaml", bad)])
    assert result["schema"]


# ---------------------------------------------------------------- [OM-UI-P0 2026-12-19]
def _all_violations(result):
    return (result.get("schema") or []) + (result.get("contract") or [])


def _new_hub():
    return {
        "object_types": ["demo", "demo_unit"],
        "default_tab": "demo",
        "tabs": {"demo": "演示"},
        "view_context": {
            "enabled": True,
            "default_perspective": "org",
            "default_as_of": "today",
            "allow_history": True,
            "perspectives": [{
                "key": "org",
                "label": "组织视角",
                "tree_views": ["security"],
                "default_tree_view": "security",
                "tabs": ["demo", "demo_unit"],
            }],
        },
        "tree_views": {
            "security": {
                "label": "安全层级",
                "kind": "org_hierarchy",
                "purpose": "security",
                "tree_endpoint": "/api/v1/demo/tree",
                "scope_key": "security",
                "label_field": "name",
                "code_field": "code",
                "badge_fields": ["status"],
            },
        },
        "scope_resolve": {
            "endpoint": "/api/v1/demo/scope-resolve",
            "method": "POST",
            "include_descendants": True,
        },
        "filters": {
            "demo": {"scope_field": "id", "mode": "effective", "scope_resolve": True},
        },
    }


def test_new_hub_contract_valid():
    raw = _raw(ui_view_config={"hub": _new_hub()})
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert _all_violations(result) == []


def test_tree_views_label_required():
    hub = _new_hub()
    hub["tree_views"]["security"].pop("label")
    result = validate_docs(docs=[("demo.yaml", _raw(ui_view_config={"hub": hub}))])
    assert _all_violations(result)


@pytest.mark.parametrize("key,value", [
    ("legacy_fallback", True),
    ("source", "legacy"),
    ("scope_entity", "org"),
    ("view_field", "security_org_id"),
    ("badge_map", {"a": {"label": "甲"}}),
])
def test_tree_view_forbidden_keys_rejected(key, value):
    hub = _new_hub()
    hub["tree_views"]["security"][key] = value
    result = validate_docs(docs=[("demo.yaml", _raw(ui_view_config={"hub": hub}))])
    assert any(key in item[2] for item in _all_violations(result))


def test_hub_filter_view_field_forbidden():
    hub = _new_hub()
    hub["filters"]["demo_unit"] = {"scope_field": "id", "view_field": "security_org_id"}
    result = validate_docs(docs=[("demo.yaml", _raw(ui_view_config={"hub": hub}))])
    assert any("view_field" in item[2] for item in _all_violations(result))


def test_hub_filter_bridge_and_scope_resolve_conflict():
    hub = _new_hub()
    hub["filters"]["demo"] = {
        "scope_resolve": True,
        "field": "id",
        "bridge": {"through": "x", "collect_field": "y"},
    }
    result = validate_docs(docs=[("demo.yaml", _raw(ui_view_config={"hub": hub}))])
    assert any("bridge" in item[2] for item in result["contract"])


def test_view_context_unknown_tree_view_rejected():
    hub = _new_hub()
    hub["view_context"]["perspectives"][0]["tree_views"] = ["missing_view"]
    result = validate_docs(docs=[("demo.yaml", _raw(ui_view_config={"hub": hub}))])
    assert any("missing_view" in item[2] for item in result["contract"])


def test_params_from_context_unknown_key_rejected():
    raw = _raw(ui_view_config={
        "list": {"data_source": {
            "url": "/api/v1/demo",
            "params_map": {"page": "page"},
            "params_from_context": {"as_of": "as_of", "bad": "nope"},
        }},
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert any("nope" in item[2] for item in result["contract"])


def test_remote_table_requires_endpoint():
    raw = _raw(ui_view_config={
        "detail": {"tabs": [{"id": "roles", "label": "角色", "type": "remote_table"}]},
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert any("endpoint" in item[2] for item in result["contract"])


def test_remote_table_valid_declaration():
    raw = _raw(ui_view_config={
        "detail": {"tabs": [{
            "id": "roles", "label": "角色", "type": "remote_table",
            "endpoint": "/api/v1/demo/roles",
            "query": {"demo_id": "{id}"},
            "params_from_context": {"as_of": "as_of"},
            "row_key": "id",
            "columns": [{"field": "role_code", "label": "角色"}],
            "empty_text": "暂无",
        }]},
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert _all_violations(result) == []


def _ui_actions_raw(ui_actions, actions=None, action_runtime=None, seeds=None):
    raw = _raw(
        ui_view_config={"list": {}},
        actions=actions if actions is not None else [
            {"id": "demo_publish", "permission": "demo:publish"},
        ],
        action_runtime=action_runtime if action_runtime is not None else [
            {"action_ref": "demo.publish", "permission": "demo:publish"},
        ],
        seeds=seeds if seeds is not None else {"permissions": ["demo:publish"]},
    )
    raw["ui_actions"] = ui_actions
    return raw


def test_ui_action_input_fields_valid():
    raw = _ui_actions_raw({
        "publish": {
            "label": "发布", "action": "demo.publish", "permission": "demo:publish",
            "confirm_message": "确认发布？",
            "input_fields": [
                {"field": "effective_from", "label": "生效日期",
                 "type": "date", "required": True},
            ],
        },
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert result["contract"] == []


def test_ui_action_unknown_action_rejected():
    raw = _ui_actions_raw({
        "ghost": {"label": "幽灵", "action": "demo.ghost", "permission": "demo:publish"},
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert any("demo.ghost" in item[2] for item in result["contract"])


def test_ui_action_write_requires_permission():
    raw = _ui_actions_raw({}, actions=[
        {"id": "demo_publish", "permission": "demo:publish"}])
    raw["ui_actions"] = {"publish": {"label": "发布", "action": "demo.publish"}}
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert any("permission" in item[2] for item in result["contract"])


def test_ui_action_select_options_requires_source():
    raw = _ui_actions_raw({
        "assign": {
            "label": "分派", "action": "demo.publish", "permission": "demo:publish",
            "input_fields": [{
                "field": "role", "type": "select",
                "options": [{"value": "a", "label": "甲"}],
            }],
        },
    })
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert any("options_source" in item[2] for item in result["contract"])
    raw["ui_actions"]["assign"]["input_fields"][0]["enum_type"] = "demo_role"
    result = validate_docs(docs=[("demo.yaml", raw)])
    assert result["contract"] == []


def test_old_hub_without_new_keys_has_no_new_errors():
    hub = {
        "object_types": ["demo"],
        "default_tab": "demo",
        "tabs": {"demo": "演示"},
        "state_key": "demoState",
        "disable_version_context": True,
        "scope": {
            "type": "hierarchy", "object": "demo", "scope_key": "demo",
            "parent_field": "parent_id", "badge_field": "kind",
            "badge_map": {"a": {"label": "甲", "type": "primary"}},
        },
        "filters": {"demo": {"field": "id"}},
    }
    result = validate_docs(docs=[("demo.yaml", _raw(ui_view_config={"hub": hub}))])
    assert result["contract"] == []
    assert result["schema"] == []