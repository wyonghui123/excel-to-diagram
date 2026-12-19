# -*- coding: utf-8 -*-
"""M4 决策表编译器单测（spec-rule-model-evolution §9.4 / FR-005）。"""
import json

import pytest

from meta.core.decision_table_compiler import (
    DecisionTableCompileError,
    DecisionTableError,
    canonical_json,
    compile_table,
    evaluate_table,
    parse_json_field,
    serialize_evaluation,
    validate_table,
)
from meta.core.rule_decisions import (
    DefaultDecision,
    IntegrationRouteDecision,
    ValidationDecision,
)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

TABLE = {
    'code': 'expense_limit_check',
    'name': '费用限额校验',
    'object_id': 'demo_doc',
    'decision_type': 'validation',
    'hit_policy': 'first',
    'status': 'draft',
    'version': 'v1',
}

FIELDS = {'amount', 'status', 'note'}


def _entry(seq, condition, output, **extra):
    row = {
        'id': seq,
        'seq': seq,
        'condition_json': json.dumps(condition, ensure_ascii=False),
        'output_json': json.dumps(output, ensure_ascii=False),
    }
    row.update(extra)
    return row


def _validation_output(**overrides):
    output = {
        'severity': 'error',
        'message': '超过限额',
        'disposition': 'block',
        'code': 'LIMIT_EXCEEDED',
    }
    output.update(overrides)
    return output


def test_compile_normalizes_ast_and_fixed_row_order():
    entries = [
        _entry(2, {'field': 'amount', 'op': '>=', 'value': 1000},
               _validation_output(code='BIG')),
        _entry(1, {'field': 'amount', 'op': '>=', 'value': 200},
               _validation_output(severity='warning', disposition='warn_ack',
                                  code='SMALL')),
    ]

    compiled = compile_table(TABLE, entries, allowed_fields=FIELDS)

    assert [item['seq'] for item in compiled['entries']] == [1, 2]
    first = compiled['entries'][0]
    # 非规范别名 >= 被归一到规范算子 ge；JSON 稳定序列化
    assert first['condition']['op'] == 'ge'
    assert first['condition_json'] == canonical_json(
        {'field': 'amount', 'op': 'ge', 'value': 200})
    assert compiled['source_version'] == 'v1'
    assert compiled['field_references'] == ['amount']

    raw = evaluate_table(compiled, {'amount': 1200})
    assert raw['decision'] == 'passed'
    assert [item['seq'] for item in raw['hit_entries']] == [1, 2]
    assert [item['seq'] for item in raw['selected']] == [1]
    assert isinstance(raw['decisions'][0], ValidationDecision)
    payload = serialize_evaluation(raw)
    assert payload['decisions'][0]['ok'] is True
    assert payload['decisions'][0]['findings'][0]['code'] == 'SMALL'
    assert payload['decisions'][0]['findings'][0]['severity'] == 'warning'
    assert payload['explain']


def test_validate_table_reports_structured_errors():
    bad_table = dict(TABLE, code='Bad Code', decision_type='unknown',
                     hit_policy='sometimes')
    bad_entries = [{
        'seq': 0,
        'condition_json': json.dumps(
            {'field': 'missing_field', 'op': '~~', 'value': 1}),
        'output_json': json.dumps(
            {'severity': 'block', 'disposition': 'hold', 'message': ''}),
    }]

    report = validate_table(bad_table, bad_entries, allowed_fields=FIELDS)
    joined = '\n'.join(report['errors'])

    assert 'code 必须是小写 slug' in joined
    assert 'decision_type 必须是' in joined
    assert 'hit_policy' in joined
    assert 'seq 必须 >= 1' in joined
    assert 'RULE_OPERATOR_INVALID' in joined

    output_report = validate_table(
        TABLE,
        [{'seq': 1,
          'condition_json': json.dumps(
              {'field': 'amount', 'op': 'ge', 'value': 1}),
          'output_json': json.dumps(
              {'severity': 'block', 'disposition': 'hold', 'message': ''})}],
        allowed_fields=FIELDS)
    output_joined = '\n'.join(output_report['errors'])
    assert 'validation.severity' in output_joined
    assert 'validation.disposition' in output_joined
    assert 'validation.message 不能为空' in output_joined


def test_validate_table_rejects_empty_and_unknown_output():
    entries = [{
        'seq': 1,
        'condition_json': '',
        'output_json': '',
    }]
    report = validate_table(TABLE, entries, allowed_fields=FIELDS)
    joined = '\n'.join(report['errors'])
    assert 'condition_json 不能为空' in joined
    assert 'output_json 不能为空' in joined

    entries = [_entry(1, {'field': 'amount', 'op': 'ge', 'value': 1},
                      {'severity': 'warning', 'message': 'ok'})]
    report = validate_table(TABLE, entries, allowed_fields={'status'})
    assert any('RULE_FACT_UNKNOWN' in item for item in report['errors'])


def test_unique_exact_overlap_is_error_and_suspect_blocks_by_default():
    same = [
        _entry(1, {'field': 'amount', 'op': 'ge', 'value': 100},
               _validation_output(code='A')),
        _entry(2, {'field': 'amount', 'op': '>=', 'value': 100},
               _validation_output(code='B')),
    ]
    report = validate_table(
        dict(TABLE, hit_policy='unique'), same, allowed_fields=FIELDS)
    assert any('RULE_OVERLAP' in item and 'unique 行条件完全重叠' in item
               for item in report['errors'])

    suspect_entries = [
        _entry(1, {'field': 'amount', 'op': 'ge', 'value': 100},
               _validation_output(code='A')),
        _entry(2, {'field': 'amount', 'op': 'ge', 'value': 200},
               _validation_output(code='B')),
    ]
    report = validate_table(
        dict(TABLE, hit_policy='unique'), suspect_entries,
        allowed_fields=FIELDS)
    assert any('RULE_OVERLAP_CONFLICT' in item for item in report['errors'])
    assert not any('RULE_OVERLAP_CONFLICT' in item
                   for item in report['warnings'])

    with pytest.raises(DecisionTableCompileError):
        compile_table(
            dict(TABLE, hit_policy='unique'), suspect_entries,
            allowed_fields=FIELDS)

    # allowlist 豁免：发布告警但允许编译；运行期 unique 多命中仍报错
    from meta.core.rule_overlap_allowlist import decision_table_pair_key
    allowlist = {
        decision_table_pair_key(TABLE['code'], 1, 2): {
            'reason': '历史豁免', 'owner': 'rule-team',
            'expires_on': '2099-01-01',
        }
    }
    waived = validate_table(
        dict(TABLE, hit_policy='unique'), suspect_entries,
        allowed_fields=FIELDS, allowlist=allowlist)
    assert waived['errors'] == []
    assert any('RULE_OVERLAP_WAIVED' in item for item in waived['warnings'])

    # 过期豁免必须阻断
    expired = validate_table(
        dict(TABLE, hit_policy='unique'), suspect_entries,
        allowed_fields=FIELDS,
        allowlist={decision_table_pair_key(TABLE['code'], 1, 2): {
            'reason': '过期', 'owner': 'rule-team', 'expires_on': '2000-01-01'}})
    assert any('RULE_OVERLAP_WAIVER_EXPIRED' in item
               for item in expired['errors'])

    # unknown：默认 WARNING，strict 阻断
    unknown_entries = [
        _entry(1, {'field': 'amount', 'op': 'ge', 'value': 100},
               _validation_output(code='A')),
        _entry(2, {'logic': 'or', 'children': [
            {'field': 'amount', 'op': 'ge', 'value': 200},
            {'field': 'status', 'op': 'eq', 'value': 'A'},
        ]}, _validation_output(code='B')),
    ]
    standard = validate_table(
        dict(TABLE, hit_policy='unique'), unknown_entries,
        allowed_fields=FIELDS)
    assert standard['errors'] == []
    assert any('RULE_OVERLAP_UNKNOWN' in item for item in standard['warnings'])
    strict_report = validate_table(
        dict(TABLE, hit_policy='unique'), unknown_entries,
        allowed_fields=FIELDS, strict=True)
    assert any('RULE_OVERLAP_UNKNOWN' in item for item in strict_report['errors'])


def test_select_policies_and_runtime_unique_overlap_error():
    entries = [
        _entry(1, {'field': 'amount', 'op': 'ge', 'value': 100},
               _validation_output(code='A')),
        _entry(2, {'field': 'amount', 'op': 'ge', 'value': 200},
               _validation_output(code='B')),
    ]
    compiled_first = compile_table(
        dict(TABLE, hit_policy='first'), entries, allowed_fields=FIELDS)
    first = evaluate_table(compiled_first, {'amount': 500})
    assert [item['seq'] for item in first['selected']] == [1]

    compiled_all = compile_table(
        dict(TABLE, hit_policy='all'), entries, allowed_fields=FIELDS)
    all_result = evaluate_table(compiled_all, {'amount': 500})
    assert [item['seq'] for item in all_result['selected']] == [1, 2]
    assert len(all_result['decisions']) == 2

    from meta.core.rule_overlap_allowlist import decision_table_pair_key
    compiled_unique = compile_table(
        dict(TABLE, hit_policy='unique'), entries, allowed_fields=FIELDS,
        allowlist={decision_table_pair_key(TABLE['code'], 1, 2): {
            'reason': '运行期重叠测试', 'owner': 'rule-team',
            'expires_on': '2099-01-01'}})
    assert compiled_unique['warnings']
    with pytest.raises(DecisionTableError) as exc:
        evaluate_table(compiled_unique, {'amount': 500})
    assert exc.value.code == 'DECISION_TABLE_OVERLAP'


def test_disabled_effective_window_and_unmatched_reason():
    entries = [
        _entry(1, {'field': 'amount', 'op': 'ge', 'value': 10},
               _validation_output(), enabled=False),
    ]
    compiled = compile_table(TABLE, entries, allowed_fields=FIELDS)
    result = evaluate_table(compiled, {'amount': 50})
    assert result['selected'] == []
    assert result['unmatched_reason'] == 'no_enabled_entries'
    assert result['candidates'][0]['skip_reason'] == 'disabled'

    dated = compile_table(
        dict(TABLE, effective_from='2026-01-01', effective_to='2026-01-31'),
        [_entry(1, {'field': 'amount', 'op': 'ge', 'value': 10},
                _validation_output())],
        allowed_fields=FIELDS)
    expired = evaluate_table(dated, {'amount': 50}, now='2026-03-01')
    assert expired['unmatched_reason'] == 'table_not_effective'

    row_dated = compile_table(
        TABLE,
        [_entry(1, {'field': 'amount', 'op': 'ge', 'value': 10},
                _validation_output(),
                effective_from='2026-02-01', effective_to='2026-02-28')],
        allowed_fields=FIELDS)
    skipped = evaluate_table(row_dated, {'amount': 50}, now='2026-03-01')
    assert skipped['unmatched_reason'] == 'no_enabled_entries'
    assert skipped['candidates'][0]['skip_reason'] == 'outside_effective'


def test_default_and_integration_route_outputs_build_typed_decisions():
    default_compiled = compile_table(
        dict(TABLE, decision_type='default', code='expense_defaults'),
        [_entry(1, {'field': 'status', 'op': 'eq', 'value': 'draft'},
                {'fields': {'note': 'auto'}})],
        allowed_fields=FIELDS)
    default_result = evaluate_table(default_compiled, {'status': 'draft'})
    assert default_result['decision'] == 'applied'
    assert default_result['final']['fields'] == {'note': 'auto'}
    assert isinstance(default_result['decisions'][0], DefaultDecision)

    route_compiled = compile_table(
        dict(TABLE, decision_type='integration_route', code='expense_route'),
        [_entry(1, {'field': 'status', 'op': 'eq', 'value': 'approved'},
                {
                    'decision': 'route',
                    'rule_key': 'route_key',
                    'targets': [{'connection': 'erp', 'endpoint': '/push'}],
                    'payload_keys': ['id'],
                    'failure_action': 'notify',
                })],
        allowed_fields=FIELDS)
    route_result = evaluate_table(route_compiled, {'status': 'approved'})
    assert route_result['decision'] == 'route'
    assert route_result['final']['targets'][0]['connection'] == 'erp'
    assert isinstance(route_result['decisions'][0], IntegrationRouteDecision)


def test_default_output_fields_must_be_writable_object_fields():
    valid = compile_table(
        dict(TABLE, decision_type='default', code='expense_defaults',
             object_id='contract_obligation'),
        [_entry(1, {'field': 'status', 'op': 'eq', 'value': 'draft'},
                {'fields': {'status': 'confirmed'}})])
    assert valid['table']['code'] == 'expense_defaults'

    report = validate_table(
        dict(TABLE, decision_type='default', code='expense_defaults',
             object_id='contract_obligation'),
        [_entry(1, {'field': 'status', 'op': 'eq', 'value': 'draft'},
                {'fields': {'created_at': 'x'}})])
    assert any('不在对象可写字段白名单' in item
               for item in report['errors'])


def test_json_helpers():
    assert parse_json_field('{"a": 1}') == {'a': 1}
    assert parse_json_field(None) is None
    assert canonical_json({'b': 1, 'a': 2}) == '{"a":2,"b":1}'


def test_dry_run_decision_table_is_pure_and_structured():
    from meta.core.rule_dry_run import (
        E_DRY_RUN_SNAPSHOT_INCOMPLETE,
        dry_run_decision_table,
    )

    missing = dry_run_decision_table(None, {'amount': 50})
    assert missing['ok'] is False
    assert missing['code'] == E_DRY_RUN_SNAPSHOT_INCOMPLETE
    assert missing['dry_run'] is True

    compiled = compile_table(
        TABLE,
        [_entry(1, {'field': 'amount', 'op': 'ge', 'value': 100},
                _validation_output())],
        allowed_fields=FIELDS)
    preview = dry_run_decision_table(compiled, {'amount': 150})
    assert preview['ok'] is True
    assert preview['dry_run'] is True
    assert preview['decisions'][0]['findings'][0]['code'] == 'LIMIT_EXCEEDED'


def test_simulate_service_decision_table_branch_returns_unified_envelope(
        monkeypatch):
    from meta.services import rule_simulate_service as sim_service
    from meta.services import decision_table_service as table_service_mod

    detail = {
        'candidates': [{'seq': 1, 'hit': True}],
        'selected': [{'seq': 1}],
        'decisions': [{'type': 'validation', 'ok': False}],
        'explain': [{'rule_id': 'decision_table:expense_limit_table'}],
        'unmatched_reason': '',
        'source_version': 'v1',
        'final': {'matched': True},
        'decision': 'blocked',
        'cached_at': '2026-12-18T00:00:00',
    }

    class _FakeService:
        def __init__(self, *args, **kwargs):
            pass

        def simulate(self, code, record=None, config_mode='baseline',
                     now=None):
            assert code == 'expense_limit_table'
            assert record == {'amount': 150}
            return detail

    monkeypatch.setattr(
        table_service_mod, 'DecisionTableService', _FakeService)
    service = sim_service.RuleSimulateService()
    result = service.simulate(
        'decision_table', object_type='contract_obligation',
        data={'amount': 150}, table_code='expense_limit_table',
        config_mode='baseline')
    assert result['ok'] is True
    assert result['scenario'] == 'decision_table'
    assert result['rule_id'] == 'decision_table:expense_limit_table'
    assert result['status'] == 'ok'
    assert result['selected'] == [{'seq': 1}]
    assert result['source_version'] == 'v1'
    assert result['decision'] == 'blocked'
    assert result['baseline'] is detail


def test_simulate_service_decision_definition_branch(monkeypatch):
    from meta.core import decision_runtime as runtime_mod
    from meta.services import rule_simulate_service as sim_service

    class _FakeRuntime:
        def __init__(self, *args, **kwargs):
            pass

        def evaluate(self, key, record=None, config_mode='baseline', now=None):
            assert key == 'approval.expense_threshold'
            assert record == {'amount': 150}
            return {
                'key': key,
                'ok': True,
                'matched': True,
                'decision': 'applied',
                'outputs': {'code': 'EXPENSE_APPROVAL'},
                'candidates': [{'key': key, 'hit': True}],
                'selected': [{'key': key}],
                'decisions': [{'type': 'validation', 'ok': True}],
                'explain': [{'rule_id': key}],
                'warnings': [],
                'unmatched_reason': '',
            }

    monkeypatch.setattr(runtime_mod, 'DecisionRuntime', _FakeRuntime)
    service = sim_service.RuleSimulateService()
    result = service.simulate(
        'decision_definition',
        decision_key='approval.expense_threshold',
        data={'amount': 150}, config_mode='baseline')
    assert result['ok'] is True
    assert result['scenario'] == 'decision_definition'
    assert result['rule_id'] == 'decision_definition:approval.expense_threshold'
    assert result['decision'] == 'applied'
    assert result['candidates'][0]['key'] == 'approval.expense_threshold'
    assert result['candidates'][0]['matched'] is True
    assert result['final'] == {'code': 'EXPENSE_APPROVAL'}
    assert result['baseline'] is None
