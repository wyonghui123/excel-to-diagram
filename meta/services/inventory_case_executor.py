# -*- coding: utf-8 -*-
"""[B4 2026-11-25] 作业异常升级案 —— 领域动作执行器（L4 库存归属）。

依据:
  docs/specs/spec-wms-task-exception-case-seam-2026-11-25.md §3.2
  docs/specs/spec-wms-work-execution-impl-2026-11-23.md §2.3 / EX-22 / AC-14
  docs/specs/spec-platform-l1-governance-2026-12-03/spec.md §FR-003（L1→L4 归位）

分层纪律:
- 本模块由原 `meta/services/case_executors/task_exception.py` 迁入 L4，
  使 `inventory_posting_service`（L4）/ `quality_case_executors`（L5）依赖合法。
- 通过 L0 hook `case_executor.task_exception` 暴露给 L1 `CaseService` 延迟解析，
  L1 不得直接 import 本模块。
- 复用 `quality_case_executors` 的 no-op 处置动作（use_as_is / rework / scrap /
  return / pending_mrb），本模块只补一个过账动作 `adjust_qty`。
- 执行器不改 cases / case_lines / case_actions 状态（状态由 CaseService 独占）。
- 过账来源固定 `source_doc_type='case_action'` + `source_doc_id=action.id`
  （EX-22），事件键确定，重复执行复用既有事务。
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from meta.core.case_kernel.executors import (
    EXECUTION_STATUS_EXECUTED,
    CaseActionContext,
    CaseActionDef,
    CaseExecutionError,
    CaseExecutionResult,
    register_case_executor,
)
from meta.core.hook_registry import register_hook
from meta.services.inventory_posting_service import InventoryPostingService
from meta.services.quality_case_executors import ensure_registered as \
    ensure_quality_registered

CASE_TYPE_CODE = 'WMS_TASK_EXCEPTION'
SOURCE_OBJECT_TYPE = 'task_exception'
ADJUST_ACTION = 'adjust_qty'

HOOK_NAME = 'case_executor.task_exception'


def _first_row(data_source: Any, sql: str,
               params: list) -> Optional[Dict[str, Any]]:
    rows = data_source.query(sql, params)
    return rows[0] if rows else None


def _load_exception(ctx: CaseActionContext) -> Optional[Dict[str, Any]]:
    source_id = (ctx.case or {}).get('source_object_id')
    if source_id in (None, ''):
        return None
    return _first_row(
        ctx.data_source,
        'SELECT id, task_id, exception_type, expected_qty, actual_qty '
        'FROM task_exceptions WHERE id = ?', [source_id])


def _load_warehouse_task(ctx: CaseActionContext,
                         task_id: Any) -> Optional[Dict[str, Any]]:
    return _first_row(
        ctx.data_source,
        'SELECT task_id, from_location_id, item_id, uom_id, batch_id, '
        'stock_status FROM warehouse_tasks WHERE task_id = ?', [task_id])


def _org_of_location(ctx: CaseActionContext, location_id: Any) -> Any:
    row = _first_row(ctx.data_source,
                     'SELECT org_id FROM locations WHERE id = ?', [location_id])
    return row.get('org_id') if row else None


class _AdjustQtyExecutor:
    """按异常快照差额做库存调整：actual > expected 盘盈，反之盘亏。"""

    action_code = ADJUST_ACTION

    def validate(self, ctx: CaseActionContext) -> None:
        case = ctx.case or {}
        if str(case.get('source_object_type') or '') != SOURCE_OBJECT_TYPE:
            raise CaseExecutionError(
                'CASE_SOURCE_INVALID',
                '案件来源类型必须为 {0}，实际 {1!r}'.format(
                    SOURCE_OBJECT_TYPE, case.get('source_object_type')))
        exception = _load_exception(ctx)
        if exception is None:
            raise CaseExecutionError(
                'CASE_SOURCE_INVALID',
                '来源异常不存在: id={0!r}'.format(case.get('source_object_id')))
        if exception.get('expected_qty') is None \
                or exception.get('actual_qty') is None:
            raise CaseExecutionError(
                'CASE_QTY_INVALID', '异常缺少期望 / 实际数量快照，无法调整')
        if _load_warehouse_task(ctx, exception.get('task_id')) is None:
            raise CaseExecutionError(
                'CASE_SOURCE_INVALID',
                '异常任务 {0!r} 缺 warehouse_task，无法定位过账维度'.format(
                    exception.get('task_id')))

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        exception = _load_exception(ctx)
        wt = _load_warehouse_task(ctx, exception.get('task_id'))
        delta = float(exception.get('actual_qty') or 0) \
            - float(exception.get('expected_qty') or 0)
        if abs(delta) < 1e-9:
            return CaseExecutionResult(
                status=EXECUTION_STATUS_EXECUTED,
                result={'adjust_qty': 0.0, 'delta': 0.0},
                side_effects=())

        code = 'ADJ_INCREASE' if delta > 0 else 'ADJ_DECREASE'
        action = ctx.action or {}
        action_id = action.get('id')
        org_id = _org_of_location(ctx, wt.get('from_location_id'))
        if org_id in (None, ''):
            raise CaseExecutionError(
                'CASE_SOURCE_INVALID',
                '无法从库位派生库存组织: {0!r}'.format(wt.get('from_location_id')))

        entry = {
            'org_id': org_id,
            'location_id': wt.get('from_location_id'),
            'item_id': wt.get('item_id'),
            'uom_id': wt.get('uom_id'),
            'qty': round(abs(delta), 6),
            'batch_id': wt.get('batch_id'),
            'stock_status': wt.get('stock_status') or 'unrestricted',
            'transaction_type': code,
            'direction': 'in' if delta > 0 else 'out',
            'source_line_id': 1,
            'remark': 'task_exception {0} {1}'.format(exception.get('id'), code),
        }
        result = InventoryPostingService(ctx.data_source).post_entries(
            [entry],
            {'source_doc_type': 'case_action',
             'source_doc_id': action_id,
             'source_event_key': 'case_action:{0}'.format(action_id),
             'created_by': ctx.actor})
        if result.get('skipped'):
            raise CaseExecutionError(
                'INV_POSTING_DISABLED', '库存过账开关已关闭，无法执行差异调整')
        return CaseExecutionResult(
            status=EXECUTION_STATUS_EXECUTED,
            result={'adjust_qty': round(abs(delta), 6),
                    'transaction_type': code,
                    'transaction_ids': [txn['id'] for txn in
                                        result.get('transactions') or []]},
            side_effects=('inventory_posted',))


def register_task_exception_executors() -> None:
    """幂等注册 WMS_TASK_EXCEPTION 的处置 + 过账动作。

    以注册表实际内容判重（而非模块标志），避免测试 `clear_registry()`
    后标志已置位导致 adjust_qty 丢失。
    """
    from meta.core.case_kernel.executors import registered_action_codes
    ensure_quality_registered(CASE_TYPE_CODE)
    if ADJUST_ACTION in registered_action_codes(CASE_TYPE_CODE):
        return
    try:
        # qty 由异常快照派生，动作本身不报量（qty_mode=none）；
        # 归 corrective 组，避免处置组的 case_line 数量守恒约束。
        register_case_executor(
            _AdjustQtyExecutor(),
            CaseActionDef(ADJUST_ACTION, '差异调整', 'corrective', 'none',
                          'wms:{0}'.format(ADJUST_ACTION)),
            case_type_code=CASE_TYPE_CODE)
    except CaseExecutionError as error:  # 已有注册（重复调用 / 测试重载）
        if 'CASE_EXECUTOR_DUPLICATE' not in str(error):
            raise
    _registered = True


def registered_actions() -> Any:
    """本类型已注册动作码（诊断 / 测试用）。"""
    from meta.core.case_kernel.executors import registered_action_codes
    return registered_action_codes(CASE_TYPE_CODE)


# L1 通过 L0 hook 延迟解析该注册函数；模块被启动装配导入即完成登记。
register_hook(HOOK_NAME, register_task_exception_executors, replace=True)
