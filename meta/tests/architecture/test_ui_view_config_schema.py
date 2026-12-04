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