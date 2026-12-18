# -*- coding: utf-8 -*-
"""M5 命名决策 DAG 运行期单测（spec-rule-model-evolution §9.5 / FR-006）。"""
import json

import pytest

from meta.core.decision_runtime import (
    DECISION_DEF_DISABLED,
    DECISION_DEF_NOT_FOUND,
    DECISION_DEP_CYCLE,
    DECISION_DEP_DISABLED,
    DECISION_DEP_UNKNOWN,
    DECISION_FACT_UNKNOWN,
    RULE_SET_OUTPUT_FIELDS,
    DecisionContext,
    DecisionRuntime,
    DecisionRuntimeError,
    linearize,
    normalize_definitions,
    normalize_dependencies,
    validate_definition_graph,
)
from meta.core.decision_table_compiler import compile_table, evaluate_table

pytestmark = pytest.mark.unit


def _definition(key, **extra):
    data = {
        'key': key,
        'name': key,
        'source_kind': 'decision_table',
        'source_table_code': 't_' + key.replace('.', '_'),
        'status': 'active',
    }
    data.update(extra)
    return data


def _compiled(code, decision_type, entries, object_id='demo_doc'):
    table = {
        'code': code,
        'name': code,
        'object_id': object_id,
        'decision_type': decision_type,
        'hit_policy': 'first',
        'status': 'active',
        'version': 'v1',
    }
    allowed = {'amount', 'status', 'decisions.approval.base.matched',
               'decisions.approval.base.ghost',
               'decisions.not_declared.value'}
    return compile_table(table, entries, allowed_fields=allowed)


def _entry(seq, condition, output):
    return {
        'id': seq,
        'seq': seq,
        'condition_json': json.dumps(condition, ensure_ascii=False),
        'output_json': json.dumps(output, ensure_ascii=False),
    }


class _FakeTableService:
    def __init__(self, tables):
        self.tables = tables
        self.evaluate_calls = []

    def get_compiled(self, code):
        return self.tables[code]

    def evaluate_compiled(self, compiled, record, context=None, now=None):
        code = compiled['table']['code']
        self.evaluate_calls.append(code)
        return evaluate_table(compiled, record, context=context, now=now)


def _base_tables():
    base = _compiled(
        't_approval_base', 'validation',
        [_entry(1, {'field': 'amount', 'op': '>=', 'value': 100},
                {'severity': 'info', 'message': '基础检查通过',
                 'code': 'BASE_OK'})])
    root = _compiled(
        't_approval_expense_threshold', 'validation',
        [_entry(1, {
            'logic': 'and',
            'children': [
                {'field': 'decisions.approval.base.matched',
                 'op': 'eq', 'value': True},
                {'field': 'amount', 'op': '>=', 'value': 500},
            ],
        }, {'severity': 'error', 'message': '需要审批',
            'code': 'APPROVAL_REQUIRED'})])
    return {'t_approval_base': base,
            't_approval_expense_threshold': root}


def test_linearize_is_deterministic_topological_order():
    keys = ['approval.e', 'approval.d', 'approval.c', 'approval.b',
            'approval.a']
    definitions = normalize_definitions(
        [_definition(key) for key in keys])
    deps = normalize_dependencies({
        'approval.b': ['approval.a'],
        'approval.c': ['approval.a'],
        'approval.d': ['approval.c', 'approval.b'],
    })

    order = linearize(definitions, deps, allow_statuses=('active',))

    assert order == ['approval.a', 'approval.b', 'approval.c',
                     'approval.d', 'approval.e']
    assert validate_definition_graph(
        [_definition(key) for key in keys],
        {'approval.b': ['approval.a'], 'approval.c': ['approval.a'],
         'approval.d': ['approval.c', 'approval.b']},
    ) == order


def test_linearize_static_errors():
    definitions = normalize_definitions(
        [_definition('a'), _definition('b')])

    with pytest.raises(DecisionRuntimeError) as exc:
        linearize(definitions, normalize_dependencies({'a': ['ghost']}))
    assert exc.value.code == DECISION_DEP_UNKNOWN

    with pytest.raises(DecisionRuntimeError) as exc:
        linearize(definitions, normalize_dependencies({'a': ['a']}))
    assert exc.value.code == DECISION_DEP_CYCLE

    with pytest.raises(DecisionRuntimeError) as exc:
        linearize(definitions, normalize_dependencies(
            {'a': ['b'], 'b': ['a']}))
    assert exc.value.code == DECISION_DEP_CYCLE

    disabled = normalize_definitions(
        [_definition('a'), _definition('b', status='inactive')])
    with pytest.raises(DecisionRuntimeError) as exc:
        linearize(disabled, normalize_dependencies({'a': ['b']}))
    assert exc.value.code == DECISION_DEP_DISABLED


def test_runtime_evaluates_dependency_and_reads_controlled_fact():
    tables = _base_tables()
    fake = _FakeTableService(tables)
    runtime = DecisionRuntime(
        definitions=[_definition('approval.base'),
                     _definition('approval.expense_threshold')],
        dependencies={'approval.expense_threshold': ['approval.base']},
        table_service=fake)

    record = {'amount': 600}
    dc = DecisionContext()
    result = runtime.evaluate(
        'approval.expense_threshold', record, decision_context=dc)

    assert result['ok'] is True
    assert result['matched'] is True
    assert result['decision'] == 'blocked'
    assert result['outputs']['code'] == 'APPROVAL_REQUIRED'
    assert result['results']['approval.base']['matched'] is True
    assert fake.evaluate_calls == ['t_approval_base',
                                   't_approval_expense_threshold']

    # 请求级缓存：同一 DecisionContext 不重复求值
    again = runtime.evaluate(
        'approval.expense_threshold', record, decision_context=dc)
    assert again['matched'] is True
    assert fake.evaluate_calls == ['t_approval_base',
                                   't_approval_expense_threshold']
    assert again['evaluated'] == []


def test_runtime_unknown_fact_returns_unmatched_with_code():
    base = _compiled(
        't_approval_base', 'validation',
        [_entry(1, {'field': 'amount', 'op': '>=', 'value': 100},
                {'severity': 'info', 'message': 'ok', 'code': 'BASE_OK'})])
    root = _compiled(
        't_approval_expense_threshold', 'validation',
        [_entry(1, {'field': 'decisions.approval.base.ghost',
                    'op': 'eq', 'value': 1},
                {'severity': 'error', 'message': 'x', 'code': 'X'})])
    root_unknown_key = _compiled(
        't_approval_expense_threshold', 'validation',
        [_entry(1, {'field': 'decisions.not_declared.value',
                    'op': 'eq', 'value': 1},
                {'severity': 'error', 'message': 'x', 'code': 'X'})])
    fake = _FakeTableService({
        't_approval_base': base,
        't_approval_expense_threshold': root,
    })
    runtime = DecisionRuntime(
        definitions=[_definition('approval.base'),
                     _definition('approval.expense_threshold')],
        dependencies={'approval.expense_threshold': ['approval.base']},
        table_service=fake)
    result = runtime.evaluate('approval.expense_threshold', {'amount': 600})
    assert result['matched'] is False
    assert result['unmatched_reason'] == DECISION_FACT_UNKNOWN
    assert any(item['code'] == DECISION_FACT_UNKNOWN
               for item in result['warnings'])

    fake2 = _FakeTableService({
        't_approval_base': base,
        't_approval_expense_threshold': root_unknown_key,
    })
    runtime2 = DecisionRuntime(
        definitions=[_definition('approval.base'),
                     _definition('approval.expense_threshold')],
        dependencies={'approval.expense_threshold': ['approval.base']},
        table_service=fake2)
    result2 = runtime2.evaluate('approval.expense_threshold', {'amount': 600})
    assert result2['matched'] is False
    assert result2['unmatched_reason'] == DECISION_FACT_UNKNOWN


def test_runtime_error_codes_for_missing_disabled_and_cycles():
    fake = _FakeTableService(_base_tables())

    runtime_missing_key = DecisionRuntime(
        definitions=[_definition('approval.base')], table_service=fake)
    with pytest.raises(DecisionRuntimeError) as exc:
        runtime_missing_key.evaluate('nope', {'amount': 1})
    assert exc.value.code == DECISION_DEF_NOT_FOUND

    runtime_disabled_root = DecisionRuntime(
        definitions=[_definition('approval.base', status='inactive')],
        table_service=fake)
    with pytest.raises(DecisionRuntimeError) as exc:
        runtime_disabled_root.evaluate('approval.base', {'amount': 1})
    assert exc.value.code == DECISION_DEF_DISABLED

    runtime_unknown_dep = DecisionRuntime(
        definitions=[_definition('approval.base')],
        dependencies={'approval.base': ['ghost']},
        table_service=fake)
    with pytest.raises(DecisionRuntimeError) as exc:
        runtime_unknown_dep.evaluate('approval.base', {'amount': 1})
    assert exc.value.code == DECISION_DEP_UNKNOWN

    runtime_disabled_dep = DecisionRuntime(
        definitions=[_definition('approval.base', status='inactive'),
                     _definition('approval.expense_threshold')],
        dependencies={'approval.expense_threshold': ['approval.base']},
        table_service=fake)
    with pytest.raises(DecisionRuntimeError) as exc:
        runtime_disabled_dep.evaluate('approval.expense_threshold',
                                      {'amount': 1})
    assert exc.value.code == DECISION_DEP_DISABLED


def test_declared_output_fields_for_rule_set_and_table():
    table_compiled = _base_tables()['t_approval_base']
    fake = _FakeTableService({'t_approval_base': table_compiled})
    runtime = DecisionRuntime(
        definitions=[
            _definition('approval.base'),
            _definition(
                'approval.valid',
                source_kind='rule_set',
                source_table_code=None,
                source_object_id='demo_doc',
                source_rule_type='validation'),
        ],
        table_service=fake)

    fields = runtime.declared_output_fields('approval.base')
    assert {'matched', 'decision', 'ok', 'findings', 'code',
            'severity', 'message'} <= fields
    assert runtime.declared_output_fields('approval.valid') == \
        set(RULE_SET_OUTPUT_FIELDS['validation'])


def test_approval_conditions_can_read_named_decision_outputs():
    from meta.services.document_approval_service import DocumentApprovalResolver

    decision_context = DecisionContext()
    decision_context.set('approval.expense_threshold', {
        'matched': True,
        'decision': 'applied',
        'required': True,
    })
    resolver = DocumentApprovalResolver._decision_resolver(decision_context)
    assert resolver(
        'decisions.approval.expense_threshold.required') is True
    assert resolver('decisions.approval.expense_threshold.missing') is None

    conditions = [{
        'field_id': 'decisions.approval.expense_threshold.required',
        'operator': '=',
        'value': True,
    }]
    assert DocumentApprovalResolver._conditions_hold(
        None, {}, conditions, context={'decision_resolver': resolver}) is True
    assert DocumentApprovalResolver._conditions_hold(
        None, {}, conditions) is False
