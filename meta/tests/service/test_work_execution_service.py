# -*- coding: utf-8 -*-
"""A8 作业执行服务测试（P0-T2 / T3 / T4 / T5 / T7；对应任务册 §14.7）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_work_execution_service.py
"""
import inspect

import pytest

from meta.core.feature_flags import set_flag
from meta.services.inventory_guard_service import InventoryError
from meta.services.work_execution_service import (
    EXCEPTION_MATRIX, WorkExecutionService)
from meta.tests.inventory_test_doubles import LOCATION_ID, MemDS
from meta.tests.shared.work_execution_fixtures import (
    GROUP_ID, NEW_KIND_TASK_ID, NON_MOVE_TASK_ID, RESERVATION_ID, TASK_ID,
    TO_LOCATION_ID, WAVE_ID, add_group_wave_links, add_kind_task,
    add_non_move_task_with_wt, add_open_exception, add_operation_projection,
    add_progress_views, build_work_execution_db, operation_status,
    unknown_kind_rejected)

RESOLUTIONS = ('reallocate', 'adjust', 'reserve_release', 'return_to_stock',
               'manual_review', 'escalate_case')


def _setup(planned=10.0, with_reservation=False):
    conn = build_work_execution_db(planned, with_reservation)
    return conn, MemDS(conn)


def _txn_count(conn):
    return conn.execute(
        'SELECT COUNT(*) FROM inventory_transactions').fetchone()[0]


def _qty_at(conn, location_id):
    row = conn.execute(
        'SELECT COALESCE(SUM(qty_on_hand), 0) FROM inventory_balances '
        'WHERE location_id = ?', [location_id]).fetchone()
    return float(row[0] or 0)


def _confirm(ds, qty, token='tok-1', exception=None, lines=None):
    payload = {'client_token': token,
               'lines': lines or [{'seq': 1, 'qty': qty}]}
    if exception:
        payload['exception'] = exception
    return WorkExecutionService(ds).confirm_task(TASK_ID, payload, 'tester')


def test_replay_same_token_keeps_transactions():
    """1. 同一 client_token 两次确认：事务数不变。"""
    conn, ds = _setup()
    first = _confirm(ds, 10)
    count = _txn_count(conn)
    assert count == 2
    second = _confirm(ds, 10)
    assert _txn_count(conn) == count
    assert second.get('idempotent_replay') is True
    assert second['confirmed_qty'] == first['confirmed_qty'] == 10


def test_partial_then_done_and_reservation_closed():
    """2. 6+4 两次确认：done、qty_fulfilled=10、预留关闭。"""
    conn, ds = _setup(with_reservation=True)
    first = _confirm(ds, 6, token='tok-a')
    assert first['task_status'] == 'in_progress'
    assert first['confirmed_qty'] == 6
    second = _confirm(ds, 4, token='tok-b')
    assert second['task_status'] == 'done'
    assert second['confirmed_qty'] == 10
    assert second['remaining_qty'] == 0
    row = conn.execute(
        'SELECT qty_fulfilled, status FROM inventory_reservations WHERE id = ?',
        [RESERVATION_ID]).fetchone()
    assert float(row[0]) == 10
    assert row[1] == 'closed'
    assert second['confirmed_qty'] == _qty_at(conn, TO_LOCATION_ID)


def test_over_confirm_rejected_without_transactions():
    """3. 确认 11 > 计划 10：拒绝且无事务落库。"""
    conn, ds = _setup()
    with pytest.raises(InventoryError) as exc:
        _confirm(ds, 11)
    assert exc.value.code == 'TASK_QTY_EXCEEDED'
    assert _txn_count(conn) == 0
    status = conn.execute(
        'SELECT status FROM tasks WHERE id = ?', [TASK_ID]).fetchone()[0]
    assert status == 'ready'


def test_reverse_restores_balance_and_keeps_done():
    """4. 冲销后余额与已确认量回到确认前，任务仍 done。"""
    conn, ds = _setup(with_reservation=True)
    _confirm(ds, 10)
    assert _qty_at(conn, TO_LOCATION_ID) == 10
    result = WorkExecutionService(ds).reverse_task(
        TASK_ID, {'reason': '误确认'}, 'tester')
    assert result['confirmed_qty'] == 0
    assert result['task_status'] == 'done'
    assert _qty_at(conn, TO_LOCATION_ID) == 0
    row = conn.execute(
        'SELECT qty_fulfilled FROM inventory_reservations WHERE id = ?',
        [RESERVATION_ID]).fetchone()
    assert float(row[0]) == 0


def test_second_reverse_rejected():
    """5. 二次冲销被拒。"""
    conn, ds = _setup()
    _confirm(ds, 10)
    service = WorkExecutionService(ds)
    service.reverse_task(TASK_ID, {}, 'tester')
    with pytest.raises(InventoryError) as exc:
        service.reverse_task(TASK_ID, {}, 'tester')
    assert exc.value.code == 'TASK_REVERSAL_DUPLICATE'


def test_exception_matrix_42_cells():
    """6. 矩阵 42 格遍历：白名单内放行，其余拒绝；状态映射正确。"""
    allowed = 0
    rejected = 0
    for index, (exception_type, resolutions) in enumerate(
            EXCEPTION_MATRIX.items()):
        for resolution in RESOLUTIONS:
            conn, ds = _setup()
            exception = {'type': exception_type, 'resolution': resolution,
                         'note': 'matrix'}
            if resolution == 'escalate_case':
                exception['case_id'] = 5000 + index * 10
            try:
                result = _confirm(ds, 10, token='mx-%s-%s' % (exception_type,
                                                              resolution),
                                  exception=exception)
            except InventoryError as error:
                assert error.code == 'TASK_EXCEPTION_MATRIX_INVALID'
                rejected += 1
                assert _txn_count(conn) == 0
                continue
            allowed += 1
            assert resolution in resolutions
            if resolution in ('manual_review', 'escalate_case'):
                assert result['task_status'] == 'blocked'
            else:
                assert result['task_status'] == 'done'
            if resolution == 'reallocate':
                rows = conn.execute(
                    'SELECT origin_key FROM tasks WHERE id <> ?', [TASK_ID]
                ).fetchall()
                assert rows and rows[0][0].endswith('#r1')
    assert allowed == sum(len(v) for v in EXCEPTION_MATRIX.values())
    assert allowed + rejected == 42
    assert allowed == 28 and rejected == 14


def test_duplicate_escalation_rejected():
    """7. 同一异常上升级：第二次被拒。"""
    conn, ds = _setup()
    exception = {'type': 'other', 'resolution': 'escalate_case', 'case_id': 88}
    _confirm(ds, 10, token='esc-1', exception=exception)
    assert conn.execute(
        'SELECT COUNT(*) FROM task_exceptions WHERE case_id = 88'
    ).fetchone()[0] == 1
    with pytest.raises(InventoryError):
        _confirm(ds, 10, token='esc-2', exception=exception)
    assert conn.execute(
        'SELECT COUNT(*) FROM task_exceptions WHERE case_id = 88'
    ).fetchone()[0] == 1


def test_no_direct_write_path():
    """8. 服务内不存在直接改写事务账 / HU 事件的路径。"""
    source = inspect.getsource(WorkExecutionService)
    forbidden = ('UPDATE inventory_transactions', 'DELETE ' + 'FROM '
                 'inventory_transactions', 'UPDATE hu_transactions',
                 'DELETE ' + 'FROM hu_transactions')
    for needle in forbidden:
        assert needle not in source


def test_feature_flag_disabled_rejects_work_task():
    """9. M6：总开关关闭时拒绝确认与冲销 task_kind 非空任务。"""
    conn, ds = _setup()
    set_flag('ENABLE_WMS_WORK_EXECUTION', False)
    try:
        with pytest.raises(InventoryError) as confirm_error:
            _confirm(ds, 10)
        assert confirm_error.value.code == 'TASK_FEATURE_DISABLED'
        with pytest.raises(InventoryError) as reverse_error:
            WorkExecutionService(ds).reverse_task(TASK_ID, {}, 'tester')
        assert reverse_error.value.code == 'TASK_FEATURE_DISABLED'
        assert _txn_count(conn) == 0
    finally:
        set_flag('ENABLE_WMS_WORK_EXECUTION', True)


def test_operation_status_projection_recomputed():
    """10. XD-6：任务状态迁移同事务重算工序投影（running → completed）。"""
    conn, ds = _setup()
    add_operation_projection(conn)
    assert operation_status(conn) == 'pending'
    _confirm(ds, 6, token='proj-1')
    assert operation_status(conn) == 'running'
    _confirm(ds, 4, token='proj-2')
    assert operation_status(conn) == 'completed'


def test_new_kind_runs_without_code_change():
    """11. SOT-E14：新增 profile 行（kind 已入枚举）即可执行，服务无 kind 分支。"""
    conn, ds = _setup()
    add_kind_task(conn)
    result = WorkExecutionService(ds).confirm_task(
        NEW_KIND_TASK_ID,
        {'client_token': 'tok-new-kind', 'lines': [{'seq': 1, 'qty': 5}]},
        'tester')
    assert result['task_status'] == 'done'
    assert result['confirmed_qty'] == 5


def test_non_move_kind_rejects_warehouse_task():
    """12. EX-13：非移动类存在 warehouse_task 时拒绝确认。"""
    conn, ds = _setup()
    add_non_move_task_with_wt(conn)
    with pytest.raises(InventoryError) as error:
        WorkExecutionService(ds).confirm_task(
            NON_MOVE_TASK_ID,
            {'client_token': 'tok-count', 'lines': [{'seq': 1, 'qty': 5}]},
            'tester')
    assert error.value.code == 'TASK_WT_NOT_ALLOWED'
    assert _txn_count(conn) == 0


def test_open_exception_blocks_done():
    """13. EX-12：存在 open 异常的任务不得进入 done。"""
    conn, ds = _setup()
    add_open_exception(conn)
    with pytest.raises(InventoryError) as error:
        _confirm(ds, 10)
    assert error.value.code == 'TASK_EXCEPTION_OPEN'
    assert _txn_count(conn) == 0
    row = conn.execute('SELECT status FROM tasks WHERE id = ?',
                       [TASK_ID]).fetchone()
    assert row[0] == 'ready'


def test_progress_views_aggregate_read_time():
    """14. AC-08：v_task_group_progress / v_wave_progress 读时聚合。"""
    conn, ds = _setup()
    add_progress_views(conn)
    add_group_wave_links(conn)
    _confirm(ds, 10)

    group = conn.execute(
        'SELECT task_total, task_done, task_open, progress_pct '
        'FROM v_task_group_progress WHERE group_id = ?',
        [GROUP_ID]).fetchone()
    assert group == (1, 1, 0, 100.0)

    wave = conn.execute(
        'SELECT line_count, qty_requested, qty_confirmed, task_count, '
        'task_done FROM v_wave_progress WHERE wave_id = ?',
        [WAVE_ID]).fetchone()
    assert wave == (1, 10.0, 10.0, 1, 1)


def test_unknown_kind_rejected_by_enum():
    """15. EX-01 负向：枚举外的 task_kind 无法落库。"""
    conn, _ds = _setup()
    assert unknown_kind_rejected(conn) is True
