# -*- coding: utf-8 -*-
"""[2026-11-12] 聚合根派生 + 头→行追溯服务测试。

覆盖 spec-doc-flow-header-trace-2026-11-12 §3.4（聚合根判定边界）
与 §4.2~§4.3（头→行展开、聚合键、正数减红字、撤销边不计数量）。
测试入口：python d:\filework\test.py --file meta/tests/test_doc_flow_trace.py
"""
import pytest

from meta.core.datasource import (
    _clear_data_source_cache_for_testing,
    get_data_source,
)
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables
from meta.core.models import FieldType, MetaObject
from meta.core.models_annotations import SemanticAnnotation
from meta.services.doc_flow_service import DocFlowService, DocFlowServiceError
from meta.tests import test_db_support as _tds

@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


HEAD_BO = "tft_invoice"
LINE_BO = "tft_invoice_line"
ORPHAN_LINE_BO = "tft_link"
CORE_BO = "tft_core_org"
CUSTOMER_BO = "tft_customer"
ARCH_BO = "tft_arch_node"
CYCLE_A_BO = "tft_cycle_a"
CYCLE_B_BO = "tft_cycle_b"
SYS_EVENT_BO = "tft_sys_event"
SLA_BO = "tft_sla_milestone"

_REGISTERED_BOS = (
    HEAD_BO, LINE_BO, ORPHAN_LINE_BO, CORE_BO, CUSTOMER_BO,
    ARCH_BO, CYCLE_A_BO, CYCLE_B_BO, SYS_EVENT_BO, SLA_BO,
)


def _field(fid, ftype, **kw):
    from meta.core.models import MetaField
    return MetaField(id=fid, name=fid, field_type=ftype, db_column=fid, **kw)


def _demo_metas():
    head = MetaObject(
        id=HEAD_BO, name="追溯单据头", table_name="tft_invoices",
        semantics=SemanticAnnotation(category="business_document"),
        fields=[
            _field("id", FieldType.STRING, required=True, unique=True),
            _field("invoice_no", FieldType.STRING),
        ],
    )
    line = MetaObject(
        id=LINE_BO, name="追溯单据行", table_name="tft_invoice_lines",
        parent_object=HEAD_BO,
        hierarchy={"parent_field": "invoice_id"},
        semantics=SemanticAnnotation(category="business_document_line"),
        fields=[
            _field("id", FieldType.STRING, required=True, unique=True),
            _field("invoice_id", FieldType.STRING),
            _field("quantity", FieldType.FLOAT),
        ],
    )
    orphan_line = MetaObject(
        id=ORPHAN_LINE_BO, name="无父行级对象", table_name="tft_links",
        semantics=SemanticAnnotation(category="business_document_line"),
        fields=[_field("id", FieldType.STRING, required=True, unique=True)],
    )
    core = MetaObject(
        id=CORE_BO, name="主数据父", table_name="tft_core_orgs",
        semantics=SemanticAnnotation(category="core_entity"),
        fields=[_field("id", FieldType.STRING, required=True, unique=True)],
    )
    customer = MetaObject(
        id=CUSTOMER_BO, name="主数据子", table_name="tft_customers",
        parent_object=CORE_BO,
        semantics=SemanticAnnotation(category="core_entity"),
        fields=[_field("id", FieldType.STRING, required=True, unique=True)],
    )
    arch = MetaObject(
        id=ARCH_BO, name="架构节点", table_name="tft_arch_nodes",
        parent_object="tft_service_module",
        semantics=SemanticAnnotation(category="architecture"),
        fields=[_field("id", FieldType.STRING, required=True, unique=True)],
    )
    cycle_a = MetaObject(
        id=CYCLE_A_BO, name="环A", table_name="tft_cycle_a",
        parent_object=CYCLE_B_BO,
        semantics=SemanticAnnotation(category="business_document"),
        fields=[_field("id", FieldType.STRING, required=True, unique=True)],
    )
    cycle_b = MetaObject(
        id=CYCLE_B_BO, name="环B", table_name="tft_cycle_b",
        parent_object=CYCLE_A_BO,
        semantics=SemanticAnnotation(category="business_document"),
        fields=[_field("id", FieldType.STRING, required=True, unique=True)],
    )
    # 系统事件 / 主数据从属即使 parent_object 指向单据头，也不属于聚合
    sys_event = MetaObject(
        id=SYS_EVENT_BO, name="系统事件", table_name="tft_sys_events",
        parent_object=HEAD_BO,
        hierarchy={"parent_field": "invoice_id"},
        semantics=SemanticAnnotation(category="system_entity"),
        fields=[
            _field("id", FieldType.STRING, required=True, unique=True),
            _field("invoice_id", FieldType.STRING),
        ],
    )
    sla = MetaObject(
        id=SLA_BO, name="主数据从属", table_name="tft_sla_milestones",
        parent_object=HEAD_BO,
        hierarchy={"parent_field": "invoice_id"},
        semantics=SemanticAnnotation(category="core_entity"),
        fields=[
            _field("id", FieldType.STRING, required=True, unique=True),
            _field("invoice_id", FieldType.STRING),
        ],
    )
    return [head, line, orphan_line, core, customer, arch, cycle_a, cycle_b,
            sys_event, sla]


@pytest.fixture()
def metas(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_DB_DIR", str(tmp_path / "db"))
    monkeypatch.delenv("APP_DB_ROUTING", raising=False)
    monkeypatch.delenv("ENABLED_APPS", raising=False)
    _clear_data_source_cache_for_testing()
    from meta.core.models import registry
    demo = _demo_metas()
    for obj in demo:
        registry.register(obj)
    yield demo
    for bo_id in _REGISTERED_BOS:
        registry._objects.pop(bo_id, None)
    _clear_data_source_cache_for_testing()


@pytest.fixture()
def service(metas, tmp_path, monkeypatch):
    from meta.core import uid as uid_module
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.core.table_name_validator import invalidate_cache

    # 假表 tft_* 不进生产 uid 注册表；进程内补类型码 TFT（new_uid 会校验 values 集）。
    _real_load_registry = uid_module._load_registry

    class _TestRegistry(dict):
        def get(self, key, default=None):
            return dict.get(self, key) or (
                'TFT' if str(key).startswith('tft_') else default)

    def _registry_with_test_tables():
        reg = _TestRegistry(_real_load_registry())
        reg['tft_invoices'] = 'TFT'
        return reg

    monkeypatch.setattr(uid_module, '_load_registry', _registry_with_test_tables)
    monkeypatch.setenv('INSTANCE_CODE', 'SZ01')

    app_ds = _tds.new_compat_conn()
    platform_ds = _tds.new_compat_conn()
    invalidate_cache()
    sync_schema_from_meta(
        app_ds, [metas[0], metas[1], metas[2], metas[8], metas[9]])
    ensure_doc_flow_edge_tables(app_ds)
    return DocFlowService(app_ds, platform_ds)


# ---------------------------------------------------------------- 聚合根边界

def test_line_resolves_to_head(metas):
    line = metas[1]
    assert line.get_aggregate_root().id == HEAD_BO
    assert line.get_aggregate_parent_field() == "invoice_id"


def test_head_is_its_own_root(metas):
    head = metas[0]
    assert head.get_aggregate_root().id == HEAD_BO
    assert [child.id for child in head.get_aggregate_children()] == [LINE_BO]


def test_orphan_line_has_no_root(metas):
    assert metas[2].get_aggregate_root() is None


def test_core_entity_has_no_root(metas):
    assert metas[4].get_aggregate_root() is None


def test_architecture_node_has_no_root(metas):
    assert metas[5].get_aggregate_root() is None


def test_cycle_returns_none(metas):
    assert metas[6].get_aggregate_root() is None


def test_non_business_children_excluded_from_aggregate(metas):
    """work_order 等头挂载的 system_entity/core_entity 子对象不参与追溯展开。"""
    head = metas[0]
    assert [child.id for child in head.get_aggregate_children()] == [LINE_BO]
    assert metas[8].get_aggregate_root() is None   # system_entity 子对象
    assert metas[9].get_aggregate_root() is None   # core_entity 子对象


def test_parent_field_falls_back_to_parent_id():
    obj = MetaObject(
        id="tft_fallback", name="回落", table_name="tft_fallback",
        parent_object="tft_some_head",
    )
    assert obj.get_aggregate_parent_field() == "tft_some_head_id"


def test_system_and_relationship_categories_excluded(metas):
    """system / relationship 类对象即使误挂单据头，也不进入聚合（防御性）。"""
    from meta.core.models import registry

    guards = []
    try:
        for category in ("system", "relationship"):
            guard = MetaObject(
                id="tft_guard_" + category, name="类别守卫",
                table_name="tft_guards_" + category, parent_object=HEAD_BO,
                semantics=SemanticAnnotation(category=category),
                fields=[_field("id", FieldType.STRING, required=True, unique=True)],
            )
            registry.register(guard)
            guards.append(guard)

        assert [child.id for child in metas[0].get_aggregate_children()] == [LINE_BO]
        for guard in guards:
            assert guard.get_aggregate_root() is None
    finally:
        for guard in guards:
            registry._objects.pop(guard.id, None)


# ---------------------------------------------------------------- 头→行追溯

def _seed_invoice(app_ds):
    app_ds.insert("tft_invoices", {"id": "VI-1", "invoice_no": "INV-1"})
    for line_id in ("L1", "L2", "L3"):
        app_ds.insert("tft_invoice_lines", {
            "id": line_id, "invoice_id": "VI-1", "quantity": 10,
        })
    # 非业务子对象：挂同一单据头，但不计入行展开
    for event_id in ("EV-1", "EV-2"):
        app_ds.insert("tft_sys_events", {"id": event_id, "invoice_id": "VI-1"})
    app_ds.insert("tft_sla_milestones", {"id": "SLA-1", "invoice_id": "VI-1"})


def _edge(edge_id, source_bo, source_id, target_bo, target_id,
          quantity, rule_id="r1", sign="normal", status="active"):
    return {
        "id": edge_id,
        "source_bo": source_bo, "source_id": source_id, "source_item": "",
        "target_bo": target_bo, "target_id": target_id, "target_item": "",
        "quantity": quantity, "quantity_sign": sign, "status": status,
        "rule_id": rule_id, "pool": "default", "edge_kind": "normal",
        "unit": "EA", "derived_at": "2026-11-12T10:00:00",
    }


def test_trace_expands_head_to_lines(service):
    app_ds = service.app_ds
    _seed_invoice(app_ds)
    # 上游：同一对端两行正常 + 一条红字
    app_ds.insert("doc_flow_edges", _edge("e1", "po_line", "PO-1", LINE_BO, "L1", 5))
    app_ds.insert("doc_flow_edges", _edge("e2", "po_line", "PO-1", LINE_BO, "L2", 7))
    app_ds.insert("doc_flow_edges", _edge(
        "e3", "po_line", "PO-1", LINE_BO, "L3", 2, sign="red"))
    # 下游：一条正常 + 一条已撤销
    app_ds.insert("doc_flow_edges", _edge("e4", LINE_BO, "L1", "so_line", "SO-1", 10))
    app_ds.insert("doc_flow_edges", _edge(
        "e5", LINE_BO, "L2", "so_line", "SO-1", 10, status="reversed"))

    data = service.trace_records(HEAD_BO, "VI-1")

    assert data["expanded"] is True
    assert data["line_scope"]["count"] == 3
    assert data["line_scope"]["object"] == LINE_BO
    assert data["line_scope"]["ids"] == ["L1", "L2", "L3"]
    assert data["root_object"] == HEAD_BO
    assert data["root_id"] == "VI-1"

    upstream = data["upstream"]["items"]
    assert len(upstream) == 1
    assert upstream[0]["peer_id"] == "PO-1"
    assert upstream[0]["quantity"] == 10.0
    assert upstream[0]["edge_count"] == 3
    assert upstream[0]["raw_count"] == 3

    downstream = data["downstream"]["items"]
    assert len(downstream) == 1
    assert downstream[0]["peer_id"] == "SO-1"
    assert downstream[0]["quantity"] == 10.0
    assert downstream[0]["edge_count"] == 1
    assert downstream[0]["raw_count"] == 2


def test_trace_line_id_normalizes_to_head(service):
    _seed_invoice(service.app_ds)
    service.app_ds.insert("doc_flow_edges", _edge(
        "e1", "po_line", "PO-1", LINE_BO, "L1", 5))

    by_head = service.trace_records(HEAD_BO, "VI-1")
    by_line = service.trace_records(LINE_BO, "L1")

    assert by_line["root_id"] == by_head["root_id"] == "VI-1"
    assert by_line["upstream"] == by_head["upstream"]
    assert by_line["downstream"] == by_head["downstream"]


def test_trace_without_lines_is_not_error(service):
    service.app_ds.insert("tft_invoices", {"id": "VI-2", "invoice_no": "INV-2"})
    data = service.trace_records(HEAD_BO, "VI-2")
    assert data["expanded"] is False
    assert data["upstream"]["items"] == []
    assert data["line_scope"]["count"] == 0


def test_trace_unknown_bo_raises(service):
    with pytest.raises(DocFlowServiceError) as exc:
        service.trace_records("tft_not_exists", "X")
    assert exc.value.code == "DOC_FLOW_BO_NOT_FOUND"


# ---------------------------------------------------------------- 真实 schema

def test_real_vendor_invoice_line_resolves_to_head():
    from meta.core.models import registry
    line = registry.get("vendor_invoice_line")
    if line is None:
        pytest.skip("registry 未加载真实 schema")
    assert line.get_aggregate_root().id == "vendor_invoice"
    assert line.get_aggregate_parent_field() == "invoice_id"


# ---------------------------------------------------------------- S9 T1/T2 trace v2

def _s9_edge(edge_id, source_bo, source_id, target_bo, target_id,
             quantity, *, rule_id="rule_a", edge_kind="normal",
             sign="normal", status="active", reverses_edge_id="",
             biz_ref_type="", biz_ref_id="", tenant_id=1, derive_key=""):
    row = _edge(edge_id, source_bo, source_id, target_bo, target_id,
                quantity, rule_id=rule_id, sign=sign, status=status)
    row.update({
        "edge_kind": edge_kind,
        "reverses_edge_id": reverses_edge_id,
        "biz_ref_type": biz_ref_type,
        "biz_ref_id": biz_ref_id,
        "tenant_id": tenant_id,
        "derive_key": derive_key,
    })
    return row


def test_metadata_owner_enum_closure_and_sign_map():
    from meta.core.doc_flow_metrics import load_metric_config
    from meta.core import schema_metadata
    config = load_metric_config()
    fact_kinds = set(config["flow_direction_by_edge_kind"])
    assert fact_kinds == set(config["sign_by_edge_kind"])
    assert set(config["quantity_signs"]) == {"normal", "red"}
    raw_fields = schema_metadata.schema_fields("doc_flow_rule")
    edge_field = next(f for f in raw_fields if str(f.get("id")) == "edge_kind")
    rule_values = set()
    for entry in edge_field.get("enum_values") or []:
        value = entry.get("value") if isinstance(entry, dict) else entry
        if value is not None:
            rule_values.add(str(value))
    assert rule_values == {"normal", "red_ink", "counter"}
    assert rule_values <= fact_kinds
    from pathlib import Path
    import meta.core.doc_flow_projection as projection
    source = Path(projection.__file__).read_text(encoding="utf-8")
    assert "rule_id.split" not in source


def test_sign_formula_shared_across_sql_and_python():
    from meta.core.doc_flow_metrics import signed_edge_qty, load_metric_config
    from meta.core.doc_flow_schema import _build_consumed_view_meta
    cfg = load_metric_config()
    view_sql = _build_consumed_view_meta().view_definition
    assert "edge_kind" in view_sql and "ABS(quantity)" in view_sql
    assert signed_edge_qty("normal", "normal", 10) == 10.0
    assert signed_edge_qty("normal", "red", 3) == -3.0
    assert signed_edge_qty("red_ink", "red", 4) == -4.0
    assert signed_edge_qty("counter", "normal", 2) == -2.0
    assert signed_edge_qty("reversal", "red", 1) == -1.0
    assert signed_edge_qty("reversal", "normal", 1) == 1.0
    assert cfg["sign_by_edge_kind"]["counter"] == "negative"


def test_trace_v2_merges_structured_compensations_by_graph(service):
    app_ds = service.app_ds
    _seed_invoice(app_ds)
    app_ds.insert("doc_flow_edges", _s9_edge(
        "e-orig", "po_line", "PO-1", LINE_BO, "L1", 10,
        rule_id="rule_a", biz_ref_type="doc_line", biz_ref_id="origin:PO:1"))
    app_ds.insert("doc_flow_edges", _s9_edge(
        "e-red", "po_line", "PO-1", LINE_BO, "L1", 3,
        rule_id="rule_a#document:RED-1", edge_kind="red_ink", sign="red",
        reverses_edge_id="e-orig",
        biz_ref_type="document", biz_ref_id="credit:RED-1"))
    app_ds.insert("doc_flow_edges", _s9_edge(
        "e-cnt", "po_line", "PO-1", LINE_BO, "L1", 2,
        rule_id="rule_a#document:RED-2", edge_kind="counter", sign="normal",
        reverses_edge_id="e-orig",
        biz_ref_type="document", biz_ref_id="credit:RED-2"))

    data = service.trace_records(HEAD_BO, "VI-1")
    assert {
        "schema_version", "legend", "scope_mode", "object", "root_object",
        "root_id", "upstream", "downstream", "expanded", "line_scope",
        "truncated",
    } <= set(data)
    assert data["schema_version"] == "doc-flow-trace-v2"
    assert data["scope_mode"] == "head_expanded"
    assert set(data["legend"]["edge_kinds"]) == {
        "normal", "red_ink", "counter", "reversal"}
    items = data["upstream"]["items"]
    assert len(items) == 1
    item = items[0]
    assert item["display_rule_id"] == "rule_a"
    assert item["rule_id"] == "rule_a"
    assert item["originating_edge_id"] == "e-orig"
    assert item["originating_rule_id"] == "rule_a"
    assert set(item["raw_rule_ids"]) == {
        "rule_a", "rule_a#document:RED-1", "rule_a#document:RED-2"}
    assert item["quantity"] == pytest.approx(5.0)
    assert item["gross_qty"] == pytest.approx(10.0)
    assert item["red_qty"] == pytest.approx(3.0)
    assert item["counter_qty"] == pytest.approx(2.0)
    assert item["reversal_qty"] == pytest.approx(0.0)
    assert set(item["edge_kinds"]) == {"normal", "red_ink", "counter"}
    assert item["legacy"] is False
    assert item["orphan_compensation"] is False
    assert item["facts_truncated"] is False
    assert {
        "peer_bo", "peer_id", "peer_item", "rule_id", "display_rule_id",
        "originating_rule_id", "originating_edge_id", "orphan_compensation",
        "raw_rule_ids", "pool", "quantity", "gross_qty", "red_qty",
        "counter_qty", "reversal_qty", "edge_kinds", "biz_refs",
        "reverses_edge_ids", "facts", "facts_truncated", "edge_ids",
        "edge_count", "raw_count", "balanced", "legacy", "has_retired",
    } <= set(item)
    assert {
        "edge_id", "edge_kind", "quantity_sign", "quantity", "signed_qty",
        "flow_direction", "reverses_edge_id", "biz_ref_type", "biz_ref_id",
        "derived_at", "legacy", "status", "unknown_kind",
    } <= set(item["facts"][0])
    assert len(item["facts"]) == 3
    assert {f["edge_kind"] for f in item["facts"]} == {
        "normal", "red_ink", "counter"}
    assert len(item["biz_refs"]) == 3
    assert item["balanced"] is False


def test_trace_v2_orphan_and_legacy_classification(service):
    app_ds = service.app_ds
    _seed_invoice(app_ds)
    app_ds.insert("doc_flow_edges", _s9_edge(
        "e-orphan", "po_line", "PO-1", LINE_BO, "L1", 2,
        rule_id="rule_b#document:X", edge_kind="reversal", sign="normal",
        reverses_edge_id="not-found", biz_ref_type="document",
        biz_ref_id="credit:X"))
    app_ds.insert("doc_flow_edges", _s9_edge(
        "e-l1", "po_line", "PO-2", LINE_BO, "L2", 5,
        rule_id="rule_legacy"))
    app_ds.insert("doc_flow_edges", _s9_edge(
        "e-l2", "po_line", "PO-2", LINE_BO, "L2", 2,
        rule_id="rule_legacy#red:OLD", sign="red"))
    app_ds.insert("doc_flow_edges", _s9_edge(
        "e-retired", "po_line", "PO-3", LINE_BO, "L3", 4,
        rule_id="rule_c", status="reversed"))
    data = service.trace_records(HEAD_BO, "VI-1")
    by_peer = {item["peer_id"]: item for item in data["upstream"]["items"]}
    orphan = by_peer["PO-1"]
    assert orphan["orphan_compensation"] is True
    assert orphan["display_rule_id"] == "rule_b#document:X"
    legacy = by_peer["PO-2"]
    assert legacy["legacy"] is True
    assert legacy["display_rule_id"] == "rule_legacy"
    assert legacy["quantity"] == pytest.approx(3.0)
    assert legacy["red_qty"] == pytest.approx(2.0)
    assert legacy["gross_qty"] == pytest.approx(5.0)
    retired = by_peer["PO-3"]
    assert retired["has_retired"] is True
    assert retired["edge_count"] == 0
    assert retired["raw_count"] == 1


def test_edges_additive_expand_edge_ids_and_tenant(service):
    from meta.core.tenant_context import tenant_scope
    app_ds = service.app_ds
    _seed_invoice(app_ds)
    app_ds.insert("doc_flow_edges", _s9_edge(
        "e1", "po_line", "PO-1", LINE_BO, "L1", 5,
        rule_id="r1", biz_ref_type="doc_line", biz_ref_id="origin:PO:1"))
    app_ds.insert("doc_flow_edges", _s9_edge(
        "e-t2", "po_line", "PO-1", LINE_BO, "L1", 7,
        rule_id="r2", tenant_id=2))

    default = service.list_edges(source_bo="po_line", source_id="PO-1")
    assert default["total"] == 1
    assert "expanded" not in default
    item = default["items"][0]
    assert item["biz_ref_type"] == "doc_line"
    assert item["signed_qty"] == pytest.approx(5.0)
    assert item["flow_direction"] == "forward"
    assert item["legacy"] is False
    assert item["unknown_kind"] is False

    expanded = service.list_edges(
        source_bo=HEAD_BO, source_id="VI-1", expand="true")
    assert expanded["expanded"] is True
    assert expanded["scope_mode"] == "head_expanded"
    assert expanded["line_scope"]["count"] == 3
    assert {e["id"] for e in expanded["items"]} == {"e1"}

    by_ids = service.list_edges(edge_ids="e1,e-t2")
    assert {e["id"] for e in by_ids["items"]} == {"e1"}
    with pytest.raises(DocFlowServiceError) as exc:
        service.list_edges(source_bo="po_line", source_id="PO-1",
                           edge_ids="e1")
    assert exc.value.code == "DOC_FLOW_EDGE_IDS_INVALID"

    with tenant_scope(2):
        scoped = service.list_edges(source_bo="po_line", source_id="PO-1")
    assert {e["id"] for e in scoped["items"]} == {"e-t2"}

    with pytest.raises(DocFlowServiceError):
        service.list_edges(edge_ids=" , ")


def test_edges_view_accepts_expand_and_edge_ids(monkeypatch):
    from flask import Flask
    from meta.api import doc_flow_api as api
    captured = {}

    class _Svc:
        def list_edges(self, **kwargs):
            captured.clear()
            captured.update(kwargs)
            return {"items": [], "total": 0}

    monkeypatch.setattr(api, "get_doc_flow_service", lambda: _Svc())
    app = Flask(__name__)
    with app.test_request_context(
            "/api/v2/doc-flow/edges?edge_ids=e1,e2"):
        from meta.api import doc_flow_api as api_module
        body, status = api_module._edges_view()
    assert status == 200
    assert captured.get("edge_ids") == "e1,e2"
    with app.test_request_context(
            "/api/v2/doc-flow/edges?source_bo=" + HEAD_BO +
            "&source_id=VI-1&expand=true"):
        body, status = api_module._edges_view()
    assert status == 200
    assert captured.get("expand") == "true"


def test_edges_edge_ids_filters_by_object_read_permission(monkeypatch):
    from flask import Flask
    from meta.api import doc_flow_api as api

    class _Svc:
        def list_edges(self, **kwargs):
            return {"items": [
                {"id": "ok", "source_bo": "visible_bo", "target_bo": "visible_bo"},
                {"id": "no", "source_bo": "visible_bo", "target_bo": "secret_bo"},
            ], "total": 2}

    def fake_forbidden(bo):
        if bo == "secret_bo":
            return ({"success": False, "code": "DOC_FLOW_FORBIDDEN"}, 403)
        return None

    monkeypatch.setattr(api, "get_doc_flow_service", lambda: _Svc())
    monkeypatch.setattr(api, "_forbidden", fake_forbidden)
    app = Flask(__name__)
    with app.test_request_context("/api/v2/doc-flow/edges?edge_ids=ok,no"):
        body, status = api._edges_view()
    assert status == 200
    assert [item["id"] for item in body["data"]["items"]] == ["ok"]
    assert body["data"]["total"] == 1


# ---------------------------------------------------------------------------
# 跨边界 Phase 0：非数量事实边投影 fail-closed / 外部关系独立分组
# ---------------------------------------------------------------------------

def _cb_edge_row(**overrides):
    row = {
        "id": "e-cb", "edge_kind": "normal", "quantity_sign": "normal",
        "quantity": 10.0, "rule_id": "r1",
        "source_bo": "sales_line", "source_id": "S1", "source_item": "L1",
        "target_bo": "delivery_line", "target_id": "D1", "target_item": "L1",
        "pool": "default", "tenant_id": 1, "status": "active",
        "derived_at": "2026-12-23T10:00:00+08:00", "derived_by": "tester",
        "source_instance_id": "inst-a", "target_instance_id": "inst-b",
        "unit": "PCS", "biz_ref_type": "", "biz_ref_id": "",
        "reverses_edge_id": "", "derive_key": "", "legacy": False,
    }
    row.update(overrides)
    return row


def test_cross_boundary_legend_and_projection_fail_closed():
    from meta.core.doc_flow_metrics import load_metric_config
    from meta.core.doc_flow_projection import (
        aggregate_trace_edges, config_context, project_edge, trace_legend,
    )
    config = load_metric_config()
    assert "collab" in config["non_quantity_edge_kinds"]
    assert "collab" not in config["sign_by_edge_kind"]
    assert "collab" not in config["flow_direction_by_edge_kind"]
    ctx = config_context()
    assert set(ctx["quantity_edge_kinds"]) == set(config["sign_by_edge_kind"])
    assert ctx["non_quantity_edge_kinds"] == list(
        config["non_quantity_edge_kinds"])
    assert ctx["external_flow_direction"] == "external"
    assert ctx["unknown_flow_direction"] == "unknown"
    legend = trace_legend(ctx)
    assert legend["non_quantity_edge_kinds"] == ["collab"]
    assert legend["external_flow_direction"] == "external"
    assert legend["unknown_flow_direction"] == "unknown"
    assert "collab" not in legend["edge_kinds"]

    collab = project_edge(_cb_edge_row(
        id="e-ext", edge_kind="collab", rule_id="collab.link", quantity=5.0),
        context=ctx)
    assert collab["quantity_fact"] is False
    assert collab["signed_qty"] is None
    assert collab["external"] is True
    assert collab["flow_direction"] == "external"
    assert collab["unknown_kind"] is False
    assert collab["quantity_role"] == "reference"

    unknown = project_edge(_cb_edge_row(
        id="e-unk", edge_kind="mystery", quantity=7.0), context=ctx)
    assert unknown["quantity_fact"] is False
    assert unknown["signed_qty"] is None
    assert unknown["external"] is False
    assert unknown["flow_direction"] == "unknown"
    assert unknown["unknown_kind"] is True

    normal = project_edge(_cb_edge_row(id="e-n", quantity=10.0), context=ctx)
    assert normal["quantity_fact"] is True
    assert normal["signed_qty"] == 10.0
    assert normal["external"] is False
    assert normal["flow_direction"] == "forward"
    assert normal["unknown_kind"] is False

    rows = [
        _cb_edge_row(id="e-n", quantity=10.0),
        _cb_edge_row(id="e-ext", edge_kind="collab",
                     rule_id="collab.link", quantity=5.0, target_bo="collab"),
        _cb_edge_row(id="e-unk", edge_kind="mystery", quantity=7.0),
    ]
    result = aggregate_trace_edges(rows, "source", context=ctx)
    assert result["total"] == 1
    main = result["items"][0]
    assert main["quantity"] == pytest.approx(10.0)
    assert main["quantity_fact"] is True
    assert main["has_non_quantity"] is True
    assert main["edge_count"] == 1
    assert result["external_total"] == 1
    ext = result["external_items"][0]
    assert ext["edge_kind"] == "collab"
    assert ext["quantity_fact"] is False
    assert ext["signed_qty"] is None
    assert ext["reference_qty"] == pytest.approx(5.0)
    assert ext["peer_instance_id"] == "inst-a"
    assert ext["quantity_role"] == "reference"
    assert ext["edge_count"] == 1