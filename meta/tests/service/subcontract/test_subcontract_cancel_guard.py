# -*- coding: utf-8 -*-
"""GAP-08 工序取消守卫（R-OS-11）验收。

规则: 取消外协工序前必须「PO 行已取消 + 供应商处余额为 0」，
     否则抛 `OS_CANCEL_HAS_CUSTODY_BALANCE`。
种子数据集中在 meta/tests/shared/subcontract_fixtures.py。
"""

import os

# 与项目测试同口径：只用内存库，不触碰真实库
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

from meta.core.task_control import (
    TaskControlError, _assert_operation_cancel_allowed,
)
from meta.services.subcontract_service import SubcontractError, SubcontractService
from meta.tests.shared.subcontract_fixtures import (
    COMPONENT_ID, OPERATION_ID, PO_LINE_ID, build,
)


def _guard(ds):
    return SubcontractService(ds).assert_operation_cancel_allowed(OPERATION_ID)


def _cancel_po(ds, status='cancelled'):
    ds.update('purchase_order_lines', PO_LINE_ID, {'status': status})


def test_non_outside_operation_is_allowed():
    conn, ds = build()
    try:
        ds.update('work_order_operations', OPERATION_ID,
                  {'is_outside_processing': 0})
        assert _guard(ds)['custody_net_qty'] == 0.0
    finally:
        conn.close()


def test_no_po_line_and_no_custody_is_allowed():
    conn, ds = build(seed_po_line=False)
    try:
        assert _guard(ds)['custody_net_qty'] == 0.0
    finally:
        conn.close()


def test_open_po_line_blocks_cancel():
    conn, ds = build()
    try:
        with pytest.raises(SubcontractError) as exc:
            _guard(ds)
        assert exc.value.rule == 'OS_CANCEL_HAS_CUSTODY_BALANCE'
        assert exc.value.details['open_po_lines'][0]['id'] == PO_LINE_ID
    finally:
        conn.close()


def test_custody_balance_blocks_cancel_after_po_cancelled():
    conn, ds = build()
    try:
        _cancel_po(ds)
        SubcontractService(ds).issue_materials(
            OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': 20}])
        with pytest.raises(SubcontractError) as exc:
            _guard(ds)
        assert exc.value.rule == 'OS_CANCEL_HAS_CUSTODY_BALANCE'
        assert exc.value.details['open_po_lines'] == []
        assert exc.value.details['custody_net_qty'] == pytest.approx(20)
    finally:
        conn.close()


def test_return_clears_balance_and_allows_cancel():
    conn, ds = build()
    try:
        svc = SubcontractService(ds)
        svc.issue_materials(
            OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': 20}])
        svc.return_materials(
            OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': 20}])
        _cancel_po(ds)
        assert _guard(ds)['custody_net_qty'] == pytest.approx(0)
    finally:
        conn.close()


def test_adjust_out_clears_balance_and_allows_cancel():
    conn, ds = build()
    try:
        svc = SubcontractService(ds)
        svc.issue_materials(
            OPERATION_ID, [{'component_id': COMPONENT_ID, 'qty': 20}])
        svc.adjust_custody(
            OPERATION_ID,
            [{'component_id': COMPONENT_ID, 'qty': 20, 'direction': 'out'}],
            '供应商处盘亏')
        _cancel_po(ds)
        assert _guard(ds)['custody_net_qty'] == pytest.approx(0)
    finally:
        conn.close()


def test_adjust_in_increases_balance_and_blocks_cancel():
    conn, ds = build()
    try:
        _cancel_po(ds)
        SubcontractService(ds).adjust_custody(
            OPERATION_ID,
            [{'component_id': COMPONENT_ID, 'qty': 5, 'direction': 'in'}],
            '供应商处盘盈')
        with pytest.raises(SubcontractError) as exc:
            _guard(ds)
        assert exc.value.rule == 'OS_CANCEL_HAS_CUSTODY_BALANCE'
        assert exc.value.details['custody_net_qty'] == pytest.approx(5)
    finally:
        conn.close()


def test_task_hook_blocks_operation_task():
    conn, ds = build()
    try:
        task = {'doc_ref_type': 'work_order_operation',
                'doc_ref_id': OPERATION_ID}
        with pytest.raises(TaskControlError) as exc:
            _assert_operation_cancel_allowed(ds, task)
        assert 'OS_CANCEL_HAS_CUSTODY_BALANCE' in str(exc.value)
    finally:
        conn.close()


def test_task_hook_skips_other_doc_types():
    conn, ds = build()
    try:
        _assert_operation_cancel_allowed(
            ds, {'doc_ref_type': 'purchase_order', 'doc_ref_id': 601})
    finally:
        conn.close()