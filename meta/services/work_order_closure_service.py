# -*- coding: utf-8 -*-
"""工单关单 / 取消领域命令（P0-1）。

两段式收口：
  · Resolved（等价 TECO）—— 已释放未发料预留，禁止新增领料，只允许退料；
  · Closed（等价 CLSD）—— 校验无未清事项后定稿成本、写 closed_at。
  · Cancelled —— 仅限未开工/施工中且无已领未退的工单，联动服务计划行作废。

事务边界由调用方控制（与 WorkOrderService 同构，本服务不自行开事务），
所有校验/副作用在同一事务内完成，任一步失败整体回滚。
"""

import logging
from typing import Any, Dict, List
from uuid import uuid4

from meta.core.metadata_resolver import MetadataResolver
from meta.core.asset_rule_codes import (
    RULES,
    WO_CANCEL_MATERIAL_OPEN,
    WO_CANCEL_REASON_REQUIRED,
    WO_CLOSE_MATERIAL_OPEN,
    WO_CLOSE_OPERATION_PENDING,
    WO_CLOSE_PERMIT_OPEN,
    WO_CLOSE_RESERVATION_OPEN,
    WO_CLOSE_TASK_PENDING,
)
from meta.core.hook_registry import get_hook
from meta.core.work_order_status import OPERATION_TERMINAL_STATUSES
from meta.services.work_order_service import (
    COMPONENT_TABLE,
    OPERATION_TABLE,
    PERMIT_TABLE,
    SCHEDULE_TABLE,
    STATUS_CANCELLED,
    STATUS_CLOSED,
    STATUS_IN_PROGRESS,
    STATUS_NEW,
    STATUS_RESOLVED,
    STATUS_WAITING,
    WorkOrderError,
    WorkOrderService,
    _blank,
    _now,
)

logger = logging.getLogger(__name__)

TASK_TABLE = MetadataResolver.table_name('task', 'tasks')
RESERVATION_TABLE = MetadataResolver.table_name('inventory_reservation', 'inventory_reservations')

#: 执行任务终态（不会再推进）
TASK_TERMINAL = ('done', 'failed', 'cancelled', 'skipped', 'dead')
#: 工序终态
OPERATION_TERMINAL = OPERATION_TERMINAL_STATUSES
#: 许可未收口状态
PERMIT_OPEN = ('requested', 'approved', 'issued')
#: 可取消状态
CANCELABLE = (STATUS_NEW, STATUS_IN_PROGRESS, STATUS_WAITING)


class WorkOrderClosureService(WorkOrderService):
    """关单 / 取消 / 成本定稿（写入面唯一入口）。"""

    # ------------------------------------------------------------ close

    def close_work_order(self, work_order_id: Any, actor: Any = None,
                         reason: Any = None, payload: Any = None,
                         note: Any = None) -> Dict[str, Any]:
        """Resolved → Closed：校验无未清事项 → 成本定稿 → 写 closed_at。"""
        occurred = _now()
        trace_id = uuid4().hex
        rule_key = RULES[WO_CLOSE_TASK_PENDING]['rule_key']
        work_order = self._require_work_order(work_order_id)
        status = str(work_order.get('status'))

        if status == STATUS_CLOSED:
            # 幂等：重试返回既有结果，不重复写事件
            return {'id': work_order.get('id'), 'status': STATUS_CLOSED,
                    'closed_at': work_order.get('closed_at'),
                    'cost_finalized_at': work_order.get('cost_finalized_at'),
                    'finalized_by': work_order.get('finalized_by'),
                    'already_closed': True}
        if status != STATUS_RESOLVED:
            raise WorkOrderError(
                '仅已解决（Resolved）工单可关闭', field_name='status',
                rule='ST_STATE_INVALID', details={'status': status})

        self._assert_no_pending_tasks(work_order, trace_id, rule_key)
        self._assert_no_pending_operations(work_order, trace_id, rule_key)
        self._assert_permits_closed(work_order, trace_id, rule_key)
        self._assert_materials_closed(work_order, trace_id, rule_key)
        self._assert_reservations_closed(work_order, trace_id, rule_key)
        self._assert_subcontract_cleared(work_order, trace_id, rule_key)

        cost_finalized_at = work_order.get('cost_finalized_at')
        finalized_by = work_order.get('finalized_by')
        extra_sets: Dict[str, Any] = {'closed_at': occurred}
        if _blank(cost_finalized_at):
            cost_finalized_at = occurred
            finalized_by = str(actor)[:60] if not _blank(actor) else None
            extra_sets['cost_finalized_at'] = cost_finalized_at
            extra_sets['finalized_by'] = finalized_by

        self._trace(trace_id, rule_key, 'allow',
                    object_type='work_order', object_id=work_order.get('id'),
                    inputs={'checks': ['tasks', 'operations', 'permits',
                                       'materials', 'reservations'],
                            'status': status},
                    message='关单校验通过', actor=actor)
        self._append_event(work_order.get('id'), 'close', occurred, actor,
                           payload, note or reason)
        self._apply_transition('close', work_order, occurred=occurred,
                               extra_sets=extra_sets)
        self._append_change_event(work_order.get('id'), 'state_changed',
                                  {'status': (status, STATUS_CLOSED)})
        return {'id': work_order.get('id'), 'status': STATUS_CLOSED,
                'closed_at': occurred,
                'cost_finalized_at': cost_finalized_at,
                'finalized_by': finalized_by,
                'already_closed': False}

    # ------------------------------------------------------------ cancel

    def cancel_work_order(self, work_order_id: Any, actor: Any = None,
                          reason: Any = None, payload: Any = None) -> Dict[str, Any]:
        """New / In Progress / Waiting → Cancelled（有已领未退则阻断）。"""
        occurred = _now()
        trace_id = uuid4().hex
        rule_key = RULES[WO_CANCEL_MATERIAL_OPEN]['rule_key']
        if _blank(reason) or not str(reason).strip():
            raise WorkOrderError('取消原因必填', field_name='reason',
                                 rule=WO_CANCEL_REASON_REQUIRED)

        work_order = self._require_work_order(work_order_id)
        status = str(work_order.get('status'))
        if status not in CANCELABLE:
            raise WorkOrderError(
                '当前状态不允许取消', field_name='status',
                rule='ST_STATE_INVALID', details={'status': status})

        self._assert_materials_closed(work_order, trace_id, rule_key,
                                      code=WO_CANCEL_MATERIAL_OPEN,
                                      message='存在已领未退物料，禁止取消')
        self._assert_subcontract_cleared(work_order, trace_id, rule_key)

        # 释放未发料预留（同一事务；失败整体回滚）
        self._release_reservations(work_order.get('id'),
                                   reason='工单取消释放未发料预留')
        schedule_id = work_order.get('schedule_id')
        if not _blank(schedule_id):
            self.ds.execute(
                "UPDATE %s SET status = 'cancelled', updated_at = ? WHERE id = ?"
                % SCHEDULE_TABLE, [occurred, schedule_id])

        self._trace(trace_id, rule_key, 'allow',
                    object_type='work_order', object_id=work_order.get('id'),
                    inputs={'status': status, 'reason': str(reason)[:200]},
                    message='取消失败校验通过', actor=actor)
        self._append_event(work_order.get('id'), 'cancel', occurred, actor,
                           payload, reason)
        self._apply_transition('cancel', work_order, occurred=occurred)
        self._append_change_event(work_order.get('id'), 'state_changed',
                                  {'status': (status, STATUS_CANCELLED)})
        return {'id': work_order.get('id'), 'status': STATUS_CANCELLED,
                'schedule_id': schedule_id,
                'reservations_released': True}

    # ------------------------------------------------------------ blockers

    def list_blockers(self, work_order_id: Any, mode: str = 'close') -> Dict[str, Any]:
        """只读预览关单/取消的前置阻断（不抛业务错、不写 trace、不写事件）。"""
        if mode not in ('close', 'cancel'):
            raise WorkOrderError('未知阻断清单模式：%s' % mode,
                                 field_name='mode', rule='INVALID_PARAMETER')
        work_order = self._require_work_order(work_order_id)
        work_order_id = work_order.get('id')

        if mode == 'cancel':
            checks = [
                (WO_CANCEL_MATERIAL_OPEN, '存在已领未退物料，禁止取消',
                 'open_components', self._open_materials(work_order_id)),
            ]
        else:
            checks = [
                (WO_CLOSE_TASK_PENDING, '存在未结执行任务，禁止关闭',
                 'pending_tasks', self._pending_tasks(work_order_id)),
                (WO_CLOSE_OPERATION_PENDING, '存在未结工序，禁止关闭',
                 'pending_operations', self._pending_operations(work_order_id)),
                (WO_CLOSE_PERMIT_OPEN, '工作许可未收口，禁止关闭',
                 'open_permits',
                 self._open_permits(work_order_id)
                 if self._permit_required(work_order) else []),
                (WO_CLOSE_MATERIAL_OPEN, '存在已领未退物料，禁止关闭',
                 'open_components', self._open_materials(work_order_id)),
                (WO_CLOSE_RESERVATION_OPEN, '存在未清库存预留，禁止关闭',
                 'open_reservations', self._open_reservations(work_order_id)),
            ]

        blockers = []
        for code, message, key, rows in checks:
            if rows:
                blockers.append({'code': code, 'message': message,
                                 'details': {key: rows}})
        return {'id': work_order_id, 'status': work_order.get('status'),
                'closeable': not blockers, 'blockers': blockers}

    # ------------------------------------------------------------ checks

    def _assert_no_pending_tasks(self, work_order: Dict[str, Any],
                                 trace_id: str, rule_key: str) -> None:
        pending = self._pending_tasks(work_order.get('id'))
        if not pending:
            return
        self._block(trace_id, rule_key, WO_CLOSE_TASK_PENDING,
                    '存在未结执行任务，禁止关闭',
                    {'pending_tasks': pending})

    def _assert_no_pending_operations(self, work_order: Dict[str, Any],
                                      trace_id: str, rule_key: str) -> None:
        pending = self._pending_operations(work_order.get('id'))
        if not pending:
            return
        self._block(trace_id, rule_key, WO_CLOSE_OPERATION_PENDING,
                    '存在未结工序，禁止关闭',
                    {'pending_operations': pending})

    def _assert_permits_closed(self, work_order: Dict[str, Any],
                               trace_id: str, rule_key: str) -> None:
        if not self._permit_required(work_order):
            return
        pending = self._open_permits(work_order.get('id'))
        if not pending:
            return
        self._block(trace_id, rule_key, WO_CLOSE_PERMIT_OPEN,
                    '工作许可未收口，禁止关闭',
                    {'open_permits': pending})

    def _assert_materials_closed(self, work_order: Dict[str, Any],
                                 trace_id: str, rule_key: str,
                                 code: str = WO_CLOSE_MATERIAL_OPEN,
                                 message: str = '存在已领未退物料，禁止关闭') -> None:
        pending = self._open_materials(work_order.get('id'))
        if not pending:
            return
        self._block(trace_id, rule_key, code, message,
                    {'open_components': pending})

    def _assert_reservations_closed(self, work_order: Dict[str, Any],
                                    trace_id: str, rule_key: str) -> None:
        pending = self._open_reservations(work_order.get('id'))
        if not pending:
            return
        self._block(trace_id, rule_key, WO_CLOSE_RESERVATION_OPEN,
                    '存在未清库存预留，禁止关闭',
                    {'open_reservations': pending})

    def _assert_subcontract_cleared(self, work_order: Dict[str, Any],
                                    trace_id: str, rule_key: str) -> None:
        """R-OS-24：工单级委外事实净额（发料 − 耗用 − 报废 − 退料）必须为 0。

        精简测试库 / 旧库无委外表时静默跳过（与 `_pending_tasks` 同策略）。
        """
        try:
            net = get_hook('subcontract.service')(
                self.ds).work_order_custody_net(work_order.get('id'))
        except Exception as error:  # noqa: BLE001 - 旧库缺表时降级
            logger.debug('[work_order] 委外净额校验跳过: %s', error)
            return
        if abs(float(net or 0)) > 1e-6:
            self._block(trace_id, rule_key, 'OS_WO_CLOSE_CUSTODY_BALANCE',
                        '委外物料仍有供应商处余额，禁止关闭',
                        {'custody_net_qty': round(float(net), 6)})

    # ------------------------------------------------------------ queries

    def _pending_tasks(self, work_order_id: Any) -> List[Dict[str, Any]]:
        try:
            rows = self.ds.query(
                'SELECT id, code, status FROM %s WHERE doc_ref = ?'
                % TASK_TABLE, ['work_order:%s' % work_order_id])
        except Exception as error:  # noqa: BLE001 - 旧库/精简测试库无 tasks 表
            logger.debug('[work_order] tasks 查询跳过: %s', error)
            return []
        return [{'id': row.get('id'), 'code': row.get('code'),
                 'status': row.get('status')}
                for row in rows
                if str(row.get('status')) not in TASK_TERMINAL]

    def _pending_operations(self, work_order_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, seq, operation_name, status FROM %s '
            'WHERE work_order_id = ?' % OPERATION_TABLE, [work_order_id])
        return [{'id': row.get('id'), 'seq': row.get('seq'),
                 'operation_name': row.get('operation_name'),
                 'status': row.get('status')}
                for row in rows
                if str(row.get('status')) not in OPERATION_TERMINAL]

    def _open_permits(self, work_order_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, permit_no, status FROM %s WHERE work_order_id = ?'
            % PERMIT_TABLE, [work_order_id])
        return [{'id': row.get('id'), 'permit_no': row.get('permit_no'),
                 'status': row.get('status')}
                for row in rows
                if str(row.get('status')) in PERMIT_OPEN]

    def _open_materials(self, work_order_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, line_no, component_item_id, qty_issued, qty_returned '
            'FROM %s WHERE work_order_id = ?' % COMPONENT_TABLE,
            [work_order_id])
        return [{'id': row.get('id'), 'line_no': row.get('line_no'),
                 'component_item_id': row.get('component_item_id'),
                 'qty_issued': row.get('qty_issued'),
                 'qty_returned': row.get('qty_returned')}
                for row in rows
                if _num(row.get('qty_issued')) > _num(row.get('qty_returned'))]

    def _open_reservations(self, work_order_id: Any) -> List[Dict[str, Any]]:
        try:
            from meta.core.inventory_constants import (
                STATUS_OPEN, STATUS_PARTIALLY_FULFILLED)
            rows = self.ds.query(
                'SELECT id, source_line_id, status FROM %s '
                'WHERE source_doc_type = ? AND source_doc_id = ? '
                'AND status IN (?, ?)' % RESERVATION_TABLE,
                ['work_order', work_order_id,
                 STATUS_OPEN, STATUS_PARTIALLY_FULFILLED])
        except Exception as error:  # noqa: BLE001 - 预留表缺失时跳过
            logger.debug('[work_order] inventory_reservations 查询跳过: %s', error)
            return []
        return [{'id': row.get('id'),
                 'source_line_id': row.get('source_line_id'),
                 'status': row.get('status')} for row in rows]

    @staticmethod
    def _permit_required(work_order: Dict[str, Any]) -> bool:
        value = work_order.get('is_permit_required')
        return bool(_num(value))

    # ------------------------------------------------------------ tools

    def _block(self, trace_id: str, rule_key: str, code: str,
               message: str, details: Dict[str, Any]) -> None:
        self._trace(trace_id, rule_key, 'block', object_type='work_order',
                    violation_code=code, inputs=details, message=message)
        raise WorkOrderError(message, field_name='status', rule=code,
                             details={'trace_id': trace_id, **details})


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0
