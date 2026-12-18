# -*- coding: utf-8 -*-
"""完工欠产容差（P1-2）回归测试。

依据: docs/specs/spec-fulfillment-orchestration-p1-2026-12-12.md §5

口径:
  · 容差取值 = `control_parameter_defs` 的 percent / absolute 两码（0 = 未启用）；
  · `within` 只在 `work_order_completion.completion_tolerance` 判一次，
    关单（实关）与 `list_blockers`（预览）都消费同一 `gate_decision(context='close')`
    （D23 / F12）；
  · 发运闸口（context='ship'）不看容差、不改 severity（D9）；
  · 同一维度组合同时配 percent 与 absolute → TOLERANCE_BASIS_CONFLICT（D15）。
"""

import json
import sqlite3

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core.asset_rule_codes import WO_CLOSE_COMPLETION_SHORT
from meta.services import work_order_completion
from meta.services.work_order_closure_service import WorkOrderClosureService
from meta.services.work_order_service import WorkOrderError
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
    'work_order_cost_snapshot',
    'type_definitions',
    'purchase_order_lines',
    'vendor_invoice_lines',
    'deliveries',
    'delivery_lines',
    # P1-2：容差参数 + 关单留痕
    'control_parameter_defs',
    'control_parameter_values',
    'change_events',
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


def _work_order(ds, planned_qty=None, **extra) -> int:
    row = {
        'work_order_no': 'WO-TOL-%04d' % _next(),
        'order_type': 'production',
        'status': 'Resolved',
    }
    if planned_qty is not None:
        row['planned_qty'] = planned_qty
    row.update(extra)
    return ds.insert('work_orders', row)


def _completion_receipt(ds, work_order_id, qty, status='posted') -> int:
    delivery_id = ds.insert('deliveries', {
        'delivery_no': 'RCV-TOL-%04d' % _next(),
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


def _param(ds, code, default_value, basis) -> int:
    return ds.insert('control_parameter_defs', {
        'code': code,
        'name': code,
        'domain': 'tolerance',
        'value_type': 'decimal',
        'target_bo': 'work_order',
        'tolerance_direction': 'under',
        'tolerance_basis': basis,
        'default_value': default_value,
        'status': 'active',
        'description': code,
    })


def _param_value(ds, param_id, value, **dims) -> int:
    row = {'control_parameter_id': param_id, 'value': value, 'status': 'active'}
    row.update(dims)
    return ds.insert('control_parameter_values', row)


def _percent_def(ds, default_value='0.00') -> int:
    return _param(ds, work_order_completion.TOLERANCE_PERCENT_CODE,
                  default_value, 'percent')


def _absolute_def(ds, default_value='0.00') -> int:
    return _param(ds, work_order_completion.TOLERANCE_QTY_CODE,
                  default_value, 'absolute')


def _change_events(ds, work_order_id, event_type):
    rows = ds.query(
        'SELECT event_type, new_values FROM change_events '
        "WHERE object_type = 'work_order' AND object_id = ?", [work_order_id])
    return [dict(row) for row in rows
            if row.get('event_type') == event_type]


def _assert_rule(callable_, rule) -> None:
    with pytest.raises(WorkOrderError) as caught:
        callable_()
    assert caught.value.rule == rule, caught.value.rule


# ------------------------------------------------------------------ 容差内放行

def test_percent_tolerance_within_allows_close_and_records_undercompleted(ds):
    """percent 5%：计划 100 / 入库 96 → 容差内可关，并留痕欠产。"""
    _percent_def(ds, '5.00')
    _absolute_def(ds, '0.00')
    work_order_id = _work_order(ds, planned_qty=100)
    _completion_receipt(ds, work_order_id, 96)

    result = WorkOrderClosureService(ds).close_work_order(
        work_order_id, actor='alice')

    assert result['status'] == 'Closed'
    events = _change_events(ds, work_order_id, 'work_order_undercompleted')
    assert len(events) == 1
    raw_payload = events[0]['new_values']
    payload = (json.loads(raw_payload)
               if isinstance(raw_payload, (str, bytes, bytearray))
               else raw_payload)
    assert payload['short_qty'] == pytest.approx(4.0)
    assert payload['ratio'] == pytest.approx(0.04)
    assert payload['basis'] == 'percent'
    assert payload['tolerance_value'] == pytest.approx(5.0)
    assert payload['actor'] == 'alice'


def test_percent_tolerance_within_close_does_not_record_when_complete(ds):
    """完工足量：不写欠产事件。"""
    _percent_def(ds, '5.00')
    work_order_id = _work_order(ds, planned_qty=10)
    _completion_receipt(ds, work_order_id, 10)

    WorkOrderClosureService(ds).close_work_order(work_order_id)

    assert _change_events(ds, work_order_id, 'work_order_undercompleted') == []


# ------------------------------------------------------------------ 超容差阻断

def test_percent_tolerance_exceeded_still_blocks(ds):
    """percent 5%：计划 100 / 入库 90 → 超容差仍阻断，预览同步不可关。"""
    _percent_def(ds, '5.00')
    work_order_id = _work_order(ds, planned_qty=100)
    _completion_receipt(ds, work_order_id, 90)

    preview = WorkOrderClosureService(ds).list_blockers(
        work_order_id, 'close')
    assert preview['closeable'] is False
    assert [b['code'] for b in preview['blockers']] == [
        WO_CLOSE_COMPLETION_SHORT]
    blocker = preview['blockers'][0]
    assert blocker['blocking'] is True
    assert blocker['overridable'] is None
    assert blocker['details']['completion_short'][0][
        'short_qty'] == pytest.approx(10.0)

    _assert_rule(
        lambda: WorkOrderClosureService(ds).close_work_order(work_order_id),
        WO_CLOSE_COMPLETION_SHORT)


def test_zero_tolerance_is_strict(ds):
    """两码均为 0 → 零容差（默认行为不变）。"""
    _percent_def(ds, '0.00')
    _absolute_def(ds, '0.00')
    work_order_id = _work_order(ds, planned_qty=10)
    _completion_receipt(ds, work_order_id, 9.5)

    _assert_rule(
        lambda: WorkOrderClosureService(ds).close_work_order(work_order_id),
        WO_CLOSE_COMPLETION_SHORT)


# ------------------------------------------------------------------ 数量基准

def test_absolute_tolerance_uses_qty_ceiling(ds):
    """absolute 2：计划 10 / 入库 8.5 → 缺口 1.5 ≤ 2，可关。"""
    _percent_def(ds, '0.00')
    _absolute_def(ds, '2.00')
    work_order_id = _work_order(ds, planned_qty=10)
    _completion_receipt(ds, work_order_id, 8.5)

    tolerance = work_order_completion.completion_tolerance(
        ds, ds.find_by_id('work_orders', work_order_id))

    assert tolerance['basis'] == 'absolute'
    assert tolerance['allowed_short_qty'] == pytest.approx(2.0)
    assert tolerance['within'] is True

    result = WorkOrderClosureService(ds).close_work_order(work_order_id)
    assert result['status'] == 'Closed'


# ------------------------------------------------------------------ D15 冲突

def test_basis_conflict_when_both_bases_on_same_scope(ds):
    """同一维度组合同时配 percent 与 absolute → 不隐式覆盖，直接报冲突。"""
    _percent_def(ds, '5.00')
    _absolute_def(ds, '2.00')
    work_order_id = _work_order(ds, planned_qty=10)

    with pytest.raises(work_order_completion.ToleranceBasisConflictError) as caught:
        work_order_completion.completion_tolerance(
            ds, ds.find_by_id('work_orders', work_order_id))

    assert caught.value.rule == work_order_completion.TOLERANCE_BASIS_CONFLICT


def test_more_specific_dimension_wins_across_basis(ds):
    """D15：不同维度允许并存，更具体者（带 document_type_id 的行）生效。"""
    percent_id = _percent_def(ds, '0.00')
    _percent_value = _param_value(ds, percent_id, '1.00', document_type_id=7)
    _absolute_def(ds, '5.00')
    work_order_id = _work_order(ds, planned_qty=100, document_type_id=7)
    _completion_receipt(ds, work_order_id, 99.5)

    tolerance = work_order_completion.completion_tolerance(
        ds, ds.find_by_id('work_orders', work_order_id))

    assert tolerance['basis'] == 'percent'
    assert tolerance['scope'] == {'document_type_id': 7}
    assert tolerance['allowed_short_qty'] == pytest.approx(1.0)
    assert tolerance['within'] is True


# ------------------------------------------------------------------ D9 发运闸口

def test_ship_gate_ignores_tolerance(ds):
    """D9：容差只作用于关单；发运闸口仍按原口径判 receipt_short。"""
    _percent_def(ds, '5.00')
    work_order_id = _work_order(ds, planned_qty=100)
    _completion_receipt(ds, work_order_id, 96)

    close_decision = work_order_completion.gate_decision(
        ds, work_order_id, 'Resolved', context='close')
    ship_decision = work_order_completion.gate_decision(
        ds, work_order_id, 'Resolved', context='ship')

    assert 'receipt_short' not in close_decision['reasons']
    assert close_decision['gate'] == 'pass'
    assert 'receipt_short' in ship_decision['reasons']
    assert ship_decision['gate'] == 'block'


# ------------------------------------------------------------------ 预览口径

def test_preview_exposes_tolerance_within_as_overridable(ds):
    """D23：容差内的欠产在预览里不阻断，`overridable` 暴露容差明细。"""
    _percent_def(ds, '5.00')
    work_order_id = _work_order(ds, planned_qty=100)
    _completion_receipt(ds, work_order_id, 96)

    preview = WorkOrderClosureService(ds).list_blockers(
        work_order_id, 'close')

    assert preview['closeable'] is True
    assert [b['code'] for b in preview['blockers']] == [
        WO_CLOSE_COMPLETION_SHORT]
    blocker = preview['blockers'][0]
    assert blocker['blocking'] is False
    assert blocker['overridable']['within'] is True
    assert blocker['overridable']['basis'] == 'percent'
    assert blocker['overridable']['allowed_short_qty'] == pytest.approx(5.0)


def test_completion_summary_passes_tolerance_through(ds):
    """完工汇总透传容差，避免调用方二次计算。"""
    _absolute_def(ds, '3.00')
    work_order_id = _work_order(ds, planned_qty=20)
    _completion_receipt(ds, work_order_id, 18)

    summary = work_order_completion.completion_summary(ds, work_order_id)

    assert summary['planned_qty'] == pytest.approx(20.0)
    assert summary['completed_qty'] == pytest.approx(18.0)
    assert summary['short_qty'] == pytest.approx(2.0)
    assert summary['undercompleted'] is True
    assert summary['tolerance']['basis'] == 'absolute'
    assert summary['tolerance']['within'] is True