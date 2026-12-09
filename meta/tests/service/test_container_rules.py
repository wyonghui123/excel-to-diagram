# -*- coding: utf-8 -*-
"""混装判定原语 ``container_compatibility``（W5，spec §15.4）。

覆盖：同值 / 异值 / 多维 / 空候选 / 双 None / 空串 / 互斥模式 /
未知维度 / 非法模式 / 无副作用 / 顺序与去重。
"""

import pytest

from meta.core.container_rules import (
    MIXING_DIMENSIONS, container_compatibility)

_DIMS = ['item_id', 'batch_id']


# (existing, candidate, dims, incompatibility, expected)
_COMPAT_CASES = [
    ({'item_id': 1, 'batch_id': 10}, {'item_id': 1, 'batch_id': 10},
     _DIMS, None, []),
    ({'item_id': 1, 'batch_id': 10}, {'item_id': 2, 'batch_id': 10},
     _DIMS, None, ['item_id']),
    ({'item_id': 1, 'batch_id': 10}, {'item_id': 1, 'batch_id': 11},
     _DIMS, None, ['batch_id']),
    # 空候选 ⇒ 所有维度冲突
    ({'item_id': 1, 'batch_id': 10}, {}, _DIMS, None,
     ['item_id', 'batch_id']),
    # 空对空不允许合并（缺失值不可比较）
    ({'item_id': None}, {'item_id': None}, ['item_id'], None, ['item_id']),
    # 空白串 / 空串 / 缺失值均视为冲突
    ({'batch_id': '  '}, {'batch_id': None}, ['batch_id'], None, ['batch_id']),
    ({'batch_id': ''}, {'batch_id': 10}, ['batch_id'], None, ['batch_id']),
    ({'org_id': 1}, {'org_id': 2}, ['org_id'],
     {'org_id': 'distinct'}, []),
    ({'org_id': 1}, {'org_id': 1}, ['org_id'],
     {'org_id': 'distinct'}, ['org_id']),
    ({'org_id': None}, {'org_id': 3}, ['org_id'],
     {'org_id': 'distinct'}, ['org_id']),
]

# (dims, incompatibility) —— 非法入参
# 注：stock_status 已并入 LOCATION_MIXING_DIMENSIONS（合法），改用未登记维度
_INVALID_CASES = [
    (['unknown_dim'], None),
    (['item_id'], {'customer_id': 'distinct'}),
    (['item_id'], {'item_id': 'exclude'}),
]


@pytest.mark.parametrize(
    "existing,candidate,dims,incompatibility,expected", _COMPAT_CASES)
def test_container_compatibility(existing, candidate, dims, incompatibility,
                                 expected):
    assert container_compatibility(
        existing, candidate, dims,
        incompatibility=incompatibility) == expected


@pytest.mark.parametrize("dims,incompatibility", _INVALID_CASES)
def test_container_compatibility_rejects_invalid_input(dims, incompatibility):
    with pytest.raises(ValueError):
        container_compatibility({}, {}, dims, incompatibility=incompatibility)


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
