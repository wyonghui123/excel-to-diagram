# -*- coding: utf-8 -*-
"""[L25 B1/B3] 指标覆盖索引 EXPLAIN 证据 + 指标声明只读快照/base_hash 验收。"""
from __future__ import annotations

import pytest

from meta.core.datasource import (
    _clear_data_source_cache_for_testing, get_data_source,
)
from meta.core.doc_flow_metrics import (
    DocFlowMetricsError, metrics_declaration_snapshot,
)
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables

pytestmark = pytest.mark.unit


@pytest.fixture
def ds(tmp_path):
    _clear_data_source_cache_for_testing()
    data_source = get_data_source(
        "sqlite", database=str(tmp_path / "explain.db"))
    ensure_doc_flow_edge_tables(data_source)
    yield data_source
    data_source.disconnect()
    _clear_data_source_cache_for_testing()


def _plan_text(ds, sql):
    rows = ds.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
    return " ".join(str(row[-1]) for row in rows)


def test_explain_plans_hit_metric_and_identity_indexes(ds):
    consumed_sql = (
        "SELECT COALESCE(SUM(CASE WHEN status='active' AND "
        "quantity_sign='normal' THEN quantity ELSE 0 END), 0) - "
        "COALESCE(SUM(CASE WHEN status='active' AND quantity_sign='red' "
        "THEN quantity ELSE 0 END), 0) FROM doc_flow_edges "
        "WHERE tenant_id = 1 AND source_bo = 'src' AND source_id = '1' "
        "AND source_item = '' AND pool = 'default' AND status = 'active' "
        "AND quantity_sign IN ('normal','red')"
    )
    plan = _plan_text(ds, consumed_sql)
    assert "idx_doc_flow_edge_metrics" in plan

    returned_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM doc_flow_edges "
        "WHERE tenant_id = 1 AND status = 'active' AND edge_kind = 'normal' "
        "AND biz_ref_type = 'doc_line' AND biz_ref_id = 'origin:O1:L1'"
    )
    plan = _plan_text(ds, returned_sql)
    assert "idx_doc_flow_edges_biz_ref" in plan

    reversible_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM doc_flow_edges "
        "WHERE tenant_id = 1 AND reverses_edge_id = 'orig1' "
        "AND edge_kind IN ('red_ink','counter') AND status = 'active'"
    )
    plan = _plan_text(ds, reversible_sql)
    assert "idx_doc_flow_edges_reverses" in plan


def test_metrics_snapshot_base_hash_and_validation():
    snapshot = metrics_declaration_snapshot()
    assert snapshot["validated"] is True
    assert snapshot["tenant_override_allowed"] is False
    assert len(snapshot["base_hash"]) == 64
    assert set(snapshot["metric_codes"]) == {
        "consumed", "red", "reversed", "counter",
        "returned", "reversible", "returnable",
    }
    assert snapshot["source"] == "meta/config/doc_flow_metrics.yaml"

    # 非法配置 fail-closed（V-RR-10）
    with pytest.raises(DocFlowMetricsError) as exc:
        metrics_declaration_snapshot(config={"version": 1, "metrics": "bad"})
    assert exc.value.code == "DOC_FLOW_METRIC_INVALID"

# --- P2 PG 兼容（批 73）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
