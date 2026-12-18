# -*- coding: utf-8 -*-
"""乐观更新内核测试（CAP-03 / U-B1）。

覆盖：命中 / 冲突 / NULL 等值 / 行不存在 / 表不存在 / 入参校验，
并固定 `MemDataSource.execute` 的 `rowcount` 语义（内核依赖该契约）。
"""

import sqlite3

import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

from meta.core.exceptions import ConcurrentModificationError
from meta.core.optimistic_update import (
    OptimisticUpdateConflict, optimistic_update)
from meta.tests.factories._raw_sql_bridge import insert, update
from meta.tests.shared.mocks import MemDataSource

_DDL = (
    'CREATE TABLE t_item ('
    ' id INTEGER PRIMARY KEY, qty REAL, qty_reserved REAL, '
    ' note TEXT, status TEXT)'
)


def _ds(rows=()):
    conn = _p2_mem_conn()
    conn.executescript(_DDL)
    ds = MemDataSource(conn)
    for row_id, qty, reserved, note, status in rows:
        insert(ds, 't_item', id=row_id, qty=qty, qty_reserved=reserved,
               note=note, status=status)
    return ds


def _row(ds, row_id):
    return ds.query('SELECT * FROM t_item WHERE id = ?', [row_id])[0]


def test_update_hits_when_expected_matches_original_values():
    ds = _ds([(1, 10.0, 2.0, 'a', 'draft')])
    assert optimistic_update(ds, 't_item', 1, {'qty': 7.0},
                             {'qty': 10.0, 'status': 'draft'}) == 1
    assert _row(ds, 1)['qty'] == 7.0


def test_update_conflicts_when_expected_differs():
    ds = _ds([(1, 10.0, 2.0, 'a', 'draft')])
    with pytest.raises(OptimisticUpdateConflict) as info:
        optimistic_update(ds, 't_item', 1, {'qty': 7.0}, {'qty': 9.0})
    assert info.value.details == {
        'table': 't_item', 'row_id': 1,
        'expected': {'qty': 9.0}, 'actual': None,
    }
    assert _row(ds, 1)['qty'] == 10.0  # 冲突时不落库


def test_conflict_is_concurrent_modification_error():
    assert issubclass(OptimisticUpdateConflict, ConcurrentModificationError)
    ds = _ds([(1, 1.0, 0.0, None, 'draft')])
    with pytest.raises(ConcurrentModificationError):
        optimistic_update(ds, 't_item', 1, {'qty': 2.0}, {'qty': 5.0})


def test_none_expected_matches_null_column():
    ds = _ds([(1, 1.0, 0.0, None, 'draft')])
    assert optimistic_update(ds, 't_item', 1, {'note': 'x'}, {'note': None}) == 1
    assert _row(ds, 1)['note'] == 'x'


def test_none_expected_conflicts_on_non_null_column():
    ds = _ds([(1, 1.0, 0.0, 'a', 'draft')])
    with pytest.raises(OptimisticUpdateConflict):
        optimistic_update(ds, 't_item', 1, {'note': 'x'}, {'note': None})
    assert _row(ds, 1)['note'] == 'a'


def test_missing_row_conflicts():
    ds = _ds([(1, 1.0, 0.0, None, 'draft')])
    with pytest.raises(OptimisticUpdateConflict):
        optimistic_update(ds, 't_item', 99, {'qty': 2.0}, {'qty': 1.0})


def test_missing_table_error_propagates():
    """表不存在属配置错误，内核不吞异常。"""
    if _tds.is_backend('sqlite'):
        expected = sqlite3.OperationalError
    else:
        from psycopg2 import Error as PgError
        expected = PgError
    ds = _ds()
    with pytest.raises(expected):
        optimistic_update(ds, 't_missing', 1, {'qty': 1.0}, {'qty': 0.0})


def test_empty_values_or_expected_rejected():
    ds = _ds([(1, 1.0, 0.0, None, 'draft')])
    with pytest.raises(ValueError):
        optimistic_update(ds, 't_item', 1, {}, {'qty': 1.0})
    with pytest.raises(ValueError):
        optimistic_update(ds, 't_item', 1, {'qty': 2.0}, {})


def test_memdatasource_rowcount_semantics():
    """固定内核依赖的契约：命中 1 行 → 1；未命中 → 0。"""
    ds = _ds([(1, 1.0, 0.0, None, 'draft')])
    hit = update(ds, 't_item', {'id': 1}, qty=2.0)
    miss = update(ds, 't_item', {'id': 99}, qty=3.0)
    assert hit.rowcount == 1
    assert miss.rowcount == 0