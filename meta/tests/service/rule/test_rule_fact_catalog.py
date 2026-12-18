# -*- coding: utf-8 -*-
"""M6 事实目录与算子能力声明测试（spec-rule-model-evolution §9.6 / FR-007）。"""
from pathlib import Path

import pytest

from meta.core.rule_fact_catalog import (
    allowed_facts_for_object,
    allowed_operators,
    object_facts,
    operator_catalog,
    operators_payload,
)
from meta.core.rule_predicate import OPERATORS, normalize_operator
from meta.services.rule_fact_catalog_service import RuleFactCatalogService

pytestmark = pytest.mark.unit


def test_operator_catalog_is_derived_from_predicate():
    payload = operators_payload()
    canonical = set(allowed_operators())
    assert canonical == set(OPERATORS)
    assert payload['allowed_operators'] == sorted(OPERATORS)
    assert payload['field_type_operators']['number']
    atoms = {item['name']: item for item in payload['atoms']}
    assert {'exists', 'edge_consumed'} <= set(atoms)
    assert atoms['exists']['returns'] == 'bool'
    assert atoms['edge_consumed']['signature']

    catalog = operator_catalog()
    codes = {item['code'] for item in catalog}
    assert codes == canonical
    by_code = {item['code']: item for item in catalog}
    assert by_code['ge']['symbol'] == '>='
    assert by_code['le']['symbol'] == '<='
    assert '>=' in by_code['ge']['aliases']
    assert 'gte' in by_code['ge']['aliases']
    for item in catalog:
        assert item['symbol']
        assert item['label']
        assert isinstance(item['aliases'], list)


def test_object_facts_cover_fields_system_metrics_and_decisions():
    facts = object_facts(
        'contract_obligation',
        {'approval.expense_threshold': {'matched', 'decision'}})
    assert facts is not None
    assert facts['object_id'] == 'contract_obligation'
    by_id = {item['field_id']: item for item in facts['facts']}

    assert 'amount' in by_id
    assert by_id['amount']['source'] == 'object_field'
    assert by_id['amount']['allowed_operators']
    canonical = set(allowed_operators())
    for fact in facts['facts']:
        assert set(fact['allowed_operators']) <= canonical
        for op in fact['allowed_operators']:
            assert normalize_operator(op) == op

    assert by_id['id']['source'] in ('object_field', 'object_field_alias',
                                     'system')
    assert by_id['created_at']['source'] in ('object_field', 'system')
    decision_fact = by_id[
        'decisions.approval.expense_threshold.matched']
    assert decision_fact['source'] == 'decision'
    assert decision_fact['decision_key'] == 'approval.expense_threshold'
    assert decision_fact['allowed_operators'] == allowed_operators()

    assert 'amount' in allowed_facts_for_object('contract_obligation')
    assert object_facts('no_such_object_xyz') is None


def test_fact_catalog_service_returns_catalog_and_single_object():
    service = RuleFactCatalogService(include_decisions=False)
    full = service.get_catalog()
    assert full['total'] == len(full['objects'])
    assert full['total'] > 0
    assert full['allowed_operators'] == sorted(OPERATORS)
    assert 'field_type_operators' in full

    single = service.get_catalog('contract_obligation')
    assert single['total'] == 1
    assert single['objects'][0]['object_id'] == 'contract_obligation'

    missing = service.get_catalog('no_such_object_xyz')
    assert missing['objects'] == []
    assert missing['total'] == 0
    assert service.get_object_facts('no_such_object_xyz') is None


def test_frontend_operators_has_no_local_type_whitelist():
    root = Path(__file__).resolve().parents[4]
    operators_ts = (root / 'src' / 'composables' / 'conditionRule'
                    / 'operators.ts').read_text(encoding='utf-8')
    approval_js = (root / 'src' / 'views' / 'RuleCenter'
                   / 'approvalPolicyConditions.js').read_text(encoding='utf-8')
    assert 'baseOperatorOptions' not in operators_ts
    assert 'OPERATOR_SYMBOLS' in operators_ts
    assert "conditionRule/operators" in approval_js
    assert 'OP_ALIASES = {' not in approval_js


def test_fact_catalog_api_routes_registered():
    import meta.api.rule_center_api as api

    # Blueprint 注册前 deferred 函数不可枚举路由；直接检查模块路由声明。
    source = Path(api.__file__).read_text(encoding='utf-8')
    assert "'/fact-catalog'" in source
    assert "'/operators'" in source
    assert "'/decision-tables'" in source
    assert "'/decision-definitions'" in source
