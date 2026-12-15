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