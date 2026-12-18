# -*- coding: utf-8 -*-
"""返工工单来源（R-OS-13 / GAP-10）。

口径:
  · 返工工单 = 新建工单，`source_demand_type='rework'`、`source_demand_id=原工单`。
  · 禁止填 order_id / order_line_id / schedule_id（不追溯销售单据）。
  · 禁止自引用与返工链成环（OS_REWORK_CYCLE）。
  · 物料 / 数量缺省继承原工单，显式入参优先。
"""

import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.services.work_order_service import (
    WorkOrderError,
    WorkOrderService,
)
from meta.tests.service.work_order.test_work_order_creation_all import _SCHEMA
from meta.tests.shared.mocks import MemDataSource

SOURCE_WO = 900


def _db():
    """生产工单最小库：work_orders 补 item_id / planned_qty，并种一张原工单。"""
    conn = _p2_mem_conn()
    conn.executescript(_SCHEMA)
    conn.execute('ALTER TABLE work_orders ADD COLUMN item_id INTEGER')
    conn.execute('ALTER TABLE work_orders ADD COLUMN planned_qty REAL')
    conn.execute(
        "INSERT INTO work_orders (id, work_order_no, order_type, project_id, "
        "source_demand_type, source_demand_id, item_id, planned_qty, status) "
        "VALUES (?, 'WO-900', 'production', NULL, 'manual', NULL, 500, 12, "
        "'In Progress')", [SOURCE_WO])
    return conn


def _svc(conn):
    return WorkOrderService(MemDataSource(conn))


def _create(conn, **over):
    payload = {'order_type': 'production',
               'source_demand_type': 'rework',
               'source_demand_id': SOURCE_WO}
    payload.update(over)
    return _svc(conn).create_work_order(payload)


def _add_rework(conn, wid, source_id, item_id=500, planned_qty=12):
    conn.execute(
        "INSERT INTO work_orders (id, work_order_no, order_type, "
        "source_demand_type, source_demand_id, item_id, planned_qty, status) "
        "VALUES (?, ?, 'production', 'rework', ?, ?, ?, 'In Progress')",
        [wid, 'WO-%d' % wid, source_id, item_id, planned_qty])


# --------------------------------------------------------------- 建单继承


def test_rework_inherits_source_item_and_qty():
    conn = _db()
    result = _create(conn)

    assert result['id'] != SOURCE_WO
    assert result['source_demand_type'] == 'rework'
    assert result['source_demand_id'] == SOURCE_WO
    assert result['item_id'] == 500
    assert result['planned_qty'] == pytest.approx(12)
    assert result['order_id'] is None
    assert result['order_line_id'] is None

    row = MemDataSource(conn).find_by_id('work_orders', result['id'])
    assert row['source_demand_type'] == 'rework'
    assert row['source_demand_id'] == SOURCE_WO
    assert row['schedule_id'] is None
    assert row['item_id'] == 500
    assert row['planned_qty'] == pytest.approx(12)


def test_rework_allows_explicit_item_and_qty():
    conn = _db()
    result = _create(conn, item_id=501, planned_qty=3)

    assert result['item_id'] == 501
    assert result['planned_qty'] == pytest.approx(3)


# --------------------------------------------------------------- 入参拒绝


@pytest.mark.parametrize('field,value', [
    ('order_id', 10),
    ('order_line_id', 100),
    ('schedule_id', 1),
])
def test_rework_rejects_sales_document_references(field, value):
    conn = _db()
    with pytest.raises(WorkOrderError) as err:
        _create(conn, **{field: value})
    assert err.value.rule == 'ST_SOURCE_DEMAND_INVALID'
    assert err.value.field_name == field


def test_rework_requires_source_work_order():
    conn = _db()
    with pytest.raises(WorkOrderError) as err:
        _create(conn, source_demand_id=None)
    assert err.value.rule == 'ST_SOURCE_DEMAND_REQUIRED'


def test_rework_rejects_missing_source_work_order():
    conn = _db()
    with pytest.raises(WorkOrderError) as err:
        _create(conn, source_demand_id=999)
    assert err.value.rule == 'ST_SOURCE_DEMAND_INVALID'


def test_rework_requires_item_and_positive_qty():
    conn = _db()
    conn.execute(
        "INSERT INTO work_orders (id, work_order_no, order_type, "
        "source_demand_type, item_id, planned_qty, status) "
        "VALUES (910, 'WO-910', 'production', 'manual', NULL, 12, 'New')")
    with pytest.raises(WorkOrderError) as err:
        _create(conn, source_demand_id=910)
    assert err.value.rule == 'ST_ITEM_REQUIRED'

    conn.execute(
        "INSERT INTO work_orders (id, work_order_no, order_type, "
        "source_demand_type, item_id, planned_qty, status) "
        "VALUES (911, 'WO-911', 'production', 'manual', 500, 0, 'New')")
    with pytest.raises(WorkOrderError) as err:
        _create(conn, source_demand_id=911)
    assert err.value.rule == 'ST_QTY_INVALID'


# --------------------------------------------------------------- 成环守卫


def test_rework_rejects_self_reference():
    conn = _db()
    with pytest.raises(WorkOrderError) as err:
        _create(conn, id=SOURCE_WO)
    assert err.value.rule == 'OS_REWORK_CYCLE'


def test_rework_rejects_cycle_in_chain():
    conn = _db()
    _add_rework(conn, 901, 902)
    _add_rework(conn, 902, 901)

    with pytest.raises(WorkOrderError) as err:
        _create(conn, source_demand_id=901)
    assert err.value.rule == 'OS_REWORK_CYCLE'


def test_rework_accepts_linear_chain():
    conn = _db()
    _add_rework(conn, 903, SOURCE_WO)

    result = _create(conn, source_demand_id=903)

    assert result['source_demand_id'] == 903
    assert result['item_id'] == 500
    assert result['planned_qty'] == pytest.approx(12)