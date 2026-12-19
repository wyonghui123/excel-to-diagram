# -*- coding: utf-8 -*-
"""M6 规则模型审计工具测试（spec-rule-model-evolution §9.7 / FR-007）。"""
import json
from pathlib import Path

import pytest

from meta.tools import rule_model_audit as audit

pytestmark = pytest.mark.unit


def test_audit_selected_checks_pass():
    report = audit.run_audit([
        'fact_catalog', 'capabilities', 'explain_decision',
        'overlap', 'frontend_operators', 'metadata_consistency',
    ])
    codes = {item['code'] for item in report['findings']}
    assert 'FACT_OPERATOR_UNKNOWN' not in codes
    assert 'SCENARIO_REASON_MISSING' not in codes
    assert 'EXPLAIN_ENVELOPE_INVALID' not in codes
    assert 'FRONTEND_WHITELIST_COPY' not in codes
    assert report['summary']['error_count'] == 0
    assert report['summary']['warning_count'] == 0
    assert isinstance(report['overlaps'], list)
    matrix = {(item['kind'], item['name']): item
              for item in report['capability_matrix']}
    assert ('scenario', 'decision_table') in matrix
    assert ('scenario', 'decision_definition') in matrix
    assert ('source', 'decision_table') in matrix
    assert isinstance(report['decision_table_vectors'], list)
    counts = report['counts']
    assert counts['objects'] > 0
    assert counts['rules'] > 0
    assert 'missing_governance_fields' in counts
    assert 'unmapped_carriers' in counts


def test_audit_cli_writes_json_and_exit_code(tmp_path):
    out = tmp_path / 'audit.json'
    code = audit.main([
        '--checks', 'fact_catalog,explain_decision,frontend_operators',
        '--out', str(out),
    ])
    assert code == 0
    payload = json.loads(out.read_text(encoding='utf-8'))
    assert payload['ok'] is True
    assert payload['checks'] == [
        'fact_catalog', 'explain_decision', 'frontend_operators']
    assert payload['summary']['error_count'] == 0


def test_audit_decision_table_vectors_build_from_compiled_table(monkeypatch):
    from meta.core.decision_table_compiler import compile_table

    compiled = compile_table(
        {'code': 'vector_table', 'name': '向量表', 'object_id': 'demo',
         'decision_type': 'validation', 'hit_policy': 'first',
         'status': 'active'},
        [{'id': 1, 'seq': 1,
          'condition_json': '{"field":"amount","op":"ge","value":100}',
          'output_json': '{"severity":"error","message":"over",'
                         '"code":"VECTOR"}'}],
        allowed_fields={'amount'})

    class _FakeService:
        def __init__(self, data_source=None):
            pass

        def list_tables(self, status=None):
            return [{'code': 'vector_table', 'status': 'active'}]

        def get_compiled(self, code):
            return compiled

    import meta.services.decision_table_service as table_service_mod

    monkeypatch.setattr(
        table_service_mod, 'DecisionTableService', _FakeService)
    vectors = audit._decision_table_vectors()
    assert len(vectors) == 2
    assert vectors[0]['table_code'] == 'vector_table'
    assert {item['expected'] for item in vectors} == {'hit', 'miss'}


def test_audit_unknown_check_is_error(tmp_path):
    out = tmp_path / 'audit_bad.json'
    code = audit.main([
        '--checks', 'no_such_check', '--out', str(out),
    ])
    assert code == 1
    payload = json.loads(out.read_text(encoding='utf-8'))
    assert payload['ok'] is False
    assert any(item['code'] == 'CHECK_UNKNOWN'
               for item in payload['findings'])


# --- P2 PG 兼容（批 49）: 默认租户上下文，避免 TENANT_REQUIRE_CONTEXT 失败 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


# --- P2 PG 兼容（批 49）: 绑定用例级 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(autouse=True)
def _p2_bind_pg_ds(tmp_path):
    from meta.tests import test_db_support as _p2_tds
    if _p2_tds.current_backend() != 'sqlite':
        _p2_tds.make_ds(tmp_path, 'bind.db')
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
