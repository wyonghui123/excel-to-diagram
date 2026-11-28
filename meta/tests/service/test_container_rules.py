# -*- coding: utf-8 -*-
"""混装判定原语 ``container_compatibility``（W5，spec §15.4）。

覆盖：同值 / 异值 / 多维 / 空候选 / 双 None / 空串 / 互斥模式 /
未知维度 / 非法模式 / 无副作用 / 顺序与去重。
"""

import pytest

from meta.core.container_rules import (
    MIXING_DIMENSIONS, container_compatibility)

_DIMS = ['item_id', 'batch_id']


def test_same_values_no_conflict():
    assert container_compatibility(
        {'item_id': 1, 'batch_id': 10},
        {'item_id': 1, 'batch_id': 10}, _DIMS) == []


def test_different_value_conflicts():
    assert container_compatibility(
        {'item_id': 1, 'batch_id': 10},
        {'item_id': 2, 'batch_id': 10}, _DIMS) == ['item_id']


def test_multi_dimension_reports_only_conflicting_names():
    assert container_compatibility(
        {'item_id': 1, 'batch_id': 10},
        {'item_id': 1, 'batch_id': 11}, _DIMS) == ['batch_id']


def test_empty_candidate_conflicts_all_dimensions():
    assert container_compatibility(
        {'item_id': 1, 'batch_id': 10}, {}, _DIMS) == _DIMS


def test_double_none_conflicts():
    """空对空不允许合并（缺失值不可比较）。"""
    assert container_compatibility(
        {'item_id': None}, {'item_id': None}, ['item_id']) == ['item_id']


def test_blank_string_vs_none_conflicts():
    assert container_compatibility(
        {'batch_id': '  '}, {'batch_id': None}, ['batch_id']) == ['batch_id']


def test_blank_string_vs_value_conflicts():
    assert container_compatibility(
        {'batch_id': ''}, {'batch_id': 10}, ['batch_id']) == ['batch_id']


def test_distinct_mode_allows_different_values():
    assert container_compatibility(
        {'org_id': 1}, {'org_id': 2}, ['org_id'],
        incompatibility={'org_id': 'distinct'}) == []


def test_distinct_mode_rejects_same_value():
    assert container_compatibility(
        {'org_id': 1}, {'org_id': 1}, ['org_id'],
        incompatibility={'org_id': 'distinct'}) == ['org_id']


def test_missing_value_conflicts_even_in_distinct_mode():
    assert container_compatibility(
        {'org_id': None}, {'org_id': 3}, ['org_id'],
        incompatibility={'org_id': 'distinct'}) == ['org_id']


def test_unknown_dimension_raises():
    with pytest.raises(ValueError):
        container_compatibility({}, {}, ['stock_status'])


def test_unknown_incompatibility_dimension_raises():
    with pytest.raises(ValueError):
        container_compatibility(
            {}, {}, ['item_id'],
            incompatibility={'customer_id': 'distinct'})


def test_invalid_mode_raises():
    with pytest.raises(ValueError):
        container_compatibility(
            {}, {}, ['item_id'], incompatibility={'item_id': 'exclude'})


def test_empty_dimensions_no_conflict():
    assert container_compatibility({'item_id': 1}, {}, []) == []


def test_dimension_order_preserved_and_deduplicated():
    assert container_compatibility(
        {'item_id': 1, 'batch_id': 10},
        {'item_id': 2, 'batch_id': 11},
        ['batch_id', 'item_id', 'batch_id']) == ['batch_id', 'item_id']


def test_inputs_are_not_mutated():
    existing = {'item_id': 1}
    candidate = {'item_id': 2, 'batch_id': 9}
    container_compatibility(existing, candidate, _DIMS)
    assert existing == {'item_id': 1}
    assert candidate == {'item_id': 2, 'batch_id': 9}


def test_wordlist_unchanged():
    assert set(MIXING_DIMENSIONS) == {'item_id', 'batch_id', 'org_id'}
