# -*- coding: utf-8 -*-
"""[S9-1] DocFlow 通用累计指标 + 只读预检验收。

覆盖:
- 声明式指标配置校验（平台基线 7 指标 / 非法配置 fail-closed）
- 通用执行器：consumed/red/reversed/counter/reversible 口径、legacy 兼容、breakdowns/envelope
- 租户/池隔离、批量查询常数 SQL（非 N+1）、只读零写入
- returned/returnable 缺结构化原单引用 fail-closed（basis_unresolved）
- 严格模式（写路径预留）：OVER_BASIS / BASIS_UNRESOLVED
- 逆向预检 A/B/C（零写入、下游阻断、锚唯一性）与退货可退量预检
"""
from __future__ import annotations

import pytest

from meta.core.datasource import (
    _clear_data_source_cache_for_testing, get_data_source,
)
from meta.core.doc_flow_metrics import (
    DocFlowMetricsError, list_metric_specs, load_metric_config, query_metrics,
    validate_metric_config,
)
from meta.core.doc_flow_preview import (
    returnable_preview, reversal_preview,
)
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables
from meta.services.doc_flow_service import DocFlowService, DocFlowServiceError

pytestmark = pytest.mark.unit

_TARGET_BO = "df_metrics_target"
_SOURCE_BO = "df_metrics_source"


@pytest.fixture
def ds(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_DB_DIR", str(tmp_path / "db"))
    _clear_data_source_cache_for_testing()
    data_source = get_data_source(
        "sqlite", database=str(tmp_path / "doc_flow_metrics.db"))
    ensure_doc_flow_edge_tables(data_source)
    yield data_source
    data_source.disconnect()
    _clear_data_source_cache_for_testing()


def _insert_edge(ds, *, edge_id, source_id="1", source_item="",
                 pool="default", target_id="T1", target_item="",
                 quantity=10.0, quantity_sign="normal", edge_kind="normal",
                 status="active", tenant_id=1, rule_id="metric_rule",
                 derive_key="", reverses_edge_id="", source_bo=_SOURCE_BO,
                 target_bo=_TARGET_BO):
    ds.insert("doc_flow_edges", {
        "id": edge_id,
        "source_bo": source_bo,
        "source_id": str(source_id),
        "source_item": source_item,
        "target_bo": target_bo,
        "target_id": str(target_id),
        "target_item": target_item,
        "quantity": quantity,
        "amount": 0.0,
        "currency": "CNY",
        "unit": "PCS",
        "quantity_sign": quantity_sign,
        "rule_id": rule_id,
        "derived_at": "2026-12-22T10:00:00+08:00",
        "derived_by": "test",
        "status": status,
        "pool": pool,
        "tenant_id": tenant_id,
        "source_instance_id": "",
        "target_instance_id": "",
        "derive_key": derive_key,
        "edge_kind": edge_kind,
        "reverses_edge_id": reverses_edge_id,
    })


def _row_count(ds, table="doc_flow_edges"):
    rows = ds.execute(
        "SELECT COUNT(*) FROM {0}".format(table)).fetchall()
    return int(rows[0][0])


def _query(ds, metric, subject, **extra):
    payload = {"tenant_id": 1, "metric": metric, "subject": subject}
    payload.update(extra)
    return query_metrics(ds, payload)


# ---------------------------------------------------------------------------
# 配置元数据校验
# ---------------------------------------------------------------------------

def test_platform_metric_config_valid_and_declares_seven_metrics():
    config = load_metric_config()
    codes = [m["metric_code"] for m in config["metrics"]]
    assert codes == [
        "consumed", "red", "reversed", "counter",
        "returned", "reversible", "returnable",
    ]
    assert validate_metric_config(config) == []
    specs = list_metric_specs()
    assert {spec["metric_code"] for spec in specs} == set(codes)
    assert config["flow_direction_by_edge_kind"]["normal"] == "forward"
    assert config["flow_direction_by_edge_kind"]["red_ink"] == "reverse"


@pytest.mark.parametrize("mutate, expected_code", [
    (lambda c: c["metrics"].append(dict(c["metrics"][0])), "CODE_DUPLICATE"),
    (lambda c: c["metrics"][0].update({"measure": "unknown_measure"}),
     "MEASURE_UNKNOWN"),
    (lambda c: c["metrics"][0]["filters"].append(
        {"column": "not_a_column", "value": "x"}), "FILTER_COLUMN_UNKNOWN"),
    (lambda c: c["metrics"][5].update({"formula": "basis - missing_metric"}),
     "FORMULA_SYMBOL_UNKNOWN"),
    (lambda c: c.update({"version": 2}), "VERSION_INVALID"),
    (lambda c: c["metrics"][4].update({"display_name": ""}), "LABEL_MISSING"),
])
def test_invalid_metric_config_fails_closed(mutate, expected_code):
    import copy
    config = copy.deepcopy(load_metric_config())
    mutate(config)
    issues = validate_metric_config(config)
    assert any(issue["code"] == expected_code for issue in issues)
    with pytest.raises(DocFlowMetricsError) as exc_info:
        load_metric_config(config=config)
    assert exc_info.value.code == "DOC_FLOW_METRIC_INVALID"
    assert expected_code in str(exc_info.value.details)


# ---------------------------------------------------------------------------
# 指标口径 / envelope / legacy 兼容
# ---------------------------------------------------------------------------

def test_metric_envelopes_and_legacy_compat(ds):
    # 源行 1：正常 10 + red_ink 4 + reversal 补偿 2（sign=red）
    _insert_edge(ds, edge_id="e1", source_id="1", quantity=10.0)
    _insert_edge(ds, edge_id="e2", source_id="1", quantity=4.0,
                 quantity_sign="red", edge_kind="red_ink", rule_id="metric_rule#red:R1",
                 derive_key="red:e1:R1", target_id="T2")
    _insert_edge(ds, edge_id="e3", source_id="1", quantity=2.0,
                 quantity_sign="red", edge_kind="reversal",
                 derive_key="rev:e1:RV1", reverses_edge_id="e1", target_id="T3")
    # 源行 2：legacy A 档 status=reversed
    _insert_edge(ds, edge_id="e4", source_id="2", quantity=5.0,
                 status="reversed", target_id="T4")
    # 源行 3：counter 边
    _insert_edge(ds, edge_id="e5", source_id="3", quantity=3.0,
                 edge_kind="counter", target_id="T5")

    subject1 = {"bo": _SOURCE_BO, "id": "1", "item": "", "pool": "default"}
    consumed = _query(ds, "consumed", subject1, base_qty=10.0)
    assert consumed["status"] == "resolved"
    assert consumed["used"] == pytest.approx(4.0)
    assert consumed["remaining"] == pytest.approx(6.0)
    kinds = {(b["edge_kind"], b["quantity_sign"]): b
             for b in consumed["breakdowns"]}
    assert kinds[("normal", "normal")]["qty"] == pytest.approx(10.0)
    assert kinds[("red_ink", "red")]["signed_qty"] == pytest.approx(-4.0)
    assert kinds[("reversal", "red")]["flow_direction"] == "reverse"

    red = _query(ds, "red", subject1, base_qty=10.0)
    assert red["used"] == pytest.approx(4.0)
    assert red["remaining"] == pytest.approx(6.0)

    reversed_1 = _query(ds, "reversed", subject1, base_qty=10.0)
    assert reversed_1["used"] == pytest.approx(2.0)
    assert reversed_1["remaining"] == pytest.approx(8.0)

    subject2 = {"bo": _SOURCE_BO, "id": "2", "item": "", "pool": "default"}
    reversed_2 = _query(ds, "reversed", subject2, base_qty=5.0)
    assert reversed_2["used"] == pytest.approx(5.0)
    assert reversed_2["remaining"] == pytest.approx(0.0)
    assert reversed_2["excluded"]["legacy_reversed_qty"] == pytest.approx(5.0)

    subject3 = {"bo": _SOURCE_BO, "id": "3", "item": "", "pool": "default"}
    counter = _query(ds, "counter", subject3, base_qty=3.0)
    assert counter["used"] == pytest.approx(3.0)

    reversible_fallback = _query(ds, "reversible", subject1)
    assert reversible_fallback["used"] == pytest.approx(4.0)
    assert reversible_fallback["remaining"] == pytest.approx(6.0)
    assert reversible_fallback["base_qty"] is None
    assert "base_qty_missing" in reversible_fallback["warnings"]

    reversible_with_base = _query(ds, "reversible", subject1, base_qty=12.0)
    assert reversible_with_base["used"] == pytest.approx(4.0)
    assert reversible_with_base["remaining"] == pytest.approx(8.0)
    assert reversible_with_base["warnings"] == []


def test_metric_pool_and_tenant_isolation(ds):
    _insert_edge(ds, edge_id="p1", source_id="1", pool="default",
                 quantity=10.0, tenant_id=1, target_id="T1")
    _insert_edge(ds, edge_id="p2", source_id="1", pool="billing",
                 quantity=7.0, tenant_id=1, target_id="T2")
    _insert_edge(ds, edge_id="p3", source_id="1", pool="default",
                 quantity=100.0, tenant_id=2, target_id="T3")
    subject = {"bo": _SOURCE_BO, "id": "1", "item": "", "pool": "default"}
    result = _query(ds, "consumed", subject, base_qty=12.0)
    assert result["used"] == pytest.approx(10.0)
    assert result["remaining"] == pytest.approx(2.0)
    assert result["excluded"]["other_pool_qty"] == pytest.approx(7.0)

    tenant2 = query_metrics(ds, {
        "tenant_id": 2, "metric": "consumed",
        "subject": subject, "base_qty": 100.0,
    })
    assert tenant2["used"] == pytest.approx(100.0)
    assert tenant2["remaining"] == pytest.approx(0.0)


class _RecordingDS:
    """记录 execute 调用的代理（验证批量查询常数 SQL 与零写入）。"""

    def __init__(self, inner):
        self.inner = inner
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append(sql)
        return self.inner.execute(sql, params)


def test_metrics_batch_single_sql_and_zero_writes(ds):
    for index in range(1, 4):
        _insert_edge(ds, edge_id="b%d" % index, source_id=str(index),
                     quantity=float(index * 2))
    before = _row_count(ds)
    recorder = _RecordingDS(ds)
    result = query_metrics(recorder, {
        "tenant_id": 1,
        "metric": "consumed",
        "subjects": [
            {"bo": _SOURCE_BO, "id": str(i), "item": "", "pool": "default"}
            for i in range(1, 4)
        ],
        "base_qty": 20.0,
    })
    assert result["count"] == 3
    assert [item["used"] for item in result["items"]] == [
        pytest.approx(2.0), pytest.approx(4.0), pytest.approx(6.0),
    ]
    assert len(recorder.calls) <= 2  # PRAGMA table_info + 1 条聚合 SQL
    for sql in recorder.calls:
        upper = sql.upper()
        assert "INSERT" not in upper
        assert "UPDATE" not in upper
        assert "DELETE" not in upper
    assert _row_count(ds) == before


def test_metrics_returned_returnable_basis_unresolved(ds):
    _insert_edge(ds, edge_id="r1", source_id="1", quantity=10.0)
    subject = {"bo": _SOURCE_BO, "id": "1", "item": "", "pool": "default"}
    returned = _query(ds, "returned", subject, base_qty=10.0)
    assert returned["status"] == "basis_unresolved"
    assert returned["used"] is None
    assert returned["remaining"] is None
    assert "basis_unresolved" in returned["warnings"]
    assert "biz_ref_type" in returned["reason"]

    returnable = _query(ds, "returnable", subject, base_qty=10.0)
    assert returnable["status"] == "basis_unresolved"
    assert returnable["used"] is None
    assert "basis_unresolved" in returnable["warnings"]

    with pytest.raises(DocFlowMetricsError) as exc_info:
        _query(ds, "returnable", subject, base_qty=10.0, strict=True)
    assert exc_info.value.code == "DOC_FLOW_METRIC_BASIS_UNRESOLVED"


def test_metrics_strict_over_basis_and_request_errors(ds):
    _insert_edge(ds, edge_id="s1", source_id="1", quantity=10.0)
    subject = {"bo": _SOURCE_BO, "id": "1", "item": "", "pool": "default"}
    with pytest.raises(DocFlowMetricsError) as over:
        _query(ds, "consumed", subject, base_qty=4.0, strict=True)
    assert over.value.code == "DOC_FLOW_METRIC_OVER_BASIS"
    assert over.value.details["used"] == pytest.approx(10.0)

    with pytest.raises(DocFlowMetricsError) as unknown:
        _query(ds, "not_a_metric", subject)
    assert unknown.value.code == "DOC_FLOW_METRIC_UNKNOWN"

    with pytest.raises(DocFlowMetricsError) as missing_tenant:
        query_metrics(ds, {"metric": "consumed", "subject": subject})
    assert missing_tenant.value.code == "DOC_FLOW_METRIC_INVALID"

    bad_filter = {"tenant_id": 1, "metric": "consumed",
                  "subject": subject, "filters": {"bad": "x"}}
    with pytest.raises(DocFlowMetricsError) as invalid_filter:
        query_metrics(ds, bad_filter)
    assert invalid_filter.value.code == "DOC_FLOW_METRIC_INVALID"

    # flow_direction 派生过滤（reverse 仅含逆向 edge_kind）
    _insert_edge(ds, edge_id="s2", source_id="1", quantity=3.0,
                 quantity_sign="red", edge_kind="red_ink", target_id="T2")
    reverse_only = _query(ds, "counter", subject,
                          filters={"flow_direction": "reverse"})
    assert reverse_only["status"] == "resolved"
    assert reverse_only["used"] == pytest.approx(0.0)


def test_service_tenant_authorization_and_cross_tenant_reject(ds):
    _insert_edge(ds, edge_id="t1", source_id="1", quantity=8.0, tenant_id=1)
    service = DocFlowService(ds, None)
    subject = {"bo": _SOURCE_BO, "id": "1", "item": "", "pool": "default"}
    result = service.query_metrics(
        {"metric": "consumed", "subject": subject, "base_qty": 8.0})
    assert result["used"] == pytest.approx(8.0)
    with pytest.raises(DocFlowServiceError) as exc_info:
        service.query_metrics({
            "tenant_id": 2, "metric": "consumed", "subject": subject})
    assert exc_info.value.code == "DOC_FLOW_FORBIDDEN"


# ---------------------------------------------------------------------------
# 只读预检
# ---------------------------------------------------------------------------

def test_reversal_preview_tiers_zero_write_and_downstream_block(ds):
    _insert_edge(ds, edge_id="pe1", source_id="1", quantity=10.0,
                 target_id="PT1")
    _insert_edge(ds, edge_id="pe2", source_id="1", quantity=4.0,
                 quantity_sign="red", edge_kind="red_ink", target_id="PT2")
    before = _row_count(ds)
    subject = {"bo": _SOURCE_BO, "id": "1", "item": "", "pool": "default"}

    for tier, expected_kind, expected_dir, expected_sign in (
        ("A", "reversal", "reverse", "red"),
        ("B", "counter", "reverse", "normal"),
        ("C", "red_ink", "reverse", "red"),
    ):
        preview = reversal_preview(ds, {
            "tier": tier, "original_edge_id": "pe1", "quantity": 3.0,
            "tenant_id": 1,
        })
        assert preview["writes"] == 0
        assert preview["edge_kind"] == expected_kind
        assert preview["flow_direction"] == expected_dir
        assert preview["planned_edge"]["quantity_sign"] == expected_sign
        assert preview["reversible_qty"] == pytest.approx(6.0)
        assert preview["used"] == pytest.approx(4.0)
        assert preview["allowed"] is True
        assert preview["status"] == "allowed"

    auto = reversal_preview(ds, {
        "tier": "C", "subject": subject, "quantity": 1.0, "tenant_id": 1,
    })
    assert auto["original_edge_id"] == "pe1"
    assert auto["writes"] == 0

    # 下游已消耗默认阻断
    _insert_edge(ds, edge_id="pd1", source_id="PT1", source_bo=_TARGET_BO,
                 target_id="DOWN1", quantity=2.0, pool="downstream")
    blocked = reversal_preview(ds, {
        "tier": "C", "original_edge_id": "pe1", "quantity": 1.0,
        "tenant_id": 1,
    })
    assert blocked["allowed"] is False
    assert blocked["blocked"] is True
    assert "downstream_blocked" in blocked["warnings"]
    assert blocked["downstream_blockers"][0]["edge_id"] == "pd1"
    assert _row_count(ds) == before + 1  # 仅新增了夹具下游边

    # 超可冲量
    over = reversal_preview(ds, {
        "tier": "C", "original_edge_id": "pe1", "quantity": 7.0,
        "tenant_id": 1,
    })
    assert over["allowed"] is False
    assert "over_qty" in over["warnings"]


def test_reversal_preview_rejects_ambiguous_anchor(ds):
    _insert_edge(ds, edge_id="ae1", source_id="9", quantity=5.0,
                 target_id="AT1")
    _insert_edge(ds, edge_id="ae2", source_id="9", quantity=6.0,
                 target_id="AT2")
    with pytest.raises(DocFlowMetricsError) as exc_info:
        reversal_preview(ds, {
            "tier": "C", "quantity": 1.0, "tenant_id": 1,
            "subject": {"bo": _SOURCE_BO, "id": "9", "item": "",
                        "pool": "default"},
        })
    assert exc_info.value.code == "DOC_FLOW_REVERSAL_ANCHOR_MISSING"
    assert set(exc_info.value.details["candidate_edges"]) == {"ae1", "ae2"}


def test_consumed_formula_single_source_convergence():
    from meta.core.doc_flow_conversion import _POOL_CONSUMED_SQL
    from meta.core.doc_flow_metrics import (
        SIGNED_ACTIVE_SUM_SQL, pool_consumed_sql,
    )
    from meta.core.doc_flow_schema import _build_consumed_view_meta
    view_sql = _build_consumed_view_meta().view_definition
    assert SIGNED_ACTIVE_SUM_SQL in view_sql
    assert _POOL_CONSUMED_SQL == pool_consumed_sql()


def test_preview_reversal_allows_red_original_and_isolates_tenant(ds):
    _insert_edge(ds, edge_id="red-orig", source_id="11", quantity=5.0,
                 quantity_sign="red", rule_id="r-red-orig", target_id="RT1")
    preview_a = reversal_preview(ds, {
        "tier": "A", "original_edge_id": "red-orig", "quantity": 2.0,
        "tenant_id": 1,
    })
    assert preview_a["writes"] == 0
    assert preview_a["planned_edge"]["quantity_sign"] == "normal"
    assert "edge_not_normal" not in preview_a["warnings"]
    assert preview_a["original_edge"]["edge_kind"] == "normal"
    assert preview_a["original_edge"]["flow_direction"] == "forward"
    assert preview_a["original_edge"]["quantity_sign"] == "red"
    # red_ink/counter 只可挂正向原边；红字原边仅 reversal 可补偿
    preview_c = reversal_preview(ds, {
        "tier": "C", "original_edge_id": "red-orig", "quantity": 1.0,
        "tenant_id": 1,
    })
    assert "edge_not_normal" in preview_c["warnings"]
    assert preview_c["allowed"] is False
    # 跨租户原边按不存在处理（不泄露存在性/内容）
    with pytest.raises(DocFlowMetricsError) as exc:
        reversal_preview(ds, {
            "tier": "A", "original_edge_id": "red-orig", "quantity": 1.0,
            "tenant_id": 2,
        })
    assert exc.value.code == "DOC_FLOW_REVERSAL_ANCHOR_MISSING"


def test_preview_downstream_block_force_allows_plan(ds):
    _insert_edge(ds, edge_id="orig-f", source_id="12", quantity=10.0,
                 target_id="TF1")
    _insert_edge(ds, edge_id="down-f", source_bo=_TARGET_BO,
                 source_id="TF1", target_id="NEXT1", quantity=2.0,
                 pool="downstream")
    blocked = reversal_preview(ds, {
        "tier": "A", "original_edge_id": "orig-f", "quantity": 3.0,
        "tenant_id": 1,
    })
    assert blocked["blocked"] is True
    assert blocked["allowed"] is False
    forced = reversal_preview(ds, {
        "tier": "A", "original_edge_id": "orig-f", "quantity": 3.0,
        "tenant_id": 1, "force": True,
    })
    assert forced["blocked"] is True
    assert forced["allowed"] is True
    assert "downstream_blocked" in forced["warnings"]


def test_returnable_preview_zero_write_basis_unresolved(ds):
    _insert_edge(ds, edge_id="re1", source_id="1", quantity=10.0)
    before = _row_count(ds)
    preview = returnable_preview(ds, {
        "tenant_id": 1, "quantity": 2.0, "base_qty": 10.0,
        "subject": {"bo": _SOURCE_BO, "id": "1", "item": "",
                    "pool": "default"},
    })
    assert preview["writes"] == 0
    assert preview["status"] == "basis_unresolved"
    assert preview["returnable_qty"] is None
    assert preview["allowed"] is False
    assert "basis_unresolved" in preview["warnings"]
    assert _row_count(ds) == before


# ---------------------------------------------------------------------------
# 跨边界 Phase 0：非数量事实边元数据校验 + 数量口径隔离
# ---------------------------------------------------------------------------

def test_non_quantity_kinds_metadata_validation_and_predicate():
    import copy
    from meta.core.doc_flow_metrics import (
        quantity_edge_kind_predicate_sql, quantity_edge_kinds,
        signed_edge_qty, signed_quantity_sql,
    )
    config = load_metric_config()
    assert "collab" in config["non_quantity_edge_kinds"]
    assert validate_metric_config(config) == []
    assert set(quantity_edge_kinds(config["sign_by_edge_kind"])) == set(
        config["sign_by_edge_kind"])

    overlap = copy.deepcopy(config)
    overlap["non_quantity_edge_kinds"] = ["normal"]
    issues = validate_metric_config(overlap)
    assert any(i["code"] == "NON_QUANTITY_KIND_OVERLAP" for i in issues)
    with pytest.raises(DocFlowMetricsError) as exc_info:
        load_metric_config(config=overlap)
    assert exc_info.value.code == "DOC_FLOW_METRIC_INVALID"

    direction_overlap = copy.deepcopy(config)
    direction_overlap["flow_direction_by_edge_kind"]["collab"] = "forward"
    assert any(
        i["code"] == "NON_QUANTITY_KIND_OVERLAP"
        for i in validate_metric_config(direction_overlap))

    bad = copy.deepcopy(config)
    bad["non_quantity_edge_kinds"] = ["", "collab", "collab"]
    assert any(
        i["code"] == "NON_QUANTITY_KINDS_INVALID"
        for i in validate_metric_config(bad))

    predicate = quantity_edge_kind_predicate_sql(config["sign_by_edge_kind"])
    assert "COALESCE(edge_kind,'normal') IN" in predicate
    for kind in ("normal", "red_ink", "counter", "reversal"):
        assert "'%s'" % kind in predicate
    assert "collab" not in predicate
    assert quantity_edge_kind_predicate_sql({}) == "1 = 0"
    assert signed_edge_qty("collab", "normal", 5.0) is None
    assert signed_edge_qty("mystery", "normal", 5.0) is None
    sql = signed_quantity_sql(config["sign_by_edge_kind"])
    assert "CASE WHEN NOT (" in sql


def test_collab_edge_excluded_from_all_quantity_metrics(ds):
    _insert_edge(ds, edge_id="n1", source_id="1", quantity=10.0)
    subject = {"bo": _SOURCE_BO, "id": "1", "item": "", "pool": "default"}
    metrics = ("consumed", "red", "reversed", "counter", "returned",
               "reversible", "returnable")
    before = {m: _query(ds, m, subject, base_qty=10.0) for m in metrics}
    assert before["consumed"]["used"] == pytest.approx(10.0)

    # 同池同源行插入 collab 边：不得污染任何数量口径
    _insert_edge(ds, edge_id="c1", source_id="1", quantity=99.0,
                 edge_kind="collab", rule_id="collab.link", target_id="T9")
    after = {m: _query(ds, m, subject, base_qty=10.0) for m in metrics}
    assert after == before
    breakdown_kinds = {
        b.get("edge_kind") for b in after["consumed"].get("breakdowns") or []}
    assert "collab" not in breakdown_kinds


def test_reversal_preview_rejects_non_quantity_and_unknown_kind_edges(ds):
    _insert_edge(ds, edge_id="ext1", source_id="1", quantity=5.0,
                 edge_kind="collab", rule_id="collab.link")
    _insert_edge(ds, edge_id="unk1", source_id="2", quantity=6.0,
                 edge_kind="mystery", rule_id="mystery.rule")
    before = _row_count(ds)
    for edge_id in ("ext1", "unk1"):
        with pytest.raises(DocFlowMetricsError) as exc_info:
            reversal_preview(ds, {
                "tier": "C", "original_edge_id": edge_id,
                "quantity": 1.0, "tenant_id": 1,
            })
        assert exc_info.value.code == "DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE"
        assert exc_info.value.status == 409
        assert exc_info.value.details["original_edge_id"] == edge_id
    assert _row_count(ds) == before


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
