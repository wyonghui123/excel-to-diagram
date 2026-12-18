# -*- coding: utf-8 -*-
"""M8 单一事实/元数据模型驱动契约测试（spec-rule-model §14）。"""
from pathlib import Path

import pytest

from meta.core import condition_parser, rule_fact_catalog, rule_predicate
from meta.core.decision_table_compiler import (
    MVP_DECISION_TYPES,
    VALIDATION_OUTPUT_SEVERITIES,
)
from meta.core.rule_decisions import (
    DECISION_TABLE_DECISION_TYPES,
    DECISION_TABLE_OUTPUT_SEVERITIES,
    DECISION_TYPE_NAMES,
    DECISION_TYPES,
    VALID_SEVERITIES,
)
from meta.core.rule_targets import RULE_TARGETS
from meta.core.schema_metadata import business_value_fields, schema_field_names
from meta.services.rule_config_publish_service import RuleConfigPublishService

pytestmark = pytest.mark.unit


def test_operator_specs_are_single_source_and_catalog_matches():
    rp = rule_predicate
    codes = {spec.code for spec in rp.OPERATOR_SPECS}
    assert frozenset(codes) == rp.OPERATORS
    assert set(rp.OPERATOR_ALIASES.values()) == codes
    assert rp.OPERATOR_SYMBOLS == {s.code: s.symbol for s in rp.OPERATOR_SPECS}
    assert rp.OPERATOR_LABELS == {s.code: s.label for s in rp.OPERATOR_SPECS}
    for spec in rp.OPERATOR_SPECS:
        assert spec.code in rp.OPERATOR_ALIASES
        assert spec.aliases
    catalog = rp.operator_catalog()
    assert {item['code'] for item in catalog} == codes
    by_code = {item['code']: item for item in catalog}
    assert by_code['ge']['symbol'] == '>='
    assert 'gte' in by_code['ge']['aliases']
    assert rule_fact_catalog.operator_catalog() == catalog
    assert rule_fact_catalog.OPERATOR_SYMBOLS is rp.OPERATOR_SYMBOLS
    assert rule_fact_catalog.OPERATOR_LABELS is rp.OPERATOR_LABELS


def test_field_type_operator_matrix_owner_and_parser_delegate():
    rp = rule_predicate
    matrix = rp.field_type_operators_map()
    assert matrix['number'] == list(rp.FIELD_TYPE_OPERATORS['number'])
    assert matrix['integer'] == matrix['number']
    assert matrix['datetime'] == matrix['date']
    assert matrix['text'] == ['like']
    assert 'not_a_type' not in matrix

    for field_type in ('number', 'integer', 'date', 'datetime', 'boolean',
                       'text', 'string', 'enum', 'not_a_type'):
        ops = condition_parser.allowed_operators_for(field_type)
        assert ops == list(rp.operators_for_field_type(field_type))
        assert ops
        assert set(ops) <= rp.OPERATORS
        assert all(op == rp.normalize_operator(op) for op in ops)
    assert condition_parser.allowed_operators_for('not_a_type') == \
        list(rp.FIELD_TYPE_OPERATORS['string'])
    assert condition_parser.allowed_operators_for('not_a_type') != sorted(
        rp.OPERATORS)
    assert 'is_null' not in condition_parser.allowed_operators_for('number')

    assert condition_parser.validate_operator('number', '>=')
    assert condition_parser.validate_operator('number', 'gte')
    assert not condition_parser.validate_operator('number', 'like')
    assert condition_parser.validate_operator('number', 'is null')
    # legacy NOT LIKE 仅作为读/旧数据适配兼容，不进入规则模型能力矩阵
    assert condition_parser.validate_operator('text', 'NOT LIKE')
    assert not condition_parser.validate_operator('number', 'NOT LIKE')

    payload = rule_fact_catalog.operators_payload()
    expected = {k: list(v) for k, v in matrix.items()}
    assert payload['field_type_operators'] == expected
    assert payload['operators'] == rp.operator_catalog()
    assert rule_fact_catalog._allowed_for_type('text') == ['like']


def test_frontend_operators_are_metadata_driven_and_generated_fresh():
    root = Path(__file__).resolve().parents[4]
    operators_ts = (root / 'src' / 'composables' / 'conditionRule'
                    / 'operators.ts').read_text(encoding='utf-8')
    generated = (root / 'src' / 'composables' / 'conditionRule'
                 / 'operatorCatalog.generated.ts').read_text(encoding='utf-8')
    assert 'GENERATED_OPERATOR_CATALOG' in operators_ts
    assert 'setOperatorCatalog' in operators_ts
    assert '大于等于' not in operators_ts
    assert '不等于' not in operators_ts
    assert '小于等于' not in operators_ts
    assert 'OPERATORS_BY_FIELD_TYPE' not in operators_ts
    from meta.tools.gen_operator_catalog import render
    assert generated == render()
    parser_src = Path(condition_parser.__file__).read_text(encoding='utf-8')
    assert 'OPERATORS_BY_FIELD_TYPE = {' not in parser_src
    catalog_src = Path(rule_fact_catalog.__file__).read_text(encoding='utf-8')
    assert 'OPERATOR_LABELS: Dict' not in catalog_src


def test_decision_table_sub_vocab_owned_by_rule_decisions():
    assert MVP_DECISION_TYPES == DECISION_TABLE_DECISION_TYPES
    assert VALIDATION_OUTPUT_SEVERITIES == DECISION_TABLE_OUTPUT_SEVERITIES
    assert set(MVP_DECISION_TYPES) <= DECISION_TYPE_NAMES
    assert set(MVP_DECISION_TYPES) <= set(DECISION_TYPES)
    assert set(DECISION_TABLE_OUTPUT_SEVERITIES) <= VALID_SEVERITIES
    assert 'tech_debt' not in DECISION_TABLE_OUTPUT_SEVERITIES


def test_tbd5_hit_policy_vocab_has_no_priority_or_collect():
    from meta.core.rule_hit_policy import HIT_POLICIES, ORDER_BY, validate_hit_policy

    assert HIT_POLICIES == ('first', 'all', 'unique')
    assert ORDER_BY == (
        'priority DESC', 'effective_from DESC', 'id DESC')
    assert validate_hit_policy('priority')
    assert validate_hit_policy('collect')
    from meta.core.decision_table_compiler import validate_table
    report = validate_table(
        {'code': 't', 'object_id': 'contract_obligation',
         'decision_type': 'validation', 'hit_policy': 'collect'},
        [{'seq': 1, 'condition': {'field': 'amount', 'op': 'ge',
                                  'value': 1},
          'output': {'severity': 'error', 'message': 'x',
                     'disposition': 'block', 'code': 'X'}}],
        allowed_fields=['amount'])
    assert any('hit_policy' in item for item in report['errors'])


def test_rule_target_fields_are_derived_from_schema_metadata():
    expected = {
        'decision_table': ('decision_table', 'code'),
        'decision_definition': ('decision_definition', 'key'),
    }
    for target, (schema, natural_key) in expected.items():
        spec = RULE_TARGETS[target]
        assert spec['schema'] == schema
        assert spec['natural_key'] == natural_key
        assert spec['value_fields'] == business_value_fields(
            schema, natural_key=natural_key)
        assert set(spec['value_fields']) <= set(schema_field_names(schema))

    service = RuleConfigPublishService(data_source=None)
    table_header = service._normalize_decision_header(
        'decision_table',
        {'code': 'demo_table', 'name': 'Demo', 'object_id': 'demo',
         'decision_type': 'validation'})
    assert set(table_header) == {
        'code', *RULE_TARGETS['decision_table']['value_fields']}
    assert table_header['hit_policy'] == 'first'
    assert table_header['previous_ids'] is None

    def_header = service._normalize_decision_header(
        'decision_definition',
        {'key': 'demo.decision', 'name': 'Demo', 'source_kind': 'rule_set'})
    assert set(def_header) == {
        'key', *RULE_TARGETS['decision_definition']['value_fields']}
    assert def_header['source_table_code'] is None
