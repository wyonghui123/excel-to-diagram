# -*- coding: utf-8 -*-
"""A8 作业执行服务测试（P0-T2 / T3 / T4 / T5 / T7；对应任务册 §14.7）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_work_execution_service.py
"""
import inspect
import json

import pytest

from meta.core.asset_rule_codes import (
    LOC_CAPACITY_EXCEEDED, LOC_MIX_FORBIDDEN)
from meta.core.asset_rule_params import (
    PARAM_WMS_LOCATION_CAPACITY_MODE, PARAM_WMS_LOCATION_MIXING_MODE,
    PARAM_WMS_MIXING_TRACE_ENABLED)
from meta.core.feature_flags import set_flag
from meta.services.inventory_guard_service import InventoryError
from meta.services.work_execution_service import (
    EXCEPTION_MATRIX, WorkExecutionService)
from meta.tests.inventory_test_doubles import (
    BATCH_ID, ITEM_ID, LOCATION_ID, MemDS, ORG_ID, UOM_ID)
from meta.tests.shared.work_execution_fixtures import (
    GROUP_ID, HU_ID, NEW_KIND_TASK_ID, NON_MOVE_TASK_ID, PUTAWAY_CLASS_ID,
    PUTAWAY_TASK_ID, RESERVATION_ID, TASK_ID, TO_LOCATION_ID, WAVE_ID,
    add_balance, add_group_wave_links, add_handling_unit, add_hu_with_contents,
    add_kind_task, add_non_move_task_with_wt, add_open_exception,
    add_operation_projection, add_org_feature_parameter, add_progress_views,
    build_putaway_db, build_work_execution_db, operation_status,
    set_balance_reserved, set_item_volume, set_location_class,
    set_org_feature_orgs, set_rule_parameter, set_task_kind,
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
            # v387：manual_review 落 pending_review；升级案落 escalated；
            # 其余处置直接 resolved
            expected_status = {'manual_review': 'pending_review',
                               'escalate_case': 'escalated'}.get(
                                   resolution, 'resolved')
            row = conn.execute(
                'SELECT status FROM task_exceptions WHERE task_id = ?',
                [TASK_ID]).fetchone()
            assert row and row[0] == expected_status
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


def test_org_feature_disabled_rejects_confirm_and_reverse():
    """9a. M6：全局开 + 仓未启用 → 拒绝确认与冲销。"""
    conn, ds = _setup()
    add_org_feature_parameter(conn)  # 默认 false，无穷举启用行
    with pytest.raises(InventoryError) as confirm_error:
        _confirm(ds, 10)
    assert confirm_error.value.code == 'TASK_ORG_FEATURE_DISABLED'
    assert _txn_count(conn) == 0

    set_org_feature_orgs(conn, [ORG_ID])
    _confirm(ds, 10, token='tok-org-on')
    set_org_feature_orgs(conn, [])  # 仓停用后再冲销
    with pytest.raises(InventoryError) as reverse_error:
        WorkExecutionService(ds).reverse_task(TASK_ID, {}, 'tester')
    assert reverse_error.value.code == 'TASK_ORG_FEATURE_DISABLED'


def test_org_feature_enabled_allows_work_task():
    """9b. M6：全局开 + 仓启用 → 确认通过。"""
    conn, ds = _setup()
    add_org_feature_parameter(conn, [ORG_ID])
    result = _confirm(ds, 10)
    assert result['task_status'] == 'done'
    assert _txn_count(conn) == 2


def test_global_flag_wins_over_org_enable():
    """9c. M6：全局关闭优先于按仓启用。"""
    conn, ds = _setup()
    add_org_feature_parameter(conn, [ORG_ID])
    set_flag('ENABLE_WMS_WORK_EXECUTION', False)
    try:
        with pytest.raises(InventoryError) as error:
            _confirm(ds, 10)
        assert error.value.code == 'TASK_FEATURE_DISABLED'
    finally:
        set_flag('ENABLE_WMS_WORK_EXECUTION', True)
    assert _txn_count(conn) == 0


def test_replay_exempt_from_org_gate():
    """9d. M6：同 token 重放不受按仓开关影响。"""
    conn, ds = _setup()
    add_org_feature_parameter(conn, [ORG_ID])
    _confirm(ds, 10, token='tok-replay')
    count = _txn_count(conn)
    set_org_feature_orgs(conn, [])
    replay = _confirm(ds, 10, token='tok-replay')
    assert replay.get('idempotent_replay') is True
    assert _txn_count(conn) == count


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


def test_ac05_hu_move_expands_contents_to_quantity_pairs():
    """16. AC-05 / SOT-E23：2 物料 × 2 批次 HU 移动 = 4 对分录 + 1 条 HU 事件。"""
    conn, ds = _setup(planned=10.0)
    # 批次号是全局主键（一个批次只属于一个物料），2 物料 × 2 批次用 4 个 ID
    add_hu_with_contents(conn, [
        (ITEM_ID, BATCH_ID, 2.5, UOM_ID),
        (ITEM_ID, BATCH_ID + 1, 2.5, UOM_ID),
        (ITEM_ID + 1, BATCH_ID + 2, 2.5, UOM_ID),
        (ITEM_ID + 1, BATCH_ID + 3, 2.5, UOM_ID),
    ])
    WorkExecutionService(ds).confirm_task(
        TASK_ID, {'client_token': 'tok-hu',
                  'lines': [{'seq': 1, 'qty': 10}]}, 'tester')
    out_count = conn.execute(
        "SELECT COUNT(*) FROM inventory_transactions WHERE direction = 'out'"
    ).fetchone()[0]
    in_count = conn.execute(
        "SELECT COUNT(*) FROM inventory_transactions WHERE direction = 'in'"
    ).fetchone()[0]
    assert (out_count, in_count) == (4, 4)
    groups = conn.execute(
        'SELECT COUNT(DISTINCT transfer_group_id) FROM inventory_transactions'
    ).fetchone()[0]
    assert groups == 4
    hu_event = conn.execute(
        "SELECT COUNT(*) FROM hu_transactions WHERE hu_id = ? AND "
        "txn_type = 'move'", [HU_ID]).fetchone()[0]
    assert hu_event == 1
    hu = conn.execute('SELECT location_id FROM handling_units WHERE id = ?',
                      [HU_ID]).fetchone()
    assert hu[0] == TO_LOCATION_ID


def test_hu_partial_confirm_rejected():
    """17. 整 HU 不允许部分搬：部分取出必须先拆 HU。"""
    conn, ds = _setup(planned=10.0)
    add_hu_with_contents(conn, [(ITEM_ID, BATCH_ID, 10.0, UOM_ID)])
    with pytest.raises(InventoryError) as exc:
        _confirm(ds, 4, token='tok-hu-partial')
    assert exc.value.code == 'TASK_HU_CONTENT_MISMATCH'
    assert _txn_count(conn) == 0


def test_reserved_projection_rebuilt_after_fulfilment():
    """18. SOT-E24：预留核销后余额占用列由唯一入口重算。"""
    conn, ds = _setup(with_reservation=True)
    set_balance_reserved(conn, 10)
    _confirm(ds, 10)
    row = conn.execute(
        'SELECT qty_reserved FROM inventory_balances WHERE org_id = ? AND '
        'location_id = ? AND item_id = ? AND batch_id = ?',
        [ORG_ID, LOCATION_ID, ITEM_ID, BATCH_ID]).fetchone()
    assert float(row[0]) == 0


def test_concurrent_duplicate_integrity_error_returns_replay(monkeypatch):
    """§4：并发同 token 撞过账唯一键 → 捕获后按幂等返回首次投影。"""
    import sqlite3

    conn, ds = _setup()
    _confirm(ds, 10)
    count = _txn_count(conn)

    service = WorkExecutionService(ds)

    def _boom(*args, **kwargs):
        raise sqlite3.IntegrityError(
            'UNIQUE constraint failed: inventory_transactions.'
            'tenant_id, inventory_transactions.source_event_key, '
            'inventory_transactions.source_line_id')

    monkeypatch.setattr(service, '_confirm_task', _boom)
    replay = service.confirm_task(
        TASK_ID, {'client_token': 'tok-1',
                  'lines': [{'seq': 1, 'qty': 10}]}, 'tester')
    assert replay['idempotent_replay'] is True
    assert replay['confirmed_qty'] == 10
    assert _txn_count(conn) == count


def test_integrity_error_without_posted_event_reraises(monkeypatch):
    """§4：非幂等命中的 IntegrityError 不吞，原样抛出。"""
    import sqlite3

    _conn, ds = _setup()
    service = WorkExecutionService(ds)

    def _boom(*args, **kwargs):
        raise sqlite3.IntegrityError('UNIQUE constraint failed: other')

    monkeypatch.setattr(service, '_confirm_task', _boom)
    with pytest.raises(sqlite3.IntegrityError):
        service.confirm_task(
            TASK_ID, {'client_token': 'tok-new',
                      'lines': [{'seq': 1, 'qty': 1}]}, 'tester')


def test_measurement_integrity_error_maps_to_duplicate(monkeypatch):
    """§10.1：非重放的同测点重复采集 → MEASUREMENT_DUPLICATE（422 口径）。"""
    import sqlite3

    _conn, ds = _setup()
    service = WorkExecutionService(ds)

    def _boom(*args, **kwargs):
        raise sqlite3.IntegrityError(
            'UNIQUE constraint failed: measurement_records.tenant_id, '
            'measurement_records.subject_type, measurement_records.subject_id, '
            'measurement_records.observed_at')

    monkeypatch.setattr(service, '_confirm_task', _boom)
    with pytest.raises(InventoryError) as error:
        service.confirm_task(
            TASK_ID, {'client_token': 'tok-m',
                      'lines': [{'seq': 1, 'qty': 1}]}, 'tester')
    assert error.value.code == 'MEASUREMENT_DUPLICATE'
    assert error.value.details['constraint'] == 'uk_mr_obs'


def test_replay_precedence_over_measurement_duplicate(monkeypatch):
    """§10.1 ①：同 token 已过账时，测量唯一键冲突仍按幂等重放（不降级 422）。"""
    import sqlite3

    _conn, ds = _setup()
    _confirm(ds, 10)
    service = WorkExecutionService(ds)

    def _boom(*args, **kwargs):
        raise sqlite3.IntegrityError(
            'UNIQUE constraint failed: measurement_records.observed_at')

    monkeypatch.setattr(service, '_confirm_task', _boom)
    replay = service.confirm_task(
        TASK_ID, {'client_token': 'tok-1',
                  'lines': [{'seq': 1, 'qty': 10}]}, 'tester')
    assert replay['idempotent_replay'] is True


# ----------------------------------------------------------------------
# W7/W8：库位级混装 / 容量守卫（默认 off；warn → override；block → block）
# ----------------------------------------------------------------------
class _CountingDS(MemDS):
    """统计业务表查询次数（参数表读取不计入，SOT-E33 允许）。"""

    BUSINESS_TABLES = ('handling_units', 'inventory_balances',
                       'location_classes', 'uom_conversions')

    def __init__(self, conn):
        super().__init__(conn)
        self.business_queries = []

    def query(self, sql, params=None):
        if any(name in sql for name in self.BUSINESS_TABLES):
            self.business_queries.append(sql)
        return super().query(sql, params)


def _confirm_putaway(ds, token='tok-putaway', qty=10):
    return WorkExecutionService(ds).confirm_task(
        PUTAWAY_TASK_ID,
        {'client_token': token, 'lines': [{'seq': 1, 'qty': qty}]}, 'tester')


def _rule_traces(conn, code):
    return conn.execute(
        'SELECT decision, object_type, object_id, inputs_json '
        'FROM rule_traces WHERE violation_code = ? ORDER BY id', [code]
    ).fetchall()


def test_capacity_off_returns_without_business_query():
    """W8：mode=off 直接返回，除参数读取外零业务查询。"""
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, max_hu_count=0)
    ds = _CountingDS(conn)
    WorkExecutionService(ds)._check_capacity(
        TO_LOCATION_ID, add_hu_count=5, add_qty=100)
    assert ds.business_queries == []


def test_capacity_off_keeps_confirm_result_without_trace():
    """W8：off 下超容放行且不写 trace（零行为突变）。"""
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, max_qty=1)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=100)
    result = _confirm_putaway(MemDS(conn))
    assert result['task_status'] == 'done'
    assert _rule_traces(conn, LOC_CAPACITY_EXCEEDED) == []


def test_capacity_warn_traces_override_and_allows():
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, max_qty=100)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=100)
    set_rule_parameter(conn, PARAM_WMS_LOCATION_CAPACITY_MODE, 'warn')
    result = _confirm_putaway(MemDS(conn))
    assert result['task_status'] == 'done'
    rows = _rule_traces(conn, LOC_CAPACITY_EXCEEDED)
    assert len(rows) == 1
    assert rows[0][0] == 'override'
    assert rows[0][1] == 'location'
    assert rows[0][2] == TO_LOCATION_ID


def test_capacity_block_rejects_over_max_qty():
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, max_qty=100)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=100)
    set_rule_parameter(conn, PARAM_WMS_LOCATION_CAPACITY_MODE, 'block')
    with pytest.raises(InventoryError) as error:
        _confirm_putaway(MemDS(conn))
    assert error.value.code == LOC_CAPACITY_EXCEEDED
    rows = _rule_traces(conn, LOC_CAPACITY_EXCEEDED)
    assert len(rows) == 1 and rows[0][0] == 'block'


def test_location_mixing_warn_traces_override_without_hu_ids():
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, allow_mixed_batch=0)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=5)
    set_rule_parameter(conn, PARAM_WMS_LOCATION_MIXING_MODE, 'warn')
    set_rule_parameter(conn, PARAM_WMS_MIXING_TRACE_ENABLED, 'true')
    result = _confirm_putaway(MemDS(conn))
    assert result['task_status'] == 'done'
    rows = _rule_traces(conn, LOC_MIX_FORBIDDEN)
    assert len(rows) == 1
    assert rows[0][0] == 'override'
    assert rows[0][1] == 'location'
    assert rows[0][2] == TO_LOCATION_ID
    assert 'batch_id' in rows[0][3]
    assert 'hu' not in rows[0][3].lower()


def test_location_mixing_trace_disabled_writes_nothing():
    """W7：mode=warn 但 mixing_trace_enabled=false → 放行且零 trace。"""
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, allow_mixed_batch=0)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=5)
    set_rule_parameter(conn, PARAM_WMS_LOCATION_MIXING_MODE, 'warn')
    result = _confirm_putaway(MemDS(conn))
    assert result['task_status'] == 'done'
    assert _rule_traces(conn, LOC_MIX_FORBIDDEN) == []


def test_location_mixing_block_rejects_and_traces_block():
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, allow_mixed_batch=0)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=5)
    set_rule_parameter(conn, PARAM_WMS_LOCATION_MIXING_MODE, 'block')
    set_rule_parameter(conn, PARAM_WMS_MIXING_TRACE_ENABLED, 'true')
    with pytest.raises(InventoryError) as error:
        _confirm_putaway(MemDS(conn))
    assert error.value.code == LOC_MIX_FORBIDDEN
    rows = _rule_traces(conn, LOC_MIX_FORBIDDEN)
    assert len(rows) == 1 and rows[0][0] == 'block'


def test_location_mixing_allows_configured_dimension():
    """allow_mixed_batch=1 时同库位不同批次可合位（不误拦）。"""
    conn = build_putaway_db()
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=5)
    set_rule_parameter(conn, PARAM_WMS_LOCATION_MIXING_MODE, 'block')
    result = _confirm_putaway(MemDS(conn))
    assert result['task_status'] == 'done'
    assert _rule_traces(conn, LOC_MIX_FORBIDDEN) == []


def test_location_mixing_stock_status_dimension():
    """W7：allow_mixed_status 真实生效；置 1 后同库位不同状态可合位。"""
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, allow_mixed_item=1,
                       allow_mixed_batch=1, allow_mixed_org=1,
                       allow_mixed_status=0)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=5,
                stock_status='inspection')
    set_rule_parameter(conn, PARAM_WMS_LOCATION_MIXING_MODE, 'block')
    set_rule_parameter(conn, PARAM_WMS_MIXING_TRACE_ENABLED, 'true')
    with pytest.raises(InventoryError) as error:
        _confirm_putaway(MemDS(conn))
    assert error.value.code == LOC_MIX_FORBIDDEN
    payload = json.loads(_rule_traces(conn, LOC_MIX_FORBIDDEN)[0][3])
    assert payload['conflict_dimensions'] == ['stock_status']

    allowed = build_putaway_db()
    set_location_class(allowed, PUTAWAY_CLASS_ID, allow_mixed_item=1,
                       allow_mixed_batch=1, allow_mixed_org=1,
                       allow_mixed_status=1)
    add_balance(allowed, TO_LOCATION_ID, batch_id=12, qty=5,
                stock_status='inspection')
    set_rule_parameter(allowed, PARAM_WMS_LOCATION_MIXING_MODE, 'block')
    result = _confirm_putaway(MemDS(allowed))
    assert result['task_status'] == 'done'
    assert _rule_traces(allowed, LOC_MIX_FORBIDDEN) == []


def test_capacity_hu_count_occupancy_derived_from_handling_units():
    """SOT-27：HU 数占用取 handling_units（排除 shipped），不新建占用列。"""
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, max_hu_count=1)
    add_handling_unit(conn, 9501, TO_LOCATION_ID)
    add_handling_unit(conn, 9502, TO_LOCATION_ID, status='shipped')
    service = WorkExecutionService(MemDS(conn))
    occupancy = service._location_occupancy(TO_LOCATION_ID)
    assert occupancy['hu_count'] == 1


def test_capacity_hu_count_counts_root_containers_only():
    """W8.1：嵌套子箱不重复计入 HU 数，体积也只取根容器（SOT-35）。"""
    conn = build_putaway_db()
    add_handling_unit(conn, 9510, TO_LOCATION_ID, volume=30)
    add_handling_unit(conn, 9511, TO_LOCATION_ID, volume=99,
                      parent_hu_id=9510)
    service = WorkExecutionService(MemDS(conn))
    occupancy = service._location_occupancy(TO_LOCATION_ID)
    assert occupancy['hu_count'] == 1
    assert occupancy['volume'] == 30


def test_capacity_volume_block_rejects_over_usable_volume():
    """W8.1：散货体积超 usable_volume → block 拒绝并留 block 轨迹。"""
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, usable_volume=50)
    set_item_volume(conn, 2)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=30)
    set_rule_parameter(conn, PARAM_WMS_LOCATION_CAPACITY_MODE, 'block')
    with pytest.raises(InventoryError) as error:
        _confirm_putaway(MemDS(conn))
    assert error.value.code == LOC_CAPACITY_EXCEEDED
    rows = _rule_traces(conn, LOC_CAPACITY_EXCEEDED)
    assert len(rows) == 1 and rows[0][0] == 'block'
    payload = json.loads(rows[0][3])
    assert 'usable_volume' in payload['exceeded']


def test_capacity_volume_override_allows_replenish():
    """W8.1：补货来源 + is_capacity_override=1 → 抑制 block，留 override。"""
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, usable_volume=50,
                       is_capacity_override=1)
    set_item_volume(conn, 2)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=30)
    set_rule_parameter(conn, PARAM_WMS_LOCATION_CAPACITY_MODE, 'block')
    set_task_kind(conn, 'wms_replenish')
    result = _confirm_putaway(MemDS(conn))
    assert result['task_status'] == 'done'
    rows = _rule_traces(conn, LOC_CAPACITY_EXCEEDED)
    assert len(rows) == 1 and rows[0][0] == 'override'
    payload = json.loads(rows[0][3])
    assert payload['override'] == 'is_capacity_override'
    assert 'usable_volume' in payload['exceeded']


def test_capacity_volume_override_ignored_for_putaway():
    """W8.1：非补货来源即使分类允许越容也不放行。"""
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, usable_volume=50,
                       is_capacity_override=1)
    set_item_volume(conn, 2)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=30)
    set_rule_parameter(conn, PARAM_WMS_LOCATION_CAPACITY_MODE, 'block')
    with pytest.raises(InventoryError) as error:
        _confirm_putaway(MemDS(conn))
    assert error.value.code == LOC_CAPACITY_EXCEEDED


def test_capacity_volume_missing_marked_in_trace():
    """W8.1：物料体积空值按 0 计，轨迹 missing 标 volume。"""
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, max_qty=1, usable_volume=1000)
    add_balance(conn, TO_LOCATION_ID, batch_id=12, qty=5)
    set_rule_parameter(conn, PARAM_WMS_LOCATION_CAPACITY_MODE, 'warn')
    result = _confirm_putaway(MemDS(conn))
    assert result['task_status'] == 'done'
    rows = _rule_traces(conn, LOC_CAPACITY_EXCEEDED)
    assert len(rows) == 1 and rows[0][0] == 'override'
    payload = json.loads(rows[0][3])
    assert payload['missing'] == ['volume']
    assert payload['add']['volume'] == 0
