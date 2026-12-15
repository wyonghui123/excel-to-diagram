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
from hashlib import sha256
from typing import Any, Dict, List, Optional
from uuid import uuid4

from meta.core.metadata_resolver import MetadataResolver
from meta.core.asset_rule_codes import (
    RULES,
    WO_CANCEL_MATERIAL_OPEN,
    WO_CANCEL_REASON_REQUIRED,
    WO_CLOSE_COMPLETION_SHORT,
    WO_CLOSE_MATERIAL_OPEN,
    WO_CLOSE_OPERATION_PENDING,
    WO_CLOSE_PERMIT_OPEN,
    WO_CLOSE_RESERVATION_OPEN,
    WO_CLOSE_TASK_PENDING,
)
from meta.core.hook_registry import get_hook
from meta.core.work_order_status import OPERATION_TERMINAL_STATUSES
from meta.services.service_coverage_service import ServiceCoverageService
from meta.services import work_order_completion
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
from meta.core.coercion import as_float
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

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
        completion = self._assert_completion_received(
            work_order, trace_id, rule_key)
        self._assert_subcontract_cleared(work_order, trace_id, rule_key)

        cost_finalized_at = work_order.get('cost_finalized_at')
        finalized_by = work_order.get('finalized_by')
        extra_sets: Dict[str, Any] = {'closed_at': occurred}
        finalized_now = False
        if _blank(cost_finalized_at):
            cost_finalized_at = occurred
            finalized_by = str(actor)[:60] if not _blank(actor) else None
            extra_sets['cost_finalized_at'] = cost_finalized_at
            extra_sets['finalized_by'] = finalized_by
            finalized_now = True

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
        snapshot_id = None
        if finalized_now:
            snapshot_id = self._write_cost_snapshot(
                work_order, cost_finalized_at, finalized_by)
        self._append_change_event(work_order.get('id'), 'state_changed',
                                  {'status': (status, STATUS_CLOSED)})
        self._record_undercompleted(work_order, completion, occurred, actor)
        return {'id': work_order.get('id'), 'status': STATUS_CLOSED,
                'closed_at': occurred,
                'cost_finalized_at': cost_finalized_at,
                'finalized_by': finalized_by,
                'cost_snapshot_id': snapshot_id,
                'already_closed': False}

    def _write_cost_snapshot(self, work_order: Dict[str, Any],
                             finalized_at: Any,
                             finalized_by: Any) -> Any:
        """终算时落一行不可变成本快照（与本方法同一事务）。

        金额口径与 work_order_cost 视图一致：物料 = 组件领料成本，
        外协 = 委外 PO 发票行净额，人工 = 工时行已计价成本之和；间接固定 0。
        责任方：工单引用了覆盖组时，按 labor/parts 覆盖比例标注保修承担金额，
        总成本不变，可计费 = 合计 − 覆盖。
        幂等：同工单同 finalized_at 已有快照则复用（不重算、不覆盖）。
        """
        work_order_id = work_order.get('id')
        existing = tenant_scoped_execute(
            self.ds,
            "SELECT id FROM work_order_cost_snapshot "
            "WHERE work_order_id = ? AND finalized_at = ? "
            "ORDER BY id DESC LIMIT 1",
            [work_order_id, finalized_at]).fetchone()
        if existing:
            return existing[0]

        material = float(tenant_scoped_execute(
            self.ds,
            "SELECT COALESCE(SUM(COALESCE(issue_cost_amount, 0)), 0) "
            "FROM work_order_components WHERE work_order_id = ?",
            [work_order_id]).fetchone()[0] or 0)
        outsourced = float(tenant_scoped_execute(
            self.ds,
            "SELECT COALESCE(SUM(COALESCE(vil.net_amount, 0)), 0) "
            "FROM vendor_invoice_lines vil "
            "LEFT JOIN receipt_lines rl ON rl.id = vil.receipt_line_id "
            "JOIN purchase_order_lines pol "
            "ON pol.id = COALESCE(vil.order_line_id, rl.order_line_id) "
            "JOIN work_order_operations wop "
            "ON wop.id = pol.work_order_operation_id "
            "JOIN type_definitions td ON td.id = pol.line_type_id "
            "WHERE td.scope_bo = 'purchase_order' AND td.level = 'line' "
            "AND td.line_category = 'subcontract' "
            "AND wop.work_order_id = ?",
            [work_order_id]).fetchone()[0] or 0)

        labor = 0.0
        try:
            labor = float(tenant_scoped_execute(
                self.ds,
                "SELECT COALESCE(SUM(COALESCE(cost_amount, 0)), 0) "
                "FROM time_entries WHERE work_order_id = ?",
                [work_order_id]).fetchone()[0] or 0)
        except Exception:  # noqa: BLE001
            # 最小测试库 / 未跑 v521 的旧库没有计价列：人工按 0，不阻断关单
            labor = 0.0
        overhead = 0.0
        coverage = self._coverage_split(work_order, labor, material)
        covered = coverage['covered_actual_amount']
        total = material + labor + outsourced + overhead
        billable = total - covered
        source_hash = sha256(
            ('%s|%.6f|%.6f|%.6f|%.6f' % (
                work_order_id, material, labor, outsourced, overhead)
             ).encode('utf-8')).hexdigest()
        tenant_id = work_order.get('tenant_id')
        self.ds.execute(
            "INSERT INTO work_order_cost_snapshot "
            "(work_order_id, material_actual_amount, labor_actual_amount, "
            " outsourced_actual_amount, overhead_actual_amount, "
            " total_actual_amount, coverage_id, covered_labor_amount, "
            " covered_parts_amount, covered_actual_amount, "
            " billable_actual_amount, source_hash, "
            " finalized_at, finalized_by, tenant_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [work_order_id, material, labor, outsourced, overhead, total,
             coverage['coverage_id'], coverage['covered_labor_amount'],
             coverage['covered_parts_amount'], covered, billable,
             source_hash, finalized_at, finalized_by, tenant_id, _now()])
        row = tenant_scoped_execute(
            self.ds,
            "SELECT id FROM work_order_cost_snapshot "
            "WHERE work_order_id = ? AND finalized_at = ? "
            "ORDER BY id DESC LIMIT 1",
            [work_order_id, finalized_at]).fetchone()
        return row[0] if row else None

    def _coverage_split(self, work_order: Dict[str, Any], labor: float,
                        material: float) -> Dict[str, Any]:
        """按工单覆盖组折算保修承担的 labor / parts 金额（fail-open）。

        只按覆盖比例折算，不截断 coverage_limit_amount：额度是跨工单消耗台账
        （P2 服务结算范围），单工单终算时无法判定已用额度。旧库缺 sla_coverages
        表/列、覆盖组 ID 失效时按「无覆盖」终算，不阻断关单。
        """
        zero = {'coverage_id': None, 'covered_labor_amount': 0.0,
                'covered_parts_amount': 0.0, 'covered_actual_amount': 0.0}
        coverage_id = work_order.get('coverage_id')
        if _blank(coverage_id):
            return zero
        try:
            coverage_service = ServiceCoverageService(self.ds)
            covered_labor = float(coverage_service.covered_amount(
                labor, coverage_service.coverage_percent(coverage_id, 'labor')))
            covered_parts = float(coverage_service.covered_amount(
                material,
                coverage_service.coverage_percent(coverage_id, 'parts')))
        except Exception as error:  # noqa: BLE001 - 覆盖配置不可读不阻断终算
            logger.warning('[work_order] 覆盖组 %s 折算失败，按无覆盖终算: %s',
                           coverage_id, error)
            return dict(zero, coverage_id=coverage_id)
        return {'coverage_id': coverage_id,
                'covered_labor_amount': covered_labor,
                'covered_parts_amount': covered_parts,
                'covered_actual_amount': covered_labor + covered_parts}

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
            tenant_scoped_execute(
                self.ds,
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
            # P1-2 / D23：预览与实关共用同一闸口决策（gate_decision(context='close')），
            # 容差内的欠产不阻断，仅作为 warning 暴露。
            completion = work_order_completion.gate_decision(
                self.ds, work_order_id, work_order.get('status'),
                context='close', work_order=work_order)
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
                (WO_CLOSE_COMPLETION_SHORT, '生产工单完工入库量不足，禁止关闭',
                 'completion_short', self._completion_short(work_order),
                 {'blocking': 'receipt_short' in completion['reasons'],
                  'tolerance': completion['tolerance']}),
            ]

        blockers: List[Dict[str, Any]] = []
        for check in checks:
            code, message, key, rows = check[0], check[1], check[2], check[3]
            extra = check[4] if len(check) > 4 else None
            if not rows:
                continue
            item = {'code': code, 'message': message, 'details': {key: rows}}
            if extra is not None:
                # D23：容差内的欠产不阻断，`overridable` 供 UI 解释「为何可关」
                blocking = bool(extra.get('blocking', True))
                item['blocking'] = blocking
                item['overridable'] = (
                    None if blocking else (extra.get('tolerance') or {}))
            blockers.append(item)
        return {'id': work_order_id, 'status': work_order.get('status'),
                'closeable': not any(
                    blocker.get('blocking', True) for blocker in blockers),
                'blockers': blockers}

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

    def _assert_completion_received(self, work_order: Dict[str, Any],
                                    trace_id: str, rule_key: str
                                    ) -> Optional[Dict[str, Any]]:
        """P1-2：完工欠产按容差放行（D23：判定唯一入口 gate_decision）。

        仅生产工单判定（服务工单不入库）；容差内欠产不阻断，由
        `_record_undercompleted` 在关单成功后留痕。
        """
        if str(work_order.get('order_type') or '').strip().lower() \
                != 'production':
            return None
        decision = work_order_completion.gate_decision(
            self.ds, work_order.get('id'), work_order.get('status'),
            context='close', work_order=work_order)
        if 'receipt_short' in decision['reasons']:
            self._block(trace_id, rule_key, WO_CLOSE_COMPLETION_SHORT,
                        '生产工单完工入库量不足，禁止关闭',
                        {'completion_short': self._completion_short(work_order),
                         'tolerance': decision['tolerance']})
        return decision

    def _record_undercompleted(self, work_order: Dict[str, Any],
                               decision: Optional[Dict[str, Any]],
                               closed_at: Any, actor: Any) -> None:
        """P1-2：容差内放行但确有欠产 → 写 `work_order_undercompleted` 留痕。"""
        tolerance = (decision or {}).get('tolerance') or {}
        if not tolerance.get('undercompleted'):
            return
        self._append_change_event(work_order.get('id'),
                                  'work_order_undercompleted', {
                                      'planned_qty': (None, tolerance.get('planned_qty')),
                                      'completed_qty': (None, tolerance.get('completed_qty')),
                                      'short_qty': (None, tolerance.get('short_qty')),
                                      'ratio': (None, tolerance.get('short_ratio')),
                                      'basis': (None, tolerance.get('basis')),
                                      'tolerance_value': (None, tolerance.get('tolerance_value')),
                                      'actor': (None, None if _blank(actor)
                                                else str(actor)[:60]),
                                      'closed_at': (None, closed_at),
                                  })

    def _completion_short(
            self, work_order: Dict[str, Any]) -> List[Dict[str, Any]]:
        """欠产缺口明细（仅生产工单 + 有计划数量时产出）。

        是否放行由 `work_order_completion.completion_tolerance` 的容差口径决定，
        本方法只产「差多少」，不判闸口。
        """
        if str(work_order.get('order_type') or '').strip().lower() \
                != 'production':
            return []
        planned = float(work_order.get('planned_qty') or 0)
        if planned <= 0:
            return []
        received = self._posted_completion_qty(work_order.get('id'))
        if received is None or received + 1e-6 >= planned:
            return []
        return [{'planned_qty': round(planned, 6),
                 'received_qty': round(received, 6),
                 'short_qty': round(planned - received, 6)}]

    def _posted_completion_qty(self, work_order_id: Any) -> Optional[float]:
        """完工入库量 = 工单来源已过账收货行的 posted_qty 之和。

        口径唯一实现在 `work_order_completion.completion_qty`（与 produce 闸口 /
        完工-发运影子比对同源）；旧库或精简测试库缺 deliveries 时返回 None
        （跳过校验，不误阻断）。
        """
        return work_order_completion.completion_qty(self.ds, work_order_id)

    # ------------------------------------------------------------ queries

    def _pending_tasks(self, work_order_id: Any) -> List[Dict[str, Any]]:
        try:
            rows = tenant_scoped_query(
                self.ds,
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
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, seq, operation_name, status FROM %s '
            'WHERE work_order_id = ?' % OPERATION_TABLE, [work_order_id])
        return [{'id': row.get('id'), 'seq': row.get('seq'),
                 'operation_name': row.get('operation_name'),
                 'status': row.get('status')}
                for row in rows
                if str(row.get('status')) not in OPERATION_TERMINAL]

    def _open_permits(self, work_order_id: Any) -> List[Dict[str, Any]]:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, permit_no, status FROM %s WHERE work_order_id = ?'
            % PERMIT_TABLE, [work_order_id])
        return [{'id': row.get('id'), 'permit_no': row.get('permit_no'),
                 'status': row.get('status')}
                for row in rows
                if str(row.get('status')) in PERMIT_OPEN]

    def _open_materials(self, work_order_id: Any) -> List[Dict[str, Any]]:
        rows = tenant_scoped_query(
            self.ds,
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
            rows = tenant_scoped_query(
                self.ds,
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
    return as_float(value, default=0.0)
