# -*- coding: utf-8 -*-
"""评估域（M2）服务层单测。

覆盖：评分纯函数 / 加权汇总 / 分类策略 / 模板 / 计划 / 结果 / 动作。
全部在 SQLite 临时库中运行，每个用例独立复制 schema 快照。
"""
# ALLOW_SQLITE_SYNTAX: 评估域服务层单测用临时 SQLite 库 + SQLiteAdapter 验证（已登记 SQLITE_ONLY_TESTS）
from __future__ import annotations

import json
import re
import shutil
import sqlite3

import pytest

from meta.core.key_template_engine import _CREATE_TABLE_SQL
from meta.core.sql_adapters import SQLiteAdapter
from meta.services.evaluation_action_adapters import (
    ERROR_ACTION_PAYLOAD_INVALID,
    get_adapter,
)
from meta.services.evaluation_action_service import (
    ERROR_ACTION_UNAVAILABLE,
    ERROR_EXECUTE_FAILED,
    ERROR_NEEDS_APPROVAL,
    ERROR_RESULT_NOT_CONFIRMED,
    EvaluationActionError,
    EvaluationActionService,
)
from meta.services.evaluation_classification_service import (
    EvaluationClassificationService,
)
from meta.services.evaluation_plan_service import (
    ERROR_INVALID_FIELD as PLAN_INVALID_FIELD,
    ERROR_NO_SUBJECT,
    ERROR_TEMPLATE_INACTIVE,
    EvaluationPlanError,
    EvaluationPlanService,
)
from meta.services.evaluation_result_service import EvaluationResultService
from meta.services.evaluation_provider_registry import (
    ERROR_PROVIDER_NOT_FOUND,
    MetricContext,
    ProviderError,
    fetch_metric,
    fetch_values,
    list_providers,
)
from meta.services.evaluation_scoring_service import (
    EvaluationScoringService,
    evaluate,
    normalize_value,
)
from meta.services.evaluation_template_service import (
    ERROR_ACTIVE_EXISTS,
    ERROR_CODE_DUPLICATE,
    ERROR_NOT_EDITABLE,
    ERROR_WEIGHT_INVALID,
    EvaluationTemplateError,
    EvaluationTemplateService,
)
from meta.tests.shared.schema_subset import _load

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------- 夹具
_EVAL_TABLES = (
    'audit_logs', 'classification_schemes', 'currencies', 'deliveries',
    'delivery_lines', 'evaluation_actions', 'evaluation_adjustments',
    'evaluation_indicators', 'evaluation_plans', 'evaluation_plan_subjects',
    'evaluation_results', 'evaluation_scores', 'evaluation_templates',
    'items', 'number_sequences', 'orgs', 'party_relations',
    'purchase_order_lines', 'purchase_order_schedules', 'purchase_orders',
    'vendor_categories', 'vendor_invoices',
)

_EXTRA_DDL = """
CREATE TABLE IF NOT EXISTS event_outbox (
    event_id TEXT PRIMARY KEY,
    event_name TEXT NOT NULL,
    source_app TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_id INTEGER,
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    transaction_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    dedupe_key TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_event_outbox_dedupe
    ON event_outbox(dedupe_key) WHERE dedupe_key IS NOT NULL;
"""


def _strip_foreign_keys(ddl: str) -> str:
    """去掉表级 FOREIGN KEY 子句（测试库不建父表时避免约束失败）。"""
    if "FOREIGN KEY" not in ddl.upper():
        return ddl
    kept = [line for line in ddl.splitlines()
            if "FOREIGN KEY" not in line.upper()]
    return re.sub(r",\s*\)\s*$", ")", "\n".join(kept).strip())


@pytest.fixture(autouse=True)
def _instance_code(monkeypatch):
    monkeypatch.setenv("INSTANCE_CODE", "SZ01")


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    monkeypatch.delenv("TENANT_GUARD_STRICT", raising=False)
    monkeypatch.delenv("TENANT_REQUIRE_CONTEXT", raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def ds(tmp_path):
    from meta.core import db_backends as _p2_db
    from meta.tests import test_db_support as _tds
    from meta.tests.shared.db_schema import create_audit_logs
    from meta.tests.shared.schema_subset import create_tables
    conn = _tds.new_compat_conn('evaluation.db', tmp_path=tmp_path)
    create_tables(conn, [t for t in _EVAL_TABLES if t != 'audit_logs'])
    create_audit_logs(conn)
    if _p2_db.resolve_test_backend() == _p2_db.BACKEND_PG:
        conn.execute('ALTER TABLE audit_logs ALTER COLUMN object_id TYPE TEXT')
        conn.execute(
            'ALTER TABLE evaluation_actions ALTER COLUMN rollback_ref TYPE TEXT')
    conn.executescript(_EXTRA_DDL)
    conn.commit()
    yield _tds.CompatSchemaDS(conn)


# --------------------------------------------------------------------- 构造器
def _indicator(indicator_id, code, weight, **overrides):
    data = {
        "id": indicator_id,
        "code": code,
        "name": code,
        "dimension": "quality",
        "weight": weight,
        "direction": "higher_better",
        "metric_type": "quantitative",
        "missing_policy": "exclude_renormalize",
        "veto_scope": "none",
        "sort_order": indicator_id,
    }
    data.update(overrides)
    return data


def _template_payload(code, indicators, policy=None, object_type="supplier"):
    return {
        "code": code,
        "name": code,
        "object_type": object_type,
        "scoring_policy": policy or {"weight_scale": "percent"},
        "indicators": indicators,
    }


def _default_indicators():
    return [_indicator(1, "A", 60), _indicator(2, "B", 40)]


def _active_template(ds, code="TPL", object_type="supplier",
                     indicators=None):
    service = EvaluationTemplateService(ds)
    created = service.create(
        _template_payload(code, indicators or _default_indicators(),
                          object_type=object_type))
    return service.publish(created["id"])


def _plan_with_subject(ds, template, target, object_type="item",
                       scope_type="selected", code="PLAN"):
    subject = ({"item_id": target} if object_type == "item"
               else {"supplier_relation_id": target})
    service = EvaluationPlanService(ds)
    plan = service.create({
        "code": code,
        "name": code,
        "template_id": template["id"],
        "scope_type": scope_type,
        "period_start": "2026-01-01",
        "period_end": "2026-03-31",
        "subjects": [subject],
    })
    return plan, service.list_subjects(plan["id"])[0]


def _confirmed_result(ds, object_type, target, code="TPL"):
    template = _active_template(ds, code=code, object_type=object_type)
    _plan, subject = _plan_with_subject(
        ds, template, target, object_type=object_type,
        code="PLAN-%s" % code)
    scoring = EvaluationScoringService(ds)
    indicators = scoring.list_indicators(template["id"])
    scoring.save_scores(subject["id"], indicators, {
        indicators[0]["id"]: 80,
        indicators[1]["id"]: 40,
    })
    results = EvaluationResultService(ds)
    result = results.compute(subject["id"])
    results.confirm(result["id"])
    return results, result


# --------------------------------------------------------------------- 1. 纯函数
def test_normalize_quantitative_higher_and_lower():
    higher = _indicator(1, "H", 60, score_min=0, score_target=100,
                        score_max=120)
    assert normalize_value(higher, 50) == pytest.approx(50.0)
    assert normalize_value(higher, 120) == pytest.approx(100.0)
    assert normalize_value(higher, -5) == pytest.approx(0.0)
    assert normalize_value(higher, None) is None

    lower = _indicator(2, "L", 40, direction="lower_better",
                       score_min=100, score_target=0)
    assert normalize_value(lower, 25) == pytest.approx(75.0)
    assert normalize_value(lower, 0) == pytest.approx(100.0)
    assert normalize_value(lower, 100) == pytest.approx(0.0)


def test_normalize_gate_and_threshold_bands():
    gate = _indicator(1, "G", 0, metric_type="gate")
    assert normalize_value(gate, 1) == 100.0
    assert normalize_value(gate, 0) == 0.0

    banded = _indicator(2, "B", 60, source_params={
        "threshold_bands": [
            {"min": 0, "max": 59.9, "score": 40},
            {"min": 60, "max": None, "score": 90},
        ]
    })
    assert normalize_value(banded, 10) == 40.0
    assert normalize_value(banded, 70) == 90.0


def test_missing_policy_exclude_renormalize_and_zero():
    excluded = evaluate(
        [_indicator(1, "A", 60), _indicator(2, "B", 40)], {1: 100})
    assert excluded["total_score"] == pytest.approx(100.0)
    assert excluded["weights_total"] == 60.0
    assert excluded["excluded"] == [2]

    zeroed = evaluate(
        [_indicator(1, "A", 60),
         _indicator(2, "B", 40, missing_policy="zero")],
        {1: 100})
    assert zeroed["total_score"] == pytest.approx(60.0)
    assert zeroed["excluded"] == []
    assert zeroed["scores"][1]["normalized_score"] == 0.0


def test_veto_indicator_dimension_overall():
    outcome = evaluate(
        [_indicator(1, "A", 60, dimension="q"),
         _indicator(2, "B", 40, dimension="q",
                    veto_scope="indicator", veto_threshold=50)],
        {1: 100, 2: 0})
    assert outcome["veto"]["vetoed"] is True
    assert outcome["veto"]["scope"] == "indicator"
    assert outcome["scores"][1]["normalized_score"] == 0.0
    assert outcome["total_score"] == pytest.approx(60.0)

    dimension = evaluate(
        [_indicator(1, "A", 60, dimension="q"),
         _indicator(2, "B", 40, dimension="q",
                    veto_scope="dimension", veto_threshold=50)],
        {1: 100, 2: 0})
    assert dimension["veto"]["scope"] == "dimension"
    assert dimension["total_score"] == pytest.approx(0.0)

    overall = evaluate(
        [_indicator(1, "A", 60, dimension="q"),
         _indicator(2, "B", 40, dimension="q",
                    veto_scope="overall", veto_threshold=50)],
        {1: 100, 2: 0})
    assert overall["veto"]["scope"] == "overall"
    assert overall["total_score"] == pytest.approx(0.0)


# --------------------------------------------------------------------- 2. 加权
def test_evaluate_weighted_total_is_ratio_and_4dp():
    outcome = evaluate(
        [_indicator(1, "A", 60), _indicator(2, "B", 40)],
        {1: 33.3333, 2: 66.6667})
    # Σweighted / Σweight，不再额外乘 100
    assert outcome["total_score"] == pytest.approx(46.6667)
    assert outcome["scores"][0]["weighted_score"] == pytest.approx(1999.998)
    assert outcome["scores"][1]["weighted_score"] == pytest.approx(2666.668)


def test_save_scores_idempotent_upsert(ds):
    template = EvaluationTemplateService(ds).create(
        _template_payload("S1", _default_indicators(), object_type="item"))
    service = EvaluationScoringService(ds)
    indicators = service.list_indicators(template["id"])
    first = service.save_scores(999, indicators, {
        indicators[0]["id"]: 10, indicators[1]["id"]: 20})
    second = service.save_scores(999, indicators, {
        indicators[0]["id"]: 30, indicators[1]["id"]: 20})
    assert [row["id"] for row in first] == [row["id"] for row in second]
    count = ds.query(
        "SELECT COUNT(*) AS c FROM evaluation_scores "
        "WHERE plan_subject_id = ?", [999])[0]["c"]
    assert count == 2
    loaded = service.load_scores(999)
    assert loaded[indicators[0]["id"]]["value"] == pytest.approx(30.0)


# --------------------------------------------------------------------- 3. 分类
def test_classify_score_band_boundaries():
    service = EvaluationClassificationService(ds)
    scheme = {"id": 1, "code": "SB", "strategy": "score_band", "rules": {
        "bands": [
            {"min": 0, "max": 60, "grade": "C"},
            {"min": 60, "max": 80, "grade": "B"},
            {"min": 80, "max": 100, "grade": "A"},
        ]}}
    assert service.classify(scheme, 59.9)["grade"] == "C"
    assert service.classify(scheme, 60)["grade"] == "B"
    assert service.classify(scheme, 79.9)["grade"] == "B"
    assert service.classify(scheme, 80)["grade"] == "A"
    assert service.classify(scheme, 100)["grade"] == "A"


def test_classify_cumulative_share_share_and_items():
    service = EvaluationClassificationService(ds)
    scheme = {"id": 1, "code": "CS", "strategy": "cumulative_share",
              "rules": {"thresholds": [
                  {"share": 0.7, "grade": "A"},
                  {"share": 0.9, "grade": "B"},
                  {"share": 1.0, "grade": "C"},
              ]}}
    assert service.classify(scheme, 0, {"share": 0.65})["grade"] == "A"
    items = [
        {"key": "i1", "value": 70},
        {"key": "i2", "value": 20},
        {"key": "i3", "value": 10},
    ]
    result = service.classify(scheme, 0, {"items": items,
                                          "subject_key": "i2"})
    assert result["grade"] == "B"


def test_classify_matrix_quadrant_and_activate(ds):
    service = EvaluationClassificationService(ds)
    created = service.create({
        "code": "MT",
        "name": "矩阵",
        "object_type": "item",
        "strategy": "matrix",
        "rules": {"quadrants": [
            {"x_min": 0, "x_max": 50, "y_min": 0, "y_max": 50,
             "grade": "D"},
            {"x_min": 50, "x_max": 100, "y_min": 0, "y_max": 50,
             "grade": "C"},
            {"x_min": 0, "x_max": 50, "y_min": 50, "y_max": 100,
             "grade": "B"},
            {"x_min": 50, "x_max": 100, "y_min": 50, "y_max": 100,
             "grade": "A"},
        ]},
    })
    assert created["status"] == "draft"
    assert service.classify(created, 0, {"x": 60, "y": 40})["grade"] == "C"
    assert service.activate(created["id"])["status"] == "active"


# --------------------------------------------------------------------- 4. 模板
def test_template_create_with_indicators_and_duplicate_code(ds):
    service = EvaluationTemplateService(ds)
    template = service.create(
        _template_payload("T1", _default_indicators()))
    assert template["status"] == "draft"
    assert [row["code"] for row in template["indicators"]] == ["A", "B"]

    with pytest.raises(EvaluationTemplateError) as excinfo:
        service.create(_template_payload("T1", _default_indicators()))
    assert excinfo.value.code == ERROR_CODE_DUPLICATE


def test_template_weight_validation_percent_and_fraction(ds):
    service = EvaluationTemplateService(ds)
    with pytest.raises(EvaluationTemplateError) as excinfo:
        service.create(_template_payload(
            "W1", [_indicator(1, "A", 50), _indicator(2, "B", 40)]))
    assert excinfo.value.code == ERROR_WEIGHT_INVALID

    # gate 不计入权重合计
    with_gate = service.create(_template_payload(
        "W2", [_indicator(1, "A", 60), _indicator(2, "B", 40),
               _indicator(3, "G", 500, metric_type="gate")]))
    assert len(with_gate["indicators"]) == 3

    fraction_ok = service.create(_template_payload(
        "W3", [_indicator(1, "A", 0.6), _indicator(2, "B", 0.4)],
        policy={"weight_scale": "fraction"}))
    assert fraction_ok["id"]

    with pytest.raises(EvaluationTemplateError) as excinfo:
        service.create(_template_payload(
            "W4", [_indicator(1, "A", 0.6), _indicator(2, "B", 0.3)],
            policy={"weight_scale": "fraction"}))
    assert excinfo.value.code == ERROR_WEIGHT_INVALID


def test_template_publish_update_clone_and_active_conflict(ds):
    service = EvaluationTemplateService(ds)
    template = service.create(_template_payload("T2", _default_indicators()))
    published = service.publish(template["id"])
    assert published["status"] == "active"

    with pytest.raises(EvaluationTemplateError) as excinfo:
        service.update(published["id"], {"name": "改名"})
    assert excinfo.value.code == ERROR_NOT_EDITABLE

    cloned = service.clone_version(published["id"])
    assert cloned["version"] == published["version"] + 1
    assert cloned["status"] == "draft"
    assert len(cloned["indicators"]) == 2

    with pytest.raises(EvaluationTemplateError) as excinfo:
        service.publish(cloned["id"])
    assert excinfo.value.code == ERROR_ACTIVE_EXISTS

    service.retire(published["id"])
    assert service.publish(cloned["id"])["status"] == "active"


# --------------------------------------------------------------------- 5. 计划
def test_plan_create_requires_active_template_and_period_order(ds):
    template_service = EvaluationTemplateService(ds)
    draft = template_service.create(
        _template_payload("P1", _default_indicators(), object_type="item"))
    plans = EvaluationPlanService(ds)
    payload = {
        "code": "PL1",
        "name": "PL1",
        "template_id": draft["id"],
        "scope_type": "selected",
        "period_start": "2026-01-01",
        "period_end": "2026-03-31",
    }
    with pytest.raises(EvaluationPlanError) as excinfo:
        plans.create(payload)
    assert excinfo.value.code == ERROR_TEMPLATE_INACTIVE

    template_service.publish(draft["id"])
    with pytest.raises(EvaluationPlanError) as excinfo:
        plans.create(dict(payload, period_start="2026-04-01"))
    assert excinfo.value.code == PLAN_INVALID_FIELD


def test_plan_expand_selected_and_skip_duplicates(ds):
    template = _active_template(ds, code="P2", object_type="item")
    plans = EvaluationPlanService(ds)
    plan = plans.create({
        "code": "PL2",
        "name": "PL2",
        "template_id": template["id"],
        "scope_type": "selected",
        "period_start": "2026-01-01",
        "period_end": "2026-03-31",
    })

    first = plans.expand_subjects(
        plan["id"], explicit=[{"item_id": 1}, {"item_id": 2}])
    assert (first["created"], first["skipped"], first["total"]) == (2, 0, 2)

    second = plans.expand_subjects(
        plan["id"], explicit=[{"item_id": 1}, {"item_id": 3}])
    assert (second["created"], second["skipped"], second["total"]) == (1, 1, 3)
    assert [row["item_id"] for row in plans.list_subjects(plan["id"])] \
        == [1, 2, 3]


def test_plan_run_score_and_subject_transitions(ds):
    template = _active_template(ds, code="P3", object_type="item")
    plans = EvaluationPlanService(ds)
    empty = plans.create({
        "code": "PL3-EMPTY",
        "name": "空计划",
        "template_id": template["id"],
        "scope_type": "selected",
        "period_start": "2026-01-01",
        "period_end": "2026-03-31",
    })
    with pytest.raises(EvaluationPlanError) as excinfo:
        plans.transition(empty["id"], "run")
    assert excinfo.value.code == ERROR_NO_SUBJECT

    plan, subject = _plan_with_subject(
        ds, template, 1, object_type="item", code="PL3")
    assert plans.transition(plan["id"], "run")["status"] == "running"
    assert plans.transition(plan["id"], "score")["status"] == "scoring"

    assert plans.transition_subject(
        subject["id"], "score")["status"] == "scoring"
    assert plans.transition_subject(
        subject["id"], "submit")["status"] == "reviewing"
    assert plans.transition_subject(
        subject["id"], "complete")["status"] == "done"
    assert plans.summary(plan["id"]) == {"done": 1}


# --------------------------------------------------------------------- 6. 结果
def test_result_compute_persist_confirm_adjust_effective(ds):
    template = _active_template(ds, code="R1", object_type="item")
    _plan, subject = _plan_with_subject(
        ds, template, 1, object_type="item", code="PLR1")
    scoring = EvaluationScoringService(ds)
    indicators = scoring.list_indicators(template["id"])
    scoring.save_scores(subject["id"], indicators, {
        indicators[0]["id"]: 80, indicators[1]["id"]: 40})

    results = EvaluationResultService(ds)
    first = results.compute(subject["id"])
    assert first["status"] == "draft"
    assert first["total_score"] == pytest.approx(64.0)
    assert re.match(r"^1\+eval-engine/1\.0\+[0-9a-f]{10}$",
                    first["calc_version"])

    second = results.compute(subject["id"])
    assert second["id"] == first["id"]
    assert ds.query("SELECT COUNT(*) AS c FROM evaluation_results")[0]["c"] == 1

    assert results.confirm(first["id"])["status"] == "confirmed"
    adjustment = results.adjust(first["id"], {
        "target_field": "total_score",
        "adjusted_value": 70,
        "reason": "人工复核",
        "reason_code": "manual",
    })
    assert adjustment["status"] == "pending"
    assert results.transition_adjustment(
        adjustment["id"], "approve", actor=1)["status"] == "approved"

    effective = results.effective(first["id"])
    assert effective["total_score"] == pytest.approx(70.0)
    assert effective["applied_adjustments"] == [adjustment["id"]]


def test_result_recompute_after_confirm_supersedes(ds):
    template = _active_template(ds, code="R2", object_type="item")
    _plan, subject = _plan_with_subject(
        ds, template, 1, object_type="item", code="PLR2")
    scoring = EvaluationScoringService(ds)
    indicators = scoring.list_indicators(template["id"])
    scoring.save_scores(subject["id"], indicators, {
        indicators[0]["id"]: 50, indicators[1]["id"]: 50})

    results = EvaluationResultService(ds)
    old = results.compute(subject["id"])
    results.confirm(old["id"])
    new = results.compute(subject["id"])

    assert new["id"] != old["id"]
    assert new["status"] == "draft"
    assert results.get(old["id"])["status"] == "superseded"
    assert ds.query("SELECT COUNT(*) AS c FROM evaluation_results")[0]["c"] == 2


# --------------------------------------------------------------------- 7. 动作
def _make_item(ds, code="IT-001", abc_class="A"):
    return ds.insert("items", {
        "code": code,
        "name": "测试物料",
        "item_group_id": 1,
        "base_uom": 1,
        "abc_class": abc_class,
    })


def test_action_suggest_requires_confirmed_and_idempotent(ds):
    item_id = _make_item(ds)
    template = _active_template(ds, code="A1", object_type="item")
    _plan, subject = _plan_with_subject(
        ds, template, item_id, object_type="item", code="PLA1")
    scoring = EvaluationScoringService(ds)
    indicators = scoring.list_indicators(template["id"])
    scoring.save_scores(subject["id"], indicators, {
        indicators[0]["id"]: 90, indicators[1]["id"]: 80})
    results = EvaluationResultService(ds)
    result = results.compute(subject["id"])

    actions = EvaluationActionService(ds)
    with pytest.raises(EvaluationActionError) as excinfo:
        actions.suggest(result["id"], "set_abc", {"abc_class": "B"})
    assert excinfo.value.code == ERROR_RESULT_NOT_CONFIRMED

    results.confirm(result["id"])
    first = actions.suggest(result["id"], "set_abc", {"abc_class": "B"})
    assert first["status"] == "suggested"
    second = actions.suggest(result["id"], "set_abc", {"abc_class": "B"})
    assert second["id"] == first["id"]


def test_action_execute_requires_approval_and_updates_item(ds):
    item_id = _make_item(ds, abc_class="A")
    results, result = _confirmed_result(ds, "item", item_id, code="A2")
    actions = EvaluationActionService(ds)
    action = actions.suggest(result["id"], "set_abc", {"abc_class": "B"})

    with pytest.raises(EvaluationActionError) as excinfo:
        actions.execute(action["id"])
    assert excinfo.value.code == ERROR_NEEDS_APPROVAL

    assert actions.approve(action["id"])["status"] == "approved"
    assert actions.execute(action["id"])["status"] == "executed"
    row = ds.query("SELECT abc_class FROM items WHERE id = ?", [item_id])[0]
    assert row["abc_class"] == "B"


def test_action_execute_failure_marks_failed(ds):
    _results, result = _confirmed_result(ds, "supplier", 501, code="A3")

    def boom(_action, _actor):
        raise RuntimeError("boom")

    actions = EvaluationActionService(ds, handlers={"suspend": boom})
    action = actions.suggest(result["id"], "suspend", {"reason": "冻结"})
    actions.approve(action["id"])

    with pytest.raises(EvaluationActionError) as excinfo:
        actions.execute(action["id"])
    assert excinfo.value.code == ERROR_EXECUTE_FAILED

    failed = actions.get(action["id"])
    assert failed["status"] == "failed"
    assert failed["error_message"]
    assert "boom" in failed["error_message"]


# --------------------------------------------------------------------- 8. 动作适配器（M3）
def _make_relation(ds, party_id=101, stage="temporary"):
    return ds.insert("party_relations", {
        "party1_id": 1,
        "party2_id": party_id,
        "role": "vendor",
        "internal_mark": "external",
        "status": "active",
        "lifecycle_stage": stage,
        "temporary_valid_to": "2099-12-31",
    })


def _seed_supplier_chain(ds, party_id=101, item_id=None):
    relation_id = _make_relation(ds, party_id=party_id, stage="qualified")
    order_id = ds.insert("purchase_orders", {
        "order_no": "PO-1",
        "order_date": "2026-02-10",
        "status": "closed",
        "supplier_party_id": party_id,
        "org_id": 1,
        "purchase_org_id": 1,
        "currency_id": 1,
    })
    line_id = ds.insert("purchase_order_lines", {
        "order_id": order_id,
        "line_no": "10",
        "line_type_id": 1,
        "item_id": item_id,
        "qty": 10,
        "net_amount": 1000,
    })
    schedule_id = ds.insert("purchase_order_schedules", {
        "order_id": order_id,
        "line_id": line_id,
        "schedule_no": 1,
        "promised_date": "2026-02-15",
        "promised_qty": 10,
        "status": "confirmed",
    })
    delivery_id = ds.insert("deliveries", {
        "delivery_no": "RCV-1",
        "doc_type": "purchase_delivery",
        "direction": "inbound",
        "status": "posted",
        "from_party_id": party_id,
        "planned_date": "2026-02-14",
    })
    ds.insert("delivery_lines", {
        "delivery_id": delivery_id,
        "line_no": 1,
        "schedule_id": schedule_id,
        "item_id": item_id,
        "planned_qty": 10,
        "arrived_qty": 10,
        "rejected_qty": 1,
    })
    ds.insert("vendor_invoices", {
        "invoice_no": "VI-1",
        "document_type_id": 1,
        "document_category": "invoice",
        "direction": 1,
        "supplier_account_id": 1,
        "supplier_party_id": party_id,
        "currency_id": 1,
        "org_id": 1,
        "invoice_date": "2026-02-16",
        "status": "posted",
        "match_status": "exception",
    })
    return relation_id


def _supplier_ctx(relation_id):
    return MetricContext(
        object_type="supplier",
        period_start="2026-01-01",
        period_end="2026-03-31",
        supplier_relation_id=relation_id,
    )


def _item_ctx(item_id):
    return MetricContext(
        object_type="item",
        period_start="2026-01-01",
        period_end="2026-03-31",
        item_id=item_id,
    )


def _lifecycle_stage(ds, relation_id):
    rows = ds.query(
        "SELECT lifecycle_stage FROM party_relations WHERE id = ?",
        [relation_id])
    return rows[0]["lifecycle_stage"]


def _abc_class(ds, item_id):
    rows = ds.query("SELECT abc_class FROM items WHERE id = ?", [item_id])
    return rows[0]["abc_class"]


def test_action_catalog_covers_three_object_types(ds):
    catalog = EvaluationActionService(ds).catalog()
    assert {"suspend", "downgrade", "revoke_asl"} <= set(catalog)
    assert {"downgrade_tier", "credit_hold",
            "release_credit_hold"} <= set(catalog)
    assert {"set_abc", "set_planning_strategy"} <= set(catalog)
    assert catalog["suspend"]["target_type"] == "supplier"
    assert catalog["credit_hold"]["available"] is False
    assert catalog["credit_hold"]["unavailable_reason"]
    assert catalog["set_abc"]["required_payload"] == ["abc_class"]

    assert "suspend" in get_adapter("supplier", ds).specs()
    assert "downgrade_tier" in get_adapter("customer", ds).specs()
    assert "set_abc" in get_adapter("item", ds).specs()


def test_action_adapter_reports_missing_required_payload(ds):
    issues = get_adapter("supplier", ds).validate({
        "action_code": "revoke_asl",
        "payload": {},
    })
    assert [issue.code for issue in issues] == [ERROR_ACTION_PAYLOAD_INVALID]
    assert issues[0].field_name == "vendor_category_id"


def test_action_suggest_rejects_unavailable_code(ds):
    actions = EvaluationActionService(ds)
    with pytest.raises(EvaluationActionError) as excinfo:
        actions.suggest(1, "credit_hold", {})
    assert excinfo.value.code == ERROR_ACTION_UNAVAILABLE


def test_item_set_abc_preview_execute_rollback(ds):
    item_id = _make_item(ds, code="IT-M3-1", abc_class="A")
    _results, result = _confirmed_result(ds, "item", item_id, code="M3A")
    actions = EvaluationActionService(ds)
    action = actions.suggest(result["id"], "set_abc", {"abc_class": "B"})

    preview = actions.preview(action["id"])
    assert preview["executable"] is True
    assert preview["reversible"] is True
    assert preview["changes"]["abc_class"] == "B"

    actions.approve(action["id"])
    assert actions.execute(action["id"])["status"] == "executed"
    assert _abc_class(ds, item_id) == "B"

    rolled = actions.rollback(action["id"])
    assert _abc_class(ds, item_id) == "A"
    ref = json.loads(rolled["rollback_ref"])
    assert ref["outcome"]["changed"] is True


def test_supplier_suspend_preview_execute_rollback(ds):
    relation_id = _make_relation(ds, party_id=301, stage="temporary")
    _results, result = _confirmed_result(ds, "supplier", relation_id,
                                         code="M3S")
    actions = EvaluationActionService(ds)
    action = actions.suggest(result["id"], "suspend", {"reason": "绩效冻结"})
    assert action["mode"] == "blocking"

    preview = actions.preview(action["id"])
    assert preview["executable"] is True
    assert preview["changes"]["lifecycle_stage"] == "suspended"

    actions.approve(action["id"])
    assert actions.execute(action["id"])["status"] == "executed"
    assert _lifecycle_stage(ds, relation_id) == "suspended"

    actions.rollback(action["id"])
    assert _lifecycle_stage(ds, relation_id) == "temporary"


# --------------------------------------------------------------------- 9. 取数适配器（M3）
def test_provider_catalog_and_unknown_code(ds):
    assert set(list_providers()) == {
        "supplier.otd",
        "supplier.quality_reject_rate",
        "supplier.invoice_exception_rate",
        "item.spend",
    }
    assert set(list_providers("item")) == {"item.spend"}
    assert set(list_providers("supplier")) == {
        "supplier.otd",
        "supplier.quality_reject_rate",
        "supplier.invoice_exception_rate",
    }

    with pytest.raises(ProviderError) as excinfo:
        fetch_metric("supplier.unknown", _supplier_ctx(9001), ds)
    assert excinfo.value.code == ERROR_PROVIDER_NOT_FOUND


def test_provider_supplier_and_item_metrics(ds):
    item_id = _make_item(ds, code="IT-M3-2", abc_class="A")
    relation_id = _seed_supplier_chain(ds, party_id=101, item_id=item_id)
    ctx = _supplier_ctx(relation_id)

    otd = fetch_metric("supplier.otd", ctx, ds)
    assert otd["value"] == pytest.approx(100.0)
    assert otd["unit"] == "%"
    assert otd["as_of"] == "2026-02-14"
    assert otd["source_doc_type"] == "receipt"
    assert otd["source_doc_no"] == "RCV-1"

    reject = fetch_metric("supplier.quality_reject_rate", ctx, ds)
    assert reject["value"] == pytest.approx(10.0)
    assert reject["source_doc_type"] == "receipt"

    invoice = fetch_metric("supplier.invoice_exception_rate", ctx, ds)
    assert invoice["value"] == pytest.approx(100.0)
    assert invoice["as_of"] == "2026-02-16"
    assert invoice["source_doc_type"] == "vendor_invoice"
    assert invoice["source_doc_no"] == "VI-1"

    spend = fetch_metric("item.spend", _item_ctx(item_id), ds)
    assert spend["value"] == pytest.approx(1000.0)
    assert spend["unit"] is None
    assert spend["as_of"] == "2026-02-10"
    assert spend["source_doc_type"] == "purchase_order"
    assert spend["source_doc_no"] == "PO-1"


def test_provider_missing_data_returns_none(ds):
    item_id = _make_item(ds, code="IT-M3-3", abc_class="B")
    relation_id = _make_relation(ds, party_id=202, stage="qualified")
    ctx = _supplier_ctx(relation_id)

    for code in ("supplier.otd", "supplier.quality_reject_rate",
                 "supplier.invoice_exception_rate"):
        metric = fetch_metric(code, ctx, ds)
        assert metric["value"] is None
        assert metric["quality_flag"] == "missing"

    spend = fetch_metric("item.spend", _item_ctx(item_id), ds)
    assert spend["value"] is None
    assert spend["quality_flag"] == "missing"


def test_provider_fetch_values_skips_manual_indicators(ds):
    item_id = _make_item(ds, code="IT-M3-4", abc_class="A")
    relation_id = _seed_supplier_chain(ds, party_id=101, item_id=item_id)
    values = fetch_values([
        {"id": 1, "provider_code": "supplier.otd"},
        {"id": 2, "provider_code": None},
        {"id": 3, "provider_code": "  "},
        {"id": 4, "provider_code": "supplier.quality_reject_rate"},
    ], _supplier_ctx(relation_id), ds)
    assert sorted(values) == [1, 4]
    assert values[1]["value"] == pytest.approx(100.0)
    assert values[4]["value"] == pytest.approx(10.0)