# -*- coding: utf-8 -*-
"""规则重叠检查分级测试（spec-rule-model-evolution M2 / FR-003）。"""
from meta.core.rule_declaration_validator import (
    validate_hit_policies,
    validate_hit_policy_warnings,
)
from meta.core.rule_overlap_check import (
    LEVEL_DISJOINT,
    LEVEL_EXACT,
    LEVEL_SUSPECT,
    LEVEL_UNKNOWN,
    analyze_overlap,
    condition_signature,
    find_overlaps,
)


def _rule(condition, **extra):
    data = {'id': 'R1', 'rule_type': 'validation', 'hit_policy': 'unique',
            'condition': condition}
    data.update(extra)
    return data


def test_exact_condition_normalized_whitespace():
    result = analyze_overlap(
        _rule('amount >  100'), _rule('amount > 100', id='R2'))
    assert result.level == LEVEL_EXACT
    assert condition_signature('amount  >  100') == condition_signature('amount > 100')


def test_gt_vs_ge_is_suspect():
    result = analyze_overlap(_rule('amount > 100'), _rule('amount >= 100', id='R2'))
    assert result.level == LEVEL_SUSPECT


def test_gt_vs_le_is_disjoint():
    result = analyze_overlap(_rule('amount > 100'), _rule('amount <= 100', id='R2'))
    assert result.level == LEVEL_DISJOINT


def test_ge_vs_lt_same_boundary_is_disjoint():
    result = analyze_overlap(_rule('amount >= 100'), _rule('amount < 100', id='R2'))
    assert result.level == LEVEL_DISJOINT


def test_ge_and_le_same_boundary_is_suspect():
    result = analyze_overlap(_rule('amount >= 100'), _rule('amount <= 100', id='R2'))
    assert result.level == LEVEL_SUSPECT


def test_enum_in_vs_eq_same_value_is_suspect():
    result = analyze_overlap(
        _rule("status IN ('a','b')"), _rule("status = 'a'", id='R2'))
    assert result.level == LEVEL_SUSPECT


def test_enum_in_vs_eq_other_value_is_disjoint():
    result = analyze_overlap(
        _rule("status IN ('a','b')"), _rule("status = 'c'", id='R2'))
    assert result.level == LEVEL_DISJOINT


def test_enum_in_intersection():
    assert analyze_overlap(
        _rule("status IN ('a','b')"),
        _rule("status IN ('b','c')", id='R2')).level == LEVEL_SUSPECT
    assert analyze_overlap(
        _rule("status IN ('a','b')"),
        _rule("status IN ('c','d')", id='R2')).level == LEVEL_DISJOINT


def test_eq_excluded_by_not_in_is_disjoint():
    result = analyze_overlap(
        _rule('amount = 1'), _rule('amount NOT IN (1, 2)', id='R2'))
    assert result.level == LEVEL_DISJOINT


def test_null_constraints():
    assert analyze_overlap(
        _rule('remark IS NULL'), _rule('remark IS NOT NULL', id='R2')
    ).level == LEVEL_DISJOINT
    assert analyze_overlap(
        _rule('remark IS NULL'), _rule('remark = 5', id='R2')
    ).level == LEVEL_DISJOINT
    assert analyze_overlap(
        _rule('remark IS NULL'), _rule('remark IS NULL', id='R2')
    ).level == LEVEL_EXACT


def test_effective_period_disjoint_and_overlap():
    disjoint = analyze_overlap(
        _rule('amount > 100', effective_from='2026-01-01',
              effective_to='2026-06-30'),
        _rule('amount > 100', id='R2', effective_from='2026-07-01',
              effective_to='2026-12-31'))
    assert disjoint.level == LEVEL_DISJOINT
    assert '生效期' in disjoint.reason

    overlap = analyze_overlap(
        _rule('amount > 100', effective_from='2026-01-01',
              effective_to='2026-06-30'),
        _rule('amount >= 100', id='R2', effective_from='2026-06-30',
              effective_to='2026-12-31'))
    assert overlap.level == LEVEL_SUSPECT


def test_self_contradictory_rule_is_disjoint_with_anything():
    result = analyze_overlap(
        _rule('amount > 100 AND amount < 50'), _rule('status = 1', id='R2'))
    assert result.level == LEVEL_DISJOINT


def test_or_not_and_like_are_unknown():
    for condition in (
            'amount > 100 OR status = 1',
            'remark LIKE \'%urgent%\''):
        result = analyze_overlap(_rule(condition), _rule('amount > 50', id='R2'))
        assert result.level == LEVEL_UNKNOWN


def test_structured_condition_nodes_supported():
    node_a = [{'field_id': 'amount', 'operator': '>', 'value_number': 100}]
    node_b = [{'field': 'amount', 'op': 'ge', 'value': 100}]
    assert analyze_overlap(_rule(node_a), _rule(node_b, id='R2')).level == LEVEL_SUSPECT
    or_node = {'logic': 'or', 'children': [
        {'field': 'amount', 'op': 'gt', 'value': 100},
        {'field': 'status', 'op': 'eq', 'value': 'A'},
    ]}
    assert analyze_overlap(
        _rule(or_node), _rule('amount > 50', id='R2')).level == LEVEL_UNKNOWN


def test_find_overlaps_groups_by_rule_type_and_reports_pairs():
    rules = [
        _rule('amount > 100', id='R1'),
        _rule('amount >= 100', id='R2'),
        _rule('amount >= 100', id='R3', rule_type='state_transition'),
        _rule('amount <= 50', id='R4'),
    ]
    reports = find_overlaps(rules)
    pairs = {tuple(report['pair']) for report in reports}
    assert ('R1', 'R2') in pairs
    assert ('R1', 'R4') not in pairs
    assert ('R2', 'R3') not in pairs
    assert ('R2', 'R4') not in pairs
    suspect = [r for r in reports if r['level'] == LEVEL_SUSPECT]
    assert len(suspect) == 1
    assert suspect[0]['rule_key'] == 'R1'
    assert suspect[0]['other_rule_key'] == 'R2'


class _Rule:
    def __init__(self, rule_id, condition, hit_policy='unique', rule_type='validation'):
        self.id = rule_id
        self.condition = condition
        self.hit_policy = hit_policy
        self.rule_type = rule_type


class _Object:
    def __init__(self, rules):
        self.id = 'purchase_order'
        self.rules = rules


def test_validator_exact_error_and_suspect_default_block():
    exact_obj = _Object([
        _Rule('R1', 'amount > 100'),
        _Rule('R2', ' amount >  100 '),
    ])
    assert [e.code for e in validate_hit_policies([exact_obj])] == ['RULE_OVERLAP']

    suspect_obj = _Object([
        _Rule('R1', 'amount > 100'),
        _Rule('R2', 'amount >= 100'),
    ])
    errors = validate_hit_policies([suspect_obj])
    assert [e.code for e in errors] == ['RULE_OVERLAP_CONFLICT']
    assert 'R1' in errors[0].message and 'R2' in errors[0].message
    assert validate_hit_policy_warnings([suspect_obj]) == []

    unknown_obj = _Object([
        _Rule('R1', 'amount > 100 OR status = 1'),
        _Rule('R2', 'amount > 50'),
    ])
    assert validate_hit_policies([unknown_obj]) == []
    assert [w.code for w in validate_hit_policy_warnings([unknown_obj])] == [
        'RULE_OVERLAP_UNKNOWN']
    strict_errors = validate_hit_policies(
        [unknown_obj], overlap_mode='strict')
    assert [e.code for e in strict_errors] == ['RULE_OVERLAP_UNKNOWN']


def test_overlap_allowlist_waive_expire_and_invalid(monkeypatch, tmp_path):
    import json

    from meta.core.rule_overlap_allowlist import bo_rule_pair_key

    suspect_obj = _Object([
        _Rule('R1', 'amount > 100'),
        _Rule('R2', 'amount >= 100'),
    ])
    pair_key = bo_rule_pair_key('purchase_order', 'R1', 'R2')
    allowlist_file = tmp_path / 'allowlist.json'

    def _write(entry):
        allowlist_file.write_text(
            json.dumps({'pairs': {pair_key: entry}}), encoding='utf-8')

    monkeypatch.setenv('RULE_OVERLAP_ALLOWLIST_PATH', str(allowlist_file))
    _write({
        'reason': '历史双写过渡',
        'owner': 'rule-team',
        'expires_on': '2099-01-01',
    })
    assert validate_hit_policies([suspect_obj]) == []
    warnings = validate_hit_policy_warnings([suspect_obj])
    assert [w.code for w in warnings] == ['RULE_OVERLAP_WAIVED']
    assert '2099-01-01' in warnings[0].message

    _write({
        'reason': '过期豁免',
        'owner': 'rule-team',
        'expires_on': '2000-01-01',
    })
    expired = validate_hit_policies([suspect_obj])
    assert [e.code for e in expired] == ['RULE_OVERLAP_WAIVER_EXPIRED']
    assert validate_hit_policy_warnings([suspect_obj]) == []

    # exact 永不豁免
    allowlist_file.write_text(json.dumps({'pairs': {
        pair_key: {'reason': 'x', 'owner': 'o', 'expires_on': '2099-01-01'},
    }}), encoding='utf-8')
    exact_obj = _Object([
        _Rule('R1', 'amount > 100'),
        _Rule('R2', 'amount > 100'),
    ])
    assert [e.code for e in validate_hit_policies([exact_obj])] == ['RULE_OVERLAP']

    allowlist_file.write_text(json.dumps({'pairs': {
        pair_key: {'reason': '', 'owner': 'o', 'expires_on': '2099-01-01'},
    }}), encoding='utf-8')
    invalid = validate_hit_policies([suspect_obj])
    assert any(e.code == 'RULE_OVERLAP_ALLOWLIST_INVALID' for e in invalid)


def test_overlap_mode_env_precedence_and_invalid_fallback(monkeypatch):
    unknown_obj = _Object([
        _Rule('R1', 'amount > 100 OR status = 1'),
        _Rule('R2', 'amount > 50'),
    ])
    monkeypatch.setenv('RULE_OVERLAP_MODE', 'strict')
    assert [e.code for e in validate_hit_policies([unknown_obj])] == [
        'RULE_OVERLAP_UNKNOWN']
    monkeypatch.setenv('RULE_OVERLAP_MODE', 'bogus')
    assert validate_hit_policies([unknown_obj]) == []
    assert [w.code for w in validate_hit_policy_warnings([unknown_obj])] == [
        'RULE_OVERLAP_UNKNOWN']


def test_validator_warning_skips_disjoint_and_reports_unknown():
    disjoint_obj = _Object([
        _Rule('R1', 'amount > 100'),
        _Rule('R2', 'amount <= 100'),
    ])
    assert validate_hit_policy_warnings([disjoint_obj]) == []

    unknown_obj = _Object([
        _Rule('R1', 'amount > 100 OR status = 1'),
        _Rule('R2', 'amount > 50'),
    ])
    assert [w.code for w in validate_hit_policy_warnings([unknown_obj])] == [
        'RULE_OVERLAP_UNKNOWN']
