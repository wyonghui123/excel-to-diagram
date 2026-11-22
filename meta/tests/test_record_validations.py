# -*- coding: utf-8 -*-
"""[DP-05 2026-11-22] 声明式字段校验测试。"""
from types import SimpleNamespace

from meta.core.record_validations import validate_record


def _obj(*rules):
    return SimpleNamespace(validations=list(rules))


def test_no_declaration_returns_empty():
    assert validate_record(SimpleNamespace(validations=[]), {}) == []


def test_required_on_create():
    obj = _obj({'field': 'period_end', 'rule': 'required'})
    assert len(validate_record(obj, {'period_end': ''})) == 1
    assert validate_record(obj, {'period_end': '2026-11-01'}) == []


def test_required_skips_absent_field_on_update():
    obj = _obj({'field': 'period_end', 'rule': 'required'})
    assert validate_record(obj, {'note': 'x'}, mode='update') == []
    assert len(validate_record(obj, {'period_end': ''}, mode='update')) == 1


def test_required_if():
    obj = _obj({'field': 'reason', 'rule': 'required_if',
                'other_field': 'status', 'value': 'cancelled'})
    assert len(validate_record(obj, {'status': 'cancelled'})) == 1
    assert validate_record(obj, {'status': 'draft'}) == []


def test_min_max_with_other_field():
    obj = _obj(
        {'field': 'end_date', 'rule': 'min', 'other_field': 'start_date'},
        {'field': 'qty', 'rule': 'min', 'value': 0},
        {'field': 'qty', 'rule': 'max', 'value': 100},
    )
    assert len(validate_record(obj, {'end_date': '2026-01-01',
                                     'start_date': '2026-02-01'})) == 1
    assert len(validate_record(obj, {'qty': -1})) == 1
    assert len(validate_record(obj, {'qty': 101})) == 1
    assert validate_record(obj, {'qty': 50}) == []


def test_length_regex_in():
    obj = _obj(
        {'field': 'memo', 'rule': 'max_length', 'value': 3},
        {'field': 'code', 'rule': 'regex', 'value': r'^[A-Z]{2}-\d+$'},
        {'field': 'status', 'rule': 'in', 'values': ['draft', 'active']},
    )
    errors = validate_record(obj, {'memo': 'abcd', 'code': 'x1', 'status': 'bad'})
    assert len(errors) == 3
    assert validate_record(obj, {'memo': 'abc', 'code': 'AB-1', 'status': 'draft'}) == []


def test_unknown_rule_is_skipped():
    obj = _obj({'field': 'x', 'rule': 'unknown'})
    assert validate_record(obj, {'x': 1}) == []
