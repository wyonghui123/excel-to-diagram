# -*- coding: utf-8 -*-
"""P0.5 验收（research-mto-fulfillment-fusion §7 D1 / §9）：完工-发运影子比对。

覆盖：
  1. 判定口径：完工未发 / 发货无完工 / 超完工（容差内/外）；
  2. 只计已过账收货行、已发运且未作废的出站行；
  3. 窗口与取消工单过滤；
  4. 只读：不改任何业务表行数，不建任务、不发事件。
"""

import sqlite3
from datetime import date, timedelta

import pytest

from meta.services.fulfillment_completion_shadow_service import (
    STATUS_COMPLETED_NOT_SHIPPED,
    STATUS_OK,
    STATUS_OVER_SHIPPED,
    STATUS_SHIPPED_WITHOUT_COMPLETION,
    compare_work_order,
    run_shadow,
)
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

TABLES = ['work_orders', 'deliveries', 'delivery_lines']

_seq = {'n': 0}


def _next() -> int:
    _seq['n'] += 1
    return _seq['n']


@pytest.fixture()
def ds():
    conn = _tds.new_compat_conn()
    create_tables(conn, TABLES)
    yield MemDataSource(conn)
    conn.close()


def _work_order(ds, *, status='In Progress', planned=10, schedule_id=None,
                created_at=None) -> int:
    n = _next()
    return ds.insert('work_orders', {
        'work_order_no': 'WO-SHW-%04d' % n,
        'order_type': 'production',
        'status': status,
        'planned_qty': planned,
        'item_id': 11,
        'source_demand_type': 'sales_order_schedule',
        'source_demand_id': schedule_id if schedule_id is not None else n,
        'created_at': created_at or '2026-12-10 08:00:00',
    })


def _receipt(ds, work_order_id, qty, *, header_status='posted',
             line_status='posted') -> None:
    delivery_id = ds.insert('deliveries', {
        'delivery_no': 'RCV-SHW-%04d' % _next(),
        'doc_type': 'purchase_delivery',
        'direction': 'internal',
        'status': header_status,
        'source_doc_type': 'work_order',
        'source_doc_id': work_order_id,
    })
    ds.insert('delivery_lines', {
        'delivery_id': delivery_id,
        'line_no': _next(),
        'item_id': 11,
        'planned_qty': qty,
        'arrived_qty': qty,
        'posted_qty': qty,
        'status': line_status,
    })


def _shipment(ds, schedule_id, qty, *, header_status='shipped',
              line_status='shipped') -> None:
    delivery_id = ds.insert('deliveries', {
        'delivery_no': 'SHP-SHW-%04d' % _next(),
        'doc_type': 'sales_delivery',
        'direction': 'outbound',
        'status': header_status,
    })
    ds.insert('delivery_lines', {
        'delivery_id': delivery_id,
        'line_no': _next(),
        'schedule_id': schedule_id,
        'item_id': 11,
        'planned_qty': qty,
        'shipped_qty': qty,
        'status': line_status,
    })


def test_verdicts_cover_four_cases(ds):
    completed_wo = _work_order(ds, planned=10, schedule_id=101)
    _receipt(ds, completed_wo, 10)

    no_completion_wo = _work_order(ds, planned=10, schedule_id=102)
    _shipment(ds, 102, 4)

    matched_wo = _work_order(ds, planned=10, schedule_id=103)
    _receipt(ds, matched_wo, 10)
    _shipment(ds, 103, 10)

    over_wo = _work_order(ds, planned=10, schedule_id=104)
    _receipt(ds, over_wo, 10)
    _shipment(ds, 104, 12)

    result = run_shadow(ds, as_of='2026-12-11', window_days=30)
    data = result['data']
    assert data['work_orders'] == 4
    verdicts = {i['work_order_id']: i['verdict'] for i in data['items']}
    assert verdicts[completed_wo] == STATUS_COMPLETED_NOT_SHIPPED
    assert verdicts[no_completion_wo] == STATUS_SHIPPED_WITHOUT_COMPLETION
    assert verdicts[matched_wo] == STATUS_OK
    assert verdicts[over_wo] == STATUS_OVER_SHIPPED
    assert data['by_verdict'][STATUS_OVER_SHIPPED] == 1
    assert data['total_completed_qty'] == pytest.approx(30)
    assert data['total_shipped_qty'] == pytest.approx(26)

    # 容差 2 时 12 vs 10 视为可解释
    tolerant = compare_work_order(ds, over_wo, tolerance=2)
    assert tolerant['verdict'] == STATUS_OK


def test_only_posted_lines_and_live_shipments_count(ds):
    wo = _work_order(ds, planned=10, schedule_id=201)
    _receipt(ds, wo, 7, header_status='draft', line_status='draft')
    _receipt(ds, wo, 3)  # 只有这条已过账
    _shipment(ds, 201, 9)
    _shipment(ds, 201, 99, header_status='cancelled')
    _shipment(ds, 201, 99, line_status='cancelled')

    row = compare_work_order(ds, wo)
    assert row['completed_qty'] == pytest.approx(3)
    assert row['shipped_qty'] == pytest.approx(9)
    assert row['verdict'] == STATUS_OVER_SHIPPED
    assert row['over_shipped_qty'] == pytest.approx(6)


def test_window_and_cancelled_filter(ds):
    old = (date(2026, 12, 11) - timedelta(days=90)).isoformat() + ' 08:00:00'
    recent = _work_order(ds, planned=10, schedule_id=301)
    stale = _work_order(ds, planned=10, schedule_id=302, created_at=old)
    cancelled = _work_order(ds, status='Cancelled', schedule_id=303)
    result = run_shadow(ds, as_of='2026-12-11', window_days=30)
    ids = {i['work_order_id'] for i in result['data']['items']}
    assert recent in ids
    assert stale not in ids
    assert cancelled not in ids

    everything = run_shadow(ds, as_of='2026-12-11', window_days=365,
                            include_cancelled=True)
    all_ids = {i['work_order_id'] for i in everything['data']['items']}
    assert {recent, stale, cancelled} <= all_ids


def test_read_only_no_rows_or_tasks(ds):
    wo = _work_order(ds, planned=10, schedule_id=401)
    _receipt(ds, wo, 10)
    _shipment(ds, 401, 10)

    def counts():
        return {t: len(ds.query('SELECT * FROM %s' % t)) for t in TABLES}

    before = counts()
    run_shadow(ds, as_of='2026-12-11')
    compare_work_order(ds, wo)
    assert counts() == before