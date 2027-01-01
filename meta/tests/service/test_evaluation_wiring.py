# -*- coding: utf-8 -*-
"""[SASS B4 2026-12-29] 评估域接线验收（SS-05 / D-SS-4）。

覆盖：
  1. 3 条评估菜单登记到 init_menu_permissions.system_menus；
  2. 6 个带 transitions 的评估对象 action_runtime 全覆盖；
  3. 通用动作路径跑通 template publish → plan create → run → score →
     submit → approve → close；
  4. evaluation_plan_subject 非法 object_type 返回领域错误而非未捕获异常；
  5. 供应商分级绩效等级消费 evaluation_result 确认结果。
"""
# ALLOW_SQLITE_SYNTAX: 全 schema SQLite 临时库 + SQLiteAdapter 验证（已登记 SQLITE_ONLY_TESTS）
from __future__ import annotations

import glob
import importlib
import os
import re
import shutil
import sqlite3
from datetime import date

import yaml

import pytest

from meta.core.key_template_engine import _CREATE_TABLE_SQL
from meta.core.sql_adapters import SQLiteAdapter
from meta.services import supplier_segmentation_service as segmentation
from meta.services.evaluation_action_adapters import get_adapter
from meta.services.evaluation_plan_service import (
    ERROR_SUBJECT_OBJECT_INVALID,
    EvaluationPlanError,
    EvaluationPlanService,
)
from meta.services.evaluation_result_service import EvaluationResultService
from meta.services.evaluation_scoring_service import EvaluationScoringService
from meta.services.evaluation_template_service import EvaluationTemplateService
from meta.services.supplier_segmentation_service import (
    SupplierSegmentationService,
)
from meta.tests.shared.schema_subset import _load

pytestmark = pytest.mark.unit

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
_INIT_MENU = os.path.join(
    _REPO_ROOT, 'meta', 'scripts', 'init_menu_permissions.py')

_EVALUATION_ACTIONS = {
    'evaluation_template': ('publish', 'retire'),
    'evaluation_plan': (
        'run', 'score', 'submit', 'approve', 'close', 'cancel'),
    'evaluation_plan_subject': ('score', 'submit', 'complete', 'skip'),
    'evaluation_result': ('confirm', 'supersede'),
    'evaluation_adjustment': ('approve', 'reject', 'expire'),
    'evaluation_action': ('approve', 'execute', 'fail', 'reject', 'expire'),
}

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
    conn = _tds.new_compat_conn('wiring.db', tmp_path=tmp_path)
    create_tables(conn, [t for t in _EVAL_TABLES if t != 'audit_logs'])
    create_audit_logs(conn)
    if _p2_db.resolve_test_backend() == _p2_db.BACKEND_PG:
        conn.execute('ALTER TABLE audit_logs ALTER COLUMN object_id TYPE TEXT')
        conn.execute(
            'ALTER TABLE evaluation_actions ALTER COLUMN rollback_ref TYPE TEXT')
    conn.executescript(_EXTRA_DDL)
    conn.commit()
    yield _tds.CompatSchemaDS(conn)


# ── 1. 菜单登记 ──

def test_three_evaluation_menus_declared_in_system_menus():
    with open(_INIT_MENU, encoding='utf-8') as stream:
        source = stream.read()
    for code in ('evaluation-templates', 'evaluation-plans',
                 'evaluation-results'):
        assert ("'menu_code': '%s'" % code) in source, code


def test_yaml_menu_declarations_apply_without_error():
    from meta.scripts.init_menu_permissions import (
        _apply_yaml_menu_declarations,
    )

    codes = []
    for path in sorted(glob.glob(os.path.join(
            _REPO_ROOT, 'meta', 'schemas', '*.yaml'))):
        with open(path, encoding='utf-8') as stream:
            raw = yaml.safe_load(stream) or {}
        code = ((raw.get('ui_view_config') or {}).get('menu') or {}).get(
            'code')
        if code:
            codes.append(code)
    assert {'evaluation-templates', 'evaluation-plans',
            'evaluation-results'}.issubset(set(codes))
    entries = [{'menu_code': code} for code in codes]
    _apply_yaml_menu_declarations(entries)
    by_code = {item['menu_code']: item for item in entries}
    assert by_code['evaluation-templates']['sort_order'] == 80
    assert by_code['evaluation-templates']['parent_menu'] == 'master-data'
    assert by_code['evaluation-plans']['sort_order'] == 81
    assert by_code['evaluation-results']['sort_order'] == 82


# ── 2. action_runtime 全覆盖 ──

def test_all_evaluation_transitions_bound_to_action_runtime():
    from meta.core.action_runtime_loader import load_declarations

    declared = {item.action_ref: item for item in load_declarations()}
    for object_id, actions in _EVALUATION_ACTIONS.items():
        for action in actions:
            ref = '%s.%s' % (object_id, action)
            assert ref in declared, ref
            spec = declared[ref].service_spec()
            assert spec and spec.get('method'), ref
            assert spec.get('arg_map', {}).get('actor') == '{actor}', ref
            module_path, _sep, class_name = str(spec['service']).partition(':')
            module = importlib.import_module(module_path)
            service_cls = getattr(module, class_name)
            assert callable(getattr(service_cls, spec['method'], None)), ref


# ── 3. 通用动作路径 ──

def _runtime_handler(action_ref):
    from meta.core.action_runtime_loader import load_declarations
    from meta.core.service_action import make_handler

    declaration = {item.action_ref: item
                   for item in load_declarations()}[action_ref]
    return make_handler(declaration.object_type, declaration.action_ref,
                        declaration.service_spec())


def _indicator(indicator_id, code, weight):
    return {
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


def _template_payload(code, object_type="item"):
    return {
        "code": code,
        "name": code,
        "object_type": object_type,
        "scoring_policy": {"weight_scale": "percent"},
        "indicators": [_indicator(1, "A", 60), _indicator(2, "B", 40)],
    }


def test_generic_action_path_template_publish_and_plan_lifecycle(
        ds, monkeypatch):
    from meta.core import action_audit
    monkeypatch.setattr(action_audit, 'resolve_action_data_source',
                        lambda: ds)

    templates = EvaluationTemplateService(ds)
    template = templates.create(_template_payload("WPL"))
    assert template["status"] == "draft"

    published = _runtime_handler('evaluation_template.publish')(
        {'id': template['id'], 'actor': 'tester'}, None)
    assert published['success'] is True
    assert templates.get(template['id'])['status'] == 'active'

    plans = EvaluationPlanService(ds)
    plan = plans.create({
        "code": "WPL-1",
        "name": "WPL-1",
        "template_id": template["id"],
        "scope_type": "selected",
        "period_start": "2026-01-01",
        "period_end": "2026-03-31",
        "subjects": [{"item_id": 1}],
    })
    assert plan["status"] == "draft"

    for action, expected in (('run', 'running'), ('score', 'scoring'),
                             ('submit', 'reviewing'),
                             ('approve', 'approved'), ('close', 'closed')):
        result = _runtime_handler('evaluation_plan.%s' % action)(
            {'id': plan['id'], 'actor': 'tester'}, None)
        assert result['success'] is True, action
        assert plans.get(plan['id'])['status'] == expected, action


# ── 4. 非法 object_type 领域错误 ──

def test_subject_invalid_object_type_is_domain_error(ds, monkeypatch):
    templates = EvaluationTemplateService(ds)
    template = templates.publish(
        templates.create(_template_payload("WOBJ"))["id"])
    plans = EvaluationPlanService(ds)
    plan = plans.create({
        "code": "WOBJ-1",
        "name": "WOBJ-1",
        "template_id": template["id"],
        "scope_type": "selected",
        "period_start": "2026-01-01",
        "period_end": "2026-03-31",
        "subjects": [{"item_id": 1}],
    })
    subject = plans.list_subjects(plan["id"])[0]
    from meta.services import evaluation_action_adapters as adapters

    def _unknown_adapter(object_type, data_source):
        raise adapters.ActionAdapterError(
            adapters.ERROR_ACTION_TARGET_INVALID,
            '未知目标对象类型: %s' % object_type, 'target_type')

    monkeypatch.setattr(adapters, 'get_adapter', _unknown_adapter)

    with pytest.raises(EvaluationPlanError) as error:
        plans.transition_subject(subject['id'], 'score', actor='tester')
    assert error.value.code == ERROR_SUBJECT_OBJECT_INVALID
    assert error.value.field_name == 'object_type'
    with pytest.raises(adapters.ActionAdapterError):
        get_adapter('unknown_type', ds)


# ── 5. 绩效等级消费评估结果 ──

def test_supplier_segmentation_consumes_confirmed_evaluation(ds):
    relation_id = ds.insert("party_relations", {
        "party1_id": 1,
        "party2_id": 991,
        "role": "vendor",
        "internal_mark": "external",
        "status": "active",
        "lifecycle_stage": "qualified",
    })
    templates = EvaluationTemplateService(ds)
    template = templates.publish(
        templates.create(_template_payload("WSEG", object_type="supplier"))["id"])
    plans = EvaluationPlanService(ds)
    plan = plans.create({
        "code": "WSEG-1",
        "name": "WSEG-1",
        "template_id": template["id"],
        "scope_type": "selected",
        "period_start": "2026-01-01",
        "period_end": "2026-03-31",
        "subjects": [{"supplier_relation_id": relation_id}],
    })
    subject = plans.list_subjects(plan["id"])[0]
    scoring = EvaluationScoringService(ds)
    indicators = scoring.list_indicators(template["id"])
    scoring.save_scores(subject["id"], indicators, {
        indicators[0]["id"]: 80,
        indicators[1]["id"]: 40,
    })
    results = EvaluationResultService(ds)
    result = results.compute(subject["id"])
    results.confirm(result["id"])

    segmentation_service = SupplierSegmentationService(ds)
    segmentation_result = segmentation_service.get_segmentation(
        relation_id, as_of=date(2026, 4, 1))
    performance = segmentation_result["performance"]
    assert performance is not None
    assert performance["result_id"] == result["id"]
    assert performance["period_end"] == "2026-03-31"
    assert performance["normalized_score"] == pytest.approx(
        result["total_score"])
    assert segmentation.VERSION == segmentation_result["version"]


def test_supplier_segmentation_performance_none_without_result(ds):
    relation_id = ds.insert("party_relations", {
        "party1_id": 1,
        "party2_id": 992,
        "role": "vendor",
        "internal_mark": "external",
        "status": "active",
        "lifecycle_stage": "qualified",
    })
    segmentation_result = SupplierSegmentationService(ds).get_segmentation(
        relation_id, as_of=date(2026, 4, 1))
    assert segmentation_result["performance"] is None
