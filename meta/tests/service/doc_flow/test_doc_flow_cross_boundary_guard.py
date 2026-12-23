# -*- coding: utf-8 -*-
"""[跨边界 Phase 0] 元数据声明 / 口径同源 / 禁止硬编码守卫。"""
from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[4]


def _read(rel_path: str) -> str:
    return (_ROOT / rel_path).read_text(encoding="utf-8")


def test_non_quantity_kinds_declared_disjoint_from_quantity_and_direction():
    from meta.core.doc_flow_metrics import load_metric_config
    config = load_metric_config()
    non_quantity = list(config.get("non_quantity_edge_kinds") or [])
    sign_keys = set(config["sign_by_edge_kind"])
    direction_keys = set(config["flow_direction_by_edge_kind"])
    assert non_quantity, "non_quantity_edge_kinds 必须显式声明"
    assert len(set(non_quantity)) == len(non_quantity)
    assert set(non_quantity).isdisjoint(sign_keys)
    assert set(non_quantity).isdisjoint(direction_keys)
    assert "collab" in non_quantity


def test_projection_legend_and_capabilities_share_single_source():
    from meta.core.doc_flow_metrics import load_metric_config
    from meta.core.doc_flow_projection import config_context, trace_legend
    config = load_metric_config()
    ctx = config_context()
    legend = trace_legend(ctx)
    assert list(legend["quantity_edge_kinds"]) == list(
        ctx["quantity_edge_kinds"])
    assert list(legend["non_quantity_edge_kinds"]) == list(
        ctx["non_quantity_edge_kinds"])
    assert list(legend["quantity_edge_kinds"]) == sorted(
        config["sign_by_edge_kind"].keys())
    assert legend["external_flow_direction"] == ctx["external_flow_direction"]
    assert legend["unknown_flow_direction"] == ctx["unknown_flow_direction"]
    # edge_kinds 只承载有明确流向的 kind，不含非数量事实边
    assert set(legend["non_quantity_edge_kinds"]).isdisjoint(
        legend["edge_kinds"])


def test_no_hardcoded_collab_branch_in_projection_service_preview_frontend():
    """非数量事实边只能经元数据/投影驱动；核心链路不得出现 collab 字面量分支。"""
    targets = (
        "meta/core/doc_flow_projection.py",
        "meta/core/doc_flow_metrics.py",
        "meta/core/doc_flow_preview.py",
        "meta/services/doc_flow_service.py",
        "src/components/business/DocFlow/DocFlowTracePanel.vue",
    )
    for rel_path in targets:
        text = _read(rel_path)
        assert "collab" not in text, "%s 出现硬编码 collab 分支" % rel_path


def test_no_rule_id_prefix_string_split_in_cross_boundary_paths():
    """结构化身份：禁止用字符串 split 解析 rule_id 前缀推断 kind/身份。"""
    targets = (
        "meta/core/doc_flow_projection.py",
        "meta/core/doc_flow_metrics.py",
        "meta/core/doc_flow_preview.py",
        "meta/services/doc_flow_service.py",
    )
    forbidden = ("rule_id.split(", "rule_id .split(", "rule_id.rsplit(")
    for rel_path in targets:
        text = _read(rel_path)
        for token in forbidden:
            assert token not in text, "%s 出现 rule_id 字符串解析: %s" % (
                rel_path, token)


def test_signed_quantity_and_predicate_fail_closed_on_undeclared_kind():
    from meta.core.doc_flow_metrics import (
        load_metric_config, quantity_edge_kind_predicate_sql, signed_edge_qty,
        signed_quantity_sql,
    )
    config = load_metric_config()
    sign_rules = config["sign_by_edge_kind"]
    sql = signed_quantity_sql(sign_rules)
    predicate = quantity_edge_kind_predicate_sql(sign_rules)
    assert "CASE WHEN NOT (%s) THEN 0" % predicate in sql
    assert quantity_edge_kind_predicate_sql({}) == "1 = 0"
    assert signed_edge_qty("collab", "normal", 1.0) is None
    assert signed_edge_qty("mystery", "normal", 1.0) is None


# --- P2 PG 兼容（批 74）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
