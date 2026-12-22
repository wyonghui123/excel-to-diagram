# -*- coding: utf-8 -*-
"""[L25 S5] 运行期 code hook：注册/协议、引擎唯一管线、事务回滚、simulate。

覆盖：
  · 三类 kind 注册/解析/未知/错 kind/禁用/旧 kind 兼容/fail-closed；
  · check_hook 拒绝零写入；map_hook 字段生效与非法字段拒绝；
  · create_hook patch 生效、异常/非法 patch 整单回滚（目标+边）；
  · simulate 执行 check/map、create_hook skipped + warning、零写入；
  · 发布校验 stage/kind 不匹配拒绝。
"""
from __future__ import annotations

import pytest

from meta.core import rule_extensions as rex
from meta.core.doc_conversion_contract import validate_rule_definition
from meta.core.doc_flow_derive_engine import DocFlowDeriveError
from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table, upsert_rules
from meta.core.doc_flow_runtime_hooks import (
    DocFlowHookError, STAGE_KIND, ensure_builtin_hooks,
    hook_availability, is_registered_hook, register_runtime_hook,
    resolve_hook, unregister_runtime_hook,
)
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables
from meta.core.models import FieldType
from meta.core.models_annotations import SemanticAnnotation, UIAnnotation
from meta.tests import test_db_support as _tds

pytestmark = pytest.mark.unit

SOURCE_BO = "s5_order_line"
HEAD_BO = "s5_delivery"
LINE_BO = "s5_delivery_line"
_REGISTERED_BOS = (SOURCE_BO, HEAD_BO, LINE_BO)


def _field(fid, ftype, **kw):
    from meta.core.models import MetaField
    return MetaField(id=fid, name=fid, field_type=ftype, db_column=fid, **kw)


def _demo_metas():
    from meta.core.models import MetaObject

    source = MetaObject(
        id=SOURCE_BO, name="S5 订单行", table_name="s5_order_lines",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("order_no", FieldType.STRING),
            _field("item_name", FieldType.STRING),
            _field("quantity", FieldType.FLOAT, required=True),
            _field("unit", FieldType.STRING),
            _field("status", FieldType.STRING, default="open"),
        ],
    )
    head = MetaObject(
        id=HEAD_BO, name="S5 交货单头", table_name="s5_deliveries",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("delivery_no", FieldType.STRING),
            _field("order_no", FieldType.STRING),
            _field("quantity", FieldType.FLOAT),
            _field("created_at", FieldType.DATETIME),
        ],
    )
    line = MetaObject(
        id=LINE_BO, name="S5 交货行", table_name="s5_delivery_lines",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("delivery_id", FieldType.INTEGER,
                   semantics=SemanticAnnotation(parent_key=True)),
            _field("item_name", FieldType.STRING),
            _field("quantity", FieldType.FLOAT),
            _field("unit", FieldType.STRING),
            _field("locked_note", FieldType.STRING,
                   ui=UIAnnotation(readonly=True)),
        ],
    )
    return source, head, line


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    from meta.core.datasource import _clear_data_source_cache_for_testing
    monkeypatch.setenv("SQLITE_DB_DIR", str(tmp_path / "db"))
    monkeypatch.delenv("APP_DB_ROUTING", raising=False)
    monkeypatch.delenv("ENABLED_APPS", raising=False)
    _clear_data_source_cache_for_testing()
    yield
    from meta.core.models import registry
    for bo_id in _REGISTERED_BOS:
        registry._objects.pop(bo_id, None)
    _clear_data_source_cache_for_testing()


@pytest.fixture
def dbs(tmp_path):
    return _tds.new_compat_conn(), _tds.new_compat_conn()


@pytest.fixture
def ready_env(dbs):
    app_ds, platform_ds = dbs
    from meta.core.models import registry
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.core.table_name_validator import invalidate_cache

    metas = _demo_metas()
    for meta in metas:
        registry.register(meta)
    invalidate_cache()
    sync_schema_from_meta(app_ds, list(metas))
    ensure_doc_flow_edge_tables(app_ds)
    ensure_doc_flow_rule_table(platform_ds)
    return app_ds, platform_ds


@pytest.fixture
def runtime_hooks():
    registered = []

    def _register(extension_id, *, stage, fn, **kwargs):
        register_runtime_hook(extension_id, stage=stage, fn=fn, **kwargs)
        registered.append(extension_id)
        return extension_id

    yield _register
    for extension_id in registered:
        unregister_runtime_hook(extension_id)


def _make_rule(platform_ds, rule_id="s5-rule", **overrides):
    rule = {
        "rule_id": rule_id,
        "source_bo": SOURCE_BO,
        "target_bo": HEAD_BO,
        "source_qty_field": "quantity",
    }
    rule.update(overrides)
    upsert_rules(platform_ds, [rule])
    return rule_id


def _insert_source(app_ds, row_id, quantity=100):
    app_ds.insert("s5_order_lines", {
        "id": row_id, "order_no": "SO-{0}".format(row_id),
        "item_name": "物料{0}".format(row_id), "quantity": quantity,
        "unit": "PCS", "status": "open",
    })


def _count(app_ds, table):
    rows = app_ds.execute("SELECT COUNT(*) FROM {0}".format(table)).fetchall()
    return int(rows[0][0])


def _derive(app_ds, platform_ds, rule_id, source_id, quantity, **kwargs):
    from meta.core.doc_flow_batch_engine import derive_batch
    return derive_batch(
        app_ds, platform_ds, rule_id,
        [{"source_id": source_id, "source_item": "", "quantity": quantity}],
        **kwargs)


# ─────────────────────────────────────────────────────────────────────────────
# A. 注册表 / 协议 / 校验
# ─────────────────────────────────────────────────────────────────────────────

def test_registry_three_kinds_legacy_and_fail_closed(runtime_hooks):
    ensure_builtin_hooks()
    assert is_registered_hook("doc_flow.hook.check", stage="check") is True
    assert is_registered_hook("doc_flow.hook.check", stage="map") is False
    assert is_registered_hook("doc_flow.hook.check") is True

    check_id = runtime_hooks(
        "test.s5.check.ok", stage="check",
        fn=lambda ctx: {"allowed": True, "issues": []})
    resolved = resolve_hook("check", check_id, tenant_id=0)
    assert resolved is not None and resolved.extension_id == check_id
    assert resolved.kind == STAGE_KIND["check"]
    avail = hook_availability("check", check_id, tenant_id=0)
    assert avail["available"] is True and avail["kind"] == STAGE_KIND["check"]

    with pytest.raises(DocFlowHookError) as exc:
        resolve_hook("check", "test.s5.missing.hook")
    assert exc.value.code == "DOC_FLOW_HOOK_UNAVAILABLE"

    # kind 与阶段不匹配 fail-closed
    with pytest.raises(DocFlowHookError) as exc:
        resolve_hook("map", check_id)
    assert exc.value.code == "DOC_FLOW_HOOK_UNAVAILABLE"

    # 禁用 hook 不可用
    disabled_id = runtime_hooks(
        "test.s5.disabled", stage="check",
        fn=lambda ctx: {"allowed": True}, enabled=False)
    assert hook_availability("check", disabled_id, tenant_id=0)[
        "available"] is False

    # 兼容旧 kind doc_flow_hook（contract.hook 定位阶段）
    legacy_id = "test.s5.legacy.check"
    rex.DEFAULT_EXTENSION_REGISTRY.register({
        "extension_id": legacy_id,
        "kind": "doc_flow_hook",
        "version": "1.0.0",
        "owner": "test",
        "capabilities": ("check",),
        "contract": {"hook": "check", "callable": lambda ctx: {"allowed": True}},
    })
    try:
        legacy_resolved = resolve_hook("check", legacy_id)
        assert legacy_resolved is not None
        assert legacy_resolved.extension_id == legacy_id
        with pytest.raises(DocFlowHookError):
            resolve_hook("map", legacy_id)
    finally:
        unregister_runtime_hook(legacy_id)

    # 新 kind 必须带 callable；stage 与 kind 不一致拒绝
    with pytest.raises(rex.RuleExtensionError):
        rex.DEFAULT_EXTENSION_REGISTRY.register({
            "extension_id": "test.s5.no.callable",
            "kind": "doc_flow_check_hook",
            "version": "1.0.0",
            "owner": "test",
            "contract": {"stage": "check"},
        })
    with pytest.raises(rex.RuleExtensionError):
        rex.DEFAULT_EXTENSION_REGISTRY.register({
            "extension_id": "test.s5.bad.stage",
            "kind": "doc_flow_map_hook",
            "version": "1.0.0",
            "owner": "test",
            "contract": {"stage": "check", "callable": lambda ctx: {}},
        })


def test_script_payload_rejected_in_hook_contract_and_payload(runtime_hooks):
    from meta.core.doc_flow_runtime_hooks import assert_no_script_payload

    with pytest.raises(DocFlowHookError) as exc:
        assert_no_script_payload({'rule_id': 'x', 'script': 'print(1)'})
    assert exc.value.code == "DOC_FLOW_HOOK_RESULT_INVALID"
    with pytest.raises(DocFlowHookError):
        assert_no_script_payload({'nested': [{'source_code': 'x=1'}]})
    assert_no_script_payload({'rule_id': 'x', 'script': ''})

    # 扩展契约携带脚本载荷同样拒绝（复用 rule_extensions owner）
    with pytest.raises(rex.RuleExtensionError):
        rex.DEFAULT_EXTENSION_REGISTRY.register({
            "extension_id": "test.s5.script",
            "kind": "doc_flow_check_hook",
            "version": "1.0.0",
            "owner": "test",
            "contract": {"stage": "check",
                         "callable": lambda ctx: {"allowed": True},
                         "script": "print(1)"},
        })


def test_contract_validates_hook_stage_and_kind(runtime_hooks):
    def _base_rule(**overrides):
        rule = {
            "rule_id": "s5-contract-rule",
            "source_bo": "shipment_line",
            "target_bo": "inventory_transaction",
            "source_qty_field": "qty",
            "target_qty_field": "qty",
            "pool": "inventory_issue",
        }
        rule.update(overrides)
        return rule

    ensure_builtin_hooks()
    check_id = runtime_hooks(
        "test.s5.contract.check", stage="check",
        fn=lambda ctx: {"allowed": True})
    map_id = runtime_hooks(
        "test.s5.contract.map", stage="map",
        fn=lambda ctx: {"fields": {}})

    assert validate_rule_definition(_base_rule(check_hook=check_id)) == []
    assert validate_rule_definition(_base_rule(map_hook=map_id)) == []

    codes = {i["code"] for i in validate_rule_definition(
        _base_rule(check_hook="test.s5.unknown"))}
    assert "DOC_FLOW_HOOK_UNAVAILABLE" in codes
    codes = {i["code"] for i in validate_rule_definition(
        _base_rule(check_hook=map_id))}
    assert "DOC_FLOW_HOOK_UNAVAILABLE" in codes


# ─────────────────────────────────────────────────────────────────────────────
# B. 引擎管线：check / map / create
# ─────────────────────────────────────────────────────────────────────────────

def test_check_hook_reject_zero_write(ready_env, runtime_hooks):
    app_ds, platform_ds = ready_env
    state = {"allowed": False}

    def check_hook(ctx):
        assert ctx["stage"] == "check"
        assert ctx["source"]["bo"] == SOURCE_BO
        assert ctx["source"]["values"]["quantity"] == 100.0
        if state["allowed"]:
            return {"allowed": True, "issues": []}
        return {"allowed": False,
                "issues": [{"code": "QTY_LOCKED", "message": "数量已锁定"}]}

    hook_id = runtime_hooks("test.s5.engine.check", stage="check", fn=check_hook)
    _make_rule(platform_ds, check_hook=hook_id, target_line_bo=LINE_BO)
    _insert_source(app_ds, 1, 100)

    with pytest.raises(DocFlowDeriveError) as exc:
        _derive(app_ds, platform_ds, "s5-rule", 1, 30)
    assert exc.value.code == "DOC_FLOW_CHECK_REJECTED"
    assert "数量已锁定" in exc.value.message
    assert _count(app_ds, "s5_deliveries") == 0
    assert _count(app_ds, "s5_delivery_lines") == 0
    assert _count(app_ds, "doc_flow_edges") == 0

    state["allowed"] = True
    batch = _derive(app_ds, platform_ds, "s5-rule", 1, 30)
    assert batch.total_edges == 1
    assert _count(app_ds, "doc_flow_edges") == 1
    assert batch.results[0].hooks
    assert batch.results[0].hooks[0]["stage"] == "check"


def test_map_hook_overrides_and_rejects_invalid(ready_env, runtime_hooks):
    app_ds, platform_ds = ready_env
    state = {"mode": "good"}

    def map_hook(ctx):
        assert ctx["stage"] == "map"
        assert "fields" in ctx["target"]
        mode = state["mode"]
        if mode == "unknown":
            return {"fields": {"no_such_field": 1}}
        if mode == "type":
            return {"fields": {"quantity": "not-a-number"}}
        if mode == "readonly":
            return {"fields": {"locked_note": "x"}}
        if mode == "schema":
            return ["bad"]
        return {"fields": {"unit": "BOX", "item_name": "HOOKED"},
                "issues": [{"code": "INFO", "message": "ok"}]}

    hook_id = runtime_hooks("test.s5.engine.map", stage="map", fn=map_hook)
    _make_rule(platform_ds, map_hook=hook_id, target_line_bo=LINE_BO)
    _insert_source(app_ds, 1, 100)
    _insert_source(app_ds, 2, 100)
    _insert_source(app_ds, 3, 100)
    _insert_source(app_ds, 4, 100)
    _insert_source(app_ds, 5, 100)

    batch = _derive(app_ds, platform_ds, "s5-rule", 1, 10)
    assert batch.total_edges == 1
    line = app_ds.execute(
        "SELECT item_name, unit FROM s5_delivery_lines WHERE delivery_id = ?",
        (batch.heads[0],)).fetchall()
    assert line == [("HOOKED", "BOX")]
    trace = [h for h in batch.results[0].hooks if h["stage"] == "map"]
    assert trace and trace[0]["hook_id"] == hook_id

    for source_id, mode, expected_code in (
            (2, "unknown", "DOC_FLOW_HOOK_FIELD_INVALID"),
            (3, "type", "DOC_FLOW_HOOK_FIELD_INVALID"),
            (4, "readonly", "DOC_FLOW_HOOK_FIELD_INVALID"),
            (5, "schema", "DOC_FLOW_HOOK_RESULT_INVALID")):
        state["mode"] = mode
        with pytest.raises(DocFlowDeriveError) as exc:
            _derive(app_ds, platform_ds, "s5-rule", source_id, 10)
        assert exc.value.code == expected_code
        # 失败不得留下半成品：行/边计数保持首次成功值
        assert _count(app_ds, "s5_delivery_lines") == 1
        assert _count(app_ds, "doc_flow_edges") == 1


def test_create_hook_patches_and_rolls_back(ready_env, runtime_hooks):
    app_ds, platform_ds = ready_env
    state = {"mode": "good"}

    def create_hook(ctx):
        assert ctx["stage"] == "create"
        target = ctx["target"]
        if state["mode"] == "raise":
            raise RuntimeError("boom")
        if state["mode"] == "bad_patch":
            return {"patches": [{
                "target": "line", "id": "999999",
                "fields": {"item_name": "x"},
            }]}
        if state["mode"] == "bad_field":
            return {"patches": [{
                "target": "line", "id": target["line_id"],
                "fields": {"no_such_field": "x"},
            }]}
        return {"patches": [{
            "target": "line", "id": target["line_id"],
            "fields": {"item_name": "PATCHED", "unit": "U2"},
        }]}

    hook_id = runtime_hooks(
        "test.s5.engine.create", stage="create", fn=create_hook)
    _make_rule(platform_ds, create_hook=hook_id, target_line_bo=LINE_BO)
    for source_id in (1, 2, 3, 4):
        _insert_source(app_ds, source_id, 100)

    batch = _derive(app_ds, platform_ds, "s5-rule", 1, 10)
    assert batch.total_edges == 1
    line_id = batch.results[0].target_id
    row = app_ds.execute(
        "SELECT item_name, unit FROM s5_delivery_lines WHERE id = ?",
        (line_id,)).fetchall()
    assert row == [("PATCHED", "U2")]
    assert [h["stage"] for h in batch.results[0].hooks] == ["create"]

    for source_id, mode, expected_code in (
            (2, "raise", "DOC_FLOW_HOOK_ERROR"),
            (3, "bad_patch", "DOC_FLOW_HOOK_PATCH_INVALID"),
            (4, "bad_field", "DOC_FLOW_HOOK_FIELD_INVALID")):
        state["mode"] = mode
        with pytest.raises(DocFlowDeriveError) as exc:
            _derive(app_ds, platform_ds, "s5-rule", source_id, 10)
        assert exc.value.code == expected_code
        # 目标行/边/单头全部回滚（只保留首次成功派生的 1 行 + 1 边）
        assert _count(app_ds, "s5_delivery_lines") == 1
        assert _count(app_ds, "s5_deliveries") == 1
        assert _count(app_ds, "doc_flow_edges") == 1


def test_create_hook_patches_single_table_header(ready_env, runtime_hooks):
    app_ds, platform_ds = ready_env

    def create_hook(ctx):
        target = ctx["target"]
        assert target["line_id"] is None
        assert target["header_id"] == target["row_id"]
        return {"patches": [{
            "target": "header", "id": target["header_id"],
            "fields": {"delivery_no": "HOOK-HDR"},
        }]}

    hook_id = runtime_hooks(
        "test.s5.engine.create.single", stage="create", fn=create_hook)
    _make_rule(platform_ds, create_hook=hook_id)
    _insert_source(app_ds, 1, 100)

    batch = _derive(app_ds, platform_ds, "s5-rule", 1, 20)
    assert batch.total_edges == 1
    row = app_ds.execute(
        "SELECT delivery_no FROM s5_deliveries WHERE id = ?",
        (batch.results[0].target_id,)).fetchall()
    assert row == [("HOOK-HDR",)]


def test_unregistered_hook_fails_closed_at_runtime(ready_env):
    app_ds, platform_ds = ready_env
    _make_rule(platform_ds, check_hook="no.such.hook")
    _insert_source(app_ds, 1, 100)

    with pytest.raises(DocFlowDeriveError) as exc:
        _derive(app_ds, platform_ds, "s5-rule", 1, 10)
    assert exc.value.code == "DOC_FLOW_HOOK_UNAVAILABLE"
    assert _count(app_ds, "s5_deliveries") == 0
    assert _count(app_ds, "doc_flow_edges") == 0


# ─────────────────────────────────────────────────────────────────────────────
# C. simulate 集成（dry-run 零写入）
# ─────────────────────────────────────────────────────────────────────────────

def test_simulate_runs_check_map_and_skips_create(
        ready_env, runtime_hooks, monkeypatch):
    from meta.services.doc_flow_service import DocFlowService

    app_ds, platform_ds = ready_env
    state = {"allowed": True, "map_mode": "good"}
    create_calls = []

    check_id = runtime_hooks(
        "test.s5.sim.check", stage="check",
        fn=lambda ctx: {"allowed": state["allowed"],
                        "issues": [] if state["allowed"] else [
                            {"code": "QTY_LOCKED", "message": "数量已锁定"}]})
    map_id = runtime_hooks(
        "test.s5.sim.map", stage="map",
        fn=lambda ctx: ({"fields": {"unit": "BOX"}}
                        if state["map_mode"] == "good"
                        else {"fields": {"no_such_field": 1}}))
    create_id = runtime_hooks(
        "test.s5.sim.create", stage="create",
        fn=lambda ctx: create_calls.append(ctx) or {"patches": []})
    _make_rule(
        platform_ds, check_hook=check_id, map_hook=map_id,
        create_hook=create_id, target_line_bo=LINE_BO,
        head_fk_field="delivery_id")
    _insert_source(app_ds, 1, 100)

    # 测试 BO 不在 meta/schemas：仅对 simulate 的契约校验放行（高级校验另有测试）
    monkeypatch.setattr(
        "meta.core.doc_conversion_contract.validate_rule_definition",
        lambda *a, **kw: [])

    service = DocFlowService(app_ds, platform_ds)
    before = {t: _count(app_ds, t) for t in (
        "s5_deliveries", "s5_delivery_lines", "doc_flow_edges")}

    result = service.simulate({
        "rule_id": "s5-rule",
        "sources": [{"source_id": 1, "quantity": 5}],
    })
    assert result["writes"] == 0
    assert result["hooks"]["check"]["available"] is True
    preview = result["previews"][0]
    assert preview["allowed"] is True
    assert preview["condition"] is True
    assert preview["fields"]["unit"] == "BOX"
    assert preview["hooks"]["check"]["allowed"] is True
    assert preview["hooks"]["map"]["hook_id"] == map_id
    assert preview["hooks"]["create"]["skipped"] is True
    assert any(w.get("code") == "DOC_FLOW_HOOK_SKIPPED"
               for w in preview["warnings"])
    assert create_calls == []
    after = {t: _count(app_ds, t) for t in before}
    assert after == before

    # check_hook 拒绝：simulate 返回未通过 + issues，不抛异常、不写库
    state["allowed"] = False
    rejected = service.simulate({
        "rule_id": "s5-rule",
        "sources": [{"source_id": 1, "quantity": 5}],
    })
    rejected_preview = rejected["previews"][0]
    assert rejected_preview["allowed"] is False
    assert rejected_preview["fields"] == {}
    assert rejected_preview["issues"][0]["code"] == "QTY_LOCKED"
    assert {t: _count(app_ds, t) for t in before} == before

    # map_hook 非法字段：与正式派生同一校验，稳定错误码
    state["allowed"] = True
    state["map_mode"] = "bad"
    from meta.services.doc_flow_service import DocFlowServiceError
    with pytest.raises(DocFlowServiceError) as exc:
        service.simulate({
            "rule_id": "s5-rule",
            "sources": [{"source_id": 1, "quantity": 5}],
        })
    assert exc.value.code == "DOC_FLOW_HOOK_FIELD_INVALID"
    assert {t: _count(app_ds, t) for t in before} == before

    # validate 返回 hook 可用性摘要（不执行 hook）
    state["map_mode"] = "good"
    validated = service.validate_rule_payload({"rule_id": "s5-rule"})
    assert validated["valid"] is True
    assert validated["hooks"]["check"]["available"] is True
    assert validated["hooks"]["map"]["hook_id"] == map_id
    assert validated["hooks"]["create"]["kind"] == STAGE_KIND["create"]


# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
