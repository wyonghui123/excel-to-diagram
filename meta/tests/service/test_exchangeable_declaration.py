# -*- coding: utf-8 -*-
"""``exchangeable`` 声明校验（S2）回归测试。

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md §13 S2
"""

import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]


def _load_tool():
    path = ROOT / "tools" / "validate_exchangeable.py"
    spec = importlib.util.spec_from_file_location("validate_exchangeable_tool", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool():
    """工具模块只加载一次（load_schemas 解析 ~460 个 YAML）。"""
    return _load_tool()


@pytest.fixture(scope="module")
def schemas(tool):
    return tool.load_schemas()


def test_declared_objects_are_all_valid(tool, schemas):
    children = tool._children_index(schemas)
    import yaml

    registry = set(
        (yaml.safe_load(tool.REGISTRY.read_text(encoding="utf-8")) or {}).keys()
    )
    declared = [d for d in schemas if d.get("exchangeable") is True]
    assert declared, "至少应有 8 个边界对象声明 exchangeable"
    for doc in declared:
        assert tool.evaluate(doc, children, registry) == [], doc.get("file")


def test_purchase_order_is_declared(schemas):
    doc = next(d for d in schemas if d.get("id") == "purchase_order")
    assert doc.get("exchangeable") is True


def test_delivery_is_declared(tool, schemas):
    """收货面以 delivery 承载（receipt 视图与写锚共享该表）。"""
    doc = next(d for d in schemas if d.get("id") == "delivery")
    assert doc.get("exchangeable") is True
    assert "delivery" in tool.BOUNDARY_CANDIDATES
    assert "receipt" not in tool.BOUNDARY_CANDIDATES
    assert "purchase_receipt_delivery" not in tool.BOUNDARY_CANDIDATES


def test_view_anchor_cannot_be_exchangeable(tool):
    """写锚没有自有物理表，声明 exchangeable 必须被拒绝。"""
    doc = {
        "id": "probe_anchor",
        "table_name": "probe_table",
        "is_view": True,
        "fields": [{"id": "status"}, {"id": "doc_no"}],
    }
    problems = tool.evaluate(doc, {"probe_anchor": ["line"]}, {"probe_table"})
    assert any("视图" in p for p in problems)


def test_main_returns_zero(tool):
    assert tool.main([]) == 0
