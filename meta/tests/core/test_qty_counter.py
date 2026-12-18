# -*- coding: utf-8 -*-
"""CAP-28 数量配额 CAS 内核测试（U-G1a）。

覆盖：正常累加 / 超限 / 两次调用仅一次成功 / 负数红冲 / 非法表名 /
伴随列同事务回写。表名走 `register_table_name` 登记，等价于生产侧
YAML 注册表。
"""

import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core.qty_counter import QtyCounterError, increment
from meta.core.table_name_validator import register_table_name
from meta.core.tenant_context import tenant_scope
from meta.tests import test_db_support as _tds
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_db_support import _AdapterCompatConnection


@pytest.fixture(autouse=True)
def _tenant_ctx():
    with tenant_scope(1):
        yield

_TABLE = 't_qty'
register_table_name(_TABLE)

_DDL = (
    'CREATE TABLE t_qty ('
    ' id INTEGER PRIMARY KEY, qty REAL, promised_qty REAL, '
    ' billed_qty REAL DEFAULT 0, billed_amount REAL DEFAULT 0)'
)


def _ds(**overrides):
    tmpdir = tempfile.mkdtemp(prefix='qty_counter_')
    conn = _AdapterCompatConnection(_tds.make_ds(Path(tmpdir), 'qty_counter.db'))
    conn.executescript(_DDL)
    row = {'id': 1, 'qty': 10, 'promised_qty': 10,
           'billed_qty': 0, 'billed_amount': 0}
    row.update(overrides)
    insert(conn, _TABLE, **row)
    return MemDataSource(conn)


def _billed(ds, column='billed_qty'):
    return ds.query('SELECT %s AS v FROM t_qty WHERE id = 1' % column)[0]['v']


def test_increment_accumulates_until_limit():
    ds = _ds()
    assert increment(ds, table=_TABLE, row_id=1, column='billed_qty',
                     delta=4) == pytest.approx(4)
    assert increment(ds, table=_TABLE, row_id=1, column='billed_qty',
                     delta=6) == pytest.approx(10)
    assert _billed(ds) == pytest.approx(10)


def test_over_limit_raises_and_keeps_value():
    ds = _ds()
    with pytest.raises(QtyCounterError):
        increment(ds, table=_TABLE, row_id=1, column='billed_qty',
                  delta=11, rule='INVOICE_QTY_EXCEEDED')
    assert _billed(ds) == pytest.approx(0)


def test_two_calls_only_one_succeeds():
    ds = _ds()
    increment(ds, table=_TABLE, row_id=1, column='billed_qty', delta=6)
    with pytest.raises(QtyCounterError):
        increment(ds, table=_TABLE, row_id=1, column='billed_qty', delta=6)
    assert _billed(ds) == pytest.approx(6)


def test_negative_delta_allows_red_flush_but_not_below_zero():
    ds = _ds(billed_qty=10)
    assert increment(ds, table=_TABLE, row_id=1, column='billed_qty',
                     delta=-4) == pytest.approx(6)
    with pytest.raises(QtyCounterError):
        increment(ds, table=_TABLE, row_id=1, column='billed_qty', delta=-7)
    assert _billed(ds) == pytest.approx(6)


def test_invalid_table_name_rejected():
    ds = _ds()
    with pytest.raises(ValueError):
        increment(ds, table='t_qty; DROP TABLE t_qty', row_id=1,
                  column='billed_qty', delta=1)


def test_companion_column_written_in_same_statement():
    ds = _ds()
    increment(ds, table=_TABLE, row_id=1, column='billed_qty', delta=4,
              extra={'billed_amount': 40})
    assert _billed(ds) == pytest.approx(4)
    assert _billed(ds, 'billed_amount') == pytest.approx(40)
    # 超限时伴随列一并回滚（同一条 UPDATE 未命中）
    with pytest.raises(QtyCounterError):
        increment(ds, table=_TABLE, row_id=1, column='billed_qty', delta=7,
                  extra={'billed_amount': 70})
    assert _billed(ds, 'billed_amount') == pytest.approx(40)


def test_nullable_limit_and_where_filter():
    ds = _ds(promised_qty=None)
    # 上限为 NULL → 不限制（对应 promised_qty IS NULL 分支）
    assert increment(ds, table=_TABLE, row_id=1, column='billed_qty',
                     delta=999, limit_expr='promised_qty*(1+?)',
                     tolerance=0, limit_nullable=True) == pytest.approx(999)
    # where 过滤未命中 → 冲突（模拟完成/短收结案后禁止写）
    with pytest.raises(QtyCounterError):
        increment(ds, table=_TABLE, row_id=1, column='billed_qty', delta=1,
                  limit_expr='qty', where='qty = ?', where_params=[0])