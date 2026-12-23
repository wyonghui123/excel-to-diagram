# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 审计用例需构造最小 audit_logs 表以验证审计 details 写入。
"""[S9-2c/S9-3] 红字/部分冲销派生写路径 + 退货正向来源守卫验收。"""
from __future__ import annotations

import pytest

from meta.core.datasource import _clear_data_source_cache_for_testing
from meta.core.doc_flow_derive_engine import DocFlowDeriveError, derive
from meta.core.doc_flow_rule_store import (
    ensure_doc_flow_rule_table, upsert_rules,
)
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables
from meta.core.models import FieldType, MetaField, MetaObject
from meta.tests import test_db_support as _tds

pytestmark = pytest.mark.unit

SRC = "s9w_order_line"
HEAD = "s9w_delivery"
RET_SRC = "s9w_return_line"
RET_TGT = "s9w_return_txn"
ORIGIN = "s9w_origin_doc"

_ALL_BOS = (SRC, HEAD, RET_SRC, RET_TGT, ORIGIN)


def _f(fid, ftype, **kw):
    return MetaField(id=fid, name=fid, field_type=ftype, db_column=fid, **kw)


def _metas():
    return [
        MetaObject(
            id=SRC, name="S9 源行", table_name="s9w_order_lines",
            fields=[
                _f("id", FieldType.INTEGER, required=True, unique=True),
                _f("qty", FieldType.FLOAT),
                _f("code", FieldType.STRING),
            ]),
        MetaObject(
            id=HEAD, name="S9 目标单头", table_name="s9w_deliveries",
            fields=[
                _f("id", FieldType.INTEGER, required=True, unique=True),
                _f("code", FieldType.STRING),
            ]),
        MetaObject(
            id=RET_SRC, name="S9 退货源行", table_name="s9w_return_lines",
            fields=[
                _f("id", FieldType.INTEGER, required=True, unique=True),
                _f("qty", FieldType.FLOAT),
                _f("origin_doc_type", FieldType.STRING),
                _f("origin_doc_id", FieldType.STRING),
                _f("origin_line_id", FieldType.STRING),
            ]),
        MetaObject(
            id=RET_TGT, name="S9 退货下游", table_name="s9w_return_txns",
            fields=[
                _f("id", FieldType.INTEGER, required=True, unique=True),
                _f("qty", FieldType.FLOAT),
            ]),
        MetaObject(
            id=ORIGIN, name="S9 原单", table_name="s9w_origin_docs",
            fields=[
                _f("id", FieldType.STRING, required=True, unique=True),
                _f("base_qty", FieldType.FLOAT),
            ]),
    ]


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_DB_DIR", str(tmp_path / "db"))
    monkeypatch.delenv("APP_DB_ROUTING", raising=False)
    monkeypatch.delenv("ENABLED_APPS", raising=False)
    _clear_data_source_cache_for_testing()
    yield
    from meta.core.models import registry
    for bo_id in _ALL_BOS:
        registry._objects.pop(bo_id, None)
    _clear_data_source_cache_for_testing()


@pytest.fixture
def env():
    from meta.core.models import registry
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.core.table_name_validator import invalidate_cache

    app_ds = _tds.new_compat_conn()
    platform_ds = _tds.new_compat_conn()
    metas = _metas()
    for meta in metas:
        registry.register(meta)
    invalidate_cache()
    sync_schema_from_meta(app_ds, list(metas))
    ensure_doc_flow_edge_tables(app_ds)
    ensure_doc_flow_rule_table(platform_ds)
    return app_ds, platform_ds


def _rule(platform_ds, rule_id, **overrides):
    payload = {
        "rule_id": rule_id, "source_bo": SRC, "target_bo": HEAD,
        "source_qty_field": "qty", "pool": "default",
        "copied_fields": ["code"],
    }
    payload.update(overrides)
    upsert_rules(platform_ds, [payload])
    return rule_id


def _edges(app_ds, where="", params=()):
    rows = app_ds.execute(
        "SELECT id, edge_kind, quantity_sign, quantity, status, "
        "reverses_edge_id, biz_ref_type, biz_ref_id, source_bo, source_id, "
        "target_bo, target_id, rule_id, derive_key FROM doc_flow_edges "
        + ("WHERE " + where if where else "") + " ORDER BY rowid",
        tuple(params),
    ).fetchall()
    keys = ("id", "edge_kind", "quantity_sign", "quantity", "status",
            "reverses_edge_id", "biz_ref_type", "biz_ref_id", "source_bo",
            "source_id", "target_bo", "target_id", "rule_id", "derive_key")
    return [dict(zip(keys, row)) for row in rows]


def _count(app_ds, table):
    return int(app_ds.execute(
        "SELECT COUNT(*) FROM {0}".format(table)).fetchone()[0])


# ---------------------------------------------------------------------------
# S9-2c 红字/部分冲销写路径
# ---------------------------------------------------------------------------

def test_red_ink_rule_creates_target_and_appends_structured_fact(env):
    app_ds, platform_ds = env
    _rule(platform_ds, "s9w-normal")
    app_ds.insert("s9w_order_lines", {"id": 1, "qty": 100, "code": "A"})
    normal = derive(app_ds, platform_ds, "s9w-normal", 1, quantity=60)
    assert normal.replay is False
    orig_id = normal.edge_id

    _rule(platform_ds, "s9w-red", edge_kind="red_ink")
    row = app_ds.insert("s9w_deliveries", {"code": "RED-1"})
    result = derive(app_ds, platform_ds, "s9w-red", 1, quantity=20,
                    target_data={"id": row}, derived_by="tester")

    assert result.replay is False
    assert result.reversal is not None
    assert result.reversal["edge_kind"] == "red_ink"
    assert result.reversal["original_edge_id"] == orig_id
    assert result.reversal["biz_ref_type"] == "document"
    assert result.reversal["biz_ref_id"] == "s9w_delivery:{0}".format(row)

    all_edges = {e["id"]: e for e in _edges(app_ds)}
    orig = all_edges[orig_id]
    assert orig["status"] == "active"
    assert orig["quantity"] == pytest.approx(60.0)

    new_edge = all_edges[result.edge_id]
    assert new_edge["edge_kind"] == "red_ink"
    assert new_edge["quantity_sign"] == "red"
    assert new_edge["quantity"] == pytest.approx(20.0)
    assert new_edge["reverses_edge_id"] == orig_id
    assert new_edge["derive_key"] == ""
    assert "#red:" not in new_edge["rule_id"]
    assert new_edge["biz_ref_type"] == "document"
    assert new_edge["biz_ref_id"] == "s9w_delivery:{0}".format(row)
    assert new_edge["source_bo"] == SRC and new_edge["source_id"] == "1"

    # attach 同目标单重放：零新增
    before = _count(app_ds, "doc_flow_edges")
    replay = derive(app_ds, platform_ds, "s9w-red", 1, quantity=20,
                    target_data={"id": row})
    assert replay.replay is True
    assert replay.edge_id == result.edge_id
    assert _count(app_ds, "doc_flow_edges") == before


def test_red_over_qty_rolls_back_created_target(env):
    app_ds, platform_ds = env
    _rule(platform_ds, "s9w-normal")
    app_ds.insert("s9w_order_lines", {"id": 1, "qty": 100, "code": "A"})
    derive(app_ds, platform_ds, "s9w-normal", 1, quantity=60)
    _rule(platform_ds, "s9w-red", edge_kind="red_ink")

    before_targets = _count(app_ds, "s9w_deliveries")
    before_edges = _count(app_ds, "doc_flow_edges")
    with pytest.raises(DocFlowDeriveError) as exc:
        derive(app_ds, platform_ds, "s9w-red", 1, quantity=70)
    assert exc.value.code == "DOC_FLOW_REVERSAL_OVER_QTY"
    assert _count(app_ds, "s9w_deliveries") == before_targets
    assert _count(app_ds, "doc_flow_edges") == before_edges


def test_counter_rule_and_explicit_anchor_and_downstream_block(env):
    app_ds, platform_ds = env
    _rule(platform_ds, "s9w-normal")
    app_ds.insert("s9w_order_lines", {"id": 1, "qty": 100, "code": "A"})
    normal = derive(app_ds, platform_ds, "s9w-normal", 1, quantity=60)

    # 下游 active 边存在 → 默认阻断
    app_ds.insert("doc_flow_edges", {
        "id": "down1", "source_bo": HEAD, "source_id": str(normal.target_id),
        "source_item": "", "target_bo": "s9w_freight", "target_id": "F1",
        "target_item": "", "quantity": 5, "quantity_sign": "normal",
        "rule_id": "down-rule", "derived_at": "2026-12-22T10:00:00+08:00",
        "derived_by": "test", "status": "active", "pool": "default",
        "tenant_id": 1, "edge_kind": "normal", "reverses_edge_id": "",
        "biz_ref_type": "", "biz_ref_id": "", "derive_key": "",
        "amount": 0, "currency": "", "unit": "",
        "source_instance_id": "", "target_instance_id": "",
    })
    _rule(platform_ds, "s9w-counter", edge_kind="counter",
          reversal_anchor="explicit")
    with pytest.raises(DocFlowDeriveError) as exc:
        derive(app_ds, platform_ds, "s9w-counter", 1, quantity=10,
               target_data={"original_edge_id": normal.edge_id})
    assert exc.value.code == "DOC_FLOW_REVERSAL_DOWNSTREAM_BLOCKED"

    # 显式 force 允许（并记录 forced）
    target_id = app_ds.insert("s9w_deliveries", {"code": "ADJ-1"})
    result = derive(app_ds, platform_ds, "s9w-counter", 1, quantity=10,
                    target_data={"id": target_id,
                                 "original_edge_id": normal.edge_id,
                                 "force": True})
    assert result.reversal["forced"] is True
    assert result.reversal["downstream_blockers"] == ["down1"]
    row = [e for e in _edges(app_ds)
           if e["id"] == result.edge_id][0]
    assert row["edge_kind"] == "counter"
    assert row["quantity_sign"] == "normal"
    assert row["reverses_edge_id"] == normal.edge_id
    assert row["biz_ref_id"] == "s9w_delivery:{0}".format(target_id)


def test_reversal_anchor_auto_ambiguous_and_missing(env):
    app_ds, platform_ds = env
    _rule(platform_ds, "s9w-normal")
    app_ds.insert("s9w_order_lines", {"id": 1, "qty": 100, "code": "A"})
    derive(app_ds, platform_ds, "s9w-normal", 1, quantity=30)
    derive(app_ds, platform_ds, "s9w-normal", 1, quantity=20)
    _rule(platform_ds, "s9w-red", edge_kind="red_ink")
    with pytest.raises(DocFlowDeriveError) as exc:
        derive(app_ds, platform_ds, "s9w-red", 1, quantity=10)
    assert exc.value.code == "DOC_FLOW_REVERSAL_ANCHOR_MISSING"

    app_ds.insert("s9w_order_lines", {"id": 2, "qty": 100, "code": "B"})
    with pytest.raises(DocFlowDeriveError) as exc:
        derive(app_ds, platform_ds, "s9w-red", 2, quantity=10)
    assert exc.value.code == "DOC_FLOW_REVERSAL_ANCHOR_MISSING"


# ---------------------------------------------------------------------------
# S9-3 退货正向来源引用 + 可退量守卫
# ---------------------------------------------------------------------------

def _return_rule(platform_ds, rule_id="s9w-return"):
    return _rule(
        platform_ds, rule_id, source_bo=RET_SRC, target_bo=RET_TGT,
        edge_kind="normal", copied_fields=[], target_qty_field="qty",
        origin_ref_fields={
            "doc_type": "origin_doc_type",
            "doc_id": "origin_doc_id",
            "line_id": "origin_line_id",
        },
        return_base_field="base_qty",
    )


def test_return_forward_guard_and_metrics(env):
    app_ds, platform_ds = env
    _return_rule(platform_ds)
    app_ds.insert("s9w_origin_docs", {"id": "L1", "base_qty": 10.0})
    app_ds.insert("s9w_return_lines", {
        "id": 1, "qty": 3.0, "origin_doc_type": ORIGIN,
        "origin_doc_id": "O1", "origin_line_id": "L1",
    })

    result = derive(app_ds, platform_ds, "s9w-return", 1, quantity=3.0)
    assert result.replay is False
    guard = result.return_guard
    assert guard["base_qty"] == pytest.approx(10.0)
    assert guard["returned_qty"] == pytest.approx(0.0)
    assert guard["returnable_qty"] == pytest.approx(10.0)
    edge = [e for e in _edges(app_ds) if e["id"] == result.edge_id][0]
    assert edge["edge_kind"] == "normal"
    assert edge["quantity_sign"] == "normal"
    assert edge["biz_ref_type"] == "doc_line"
    assert edge["biz_ref_id"] == "{0}:O1:L1".format(ORIGIN)

    # 第二行累计已退 3，可退 7；退货 8 → 超退拒绝且整单回滚
    app_ds.insert("s9w_return_lines", {
        "id": 2, "qty": 8.0, "origin_doc_type": ORIGIN,
        "origin_doc_id": "O1", "origin_line_id": "L1",
    })
    before_targets = _count(app_ds, "s9w_return_txns")
    with pytest.raises(DocFlowDeriveError) as exc:
        derive(app_ds, platform_ds, "s9w-return", 2, quantity=8.0)
    assert exc.value.code == "DOC_FLOW_RETURN_QTY_EXCEEDED"
    assert _count(app_ds, "s9w_return_txns") == before_targets

    # 可退 7 内允许
    ok = derive(app_ds, platform_ds, "s9w-return", 2, quantity=7.0)
    assert ok.return_guard["returned_qty"] == pytest.approx(3.0)
    assert ok.return_guard["returnable_qty"] == pytest.approx(7.0)


def test_return_guard_missing_origin_and_unresolved_basis(env):
    app_ds, platform_ds = env
    _return_rule(platform_ds)
    app_ds.insert("s9w_return_lines", {
        "id": 1, "qty": 2.0, "origin_doc_type": "", "origin_doc_id": "",
        "origin_line_id": "",
    })
    with pytest.raises(DocFlowDeriveError) as exc:
        derive(app_ds, platform_ds, "s9w-return", 1, quantity=2.0)
    assert exc.value.code == "DOC_FLOW_RETURN_ORIGIN_REQUIRED"

    # 原单行不存在 → 基准不可解析 fail-closed
    app_ds.insert("s9w_return_lines", {
        "id": 2, "qty": 2.0, "origin_doc_type": ORIGIN,
        "origin_doc_id": "O1", "origin_line_id": "MISSING",
    })
    with pytest.raises(DocFlowDeriveError) as exc:
        derive(app_ds, platform_ds, "s9w-return", 2, quantity=2.0)
    assert exc.value.code == "DOC_FLOW_RETURN_SOURCE_INVALID"


# ---------------------------------------------------------------------------
# U4-02 调整命令（service /adjust/preview|apply）
# ---------------------------------------------------------------------------

def test_adjust_apply_decrease_and_increase_paths(env):
    from meta.services.doc_flow_service import (
        DocFlowService, DocFlowServiceError,
    )
    app_ds, platform_ds = env
    _rule(platform_ds, "s9w-normal")
    app_ds.insert("s9w_order_lines", {"id": 1, "qty": 100, "code": "A"})
    app_ds.insert("s9w_order_lines", {"id": 2, "qty": 50, "code": "B"})
    normal = derive(app_ds, platform_ds, "s9w-normal", 1, quantity=60)
    _rule(platform_ds, "s9w-red", edge_kind="red_ink")
    red_doc = app_ds.insert("s9w_deliveries", {"code": "RED-ADJ"})
    service = DocFlowService(app_ds, platform_ds)

    preview = service.adjust_preview({
        "action": "reversal", "original_edge_id": normal.edge_id,
        "tier": "red", "quantity": 20, "rule_id": "s9w-red",
    })
    assert preview["writes"] == 0
    before = _count(app_ds, "doc_flow_edges")

    view = service.adjust_apply({
        "rule_id": "s9w-red", "action": "decrease",
        "original_edge_id": normal.edge_id, "quantity": 20,
        "target": {"mode": "append", "id": red_doc},
    }, derived_by="adjuster")
    assert view["writes"] == 1
    assert view["adjust"]["edge_kind"] == "red_ink"
    assert view["adjust"]["original_edge_id"] == normal.edge_id
    assert view["adjust"]["biz_ref_type"] == "document"
    assert view["adjust"]["biz_ref_id"] == "s9w_delivery:{0}".format(red_doc)
    assert view["adjust"]["replay"] is False
    assert _count(app_ds, "doc_flow_edges") == before + 1

    # 同目标单重放幂等
    replay = service.adjust_apply({
        "rule_id": "s9w-red", "action": "decrease",
        "original_edge_id": normal.edge_id, "quantity": 20,
        "target": {"mode": "append", "id": red_doc},
    }, derived_by="adjuster")
    assert replay["writes"] == 0
    assert replay["adjust"]["replay"] is True
    assert _count(app_ds, "doc_flow_edges") == before + 1

    # 调增走 normal 派生
    inc = service.adjust_apply({
        "rule_id": "s9w-normal", "action": "increase",
        "sources": [{"source_id": 2, "quantity": 10}],
        "target": {"mode": "create"},
    }, derived_by="adjuster")
    assert inc["totals"]["written"] == 1

    # 调减动作与 normal 规则不匹配 → fail-closed
    with pytest.raises(DocFlowServiceError) as exc:
        service.adjust_apply({
            "rule_id": "s9w-normal", "action": "decrease",
            "sources": [{"source_id": 2, "quantity": 1}],
        })
    assert exc.value.code == "DOC_FLOW_ADJUST_ACTION_INVALID"

    # [S9 T4] 档位/edge_kind 与所选规则不一致 → fail-closed
    with pytest.raises(DocFlowServiceError) as tier_exc:
        service.adjust_apply({
            "rule_id": "s9w-red", "action": "decrease",
            "original_edge_id": normal.edge_id, "quantity": 1,
            "tier": "partial", "edge_kind": "counter",
        })
    assert tier_exc.value.code == "DOC_FLOW_ADJUST_ACTION_INVALID"


def test_adjust_rejects_external_non_quantity_edge_with_zero_writes(env):
    """外部/非数量事实边（collab）或未声明 kind 边：调整预览与落库均 409 且零写入。"""
    from meta.services.doc_flow_service import (
        DocFlowService, DocFlowServiceError,
    )
    app_ds, platform_ds = env
    _rule(platform_ds, "s9w-normal")
    app_ds.insert("s9w_order_lines", {"id": 1, "qty": 100, "code": "A"})
    normal = derive(app_ds, platform_ds, "s9w-normal", 1, quantity=60)
    _rule(platform_ds, "s9w-red", edge_kind="red_ink")
    red_doc = app_ds.insert("s9w_deliveries", {"code": "RED-EXT"})

    for edge_id, kind, rule_id, target_id in (
        ("ext-edge", "collab", "collab.link", "EXT-1"),
        ("unk-edge", "mystery", "mystery.link", "EXT-2"),
    ):
        app_ds.insert("doc_flow_edges", {
            "id": edge_id, "source_bo": SRC, "source_id": "1",
            "source_item": "", "target_bo": "collab_order",
            "target_id": target_id, "target_item": "", "quantity": 5,
            "quantity_sign": "normal", "rule_id": rule_id,
            "derived_at": "2026-12-23T10:00:00+08:00", "derived_by": "test",
            "status": "active", "pool": "default", "tenant_id": 1,
            "edge_kind": kind, "reverses_edge_id": "", "biz_ref_type": "",
            "biz_ref_id": "", "derive_key": "", "amount": 0, "currency": "",
            "unit": "", "source_instance_id": "inst-a",
            "target_instance_id": "inst-b",
        })

    service = DocFlowService(app_ds, platform_ds)
    before_edges = _count(app_ds, "doc_flow_edges")
    before_targets = _count(app_ds, "s9w_deliveries")
    for edge_id in ("ext-edge", "unk-edge"):
        payload = {
            "rule_id": "s9w-red", "action": "decrease",
            "original_edge_id": edge_id, "quantity": 1,
            "target": {"mode": "append", "id": red_doc},
        }
        with pytest.raises(DocFlowServiceError) as preview_exc:
            service.adjust_preview(dict(payload))
        assert preview_exc.value.code == "DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE"
        assert preview_exc.value.status == 409
        with pytest.raises(DocFlowServiceError) as apply_exc:
            service.adjust_apply(dict(payload), derived_by="adjuster")
        assert apply_exc.value.code == "DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE"
        assert apply_exc.value.status == 409
    assert _count(app_ds, "doc_flow_edges") == before_edges
    assert _count(app_ds, "s9w_deliveries") == before_targets
    assert normal.edge_id not in ("ext-edge", "unk-edge")


def test_derive_batch_and_service_derive_reject_reversal_rules(env):
    from meta.core.doc_flow_batch_engine import derive_batch
    from meta.services.doc_flow_service import (
        DocFlowService, DocFlowServiceError,
    )
    app_ds, platform_ds = env
    _rule(platform_ds, "s9w-red", edge_kind="red_ink")
    app_ds.insert("s9w_order_lines", {"id": 1, "qty": 10, "code": "A"})
    with pytest.raises(DocFlowDeriveError) as exc:
        derive_batch(app_ds, platform_ds, "s9w-red",
                     [{"source_id": 1, "quantity": 1}])
    assert exc.value.code == "DOC_FLOW_REVERSAL_BATCH_UNSUPPORTED"

    service = DocFlowService(app_ds, platform_ds)
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            "rule_id": "s9w-red",
            "sources": [{"source_id": 1, "quantity": 1}],
            "target": {"mode": "create"},
        }, derived_by="tester")
    assert exc.value.code == "DOC_FLOW_REVERSAL_BATCH_UNSUPPORTED"
    assert _count(app_ds, "doc_flow_edges") == 0


def _edge_payload(edge_id, tenant_id, quantity):
    return {
        "id": edge_id, "source_bo": SRC, "source_id": "1",
        "source_item": "", "target_bo": HEAD,
        "target_id": "T-{0}".format(tenant_id), "target_item": "",
        "quantity": quantity, "quantity_sign": "normal",
        "rule_id": "r-{0}".format(tenant_id),
        "derived_at": "2026-12-22T10:00:00+08:00",
        "derived_by": "test", "status": "active", "pool": "default",
        "tenant_id": tenant_id, "edge_kind": "normal",
        "reverses_edge_id": "", "biz_ref_type": "", "biz_ref_id": "",
        "derive_key": "", "amount": 0, "currency": "", "unit": "",
        "source_instance_id": "", "target_instance_id": "",
    }


def test_list_sources_tenant_predicate_isolates_consumed(env):
    from meta.core.tenant_context import tenant_scope
    from meta.services.doc_flow_service import DocFlowService
    app_ds, platform_ds = env
    _rule(platform_ds, "s9w-normal")
    app_ds.insert("s9w_order_lines", {"id": 1, "qty": 100, "code": "A"})
    app_ds.insert("doc_flow_edges", _edge_payload("e-t1", 1, 4))
    app_ds.insert("doc_flow_edges", _edge_payload("e-t2", 2, 7))
    service = DocFlowService(app_ds, platform_ds)
    listed = service.list_sources("s9w-normal")
    assert listed["items"][0]["consumed_qty"] == pytest.approx(4.0)
    assert listed["items"][0]["open_qty"] == pytest.approx(96.0)
    with tenant_scope(2):
        listed2 = service.list_sources("s9w-normal")
    assert listed2["items"][0]["consumed_qty"] == pytest.approx(7.0)


def test_adjust_apply_writes_audit_details(env, monkeypatch):
    from meta.services.doc_flow_service import DocFlowService
    app_ds, platform_ds = env
    platform_ds.execute("CREATE TABLE audit_logs (id INTEGER PRIMARY KEY)")
    captured = []

    def fake_write(data_source, object_type, object_id, action, **kwargs):
        captured.append((object_type, object_id, action, kwargs))
        return True

    monkeypatch.setattr(
        "meta.core.audit_service.write_business_audit", fake_write)
    _rule(platform_ds, "s9w-normal")
    app_ds.insert("s9w_order_lines", {"id": 1, "qty": 100, "code": "A"})
    normal = derive(app_ds, platform_ds, "s9w-normal", 1, quantity=60)
    _rule(platform_ds, "s9w-red", edge_kind="red_ink")
    red_doc = app_ds.insert("s9w_deliveries", {"code": "RED-AUDIT"})
    service = DocFlowService(app_ds, platform_ds)
    service.adjust_apply({
        "rule_id": "s9w-red", "action": "decrease",
        "original_edge_id": normal.edge_id, "quantity": 5,
        "target": {"mode": "append", "id": red_doc},
    }, derived_by="auditor", trace_id="tr-1")
    assert captured, "审计未写入"
    object_type, object_id, action, kwargs = captured[-1]
    assert object_type == "doc_flow_edge"
    assert action == "doc_flow.adjust_apply"
    extra = kwargs["extra"]
    assert extra["rule_id"] == "s9w-red"
    assert extra["original_edge_id"] == normal.edge_id
    assert extra["edge_kind"] == "red_ink"
    assert extra["biz_ref_type"] == "document"
    assert extra["biz_ref_id"] == "s9w_delivery:{0}".format(red_doc)
    assert extra["quantity"] == pytest.approx(5.0)
    assert extra["pool"] == "default"
    assert extra["downstream_blockers"] == []
    assert extra["idempotent"] is False
    assert extra["trace_id"] == "tr-1"
    assert extra["actor"] == "auditor"


def test_adjust_apply_force_requires_reason_and_blocks_downstream(env):
    from meta.services.doc_flow_service import (
        DocFlowService, DocFlowServiceError,
    )
    app_ds, platform_ds = env
    _rule(platform_ds, "s9w-normal")
    app_ds.insert("s9w_order_lines", {"id": 1, "qty": 100, "code": "A"})
    normal = derive(app_ds, platform_ds, "s9w-normal", 1, quantity=60)
    app_ds.insert("doc_flow_edges", {
        "id": "down1", "source_bo": HEAD, "source_id": str(normal.target_id),
        "source_item": "", "target_bo": "s9w_freight", "target_id": "F1",
        "target_item": "", "quantity": 5, "quantity_sign": "normal",
        "rule_id": "down-rule", "derived_at": "2026-12-22T10:00:00+08:00",
        "derived_by": "test", "status": "active", "pool": "default",
        "tenant_id": 1, "edge_kind": "normal", "reverses_edge_id": "",
        "biz_ref_type": "", "biz_ref_id": "", "derive_key": "",
        "amount": 0, "currency": "", "unit": "",
        "source_instance_id": "", "target_instance_id": "",
    })
    _rule(platform_ds, "s9w-red", edge_kind="red_ink")
    red_doc = app_ds.insert("s9w_deliveries", {"code": "RED-FORCE"})
    service = DocFlowService(app_ds, platform_ds)

    with pytest.raises(DocFlowServiceError) as exc:
        service.adjust_apply({
            "rule_id": "s9w-red", "action": "decrease",
            "original_edge_id": normal.edge_id, "quantity": 5,
            "target": {"mode": "append", "id": red_doc},
        })
    assert exc.value.code == "DOC_FLOW_REVERSAL_DOWNSTREAM_BLOCKED"

    with pytest.raises(DocFlowServiceError) as exc:
        service.adjust_apply({
            "rule_id": "s9w-red", "action": "decrease",
            "original_edge_id": normal.edge_id, "quantity": 5,
            "force": True,
            "target": {"mode": "append", "id": red_doc},
        })
    assert exc.value.code == "DOC_FLOW_ADJUST_REASON_REQUIRED"

    ok = service.adjust_apply({
        "rule_id": "s9w-red", "action": "decrease",
        "original_edge_id": normal.edge_id, "quantity": 5,
        "force": True, "reason": "客户确认全额冲销",
        "target": {"mode": "append", "id": red_doc},
    }, derived_by="adjuster")
    assert ok["adjust"]["forced"] is True
    assert ok["adjust"]["reason"] == "客户确认全额冲销"
    assert ok["adjust"]["downstream_blockers"] == ["down1"]
