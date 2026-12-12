# -*- coding: utf-8 -*-
"""B1 波次分配服务测试（SOT-E6 / SOT-E8 / EX-17 / TS-2 / P0-5）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_wave_allocation_service.py
"""
import sqlite3

import pytest

from meta.services.inventory_guard_service import InventoryError
from meta.services.stock_availability_service import pickable_balance_predicate
from meta.services.wave_allocation_service import WaveAllocationService
from meta.tests.inventory_test_doubles import (
    BATCH_ID, ITEM_ID, LOCATION_ID, MemDS, ORG_ID)
from meta.tests.shared.batch_allocation_fixtures import (
    add_item_sort_policy, add_supply_balance, clear_pick_order_hints,
    enable_batch_allocation, make_balance_batchless)
from meta.tests.shared.work_execution_fixtures import (
    BATCH_EARLY_ID, NON_PICK_LOCATION_ID, SECOND_PICK_LOCATION_ID,
    STAGING_LOCATION_ID, WAVE_ID, WAVE_LINE_ID, add_wave_line,
    build_wave_allocation_db, set_batch_expiry_days,
    set_location_pick_sequence, set_wave_allocation_mode,
    set_wave_shelf_life_days)


def _setup(requested=12.0, status='released'):
    conn = build_wave_allocation_db(requested, status)
    return conn, MemDS(conn)


def _allocate(ds, **kwargs):
    return WaveAllocationService(ds).allocate_wave(WAVE_ID, kwargs, 'tester')


def _tasks(conn):
    return conn.execute(
        'SELECT task_id, from_location_id, to_location_id, item_id, qty, '
        'batch_id, reservation_id, wave_id, wave_line_id '
        'FROM warehouse_tasks WHERE wave_id = ? ORDER BY qty DESC, task_id',
        [WAVE_ID]).fetchall()


def _reservations(conn):
    return conn.execute(
        'SELECT id, reservation_key, qty_reserved, wave_line_id, '
        'demand_object_type FROM inventory_reservations WHERE wave_line_id '
        'IS NOT NULL').fetchall()


def _txn_count(conn):
    return conn.execute(
        'SELECT COUNT(*) FROM inventory_transactions').fetchone()[0]


def test_fefo_allocates_earliest_expiry_first():
    """1. FEFO：先到期的批次（库位10/批次12）先分，再分库位7/批次11。"""
    conn, ds = _setup(requested=12.0)
    result = _allocate(ds)
    assert result['created_tasks'] == 2
    assert result['allocated_qty'] == pytest.approx(12.0)
    rows = _tasks(conn)
    assert [(row[1], row[5], row[4]) for row in rows] == [
        (LOCATION_ID, BATCH_ID, 7.0),
        (SECOND_PICK_LOCATION_ID, BATCH_EARLY_ID, 5.0),
    ]
    # 不可拣库位的 100 件不参与分配
    assert all(row[1] != 11 for row in rows)


def test_allocate_writes_reservations_and_tasks_only():
    """2. SOT-E6 / E8 / EX-17：只写预留+任务，0 事务，波次状态不变。"""
    conn, ds = _setup()
    _allocate(ds)
    assert _txn_count(conn) == 0
    wave_status = conn.execute(
        'SELECT status FROM waves WHERE id = ?', [WAVE_ID]).fetchone()[0]
    assert wave_status == 'released'

    reservations = _reservations(conn)
    assert len(reservations) == 2
    assert all(row[3] == WAVE_LINE_ID for row in reservations)
    assert all(row[4] == 'wave_line' for row in reservations)

    tasks = conn.execute(
        'SELECT task_kind, status, doc_ref, origin_key FROM tasks '
        'JOIN warehouse_tasks wt ON wt.task_id = tasks.id WHERE wt.wave_id = ?',
        [WAVE_ID]).fetchall()
    assert len(tasks) == 2
    for kind, status, doc_ref, origin_key in tasks:
        assert (kind, status) == ('wms_pick', 'ready')
        assert doc_ref is None
        assert origin_key.startswith('wave:%s:line:%s:' % (WAVE_ID,
                                                           WAVE_LINE_ID))

    reservation_ids = {row[0] for row in reservations}
    for row in _tasks(conn):
        assert row[6] in reservation_ids
        assert row[7] == WAVE_ID
        assert row[8] == WAVE_LINE_ID
        assert row[2] == STAGING_LOCATION_ID


def test_repeat_allocate_keeps_task_count():
    """3. P0-5：重复 allocate 不重复建任务（去重键 = 预留键）。"""
    conn, ds = _setup()
    _allocate(ds)
    tasks_before = len(_tasks(conn))
    reservations_before = len(_reservations(conn))
    second = _allocate(ds)
    assert second['created_tasks'] == 0
    assert second['allocated_qty'] == pytest.approx(0.0)
    assert len(_tasks(conn)) == tasks_before
    assert len(_reservations(conn)) == reservations_before


def test_partial_stock_reports_shortage():
    """4. 库存不足：分到可用量为止，返回缺口，不报错。"""
    conn, ds = _setup(requested=100.0)
    result = _allocate(ds)
    line = result['lines'][0]
    assert result['allocated_qty'] == pytest.approx(25.0)
    assert line['shortage'] == pytest.approx(75.0)
    assert len(_tasks(conn)) == 2


def test_shortage_not_repeated_on_second_call():
    """5. 缺口不变：再次 allocate 不新增任务、不超分。"""
    conn, ds = _setup(requested=100.0)
    _allocate(ds)
    _allocate(ds)
    assert len(_tasks(conn)) == 2
    total = conn.execute(
        'SELECT COALESCE(SUM(qty), 0) FROM warehouse_tasks WHERE wave_id = ?',
        [WAVE_ID]).fetchone()[0]
    assert float(total) == pytest.approx(25.0)


def test_draft_wave_rejected():
    """6. 未发布波次不可分配（draft）。"""
    conn, ds = _setup(status='draft')
    with pytest.raises(InventoryError) as error:
        _allocate(ds)
    assert error.value.code == 'WAVE_STATUS_INVALID'
    assert len(_tasks(conn)) == 0
    assert len(_reservations(conn)) == 0


def test_invalid_allocation_mode_rejected_by_db_check():
    """7. 排序快照非法值由 DB CHECK 约束兜底（enum_values 生成；服务层
    WAVE_POLICY_INVALID 为冗余防御）。"""
    conn, ds = _setup()
    with pytest.raises(sqlite3.IntegrityError):
        set_wave_allocation_mode(conn, 'random')


def test_fifo_orders_by_received_date():
    """8. FIFO：先入库的批次先分（库位7/批次11 一次分满 12）。"""
    conn, ds = _setup(requested=12.0)
    set_wave_allocation_mode(conn, 'fifo')
    _allocate(ds)
    rows = _tasks(conn)
    assert len(rows) == 1
    assert (rows[0][1], rows[0][5], rows[0][4]) == (
        LOCATION_ID, BATCH_ID, pytest.approx(12.0))


def test_two_lines_do_not_double_allocate():
    """9. 多需求行共享库存：第二行只能拿剩余量（25 件总量）。"""
    conn, ds = _setup(requested=20.0)
    add_wave_line(conn, 8202, 20.0, line_no=2)
    result = _allocate(ds)
    assert len(result['lines']) == 2
    assert result['allocated_qty'] == pytest.approx(25.0)
    by_line = {row[0]: row[1] for row in conn.execute(
        'SELECT wave_line_id, COALESCE(SUM(qty), 0) FROM warehouse_tasks '
        'WHERE wave_id = ? GROUP BY wave_line_id', [WAVE_ID]).fetchall()}
    assert float(by_line[WAVE_LINE_ID]) == pytest.approx(20.0)
    assert float(by_line[8202]) == pytest.approx(5.0)


def test_source_location_as_target_rejected():
    """10. 目标库位 = 源库位时拒绝（EX-03 同源禁止）。"""
    conn, ds = _setup()
    with pytest.raises(InventoryError) as error:
        _allocate(ds, to_location_id=SECOND_PICK_LOCATION_ID)
    assert error.value.code == 'WAVE_TO_LOCATION_SAME'
    assert len(_tasks(conn)) == 0


def test_explicit_to_location_used():
    """11. 显式目标库位优先于默认暂存位。"""
    conn, ds = _setup()
    _allocate(ds, to_location_id=STAGING_LOCATION_ID)
    rows = _tasks(conn)
    assert rows and all(row[2] == STAGING_LOCATION_ID for row in rows)
    assert all(row[3] == ITEM_ID for row in rows)
    assert all(row[7] == WAVE_ID for row in rows)


def test_batchless_balance_filled_by_policy():
    """12. P3-3：余额未带批的批次管理物料，建 WT 时按策略补批。"""
    conn, ds = _setup(requested=10.0)
    enable_batch_allocation(conn, {ITEM_ID: 'ITEM900'})
    clear_pick_order_hints(conn)
    make_balance_batchless(conn, LOCATION_ID, BATCH_ID)
    add_supply_balance(conn, ORG_ID, NON_PICK_LOCATION_ID, ITEM_ID,
                       BATCH_EARLY_ID, 100)

    _allocate(ds)
    rows = conn.execute(
        'SELECT batch_id, qty FROM warehouse_tasks WHERE from_location_id = ?',
        [LOCATION_ID]).fetchall()
    assert rows
    assert rows[0][0] == BATCH_EARLY_ID
    assert float(rows[0][1]) == pytest.approx(10.0)


def test_order_clause_modifiers():
    """13. 分配修饰符：prefer_full_hu 取大、clear_location 取小（§12.5）。"""
    # 整托优先 = 数量降序（等价 SAP 大数量优先）
    sql = WaveAllocationService._order_clause('fefo', True, prefer_full_hu=True)
    assert '(b.qty_on_hand - b.qty_reserved) DESC' in sql
    # 清空库位优先 = 数量升序（先清小库位，等价 D365/EWM 清空策略）
    sql = WaveAllocationService._order_clause('fefo', True, clear_location=True)
    assert '(b.qty_on_hand - b.qty_reserved) ASC' in sql
    # 默认无修饰符
    sql = WaveAllocationService._order_clause('fefo', True)
    assert 'qty_on_hand - b.qty_reserved' not in sql


# ----------------------------------------------------------------------
# §13 排序统一与候选集收敛（WV-1~WV-6）
# ----------------------------------------------------------------------
def test_wv_predicate_converged_filter():
    """WV-1/2/3：候选谓词统一质量状态 + 段 + 关批 + 归属，且无批放行。"""
    sql, params = pickable_balance_predicate(ITEM_ID, ORG_ID, prefix='b.')
    assert 'b.stock_status IN (' in sql          # 质量状态经策略，非字面量
    assert 'b.stock_segment_type = ?' in sql     # 段过滤
    assert '(bt.id IS NULL OR bt.status != ?)' in sql          # 关批排除 + 无批放行
    assert '(bt.id IS NULL OR (bt.item_id = ? AND bt.org_id = ?))' in sql
    assert params[-2:] == [ITEM_ID, ORG_ID]      # 批次归属参数


def test_wv_resolve_sort_item_override():
    """WV-4：物料级策略 sort（expiry_date asc）覆盖波次级默认。"""
    conn, ds = _setup()
    add_item_sort_policy(conn, 'ITEM900',
                         [{'field': 'expiry_date', 'dir': 'asc'}])
    sort = WaveAllocationService(ds)._resolve_sort(ITEM_ID, ORG_ID)
    assert sort == [{'field': 'expiry_date', 'dir': 'asc'}]
    sql = WaveAllocationService._order_clause('fefo', True, sort_spec=sort)
    assert '(bt.expiry_date IS NULL) ASC' in sql
    assert 'bt.expiry_date ASC' in sql
    assert sql.rstrip().endswith('b.location_id, b.batch_id')


def test_wv_resolve_sort_fallback_wave_default():
    """WV-5：无策略（表未建）→ resolve_sort 返回 None，回退波次级排序。"""
    conn, ds = _setup()
    assert WaveAllocationService(ds)._resolve_sort(ITEM_ID, ORG_ID) is None
    sql = WaveAllocationService._order_clause('fifo', True, sort_spec=None)
    assert 'b.first_received_date' in sql


def test_wv_order_clause_modifier_with_sort_spec():
    """WV-6：物料级 sort 覆盖时，prefer_full_hu 修饰符仍作 tie-breaker。"""
    sort = [{'field': 'expiry_date', 'dir': 'asc'}]
    sql = WaveAllocationService._order_clause(
        'fefo', True, prefer_full_hu=True, sort_spec=sort)
    assert 'bt.expiry_date ASC' in sql
    assert '(b.qty_on_hand - b.qty_reserved) DESC' in sql


# ----------------------------------------------------------------------
# P3-A：保质期窗口 + 策略枚举扩展（lefo / qty_* / location_seq）
# ----------------------------------------------------------------------
def _shift_expiry(conn, batch_id, days):
    return set_batch_expiry_days(conn, batch_id, days)


def test_shelf_life_window_filters_candidates():
    """14. 保质期窗口：剩余保质期不足 today+N 的批次不参与分配。"""
    conn, ds = _setup(requested=12.0)
    _shift_expiry(conn, BATCH_ID, 10)
    _shift_expiry(conn, BATCH_EARLY_ID, 2)
    set_wave_shelf_life_days(conn, 5)

    result = _allocate(ds)
    assert result['allocated_qty'] == pytest.approx(12.0)
    rows = _tasks(conn)
    assert len(rows) == 1
    assert (rows[0][1], rows[0][5], rows[0][4]) == (
        LOCATION_ID, BATCH_ID, pytest.approx(12.0))
    assert all(row[5] != BATCH_EARLY_ID for row in rows)


def test_shelf_life_window_all_filtered_reports_reason():
    """15. 窗口过滤掉全部候选：缺口给出明确原因，不建任务。"""
    conn, ds = _setup(requested=12.0)
    _shift_expiry(conn, BATCH_ID, 1)
    _shift_expiry(conn, BATCH_EARLY_ID, 1)
    set_wave_shelf_life_days(conn, 30)

    result = _allocate(ds)
    line = result['lines'][0]
    assert result['allocated_qty'] == pytest.approx(0.0)
    assert line['shortage'] == pytest.approx(12.0)
    assert line['shortage_reason'] == 'WAVE_SHELF_LIFE_FILTERED'
    assert len(_tasks(conn)) == 0
    assert len(_reservations(conn)) == 0


def test_lefo_allocates_latest_expiry_first():
    """16. LEFO：后到期批次先分（库位7/批次11 一次分满 12）。"""
    conn, ds = _setup(requested=12.0)
    set_wave_allocation_mode(conn, 'lefo')
    _allocate(ds)
    rows = _tasks(conn)
    assert len(rows) == 1
    assert (rows[0][1], rows[0][5], rows[0][4]) == (
        LOCATION_ID, BATCH_ID, pytest.approx(12.0))


def test_qty_desc_prefers_largest_balance():
    """17. qty_desc：可用量大的余额先分（库位7 的 20 件先分 12）。"""
    conn, ds = _setup(requested=12.0)
    set_wave_allocation_mode(conn, 'qty_desc')
    _allocate(ds)
    rows = _tasks(conn)
    assert len(rows) == 1
    assert (rows[0][1], rows[0][4]) == (LOCATION_ID, pytest.approx(12.0))


def test_location_seq_orders_by_pick_sequence():
    """18. location_seq：按库位拣货顺序（pick_sequence）从小到大取货。"""
    conn, ds = _setup(requested=4.0)
    set_location_pick_sequence(conn, LOCATION_ID, 10)
    set_location_pick_sequence(conn, SECOND_PICK_LOCATION_ID, 30)
    set_wave_allocation_mode(conn, 'location_seq')
    _allocate(ds)
    rows = _tasks(conn)
    assert len(rows) == 1
    assert (rows[0][1], rows[0][4]) == (LOCATION_ID, pytest.approx(4.0))


def test_order_clause_new_policies():
    """19. 新策略 ORDER BY 口径：lefo 到期倒序、qty_asc 可用量升序。"""
    sql = WaveAllocationService._order_clause('lefo', True)
    assert 'CASE WHEN bt.expiry_date IS NULL THEN 1 ELSE 0 END' in sql
    assert 'bt.expiry_date DESC' in sql
    sql = WaveAllocationService._order_clause('qty_asc', True)
    assert '(b.qty_on_hand - b.qty_reserved) ASC' in sql
    # 数量优先策略不叠加 prefer_full_hu 修饰符
    assert WaveAllocationService._order_clause(
        'qty_desc', True, prefer_full_hu=True).count('qty_on_hand') == 1
