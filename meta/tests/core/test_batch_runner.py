# -*- coding: utf-8 -*-
"""CAP-20 批量执行器测试。

覆盖：分页推进 / 空页终止 / max_batches 限流 / 批大小归一化 /
逐项异常聚合（collect / raise）/ 非法 on_error。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.batch_runner import (
    BatchItemError, iter_batches, normalize_batch_size, run_batched)


def _paged(rows, calls):
    def fetch_page(limit, offset):
        calls.append((limit, offset))
        return rows[offset:offset + limit]
    return fetch_page


def test_iter_batches_pages_until_empty_page():
    calls = []
    batches = list(iter_batches(_paged(list(range(5)), calls), batch_size=2))
    assert [len(batch) for batch in batches] == [2, 2, 1]
    assert calls == [(2, 0), (2, 2), (2, 4), (2, 5)]


def test_iter_batches_stops_on_empty_first_page():
    calls = []
    assert list(iter_batches(_paged([], calls), batch_size=10)) == []
    assert calls == [(10, 0)]


def test_iter_batches_respects_max_batches():
    calls = []
    batches = list(iter_batches(_paged(list(range(10)), calls),
                                batch_size=2, max_batches=2))
    assert [len(batch) for batch in batches] == [2, 2]
    assert calls == [(2, 0), (2, 2)]


@pytest.mark.parametrize('value', [0, -3, None, 'abc'])
def test_normalize_batch_size_falls_back(value):
    assert normalize_batch_size(value) == 500


def test_normalize_batch_size_keeps_positive():
    assert normalize_batch_size('20') == 20


def test_run_batched_collects_failures_and_keeps_order():
    def handler(item):
        if item == 2:
            raise BatchItemError('第二项失败')
        return item * 10

    outcome = run_batched([1, 2, 3], handler)

    assert outcome['total'] == 3
    assert outcome['succeeded'] == 2
    assert outcome['failed'] == 1
    assert [entry['value'] for entry in outcome['results']] == [10, 30]
    error = outcome['errors'][0]
    assert error['item'] == 2
    assert error['error_type'] == 'BatchItemError'
    assert str(error['error']) == '第二项失败'


def test_run_batched_raise_stops_at_first_error():
    seen = []

    def handler(item):
        seen.append(item)
        if item == 2:
            raise RuntimeError('boom')
        return item

    with pytest.raises(RuntimeError):
        run_batched([1, 2, 3], handler, on_error='raise')
    assert seen == [1, 2]


def test_run_batched_rejects_unknown_on_error():
    with pytest.raises(ValueError):
        run_batched([], lambda item: item, on_error='ignore')