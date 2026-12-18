# ALLOW_RAW_SQL: 复用盘点双桩内存库（含 tasks 表），直接校验任务行
# -*- coding: utf-8 -*-
"""盘点差异 → 任务（R2 硬验收 ③）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §7 R2 ③ / §12.7.6 A

口径:
  · 差异过账后建 1 条 `tasks`，`origin_key=inventory_count:<count_id>` 幂等；
  · 差异凭证仍是差异调整单，任务只做原因复核 / 复盘 / 责任闭环；
  · 差异为 0 时该入口本就拒绝过账（INV_COUNT_NO_DIFF），不建任务；
  · 盘点更正（红冲差异调整单）后任务保留，不回写盘点行。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.inventory_guard_service import InventoryError  # noqa: E402
from meta.services.inventory_count_service import INV_COUNT_NO_DIFF  # noqa: E402
from meta.tests import inventory_adjustment_doubles as adj  # noqa: E402
from meta.tests import inventory_test_doubles as inv  # noqa: E402


def _rows(conn, sql, params=None):
    return inv.MemDS(conn).query(sql, params or [])


def _create_count(conn, **payload):
    service = adj.count_service(conn)
    data = service.prepare_create(dict(
        {'org_id': inv.ORG_ID, 'location_id': inv.LOCATION_ID}, **payload))
    return adj.insert_count(conn, data), data, service


def _lines(conn, count_id):
    return _rows(conn, 'SELECT * FROM inventory_count_lines WHERE count_id=? '
                       'ORDER BY line_no', [count_id])


def _set_counted(conn, line_id, qty, reason=None):
    conn.execute(
        'UPDATE inventory_count_lines SET counted_qty=?, variance_reason=? '
        'WHERE id=?', [qty, reason, line_id])
    conn.commit()


def _post_with_variance(conn, counted=12.0):
    """10 → counted 的差异盘点，返回 (count_id, data, posted)。"""
    adj.post_balance(conn, 10)
    count_id, data, service = _create_count(conn, tolerance_qty_abs=10)
    service.start(count_id)
    line = _lines(conn, count_id)[0]
    _set_counted(conn, line['id'], counted, reason='实盘短少')
    service.submit(count_id)
    posted = service.post(count_id)
    return count_id, data, posted


def _tasks(conn):
    return _rows(conn, 'SELECT * FROM tasks ORDER BY created_at, id')


def test_post_with_variance_creates_single_pending_task():
    conn = adj.build_adjustment_db()
    count_id, data, posted = _post_with_variance(conn, counted=12.0)

    tasks = _tasks(conn)
    assert len(tasks) == 1
    task = tasks[0]
    assert posted['variance_task_id'] == task['id']
    assert task['origin_key'] == 'inventory_count:%s' % count_id
    assert task['doc_ref_type'] == 'inventory_count'
    assert task['doc_ref_id'] == str(count_id)
    assert task['status'] == 'pending'
    assert task['priority'] == 'P1'
    assert '盘点单 %s' % data['count_no'] in task['title']
    assert 'ADJ-' in task['description']


def test_variance_task_is_idempotent_by_origin_key():
    conn = adj.build_adjustment_db()
    count_id, _data, posted = _post_with_variance(conn)
    service = adj.count_service(conn)
    header = _rows(conn, 'SELECT * FROM inventory_counts WHERE id=?',
                   [count_id])[0]

    again = service._ensure_variance_task(
        header, [(None, 2.0)], posted['adjustment_no'], 'tester',
        '2026-12-14 10:00:00')
    assert again == posted['variance_task_id']
    assert len(_tasks(conn)) == 1


def test_zero_variance_post_creates_no_task():
    conn = adj.build_adjustment_db()
    adj.post_balance(conn, 10)
    count_id, _data, service = _create_count(conn, tolerance_qty_abs=0.5)
    service.start(count_id)
    line = _lines(conn, count_id)[0]
    _set_counted(conn, line['id'], 10)
    service.submit(count_id)

    with pytest.raises(InventoryError) as exc:
        service.post(count_id)
    assert exc.value.code == INV_COUNT_NO_DIFF
    assert _tasks(conn) == []


def test_correction_keeps_variance_task():
    conn = adj.build_adjustment_db()
    count_id, _data, posted = _post_with_variance(conn)
    service = adj.count_service(conn)
    service.correct(count_id, '复盘确认差异', {'username': 'tester'})

    tasks = _tasks(conn)
    assert len(tasks) == 1
    assert tasks[0]['id'] == posted['variance_task_id']
    assert tasks[0]['status'] == 'pending'


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
