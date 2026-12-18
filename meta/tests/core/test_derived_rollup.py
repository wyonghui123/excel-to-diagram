# -*- coding: utf-8 -*-
"""CAP-29 派生汇总回写内核测试（U-G2a）。

口径：父行派生只读子行；行先写、抬头后写；值变化才写状态，
无变化只刷新 derived_at；check_drift 只读定位脏数据。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.derived_rollup import (
    RollupSpec,
    check_drift,
    recompute,
    recompute_all,
)
from meta.core.tenant_context import tenant_scope
from meta.tests import test_db_support as _tds
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_db_support import _AdapterCompatConnection


@pytest.fixture(autouse=True)
def _tenant_ctx():
    with tenant_scope(1):
        yield

_DDL = (
    'CREATE TABLE parents (id INTEGER PRIMARY KEY, status TEXT, '
    'total_qty NUMERIC, derived_at TEXT, updated_at TEXT)',
    'CREATE TABLE children (id INTEGER PRIMARY KEY, parent_id INTEGER, '
    'status TEXT, qty NUMERIC, derived_status TEXT, derived_at TEXT, '
    'updated_at TEXT)',
)


def _derive_line(row):
    if row['qty'] >= 10:
        return 'done'
    if row['qty'] > 0:
        return 'partial'
    return 'open'


def _derive_header(header, lines):
    states = [line['derived_status'] for line in lines]
    if states and all(x == 'done' for x in states):
        status = 'closed'
    elif any(x in ('done', 'partial') for x in states):
        status = 'partial'
    else:
        status = 'open'
    return {'total_qty': sum(float(line['qty']) for line in lines),
            'status': status}


def _spec(**overrides):
    params = dict(
        header_table='parents',
        line_table='children',
        parent_field='parent_id',
        header_fields=('total_qty',),
        status_field='status',
        line_status_field='derived_status',
        derived_at_field='derived_at',
        line_derived_at_field='derived_at',
        line_filter="status <> 'cancelled'",
        derive_line=_derive_line,
        derive_header=_derive_header,
    )
    params.update(overrides)
    return RollupSpec(**params)


@pytest.fixture()
def ds(tmp_path):
    conn = _AdapterCompatConnection(_tds.make_ds(tmp_path, 'derived_rollup.db'))
    for ddl in _DDL:
        conn.executescript(ddl)
    insert(conn, 'parents', id=1, status='open')
    insert(conn, 'children', id=11, parent_id=1, status='open', qty=10)
    insert(conn, 'children', id=12, parent_id=1, status='open', qty=5)
    insert(conn, 'children', id=13, parent_id=1, status='open', qty=0)
    insert(conn, 'children', id=14, parent_id=1, status='cancelled', qty=100)
    yield MemDataSource(conn)
    conn.close()


def _row(ds, table, row_id):
    return ds.query('SELECT * FROM %s WHERE id = ?' % table, [row_id])[0]


def test_recompute_derives_lines_then_header(ds):
    updates = recompute(ds, _spec(), 1)

    assert updates == {'total_qty': 15.0, 'status': 'partial'}
    assert _row(ds, 'parents', 1)['total_qty'] == 15
    assert _row(ds, 'parents', 1)['status'] == 'partial'
    assert _row(ds, 'children', 11)['derived_status'] == 'done'
    assert _row(ds, 'children', 12)['derived_status'] == 'partial'
    assert _row(ds, 'children', 13)['derived_status'] == 'open'
    # 取消行不参与派生（line_filter 过滤）
    assert _row(ds, 'children', 14)['derived_status'] is None


def test_recompute_missing_header_returns_none(ds):
    assert recompute(ds, _spec(), 999) is None


def test_recompute_all_idempotent(ds):
    first = recompute_all(ds, _spec())
    second = recompute_all(ds, _spec())

    assert first == {'headers': 1, 'lines_written': 3, 'headers_written': 1}
    assert second == {'headers': 1, 'lines_written': 0, 'headers_written': 0}


def test_check_drift_locates_dirty_rows(ds):
    recompute(ds, _spec(), 1)
    assert check_drift(ds, _spec()) == []

    ds.update('parents', 1, {'status': 'closed'})
    ds.update('children', 11, {'derived_status': 'open'})
    drift = check_drift(ds, _spec())

    assert len(drift) == 2
    by_level = {item['level']: item for item in drift}
    assert by_level['header']['stored'] == 'closed'
    assert by_level['header']['expected'] == 'partial'
    assert by_level['line']['id'] == 11
    assert by_level['line']['stored'] == 'open'
    assert by_level['line']['expected'] == 'done'

    recompute(ds, _spec(), 1)
    assert check_drift(ds, _spec()) == []


def test_status_map_adapts_vocabulary(ds):
    spec = _spec(status_map={'partial': 'in_progress'})
    updates = recompute(ds, spec, 1)

    assert updates['status'] == 'in_progress'
    assert _row(ds, 'parents', 1)['status'] == 'in_progress'
    assert check_drift(ds, spec) == []