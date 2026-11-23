# -*- coding: utf-8 -*-
"""[P4-3 2026-11-23] BO 类型模型加载器测试（spec-p4 §3）。"""
from meta.core.bo_capabilities import (
    CapabilityConfigError,
    load_types,
    type_for_category,
    validate_config,
)


def test_config_is_valid():
    assert validate_config() == []


def test_six_types_are_declared():
    types = load_types()
    assert set(types) == {
        'document_header', 'document_line', 'master_data', 'transaction',
        'config', 'support',
    }


def test_category_resolves_to_type():
    assert type_for_category('business_document').id == 'document_header'
    assert type_for_category('business_document_line').id == 'document_line'
    assert type_for_category('core_entity').id == 'master_data'
    # 原值优先：YAML 显式写 transactional 时按交易/流水归类
    assert type_for_category('transactional').id == 'transaction'
    assert type_for_category('business_config').id == 'config'


def test_unknown_category_returns_none():
    assert type_for_category('') is None
    assert type_for_category('not_a_category') is None


def test_document_line_forbids_own_transitions():
    type_def = type_for_category('business_document_line')
    assert type_def.flag('forbid_transitions')
    assert type_def.flag('forbid_action_runtime')


def test_master_data_only_allows_two_states():
    type_def = type_for_category('master_data')
    assert list(type_def.constraints['allowed_status_values']) == [
        'active', 'inactive']


def test_config_requires_event_effect():
    type_def = type_for_category('business_config')
    assert type_def.constraints['required_effects'] == ['event']


def test_unknown_constraint_key_is_rejected(tmp_path):
    config = tmp_path / 'bad.yaml'
    config.write_text(
        'version: 1\ntypes:\n'
        '  - id: x\n    categories: [auxiliary]\n'
        '    constraints:\n      no_such_rule: true\n',
        encoding='utf-8')
    try:
        load_types(config)
    except CapabilityConfigError as exc:
        assert 'no_such_rule' in str(exc)
    else:  # pragma: no cover - 未抛错即失败
        raise AssertionError('未知约束键应被拒绝')
