# -*- coding: utf-8 -*-
"""CAP-21 子表差异更新测试。

覆盖：新增 / 更新 / 无变化 / 删除失联行 / stale='keep' /
保留主键与执行数据（qty_issued）/ 入参重复键 / 非法 stale。
"""

import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core.tenant_context import tenant_scope
from meta.core.upsert_children import upsert_children
from meta.tests import test_db_support as _tds
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_db_support import _AdapterCompatConnection


@pytest.fixture(autouse=True)
def _tenant_ctx():
    with tenant_scope(1):
        yield

_DDL = (
    'CREATE TABLE t_child ('
    ' id INTEGER PRIMARY KEY, parent_id INTEGER, '
    ' code TEXT, qty REAL, qty_issued REAL NOT NULL DEFAULT 0, '
    ' created_at TEXT, note TEXT)'
)


def _ds():
    tmpdir = tempfile.mkdtemp(prefix='upsert_children_')
    conn = _AdapterCompatConnection(_tds.make_ds(Path(tmpdir), 'upsert_children.db'))
    conn.executescript(_DDL)
    return MemDataSource(conn)


def _rows(ds, parent_id=1):
    return ds.query('SELECT * FROM t_child WHERE parent_id = ? ORDER BY id',
                    [parent_id])


def _upsert(ds, rows, **kwargs):
    return upsert_children(ds, 't_child', parent_field='parent_id',
                           parent_id=1, key_field='code', rows=rows, **kwargs)


def test_inserts_new_rows_and_sets_parent():
    ds = _ds()
    stats = _upsert(ds, [{'code': 'A', 'qty': 2.0},
                         {'code': 'B', 'qty': 3.0}])
    assert stats == {'inserted': 2, 'updated': 0,
                     'unchanged': 0, 'deleted': 0}
    rows = _rows(ds)
    assert [row['code'] for row in rows] == ['A', 'B']
    assert all(row['parent_id'] == 1 for row in rows)


def test_updates_changed_columns_and_keeps_execution_data():
    ds = _ds()
    ds.insert('t_child', {'parent_id': 1, 'code': 'A', 'qty': 2.0,
                          'qty_issued': 1.5, 'created_at': '2026-01-01'})
    old_id = _rows(ds)[0]['id']

    stats = _upsert(ds, [{'code': 'A', 'qty': 5.0,
                          'created_at': '2026-11-29'}])

    assert stats == {'inserted': 0, 'updated': 1,
                     'unchanged': 0, 'deleted': 0}
    row = _rows(ds)[0]
    assert row['id'] == old_id              # 主键不被重建
    assert row['qty'] == pytest.approx(5.0)
    assert row['qty_issued'] == pytest.approx(1.5)   # 执行数据保留
    assert row['created_at'] == '2026-01-01'         # immutable 不覆盖


def test_unchanged_rows_are_not_written():
    ds = _ds()
    ds.insert('t_child', {'parent_id': 1, 'code': 'A', 'qty': 2.0})
    stats = _upsert(ds, [{'code': 'A', 'qty': 2.0}])
    assert stats == {'inserted': 0, 'updated': 0,
                     'unchanged': 1, 'deleted': 0}


def test_deletes_rows_missing_from_payload_by_default():
    ds = _ds()
    ds.insert('t_child', {'parent_id': 1, 'code': 'A', 'qty': 1.0})
    ds.insert('t_child', {'parent_id': 1, 'code': 'B', 'qty': 1.0})

    stats = _upsert(ds, [{'code': 'A', 'qty': 1.0}])

    assert stats == {'inserted': 0, 'updated': 0,
                     'unchanged': 1, 'deleted': 1}
    assert [row['code'] for row in _rows(ds)] == ['A']


def test_stale_keep_leaves_missing_rows():
    ds = _ds()
    ds.insert('t_child', {'parent_id': 1, 'code': 'B', 'qty': 1.0})
    stats = _upsert(ds, [{'code': 'A', 'qty': 1.0}], stale='keep')
    assert stats == {'inserted': 1, 'updated': 0,
                     'unchanged': 0, 'deleted': 0}
    assert sorted(row['code'] for row in _rows(ds)) == ['A', 'B']


def test_rejects_duplicate_keys():
    ds = _ds()
    with pytest.raises(ValueError):
        _upsert(ds, [{'code': 'A', 'qty': 1.0},
                     {'code': 'A', 'qty': 2.0}])


def test_rejects_unknown_stale_mode():
    ds = _ds()
    with pytest.raises(ValueError):
        _upsert(ds, [], stale='archive')


def test_rows_without_key_are_appended():
    ds = _ds()
    stats = _upsert(ds, [{'code': None, 'qty': 9.0},
                         {'code': None, 'qty': 8.0}])
    assert stats == {'inserted': 2, 'updated': 0,
                     'unchanged': 0, 'deleted': 0}
    assert sorted(row['qty'] for row in _rows(ds)) == [8.0, 9.0]
    assert all(row['code'] is None for row in _rows(ds))