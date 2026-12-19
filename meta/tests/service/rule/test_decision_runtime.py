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


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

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


def test_rule_set_source_filters_by_rule_type_and_maps_outputs(monkeypatch):
    from types import SimpleNamespace
    from meta.core import rule_provider as provider_mod

    class _FakeRule:
        def __init__(self, rule_type, rule_key):
            self.rule_type = rule_type
            self.rule_key = rule_key
            self.id = rule_key

    validation_rule = _FakeRule('validation', 'rule:vr:1')
    compute_rule = _FakeRule('compute', 'rule:cr:1')
    seen = {}

    class _FakeProvider:
        def get_enabled_rules(self, meta_object):
            return [validation_rule, compute_rule]

    class _FakeEngine:
        def validate(self, proxy, data):
            seen['rules'] = list(proxy.rules)
            return SimpleNamespace(results=[SimpleNamespace(rule_key='rule:vr:1')])

    monkeypatch.setattr(
        provider_mod, 'get_rule_provider', lambda *a, **k: _FakeProvider())
    runtime = DecisionRuntime(
        definitions=[_definition(
            'approval.valid',
            source_kind='rule_set',
            source_table_code=None,
            source_object_id='contract_obligation',
            source_rule_type='validation')],
        rule_engine=_FakeEngine())

    result = runtime.evaluate('approval.valid', {'amount': 10})

    assert result['matched'] is True
    assert result['outputs']['findings'] == [{'rule_key': 'rule:vr:1'}]
    assert seen['rules'] == [validation_rule]
    assert runtime.declared_output_fields('approval.valid') == \
        set(RULE_SET_OUTPUT_FIELDS['validation'])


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


def test_integration_route_outputs_resolve_as_controlled_facts():
    route = _compiled(
        't_approval_route', 'integration_route',
        [_entry(1, {'field': 'amount', 'op': '>=', 'value': 100},
                {'decision': 'route', 'rule_key': 'expense_route',
                 'targets': [{'connection': 'erp', 'endpoint': '/push'}],
                 'payload_keys': ['id'], 'failure_action': 'notify',
                 'explain': [{'factor': 'amount', 'value': 150}]})])
    root = compile_table(
        {
            'code': 't_approval_expense_threshold',
            'name': 'root', 'object_id': 'demo_doc',
            'decision_type': 'validation', 'hit_policy': 'first',
            'status': 'active', 'version': 'v1',
        },
        [_entry(1, {'field': 'decisions.approval.route.rule_key',
                    'op': 'eq', 'value': 'expense_route'},
                {'severity': 'error', 'message': 'routed',
                 'code': 'ROUTED'})],
        allowed_fields={'amount', 'decisions.approval.route.rule_key'})
    fake = _FakeTableService({
        't_approval_route': route,
        't_approval_expense_threshold': root,
    })
    runtime = DecisionRuntime(
        definitions=[_definition(
            'approval.route',
            source_table_code='t_approval_route'),
            _definition('approval.expense_threshold')],
        dependencies={'approval.expense_threshold': ['approval.route']},
        table_service=fake)
    result = runtime.evaluate('approval.expense_threshold', {'amount': 150})
    assert result['matched'] is True
    assert result['decision'] == 'blocked'
    assert result['results']['approval.route']['rule_key'] == 'expense_route'
    assert result['outputs']['findings'][0]['code'] == 'ROUTED'


def test_decision_service_facade_reuses_request_context():
    tables = _base_tables()
    fake = _FakeTableService(tables)
    from meta.core.decision_runtime import DecisionService

    service = DecisionService()
    service.runtime = DecisionRuntime(
        definitions=[_definition('approval.base'),
                     _definition('approval.expense_threshold')],
        dependencies={'approval.expense_threshold': ['approval.base']},
        table_service=fake)
    dc = DecisionContext()
    results = service.evaluate_many(
        ['approval.base', 'approval.expense_threshold'],
        {'amount': 600}, context=dc)
    assert results['approval.base']['matched'] is True
    assert results['approval.expense_threshold']['matched'] is True
    assert fake.evaluate_calls == ['t_approval_base',
                                   't_approval_expense_threshold']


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


def test_dry_run_approval_reads_decision_snapshot(monkeypatch):
    from meta.core import approval_meta_loader
    from meta.core.rule_dry_run import dry_run_approval

    monkeypatch.setattr(
        approval_meta_loader, 'get_approval_meta',
        lambda object_type: {'table': 'approval_policies',
                             'amount_fields': ['amount']})
    policy = {
        'id': 1, 'code': 'EXPENSE_APPROVAL', 'status': 'active',
        'scope_bo': 'contract_obligation', 'trigger_action': 'submit',
        'conditions': [{
            'field_id': 'decisions.approval.expense_threshold.required',
            'operator': '=', 'value': True,
        }],
        'steps': [{'order': 1, 'min_amount': 0, 'max_amount': None}],
    }
    result = dry_run_approval(
        'contract_obligation', {'amount': 100}, policies=[policy],
        decision_context={'approval.expense_threshold': {'required': True}})
    assert result['required'] is True
    assert result['policy_code'] == 'EXPENSE_APPROVAL'
    assert result['conditions_explain'][0]['passed'] is True

    miss = dry_run_approval(
        'contract_obligation', {'amount': 100}, policies=[policy],
        decision_context={'approval.expense_threshold': {'required': False}})
    assert miss['required'] is False


def test_dry_run_decision_definition_requires_dependency_snapshot():
    from meta.core.rule_dry_run import dry_run_decision_definition

    missing = dry_run_decision_definition(None, {'amount': 1})
    assert missing['ok'] is False
    assert missing['status'] == 'missing_context'
    assert missing['dry_run'] is True
    assert missing['required'] == ['decision_definition']

    no_defs = dry_run_decision_definition({'key': 'approval.valid'}, {})
    assert no_defs['status'] == 'missing_context'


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
