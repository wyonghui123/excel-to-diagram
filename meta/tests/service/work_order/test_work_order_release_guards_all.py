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


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core.asset_rule_codes import (
    RULES,
    WO_CANCEL_MATERIAL_OPEN,
    WO_CLOSE_COMPLETION_SHORT,
    WO_CLOSE_MATERIAL_OPEN,
    WO_CLOSE_OPERATION_PENDING,
    WO_CLOSE_PERMIT_OPEN,
    WO_CLOSE_RESERVATION_OPEN,
    WO_CLOSE_TASK_PENDING,
    WO_ISSUE_COST_FINALIZED,
    WO_ISSUE_STATUS_LOCKED,
    WO_PERMIT_NOT_FOUND,
    WO_PERMIT_STATUS_INVALID,
    WO_PERMIT_TYPE_REQUIRED,
    WO_RELEASE_PERMIT_REQUIRED,
    WO_STATUS_WRITE_FORBIDDEN,
)
from meta.core.asset_rule_params import PARAM_ALLOW_PERMIT_BYPASS
from meta.core.exceptions import StateMachineViolationError
from meta.core.interceptors.work_order_lifecycle_guard_interceptor import (
    INTERNAL_LIFECYCLE_KEY,
    WorkOrderLifecycleGuardInterceptor,
)
from meta.core.sql_adapters import SQLiteAdapter
from meta.services.work_order_closure_service import WorkOrderClosureService
from meta.services.work_order_service import (
    PERMIT_BYPASS_EVENT,
    STATUS_IN_PROGRESS,
    WorkOrderError,
    WorkOrderService,
)
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared import work_order_cost_fixtures as fx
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
    # v518 终算快照 + 外协金额聚合所需引用表
    'work_order_cost_snapshot',
    'type_definitions',
    'purchase_order_lines',
    'vendor_invoice_lines',
    # P2-d：完工入库量校验读收货行（工单来源 + 已过账 posted_qty）
    'deliveries',
    'delivery_lines',
]


@pytest.fixture()
def ds():
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn()
    create_tables(conn, TABLES)
    # receipt_lines 真实库为视图，子集快照取不到，用最小列形状占位
    fx.create_aux_tables(conn)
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

def _context(status, *, current=None, action='crud_update', internal=False,
             object_type='work_order', data_source=None):
    extra = {INTERNAL_LIFECYCLE_KEY: True} if internal else {}
    params = {'id': 1}
    if status is not None:
        params['status'] = status
    return SimpleNamespace(
        meta_object=SimpleNamespace(id=object_type),
        action=action,
        params=params,
        old_data={'status': current} if current else None,
        object_id=1,
        data_source=data_source,
        extra=extra,
    )


def test_guard_rejects_any_generic_status_write():
    """任意状态（不止终态）都不得经通用 PUT 写入。"""
    interceptor = WorkOrderLifecycleGuardInterceptor()
    for status in ('In Progress', 'Waiting', 'Resolved', 'Closed', 'Cancelled'):
        context = _context(status)
        assert interceptor.should_execute(context) is True
        with pytest.raises(StateMachineViolationError) as caught:
            interceptor.before_action(context)
        detail = caught.value.details[0]
        assert detail['rule'] == WO_STATUS_WRITE_FORBIDDEN
        assert detail['params']['allowed_endpoint']
        assert detail['trace_id']


def test_guard_allows_same_status_and_internal_marker():
    interceptor = WorkOrderLifecycleGuardInterceptor()
    # 同值回写（整对象保存）放行
    assert interceptor.before_action(
        _context('Resolved', current='Resolved')) is None
    # 内部领域命令标记放行
    assert interceptor.before_action(_context('Closed', internal=True)) is None


def test_guard_ignores_non_status_and_other_objects():
    interceptor = WorkOrderLifecycleGuardInterceptor()
    assert interceptor.should_execute(_context(None)) is False
    assert interceptor.should_execute(
        _context('Closed', object_type='project')) is False


def test_guard_rejects_create_with_non_new_status():
    interceptor = WorkOrderLifecycleGuardInterceptor()
    with pytest.raises(StateMachineViolationError) as caught:
        interceptor.before_action(_context('Closed', action='crud_create'))
    assert caught.value.details[0]['params']['action'] == 'create'
    assert interceptor.before_action(
        _context('New', action='crud_create')) is None


# --------------------------------------------------------------- 阻断清单预览

def test_list_blockers_close_empty(ds):
    work_order_id = _work_order(ds, 'Resolved')
    result = WorkOrderClosureService(ds).list_blockers(work_order_id, 'close')

    assert result == {'id': work_order_id, 'status': 'Resolved',
                      'closeable': True, 'blockers': []}


def test_list_blockers_close_reports_all_categories(ds):
    work_order_id = _work_order(ds, 'Resolved', is_permit_required=1)
    ds.insert('tasks', {
        'id': 'task-block-%s' % work_order_id, 'title': '现场作业',
        'executor_type': 'human', 'status': 'pending',
        'doc_ref': 'work_order:%s' % work_order_id})
    ds.insert('work_order_operations', {
        'work_order_id': work_order_id, 'seq': 1,
        'operation_name': '拆检', 'status': 'running'})
    ds.insert('work_order_permits', {
        'work_order_id': work_order_id, 'permit_no': 'PM-%s' % work_order_id,
        'permit_type': 'hot_work', 'status': 'issued'})
    _component(ds, work_order_id, issued=3, returned=1)
    _reservation(ds, work_order_id, status='open')

    result = WorkOrderClosureService(ds).list_blockers(work_order_id, 'close')

    assert result['closeable'] is False
    assert {b['code'] for b in result['blockers']} == {
        WO_CLOSE_TASK_PENDING, WO_CLOSE_OPERATION_PENDING,
        WO_CLOSE_PERMIT_OPEN, WO_CLOSE_MATERIAL_OPEN,
        WO_CLOSE_RESERVATION_OPEN,
    }
    assert all(b['details'] for b in result['blockers'])


def test_list_blockers_cancel_only_counts_material(ds):
    work_order_id = _work_order(ds, 'In Progress')
    _reservation(ds, work_order_id, status='open')
    _component(ds, work_order_id, issued=2, returned=2)

    result = WorkOrderClosureService(ds).list_blockers(work_order_id, 'cancel')

    assert result['closeable'] is True
    assert result['blockers'] == []

    _component(ds, work_order_id, issued=2, returned=0)
    blocked = WorkOrderClosureService(ds).list_blockers(work_order_id, 'cancel')
    assert [b['code'] for b in blocked['blockers']] == [WO_CANCEL_MATERIAL_OPEN]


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


# --------------------------------------------------------------- 专用命令路由

class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


class _FakeTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': '1', 'username': 'tester', 'token_version': 0,
                'permissions': ['*']}


_AUTH = {'Authorization': 'Bearer test-token', 'Content-Type': 'application/json'}


def test_command_routes_hold_resume_resolve_and_blockers(ds, monkeypatch):
    """开工 → 挂起 → 恢复 → 技术完成 → 关单阻断清单，全走专用入口。"""
    from flask import Flask

    import meta.api.work_order_api as wo_api
    import meta.services.auth_middleware as auth_mw

    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    wo_api.init_service(ds)
    app = Flask(__name__)
    app.register_blueprint(wo_api.work_order_bp)
    client = app.test_client()
    work_order_id = _work_order(ds, 'New')
    ds.insert('work_order_operations', {
        'work_order_id': work_order_id, 'seq': 1,
        'operation_name': '检修', 'status': 'completed', 'count_point': 0})
    try:
        started = client.post(
            '/api/v1/work-orders/%s/start' % work_order_id,
            headers=_AUTH, json={})
        assert started.status_code == 200, started.get_json()
        assert started.get_json()['data']['status'] == 'In Progress'

        held = client.post(
            '/api/v1/work-orders/%s/hold' % work_order_id,
            headers=_AUTH, json={'note': '等备件'})
        assert held.status_code == 200, held.get_json()
        assert held.get_json()['data']['status'] == 'Waiting'

        resumed = client.post(
            '/api/v1/work-orders/%s/resume' % work_order_id,
            headers=_AUTH, json={})
        assert resumed.status_code == 200, resumed.get_json()
        assert resumed.get_json()['data']['status'] == 'In Progress'

        resolved = client.post(
            '/api/v1/work-orders/%s/resolve' % work_order_id,
            headers=_AUTH, json={'failure_code': 'F-01', 'note': '已修复'})
        assert resolved.status_code == 200, resolved.get_json()
        assert resolved.get_json()['data']['status'] == 'Resolved'

        blockers = client.get(
            '/api/v1/work-orders/%s/close-blockers' % work_order_id,
            headers=_AUTH)
        assert blockers.status_code == 200, blockers.get_json()
        assert blockers.get_json()['data']['closeable'] is True

        cancel_view = client.get(
            '/api/v1/work-orders/%s/cancel-blockers' % work_order_id,
            headers=_AUTH)
        assert cancel_view.status_code == 200, cancel_view.get_json()
        assert cancel_view.get_json()['data']['blockers'] == []
    finally:
        wo_api._service = None


# =====================================================================
# 工作许可门禁（批次 4 / v391）
#
# 覆盖:
#   ① 无许可 → 阻断（reason=missing）
#   ② 许可未签发 → 阻断（reason=not_issued）
#   ③ 许可已过期 → 阻断（reason=expired）
#   ④ 有效期内已签发 → 放行
#   ⑤ 旁路需 allow_permit_bypass + release_override_reason 同时满足
#
# 口径: `work_order_permits` 表结构取自 generated_schema.sql（create_tables），
#       不手搓 DDL；许可类型码值来自 PERMIT_TYPE 字典，测试直接写码值。
# =====================================================================

PERMIT_TABLES = (
    'work_orders',
    'work_order_operations',
    'work_order_permits',
    'service_events',
    'change_events',
    'number_sequences',
    'rule_traces',
    # work_orders / change_events 的外键父表：连接池强制 PRAGMA foreign_keys=ON，
    # 父表缺失时 INSERT 会报 "no such table"（与业务无关，只为满足引用完整性）
    'type_definitions',
    'sales_order_schedules',
    'sales_orders',
    'sales_order_lines',
    'customer_accounts',
    'sla_coverages',
    'equipment',
    'skills',
    'resource_groups',
    'cases',
    'work_plans',
    'work_plan_lines',
    'work_plan_forecasts',
    'audit_logs',
    # work_order_operations.planned_subcontractor_party_id 外键父表（并发工序外协）
    'parties',
)
NOW = '2026-06-01 10:00:00'


@pytest.fixture()
def ds_adapter(tmp_path):
    from meta.tests import test_db_support as _tds
    from meta.tests.shared.mocks import MemDataSource
    conn = _tds.new_compat_conn()
    create_tables(conn, PERMIT_TABLES, with_indexes=True)
    return MemDataSource(conn)


def _permit_work_order(ds, required=1):
    cursor = insert(ds, 'work_orders', work_order_no='WO-PT-1',
                    order_type='service', status='New',
                    is_permit_required=required)
    wo_id = cursor.lastrowid
    insert(ds, 'work_order_operations', work_order_id=wo_id, seq=1,
           operation_name='拆检', count_point=0, status='completed')
    return wo_id


def _release(svc, wo_id, **kwargs):
    return svc.start_work_order(wo_id, now=NOW, actor='tester', **kwargs)


def _events(ds, wo_id):
    return [row['event_type'] for row in ds.query(
        'SELECT event_type FROM service_events WHERE work_order_id = ?',
        [wo_id])]


def test_release_blocked_without_permit(ds_adapter):
    """无任何许可：阻断并给出 reason=missing。"""
    ds = ds_adapter
    wo_id = _permit_work_order(ds)
    svc = WorkOrderService(ds)

    with pytest.raises(WorkOrderError) as exc:
        _release(svc, wo_id)

    assert exc.value.rule == WO_RELEASE_PERMIT_REQUIRED
    assert exc.value.details['reason'] == 'missing'
    assert ds.query('SELECT status FROM work_orders WHERE id = ?',
                    [wo_id])[0]['status'] == 'New'


def test_release_blocked_when_permit_not_issued(ds_adapter):
    """许可申请中（未签发）：阻断并给出 reason=not_issued。"""
    ds = ds_adapter
    wo_id = _permit_work_order(ds)
    svc = WorkOrderService(ds)
    svc.record_permit(wo_id, {'permit_type': 'electrical',
                              'status': 'requested', 'permit_no': 'PT-T-001'})

    with pytest.raises(WorkOrderError) as exc:
        _release(svc, wo_id)

    assert exc.value.rule == WO_RELEASE_PERMIT_REQUIRED
    assert exc.value.details['reason'] == 'not_issued'


def test_release_blocked_when_permit_expired(ds_adapter):
    """已签发但有效期已过：阻断并给出 reason=expired。"""
    ds = ds_adapter
    wo_id = _permit_work_order(ds)
    svc = WorkOrderService(ds)
    svc.record_permit(wo_id, {
        'permit_type': 'thermal', 'permit_no': 'PT-T-002',
        'valid_from': '2026-01-01 00:00:00',
        'valid_to': '2026-05-31 23:59:59',
    })

    with pytest.raises(WorkOrderError) as exc:
        _release(svc, wo_id)

    assert exc.value.details['reason'] == 'expired'


def test_release_passes_with_valid_permit(ds_adapter):
    """有效期内已签发：放行并写 released_at。"""
    ds = ds_adapter
    wo_id = _permit_work_order(ds)
    svc = WorkOrderService(ds)
    svc.record_permit(wo_id, {
        'permit_type': 'confined_space', 'permit_no': 'PT-T-003',
        'valid_from': '2026-05-01 00:00:00',
        'valid_to': '2026-06-30 23:59:59',
    })

    out = _release(svc, wo_id)

    assert out['status'] == STATUS_IN_PROGRESS
    assert ds.query('SELECT released_at FROM work_orders WHERE id = ?',
                    [wo_id])[0]['released_at'] == NOW


def test_permit_guards_emit_block_traces(ds_adapter):
    """3 条许可入参/查无阻断：各落 1 行 block trace，rule_key 来自 RULES。"""
    ds = ds_adapter
    wo_id = _permit_work_order(ds)
    svc = WorkOrderService(ds)

    with pytest.raises(WorkOrderError):
        svc.record_permit(wo_id, {'permit_type': ''})
    with pytest.raises(WorkOrderError):
        svc.record_permit(wo_id, {'permit_type': 'electrical',
                                  'status': 'bogus'})
    with pytest.raises(WorkOrderError):
        svc.revoke_permit(999999)

    rows = ds.query(
        "SELECT violation_code, rule_key, decision, object_type "
        "FROM rule_traces WHERE decision = 'block' ORDER BY id")
    assert [row['violation_code'] for row in rows] == [
        WO_PERMIT_TYPE_REQUIRED, WO_PERMIT_STATUS_INVALID, WO_PERMIT_NOT_FOUND]
    for row in rows:
        assert row['rule_key'] == RULES[row['violation_code']]['rule_key']
        assert row['object_type'] == 'work_order_permit'


def test_permit_bypass_requires_reason(ds_adapter, monkeypatch):
    """旁路：参数开启但无原因仍阻断；原因齐备才放行并留痕。"""
    ds = ds_adapter
    wo_id = _permit_work_order(ds)
    svc = WorkOrderService(ds)
    monkeypatch.setattr(
        svc, '_rule_parameter_with_dims',
        lambda code, default, dims: True
        if code == PARAM_ALLOW_PERMIT_BYPASS else default)

    with pytest.raises(WorkOrderError):
        _release(svc, wo_id)

    out = _release(svc, wo_id, release_override_reason='抢修放行')

    assert out['status'] == STATUS_IN_PROGRESS
    assert PERMIT_BYPASS_EVENT in _events(ds, wo_id)
    row = ds.query('SELECT release_override_reason FROM work_orders WHERE id = ?',
                   [wo_id])[0]
    assert row['release_override_reason'] == '抢修放行'


# =====================================================================
# [工序委外 P2] work_order_cost 外协实际金额聚合
#
# 对应 spec §9 / §17.8（T8）：
#   外协实际 = vendor_invoice_line.net_amount
#     → (order_line_id / receipt_line_id) → purchase_order_line
#     → work_order_operation → work_order
#   仅统计 line_category='subcontract' 的 PO 行；扣款行以负金额自然抵减。
# =====================================================================

def _cost(conn):
    cursor = conn.execute(
        'SELECT * FROM work_order_cost WHERE work_order_id = 1')
    row = cursor.fetchone()
    return dict(zip([col[0] for col in cursor.description], row))


def test_outsourced_amount_sums_processing_fee_and_deduction():
    """加工费 + 扣款（负金额）净额 = 80，并计入直接成本合计。"""
    conn = fx.build()
    fx.add_invoice(conn, 1, 100, order_line_id=602)
    fx.add_invoice(conn, 2, -20, order_line_id=602)
    # 非委外 PO 行不计入
    fx.add_invoice(conn, 3, 999, order_line_id=604, line_type_id=702)

    cost = _cost(conn)
    assert cost['material_actual_amount'] == 1000.0
    assert cost['outsourced_actual_amount'] == pytest.approx(80.0)
    assert cost['total_actual_amount'] == pytest.approx(1080.0)
    conn.close()


def test_outsourced_amount_resolves_receipt_line():
    """发票行只挂收货行时，经 receipt_line.order_line_id 回溯委外 PO 行。"""
    conn = fx.build()
    fx.add_receipt_line(conn, 900, 602)
    fx.add_invoice(conn, 1, 50, receipt_line_id=900)

    cost = _cost(conn)
    assert cost['outsourced_actual_amount'] == pytest.approx(50.0)
    assert cost['total_actual_amount'] == pytest.approx(1050.0)
    conn.close()


# =====================================================================
# [MTO P2-d] 关单强制完工入库（D1 转正）
#
# 口径：完工入库量 = 工单来源、已过账收货行的 posted_qty 之和，与 produce
#       闸口 / 完工-发运影子比对同源；仅生产工单 + 有计划数量时判定。
# =====================================================================

def _completion_receipt(ds, work_order_id, qty, status='posted') -> int:
    delivery_id = ds.insert('deliveries', {
        'delivery_no': 'RCV-P2D-%04d' % _next(),
        'doc_type': 'purchase_delivery',
        'direction': 'internal',
        'status': status,
        'source_doc_type': 'work_order',
        'source_doc_id': work_order_id,
    })
    return ds.insert('delivery_lines', {
        'delivery_id': delivery_id,
        'line_no': _next(),
        'item_id': 11,
        'planned_qty': qty,
        'arrived_qty': qty,
        'posted_qty': qty,
    })


def test_close_blocked_when_completion_receipt_short(ds):
    """生产工单完工入库 6 < 计划 10：预览与实关都阻断。"""
    work_order_id = _work_order(ds, 'Resolved', order_type='production',
                                planned_qty=10)
    _completion_receipt(ds, work_order_id, 6)

    preview = WorkOrderClosureService(ds).list_blockers(
        work_order_id, 'close')
    assert preview['closeable'] is False
    assert [b['code'] for b in preview['blockers']] == [
        WO_CLOSE_COMPLETION_SHORT]
    assert preview['blockers'][0]['details']['completion_short'][0][
        'short_qty'] == pytest.approx(4.0)

    _assert_rule(
        lambda: WorkOrderClosureService(ds).close_work_order(work_order_id),
        WO_CLOSE_COMPLETION_SHORT,
        lambda: ds.find_by_id('work_orders', work_order_id)['status'],
    )


def test_close_allowed_when_completion_receipt_covers_plan(ds):
    work_order_id = _work_order(ds, 'Resolved', order_type='production',
                                planned_qty=10)
    _completion_receipt(ds, work_order_id, 10)

    result = WorkOrderClosureService(ds).close_work_order(
        work_order_id, actor='alice')

    assert result['status'] == 'Closed'


def test_close_ignores_unposted_completion_receipt(ds):
    """已到货未过账不算完工入库（与 produce 闸口同源）。"""
    work_order_id = _work_order(ds, 'Resolved', order_type='production',
                                planned_qty=10)
    _completion_receipt(ds, work_order_id, 10, status='released')

    _assert_rule(
        lambda: WorkOrderClosureService(ds).close_work_order(work_order_id),
        WO_CLOSE_COMPLETION_SHORT,
        lambda: ds.find_by_id('work_orders', work_order_id)['status'],
    )


def test_close_service_work_order_not_gated_by_completion(ds):
    """服务工单不入库，关单不受完工入库校验影响。"""
    work_order_id = _work_order(ds, 'Resolved', planned_qty=10)

    result = WorkOrderClosureService(ds).close_work_order(
        work_order_id, actor='alice')

    assert result['status'] == 'Closed'
