# -*- coding: utf-8 -*-
"""工单关单两段式收口 + 成本锁账（P0-1）回归测试。

覆盖 plan-work-order-closure-2026-11-28.md §5 用例 1-10：

  1. Resolved 工单正常关闭（写入 closed_at / cost_finalized_at）
  2. 存在未结任务 → WO_CLOSE_TASK_PENDING
  3. 存在未结工序 → WO_CLOSE_OPERATION_PENDING
  4. 必填许可仍 issued → WO_CLOSE_PERMIT_OPEN
  5. 已领未退 → WO_CLOSE_MATERIAL_OPEN
  6. 仍有 open 预留 → WO_CLOSE_RESERVATION_OPEN
  7. 未领料工单取消（释放预留 + 计划行作废）
  8. 已领未退取消 → WO_CANCEL_MATERIAL_OPEN
  9. 通用 PUT 写 Closed / Cancelled → WO_STATUS_WRITE_FORBIDDEN
 10. 定稿后再领料 → WO_ISSUE_COST_FINALIZED

表结构取自 generated_schema.sql 子集，避免手搓 DDL 与真源漂移。
"""

import sqlite3
from types import SimpleNamespace

import pytest

from meta.core.asset_rule_codes import (
    WO_CANCEL_MATERIAL_OPEN,
    WO_CLOSE_MATERIAL_OPEN,
    WO_CLOSE_OPERATION_PENDING,
    WO_CLOSE_PERMIT_OPEN,
    WO_CLOSE_RESERVATION_OPEN,
    WO_CLOSE_TASK_PENDING,
    WO_ISSUE_COST_FINALIZED,
    WO_ISSUE_STATUS_LOCKED,
    WO_STATUS_WRITE_FORBIDDEN,
)
from meta.core.exceptions import StateMachineViolationError
from meta.core.interceptors.work_order_lifecycle_guard_interceptor import (
    INTERNAL_LIFECYCLE_KEY,
    WorkOrderLifecycleGuardInterceptor,
)
from meta.services.work_order_closure_service import WorkOrderClosureService
from meta.services.work_order_service import WorkOrderError, WorkOrderService
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables

TABLES = [
    'work_orders',
    'service_events',
    'work_order_components',
    'work_order_operations',
    'work_order_permits',
    'sales_order_schedules',
    'sla_milestones',
    'tasks',
    'inventory_reservations',
]


@pytest.fixture()
def ds():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    create_tables(conn, TABLES)
    yield MemDataSource(conn)
    conn.close()


_seq = {'n': 0}


def _next() -> int:
    _seq['n'] += 1
    return _seq['n']


def _work_order(ds, status='Resolved', **extra) -> int:
    n = _next()
    row = {
        'work_order_no': 'WO-TEST-%04d' % n,
        'order_type': 'service',
        'status': status,
    }
    row.update(extra)
    return ds.insert('work_orders', row)


def _schedule(ds, status='planned') -> int:
    return ds.insert('sales_order_schedules', {
        'order_id': 1,
        'line_id': 1,
        'schedule_no': _next(),
        'schedule_kind': 'service',
        'promised_date': '2026-12-01',
        'status': status,
    })


def _reservation(ds, work_order_id, status='open') -> int:
    n = _next()
    return ds.insert('inventory_reservations', {
        'reservation_no': 'RSV-TEST-%04d' % n,
        'org_id': 1,
        'item_id': 11,
        'uom_id': 1,
        'demand_object_type': 'work_order',
        'demand_object_id': work_order_id,
        'qty_reserved': 5,
        'status': status,
        'source_doc_type': 'work_order',
        'source_doc_id': work_order_id,
        'source_line_id': 900,
        'reservation_key': 'wo-%s-%s' % (work_order_id, n),
    })


def _component(ds, work_order_id, issued=0, returned=0) -> int:
    return ds.insert('work_order_components', {
        'work_order_id': work_order_id,
        'component_item_id': 11,
        'qty_issued': issued,
        'qty_returned': returned,
    })


def _assert_rule(callable_, rule, status_unchanged=None):
    with pytest.raises(WorkOrderError) as caught:
        callable_()
    assert caught.value.rule == rule, caught.value.rule
    if status_unchanged is not None:
        assert status_unchanged() == 'Resolved'


# --------------------------------------------------------------- close 正常

def test_close_resolved_writes_cost_and_closed_at(ds):
    work_order_id = _work_order(ds, 'Resolved')
    result = WorkOrderClosureService(ds).close_work_order(
        work_order_id, actor='alice')

    assert result['status'] == 'Closed'
    assert result['already_closed'] is False
    assert result['cost_finalized_at']
    assert result['finalized_by'] == 'alice'

    row = ds.find_by_id('work_orders', work_order_id)
    assert row['status'] == 'Closed'
    assert row['closed_at']
    assert row['cost_finalized_at']

    events = ds.query(
        'SELECT event_type FROM service_events WHERE work_order_id = ?',
        [work_order_id])
    assert [event['event_type'] for event in events] == ['close']


def test_close_is_idempotent(ds):
    work_order_id = _work_order(ds, 'Resolved')
    service = WorkOrderClosureService(ds)
    service.close_work_order(work_order_id, actor='alice')
    again = service.close_work_order(work_order_id, actor='alice')

    assert again['already_closed'] is True
    assert again['status'] == 'Closed'


# --------------------------------------------------------------- close 阻断

def test_close_blocked_by_pending_task(ds):
    work_order_id = _work_order(ds, 'Resolved')
    ds.insert('tasks', {
        'id': 'task-pending-%s' % work_order_id,
        'title': '现场作业',
        'executor_type': 'human',
        'status': 'pending',
        'doc_ref': 'work_order:%s' % work_order_id,
    })
    _assert_rule(
        lambda: WorkOrderClosureService(ds).close_work_order(work_order_id),
        WO_CLOSE_TASK_PENDING,
        lambda: ds.find_by_id('work_orders', work_order_id)['status'],
    )


def test_close_blocked_by_pending_operation(ds):
    work_order_id = _work_order(ds, 'Resolved')
    ds.insert('work_order_operations', {
        'work_order_id': work_order_id,
        'seq': 1,
        'operation_name': '拆检',
        'status': 'running',
    })
    _assert_rule(
        lambda: WorkOrderClosureService(ds).close_work_order(work_order_id),
        WO_CLOSE_OPERATION_PENDING,
        lambda: ds.find_by_id('work_orders', work_order_id)['status'],
    )


def test_close_blocked_by_open_permit(ds):
    work_order_id = _work_order(ds, 'Resolved', is_permit_required=1)
    ds.insert('work_order_permits', {
        'work_order_id': work_order_id,
        'permit_no': 'PM-%s' % work_order_id,
        'permit_type': 'hot_work',
        'status': 'issued',
    })
    _assert_rule(
        lambda: WorkOrderClosureService(ds).close_work_order(work_order_id),
        WO_CLOSE_PERMIT_OPEN,
        lambda: ds.find_by_id('work_orders', work_order_id)['status'],
    )


def test_close_blocked_by_issued_material(ds):
    work_order_id = _work_order(ds, 'Resolved')
    _component(ds, work_order_id, issued=3, returned=1)
    _assert_rule(
        lambda: WorkOrderClosureService(ds).close_work_order(work_order_id),
        WO_CLOSE_MATERIAL_OPEN,
        lambda: ds.find_by_id('work_orders', work_order_id)['status'],
    )


def test_close_blocked_by_open_reservation(ds):
    work_order_id = _work_order(ds, 'Resolved')
    _reservation(ds, work_order_id, status='open')
    _assert_rule(
        lambda: WorkOrderClosureService(ds).close_work_order(work_order_id),
        WO_CLOSE_RESERVATION_OPEN,
        lambda: ds.find_by_id('work_orders', work_order_id)['status'],
    )


# --------------------------------------------------------------- cancel

def test_cancel_releases_reservations_and_schedule(ds):
    schedule_id = _schedule(ds)
    work_order_id = _work_order(ds, 'New', schedule_id=schedule_id)
    reservation_id = _reservation(ds, work_order_id, status='open')

    result = WorkOrderClosureService(ds).cancel_work_order(
        work_order_id, actor='bob', reason='客户取消')

    assert result['status'] == 'Cancelled'
    assert result['reservations_released'] is True
    assert result['schedule_id'] == schedule_id
    assert ds.find_by_id('work_orders', work_order_id)['status'] == 'Cancelled'
    assert ds.find_by_id('inventory_reservations',
                         reservation_id)['status'] == 'cancelled'
    assert ds.find_by_id('sales_order_schedules',
                         schedule_id)['status'] == 'cancelled'

    events = ds.query(
        'SELECT event_type, note FROM service_events WHERE work_order_id = ?',
        [work_order_id])
    assert [(event['event_type'], event['note']) for event in events] == [
        ('cancel', '客户取消')]


def test_cancel_blocked_by_issued_material(ds):
    work_order_id = _work_order(ds, 'In Progress')
    _component(ds, work_order_id, issued=2, returned=0)
    _assert_rule(
        lambda: WorkOrderClosureService(ds).cancel_work_order(
            work_order_id, reason='客户取消'),
        WO_CANCEL_MATERIAL_OPEN,
    )
    assert ds.find_by_id('work_orders', work_order_id)['status'] == 'In Progress'


def test_cancel_requires_reason(ds):
    work_order_id = _work_order(ds, 'New')
    with pytest.raises(WorkOrderError) as caught:
        WorkOrderClosureService(ds).cancel_work_order(work_order_id)
    assert caught.value.rule == 'WO_CANCEL_REASON_REQUIRED'


# --------------------------------------------------------------- 通用 PUT 收敛

def _context(status, *, internal=False):
    extra = {INTERNAL_LIFECYCLE_KEY: True} if internal else {}
    return SimpleNamespace(
        meta_object=SimpleNamespace(id='work_order'),
        action='crud_update',
        params={'id': 1, 'status': status},
        extra=extra,
    )


def test_guard_rejects_generic_status_write():
    interceptor = WorkOrderLifecycleGuardInterceptor()
    for status in ('Closed', 'Cancelled'):
        context = _context(status)
        assert interceptor.should_execute(context) is True
        with pytest.raises(StateMachineViolationError) as caught:
            interceptor.before_action(context)
        detail = caught.value.details[0]
        assert detail['rule'] == WO_STATUS_WRITE_FORBIDDEN


def test_guard_allows_internal_and_non_terminal():
    interceptor = WorkOrderLifecycleGuardInterceptor()
    # 内部领域命令标记放行
    assert interceptor.before_action(_context('Closed', internal=True)) is None
    # 非终态状态迁移不归本拦截器管
    assert interceptor.should_execute(_context('Resolved')) is False


# --------------------------------------------------------------- resolve 自动释放

def test_resolve_releases_open_reservations(ds):
    """Resolved 等价 TECO：技术完成即释放未发料预留，避免完工后长期占压库存。"""
    work_order_id = _work_order(ds, 'In Progress')
    reservation_id = _reservation(ds, work_order_id, status='open')

    result = WorkOrderService(ds).resolve_event(work_order_id, actor='carol')

    assert result['status'] == 'Resolved'
    assert ds.find_by_id('inventory_reservations',
                         reservation_id)['status'] == 'cancelled'


# --------------------------------------------------------------- 成本锁账

def test_issue_blocked_after_cost_finalized(ds):
    work_order_id = _work_order(
        ds, 'In Progress', cost_finalized_at='2026-11-28 10:00:00')
    component_id = _component(ds, work_order_id)

    with pytest.raises(WorkOrderError) as caught:
        WorkOrderService(ds).record_component_issue(
            work_order_id, component_id, 1)
    assert caught.value.rule == WO_ISSUE_COST_FINALIZED


def test_issue_blocked_after_resolved(ds):
    work_order_id = _work_order(ds, 'Resolved')
    component_id = _component(ds, work_order_id)

    with pytest.raises(WorkOrderError) as caught:
        WorkOrderService(ds).record_component_issue(
            work_order_id, component_id, 1)
    assert caught.value.rule == WO_ISSUE_STATUS_LOCKED
