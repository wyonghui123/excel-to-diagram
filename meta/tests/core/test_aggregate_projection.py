# -*- coding: utf-8 -*-
"""数量投影内核测试（spec §21 / GAP-04）。

覆盖:
  - 注册缺字段 / 事实流不可解析 → fail-closed
  - 覆盖写幂等（重复调用结果一致，不累加）
  - 表不存在时跳过（测试子集）
  - 事实流缺列按 0 覆盖
"""

import pytest

from meta.core.aggregate_projection import (
    AggregateProjectionError, apply as apply_projection, get,
    register as register_projection,
)

#: 已注册且可解析的路径，仅用于通过注册校验；实际 stream 由用例替换
_RESOLVABLE = 'meta.services.subcontract_service.operation_qty_stream'


class _FakeDS:
    """最小 DataSource 替身：只实现 PRAGMA 探查与整行 update。"""

    def __init__(self, tables=('t_proj',)):
        self.tables = set(tables)
        self.rows = {}
        self.updates = []

    def query(self, sql, params=None):
        if sql.startswith('PRAGMA table_info'):
            table = sql.split('"')[1]
            return [{'name': 'id'}] if table in self.tables else []
        return []

    def update(self, table, pk, payload):
        self.updates.append((table, pk, dict(payload)))
        self.rows.setdefault(pk, {}).update(payload)


def _register(name, facts, columns=('qty_a', 'qty_b')):
    definition = register_projection(name, {
        'table': 't_proj',
        'pk': 'id',
        'columns': list(columns),
        'stream': _RESOLVABLE,
        'updated_at': 'updated_at',
    })
    definition['_stream'] = (
        lambda ds, ids: {pid: facts.get(pid, {}) for pid in ids})
    return definition


def test_register_rejects_missing_declarations():
    with pytest.raises(AggregateProjectionError) as exc:
        register_projection('_test_missing', {'table': 't_proj'})
    assert '缺少声明' in str(exc.value)


def test_register_fails_closed_when_stream_unresolvable():
    with pytest.raises(AggregateProjectionError) as exc:
        register_projection('_test_bad_stream', {
            'table': 't_proj', 'pk': 'id', 'columns': ['qty_a'],
            'stream': 'meta.core.aggregate_projection.not_exists',
        })
    assert '不可解析' in str(exc.value)
    assert get('_test_bad_stream') is None


def test_apply_overwrites_instead_of_accumulating():
    _register('_test_overwrite', {1: {'qty_a': 5, 'qty_b': 2}})
    ds = _FakeDS()

    first = apply_projection(ds, '_test_overwrite', [1])
    second = apply_projection(ds, '_test_overwrite', [1])

    assert first[1] == {'qty_a': 5.0, 'qty_b': 2.0}
    assert second[1] == first[1]
    assert ds.rows[1]['qty_a'] == pytest.approx(5)

    # 事实变化后重算覆盖为最新净额（不是 5 + 3）
    _register('_test_overwrite', {1: {'qty_a': 3}})
    apply_projection(ds, '_test_overwrite', [1])
    assert ds.rows[1]['qty_a'] == pytest.approx(3)
    assert ds.rows[1]['qty_b'] == pytest.approx(0)


def test_apply_deduplicates_parent_ids():
    _register('_test_dedup', {1: {'qty_a': 7}})
    ds = _FakeDS()

    apply_projection(ds, '_test_dedup', [1, 1, None])

    assert [row[1] for row in ds.updates] == [1]


def test_apply_skips_when_table_absent():
    _register('_test_skip', {1: {'qty_a': 7}})
    ds = _FakeDS(tables=())

    assert apply_projection(ds, '_test_skip', [1]) == {}
    assert ds.updates == []


def test_apply_defaults_missing_columns_to_zero():
    _register('_test_missing_col', {1: {'qty_a': 4}})
    ds = _FakeDS()

    record = apply_projection(ds, '_test_missing_col', [1])[1]

    assert record == {'qty_a': 4.0, 'qty_b': 0.0}
    assert ds.rows[1]['updated_at']