# -*- coding: utf-8 -*-
"""M9a-1 上下文事实 / resolve_fact / 脱敏 explain 测试。

覆盖 spec-rule-model-evolution §15.1.1：
  - context 事实目录由 rule_customization.context_fact_specs() 派生（无第二份清单）；
  - resolve_fact/evaluate 只读注入的 customization，缺失返回 None、不改 record；
  - explain/snapshot 输出脱敏上下文快照。
"""
import json
import inspect
from pathlib import Path

import pytest

from meta.core import rule_customization as rc
from meta.core import rule_fact_catalog as rfc
from meta.core.rule_customization import (
    CustomizationContext,
    masked_context_snapshot,
    resolve_context_fact,
)
from meta.core.rule_predicate import (
    FACT_UNKNOWN,
    evaluate,
    operators_for_field_type,
    validate_condition,
)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit


def test_context_facts_derived_from_owner_not_handwritten(monkeypatch):
    specs = rc.context_fact_specs()
    facts = rfc.context_facts()
    assert [item['field_id'] for item in facts] == [
        item['field_id'] for item in specs]
    by_id = {item['field_id']: item for item in facts}
    assert set(by_id) == {
        'context.org_id', 'context.document_type',
        'context.role_code', 'context.effective_at'}
    for spec in specs:
        fact = by_id[spec['field_id']]
        assert fact['source'] == 'context'
        assert fact['data_type'] == spec['data_type']
        assert fact['nullable'] is True
        assert fact['allowed_operators'] == list(
            operators_for_field_type(spec['data_type']))
    assert by_id['context.effective_at']['axis'] is None
    assert by_id['context.effective_at']['allowed_operators'] == list(
        operators_for_field_type('datetime'))

    # 改动 owner 声明时目录同步变化，证明不是手写清单
    monkeypatch.setattr(rc, 'context_fact_specs', lambda: ({
        'field_id': 'context.role_code', 'axis': 'role_code',
        'data_type': 'string', 'nullable': True, 'max_length': 64,
        'label_key': 'role_code'},))
    derived = rfc.context_facts()
    assert [item['field_id'] for item in derived] == ['context.role_code']

    source = Path(rfc.__file__).read_text(encoding='utf-8')
    assert 'context.org_id' not in source
    assert 'context.document_type' not in source
    assert 'context.role_code' not in source
    assert 'context.effective_at' not in source


def test_object_facts_and_validation_whitelist_include_context():
    catalog = rfc.object_facts('contract_obligation')
    assert catalog is not None
    by_id = {item['field_id']: item for item in catalog['facts']}
    for field_id in ('context.org_id', 'context.document_type',
                     'context.role_code', 'context.effective_at'):
        assert by_id[field_id]['source'] == 'context'

    allowed = rfc.allowed_facts_for_object('contract_obligation')
    assert {'context.org_id', 'context.role_code'} <= allowed
    assert validate_condition(
        [{'field_id': 'context.role_code', 'operator': 'eq',
          'value': 'buyer'}], allowed_fields=allowed) == []
    errors = validate_condition(
        [{'field_id': 'context.item_group_id', 'operator': 'eq',
          'value': 'ig'}], allowed_fields=allowed)
    assert any(item['code'] == FACT_UNKNOWN for item in errors)

    payload = rfc.operators_payload()
    assert [item['field_id'] for item in payload['context_facts']] == [
        item['field_id'] for item in rfc.context_facts()]


def test_evaluate_context_facts_and_masked_snapshot_without_record_mutation():
    ctx = CustomizationContext.from_context(
        {'org_id': 10, 'document_type': 'purchase_order',
         'role_code': 'buyer', 'effective_at': '2026-12-18 10:00:00'},
        tenant_id=987654321)
    record = {'amount': 100}
    condition = {'logic': 'and', 'children': [
        {'field': 'context.org_id', 'op': 'eq', 'value': '10'},
        {'field': 'context.role_code', 'op': 'in', 'value': ['buyer', 'admin']},
        {'field': 'context.effective_at', 'op': 'ge',
         'value': '2026-12-18 00:00:00'},
        {'field': 'amount', 'op': 'ge', 'value': 100},
    ]}
    result = evaluate(record, condition, {'customization': ctx})
    assert result.passed is True
    assert [item['field'] for item in result.explain] == [
        'context.org_id', 'context.role_code', 'context.effective_at', 'amount']
    assert result.explain[0]['actual'] == '10'
    assert result.explain[2]['actual'] == '2026-12-18 10:00:00'
    assert record == {'amount': 100}

    snapshot = result.context_snapshot
    assert snapshot['org_id'] == '10'
    assert snapshot['document_type'] == 'purchase_order'
    assert snapshot['role_code'] == 'buyer'
    assert snapshot['effective_at'] == '2026-12-18 10:00:00'
    assert snapshot['tenant_id'] != '987654321'
    assert snapshot['tenant_id'].startswith('***')
    assert '987654321' not in json.dumps(snapshot, ensure_ascii=False)


def test_context_fact_reads_only_injected_customization_and_returns_none():
    record = {'context.org_id': 'spoofed', 'amount': 1}
    # 未注入 customization：不回退读取 record，缺失事实返回 None
    missing_context = evaluate(
        record, {'field': 'context.org_id', 'op': 'is_null'})
    assert missing_context.passed is True
    assert missing_context.explain[0]['actual'] is None
    assert missing_context.context_snapshot is None

    # 映射注入等价；record 不被回写
    mapped = evaluate(
        {'amount': 1},
        {'field': 'context.org_id', 'op': 'eq', 'value': '20'},
        {'customization': {'org_id': 20}})
    assert mapped.passed is True
    assert mapped.explain[0]['actual'] == '20'
    assert mapped.context_snapshot['tenant_id'] is None
    assert 'customization' not in record

    unknown = evaluate(
        {}, {'field': 'context.unknown', 'op': 'is_null'},
        {'customization': {'org_id': '1'}})
    assert unknown.passed is True
    assert unknown.explain[0]['actual'] is None

    assert resolve_context_fact(None, 'context.org_id') is None
    assert resolve_context_fact(
        {'customization': {'role_code': 'buyer'}},
        'context.role_code') == 'buyer'

    empty = masked_context_snapshot(None)
    assert set(empty) == {
        'tenant_id', 'org_id', 'document_type', 'role_code',
        'item_group_id', 'line_type_id', 'effective_at'}
    assert all(value is None for value in empty.values())


def test_approval_adapter_shares_customization_scope_helpers():
    from meta.core.approval_condition import (
        approval_customization_context,
        approval_policy_matches,
        approval_policy_scope,
        approval_policy_sort_key,
    )
    from meta.core.rule_customization import matches_scope, specificity_key

    policy = {'id': 1, 'priority': 10, 'effective_from': '2026-06-01 00:00:00',
              'scope_org_id': '10'}
    scope = approval_policy_scope(policy)
    assert set(scope) == {
        'scope_org_id', 'scope_document_type', 'scope_role_code'}
    assert scope['scope_org_id'] == '10'
    ctx = CustomizationContext.from_context(
        {'org_id': 10, 'role_code': 'buyer'})
    assert approval_policy_matches(policy, ctx) is matches_scope(scope, ctx)
    assert approval_policy_sort_key(policy)[0] == specificity_key(scope)

    generic = {'id': 2, 'priority': 99,
               'effective_from': '2026-06-01 00:00:00'}
    specific = {'id': 3, 'priority': 1,
                'effective_from': '2026-06-01 00:00:00',
                'scope_org_id': '10'}
    ordered = sorted([generic, specific], key=approval_policy_sort_key,
                     reverse=True)
    assert ordered[0]['id'] == 3

    # tenant 只能来自会话/记录，请求体注入不得覆盖
    built = approval_customization_context(
        {'org_id': 1, 'tenant_id': 7},
        injected={'role_code': 'buyer', 'tenant_id': 999},
        tenant_id=None)
    assert built.tenant_id == 7
    assert built.role_code == 'buyer'

    from meta.services import document_approval_service as das
    service_src = inspect.getsource(das)
    assert 'priority DESC, effective_from DESC, id DESC' not in service_src
    assert 'def sort_key' not in service_src
