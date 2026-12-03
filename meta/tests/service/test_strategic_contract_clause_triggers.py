# -*- coding: utf-8 -*-
"""[v445 2026-12-03] 战略合同条款条件触发契约测试（P2）。

覆盖:
  · 7 种条件运算符（>= > <= < == != in）与布尔/数值/字符串比较；
  · 字段缺失或值为 None 时不触发；
  · 规则文件缺失/非法规则降级；默认种子为空规则。
"""

from meta.services.strategic_contract_clause_triggers import (
    evaluate,
    load_rules,
    rule_snapshot,
    triggered_clause_codes,
)


def test_evaluate_supports_all_operators():
    contract = {
        'amount': 100000,
        'counterparty_type': 'supplier',
        'title': '年度框架',
    }
    rules = [
        {'id': 'r1', 'when': {'field': 'amount', 'op': '>=', 'value': 50000},
         'required_clause_codes': ['CL-A']},
        {'id': 'r2', 'when': {'field': 'amount', 'op': '>', 'value': 200000},
         'required_clause_codes': ['CL-B']},
        {'id': 'r3', 'when': {'field': 'amount', 'op': '<=', 'value': 100000},
         'required_clause_codes': ['CL-C']},
        {'id': 'r4', 'when': {'field': 'amount', 'op': '<', 'value': 100000},
         'required_clause_codes': ['CL-D']},
        {'id': 'r5',
         'when': {'field': 'counterparty_type', 'op': '==',
                  'value': 'supplier'},
         'required_clause_codes': ['CL-E']},
        {'id': 'r6',
         'when': {'field': 'counterparty_type', 'op': '!=',
                  'value': 'customer'},
         'required_clause_codes': ['CL-F']},
        {'id': 'r7',
         'when': {'field': 'counterparty_type', 'op': 'in',
                  'value': ['supplier', 'partner']},
         'required_clause_codes': ['CL-G']},
        {'id': 'r8', 'when': {'field': 'absent_field', 'op': '==',
                              'value': 'x'},
         'required_clause_codes': ['CL-H']},
        {'id': 'r9', 'when': {'field': 'amount', 'op': 'in',
                              'value': [100000]},
         'required_clause_codes': ['CL-I']},
    ]

    assert evaluate(contract, rules) == [
        'CL-A', 'CL-C', 'CL-E', 'CL-F', 'CL-G', 'CL-I']


def test_evaluate_dedupes_and_sorts_codes():
    contract = {'amount': 10}
    rules = [
        {'id': 'r1', 'when': {'field': 'amount', 'op': '>=', 'value': 0},
         'required_clause_codes': ['CL-2', 'CL-1']},
        {'id': 'r2', 'when': {'field': 'amount', 'op': '>=', 'value': 0},
         'required_clause_codes': ['CL-1']},
    ]

    assert evaluate(contract, rules) == ['CL-1', 'CL-2']


def test_evaluate_compares_bool_and_numeric_strings():
    contract = {'is_external': 1, 'amount': '1000'}
    rules = [
        {'id': 'r1', 'when': {'field': 'is_external', 'op': '==',
                              'value': True},
         'required_clause_codes': ['CL-BOOL']},
        {'id': 'r2', 'when': {'field': 'amount', 'op': '>=', 'value': 500},
         'required_clause_codes': ['CL-NUM']},
    ]

    assert evaluate(contract, rules) == ['CL-BOOL', 'CL-NUM']


def test_evaluate_skips_none_value():
    contract = {'amount': None}
    rules = [{'id': 'r1', 'when': {'field': 'amount', 'op': '!=', 'value': 0},
              'required_clause_codes': ['CL-A']}]

    assert evaluate(contract, rules) == []


def test_load_rules_skips_invalid_rules(tmp_path):
    rule_file = tmp_path / 'rules.yaml'
    rule_file.write_text(
        'version: 1\n'
        'rules:\n'
        '  - id: bad-when\n'
        '    required_clause_codes: [CL-X]\n'
        '  - id: bad-op\n'
        '    when: {field: amount, op: "~", value: 1}\n'
        '    required_clause_codes: [CL-X]\n'
        '  - id: no-codes\n'
        '    when: {field: amount, op: ">=", value: 1}\n'
        '    required_clause_codes: []\n'
        '  - id: ok\n'
        '    when: {field: amount, op: ">=", value: 1}\n'
        '    required_clause_codes: [CL-OK]\n',
        encoding='utf-8')

    rules = load_rules(rule_file)

    assert [rule['id'] for rule in rules] == ['ok']


def test_load_rules_missing_file_returns_empty(tmp_path):
    assert load_rules(tmp_path / 'missing.yaml') == []


def test_default_seed_has_no_rules():
    """默认种子只声明结构，不编造条款编码。"""
    assert load_rules() == []


def test_triggered_clause_codes_uses_given_rules():
    contract = {'amount': 10}
    rules = [{'id': 'r1', 'when': {'field': 'amount', 'op': '>', 'value': 5},
              'required_clause_codes': ['CL-A']}]

    assert triggered_clause_codes(contract, rules) == ['CL-A']


def test_rule_snapshot_records_explicit_rules():
    contract = {'tenant_id': 3, 'contract_type_id': 7, 'amount': 10}
    rules = [{'id': 'r1', 'rule_key': 'KR-1', 'source_layer': 'tenant',
              'version': 'v2', 'when': {'field': 'amount', 'op': '>',
                                        'value': 5},
              'required_clause_codes': ['CL-A']}]

    snapshot = rule_snapshot(contract, rules)

    assert snapshot['snapshot_version'] == 1
    assert snapshot['tenant_id'] == 3
    assert snapshot['contract_type_id'] == 7
    assert snapshot['no_hit_policy'] == 'allow'
    assert snapshot['required_clause_codes'] == ['CL-A']
    assert snapshot['rules'][0]['rule_key'] == 'KR-1'
    assert snapshot['rules'][0]['version'] == 'v2'
    assert snapshot['rules'][0]['matched'] is True


def test_rule_snapshot_degrades_to_empty_when_no_rules():
    contract = {'tenant_id': 3}

    snapshot = rule_snapshot(contract, [])

    assert snapshot['snapshot_version'] == 1
    assert snapshot['rules'] == []
    assert snapshot['required_clause_codes'] == []