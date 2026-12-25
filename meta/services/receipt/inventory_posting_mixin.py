# -*- coding: utf-8 -*-
"""ReceiptInventoryPostingMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

import logging
from decimal import Decimal
from typing import (
    Any,
    Dict,
    List,
    Optional,
)

from meta.core.qty_counter import QtyCounterError, increment
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query
from meta.services.receipt.constants import (
    COMPLETION_SOURCE_RECEIPT,
    COMPLETION_SOURCE_SHORT_CLOSE,
    DOC_CATEGORY_RETURN,
    INBOUND_EDGE_RULE,
    SCHEDULE_KIND_SERVICE,
    SCHEDULE_PENDING_STATUSES,
    SCHEDULE_STATUS_COMPLETED,
    STATUS_POSTED,
)
from meta.services.receipt.common import (
    ReceiptError,
    _allocation_table,
    _blank,
    _dec,
    _header_table,
    _line_table,
    _now,
    _q4,
    _schedule_table,
    _type_table,
)

logger = logging.getLogger('meta.services.receipt_service')

class ReceiptInventoryPostingMixin:
    """ReceiptInventoryPostingMixin。"""

    # ------------------------------------------------------------- 库存过账
    def _service_item_ids(self, item_ids: List[Any]) -> set:
        """物料的服务属性（P-RET-14 兜底：服务行永不产生库存分录）。"""
        ids = [item_id for item_id in item_ids if item_id not in (None, '')]
        if not ids:
            return set()
        try:
            rows = tenant_scoped_query(self.ds, 
                "SELECT id FROM items WHERE item_type = 'service' AND id IN (%s)"
                % ', '.join(['?'] * len(ids)), list(ids))
        except Exception as exc:  # noqa: BLE001 - 读侧失败不阻断过账
            logger.warning('[receipt] 读取物料服务属性失败: %s', exc)
            return set()
        return {str(row.get('id')) for row in rows}

    def _post_transit_arrival(self, header: Dict[str, Any],
                              checked: List[Dict[str, Any]]) -> None:
        """[T13b] 内部调拨到货：在途库位 → 收货库位（先冲 TRANSIT_OUT）。

        仅在收货单 `transit_mode='inventory'` 时生效；随后 `RCV_TO` 转入收货
        库位，两步合计等价于「在途 → 收货库位」。事件键
        `receipt:{id}:transit_arrive` 独立，红冲面可按键精确冲销。
        """
        from meta.core.delivery.lifecycle import delivery_facts

        facts = delivery_facts(self.ds, header['id']) or {}
        if str(facts.get('transit_mode') or 'none') != 'inventory':
            return
        location_id = facts.get('transit_location_id')
        if location_id in (None, '', 0):
            raise ReceiptError('在途 inventory 模式缺少在途库位',
                               field_name='transit_location_id',
                               rule='DLV_TRANSIT_CONFIG_INVALID')
        org_id = facts.get('transit_org_id') or header.get('inventory_org_id')
        self._post_receipt_inventory(
            header, checked, 'TRANSIT_OUT', 'out',
            org_id=org_id, location_id=int(location_id),
            event_suffix='transit_arrive')

    def _post_receipt_inventory(self, header: Dict[str, Any],
                                checked: List[Dict[str, Any]],
                                transaction_type: str,
                                direction: str = 'in',
                                *, org_id: Any = None, location_id: Any = None,
                                event_suffix: str = 'post') -> Dict[int, Any]:
        """按收货行写库存分录（standard=in / return=out）。

        净收（qty_received - qty_rejected）为库存过账数量；净收为 0 的行跳过。
        库存组织默认取 receipt.inventory_org_id、库位默认取
        deliver_to_location_id；[T13b] 在途段由 `_post_transit_arrival`
        传入在途组织 / 库位与独立事件后缀，避免与正常过账互相覆盖。
        返回 ``{收货行 id: 库存事务 id}``，供 DOC_FLOW attach 边定位目标行；
        开关关闭 / 无分录时返回空映射。
        """
        from meta.core.posting_primitives import PostingContext, build_entries
        from meta.services.consignment_service import ConsignmentService
        from meta.core.inventory_errors import InventoryError
        from meta.services.inventory_guard_service import (
            InventoryGuardService)
        from meta.services.inventory_posting_service import (
            InventoryPostingService,
        )
        from meta.services.stock_segment_service import StockSegmentService

        if not InventoryGuardService(self.ds).posting_enabled():
            return {}

        org_id = org_id if org_id not in (None, '', 0) \
            else header.get('inventory_org_id')
        location_id = location_id if location_id not in (None, '', 0) \
            else header.get('deliver_to_location_id')
        segments = StockSegmentService(self.ds)
        consignment_service = ConsignmentService(self.ds)
        service_item_ids = self._service_item_ids(
            [(item.get('line') or {}).get('item_id') for item in checked])
        posting_lines: List[Dict[str, Any]] = []
        for item in checked:
            line = item.get('line') or {}
            net = float(item.get('net') or 0)
            if net <= 0:
                continue
            # 服务类验收不产生实物库存（spec-vendor-invoice §10.1 方案 C）：
            # receipt 统一承担货物收货 / 服务验收双语义，服务行只回写计划行
            # 验收量，不写库存分录、不注册批次 / 序列号 / HU。
            # P-RET-14：除计划行类型外再按物料类型兜底，防伪造 delivery 计划行。
            if str(line.get('item_id')) in service_item_ids:
                continue
            if (item.get('schedule') or {}).get('schedule_kind') == \
                    SCHEDULE_KIND_SERVICE:
                continue
            context = {
                'item_id': line.get('item_id'),
                'org_id': org_id,
            }
            # G7：项目字段只能来自该行的需求分配（收货桥复制），禁止手填不同值
            project_id, project_task_id = self._line_project_scope(line)
            if project_id:
                context['project_id'] = project_id
            if project_task_id:
                context['project_task_id'] = project_task_id
            # G1 / [CONSIGN P0-1] 寄售身份由 ConsignmentService 统一判定：
            # document_type 模式按采购订单头 document_category='consignment'，
            # legacy 模式沿用「物料开关 + 供应商」旧口径（灰度）；owner 恒为供应商。
            consignment = consignment_service.resolve_receipt_consignment(
                header, item_id=line.get('item_id'))
            if consignment['is_consignment']:
                context['owner_party_id'] = consignment['owner_party_id']
            segment = segments.resolve_segment(context)
            # [C4 TP-09] entry 组装收敛到声明式原语（receipt.yaml doc_effect.posting）；
            # 过账仍由本方法调用 InventoryPostingService.post_entries，替换可回滚。
            posting_lines.append({
                'item_id': line.get('item_id'),
                'uom_id': line.get('uom_id'),
                'qty': net,
                'batch_id': self._resolve_batch_id(
                    org_id, line.get('item_id'), line.get('lot_no'), qty=net,
                    produced_at=line.get('production_date')
                    or line.get('produced_at')),
                'source_line_id': line.get('id'),
                'segment': segment,
            })
        entries = build_entries(
            self._receipt_posting_declaration(),
            PostingContext(
                bo='receipt', header=header, lines=posting_lines,
                params={
                    'transaction_type': transaction_type,
                    'direction': direction,
                    'transaction_date': header.get('receipt_date'),
                    'org_id': org_id,
                    'location_id': location_id,
                    'remark': ('退货出库 %s' if direction == 'out'
                               else '收货单 %s') % header.get('receipt_no'),
                },
            ),
        )
        if not entries:
            return {}

        source = {
            'source_doc_type': 'receipt',
            'source_doc_id': header.get('id'),
            'source_event_key': 'receipt:%s:%s' % (
                header.get('id'), event_suffix),
            'transaction_date': header.get('receipt_date'),
            'remark': '收货单 %s %s' % (
                header.get('receipt_no'),
                '退货出库过账' if direction == 'out' else '过账'),
        }
        try:
            InventoryPostingService(self.ds).post_entries(entries, source)
        except InventoryError as e:
            raise ReceiptError(e.message, field_name='inventory', rule=e.code)

        rows = self._scoped_query(
            'inventory_transactions',
            'SELECT id, source_line_id FROM inventory_transactions '
            'WHERE source_event_key = ?', [source['source_event_key']])
        return {int(row['source_line_id']): row['id']
                for row in rows if row.get('source_line_id') is not None}

    @staticmethod
    def _receipt_posting_declaration() -> Dict[str, Any]:
        """[C4 TP-09] 取 receipt 的正向过账声明（doc_effect.posting）。

        元模型未加载（单测直接构造服务）时回退最小声明，保证过账保持既有行为。
        """
        try:
            from meta.core.yaml_loader import get_meta_object
            obj = get_meta_object('receipt')
            posting = (getattr(obj, 'doc_effect', None) or {}).get('posting') or {}
            if posting.get('primitives'):
                return dict(posting)
        except Exception as exc:  # noqa: BLE001 - 声明不可用不阻断过账
            logger.warning('[receipt] 读取正向过账声明失败，使用默认声明: %s', exc)
        return {'primitives': [{'name': 'inventory_in'}]}

    def _write_receipt_inbound_edges(self, checked: List[Dict[str, Any]],
                                     txns: Dict[int, Any],
                                     rule_id: str = INBOUND_EDGE_RULE) -> None:
        """把「收货行 → 入库事务」写成 DOC_FLOW 边（attach 模式）。

        未启用 DOC_FLOW（规则 / 边表缺失）或当日无入库事务时降级为告警，
        不阻断收货过账。
        """
        if not txns:
            return
        from meta.core.doc_flow_attach import attach_edge
        for item in checked:
            line = item.get('line') or {}
            net = float(item.get('net') or 0)
            if net <= 0:
                continue
            txn_id = txns.get(int(line.get('id') or 0))
            if not txn_id:
                continue
            attach_edge(
                self.ds, self.platform_ds, rule_id,
                line.get('id'), txn_id, net,
                target_item=str(line.get('id') or ''),
                unit=str(line.get('uom_id') or ''),
                derived_by='receipt_service')

    def _line_project_scope(self, line: Dict[str, Any]) -> tuple:
        """G7：收货行的项目 / 任务归属以该行 active 需求分配为唯一真源。

        · 无分配：回退到收货行自身的 project_task_id（来源单据口径）。
        · 分配不唯一 / 与行上手填值冲突：400，禁止调用方自造项目归属。
        """
        rows = tenant_scoped_query(self.ds, 
            "SELECT project_id, project_task_id FROM %s "
            "WHERE target_bo = 'receipt' AND target_line_id = ? "
            "AND status = 'active'" % _allocation_table(),
            [line.get('id')])
        pairs = {(int(row.get('project_id') or 0),
                  int(row.get('project_task_id') or 0)) for row in rows}
        line_task = int(line.get('project_task_id') or 0)
        if len(pairs) > 1:
            raise ReceiptError(
                '收货行 %s 的项目分配不唯一（%s 组），无法确定库存归属'
                % (line.get('id'), len(pairs)),
                field_name='project_task_id',
                rule='RC_PROJECT_SOURCE_AMBIGUOUS')
        if not pairs:
            return int(line.get('project_id') or 0), line_task
        project_id, task_id = pairs.pop()
        if line_task and line_task != task_id:
            raise ReceiptError(
                '收货行 %s 的项目任务 %s 与需求分配 %s 不一致（禁止手填）'
                % (line.get('id'), line_task, task_id or '空'),
                field_name='project_task_id',
                rule='RC_PROJECT_SOURCE_MISMATCH')
        return project_id, task_id

    # ------------------------------------------------------------------ 计划行回写
    def _apply_schedule_receipt(self, schedule: Dict[str, Any], net: Decimal,
                                rejected: Decimal, tol: Decimal,
                                now: str) -> None:
        """标准单：条件 UPDATE 原子累加（R-RC-5）；`rowcount=0` 即拒绝。"""
        try:
            increment(
                self.ds, table=_schedule_table(), row_id=schedule['id'],
                column='received_qty', delta=net,
                extra={'rejected_qty': rejected},
                set_values={'updated_at': now},
                limit_expr='promised_qty*(1+?)', tolerance=tol, decimals=6,
                limit_nullable=True,
                where="COALESCE(completion_source, '') <> ?",
                where_params=[COMPLETION_SOURCE_SHORT_CLOSE],
                rule='RC_OVER_RECEIPT')
        except QtyCounterError:
            fresh = self._load_schedule(schedule['id']) or {}
            if fresh.get('completion_source') == COMPLETION_SOURCE_SHORT_CLOSE:
                raise ReceiptError('计划行已短收结案，禁止再收货',
                                   field_name='schedule_id',
                                   rule='RC_SCHEDULE_CLOSED') from None
            raise ReceiptError(
                '收货数量超过计划行承诺量（promised_qty=%s，容差 %s%%）'
                % (schedule.get('promised_qty'), tol * 100),
                field_name='qty_received', rule='RC_OVER_RECEIPT') from None

        # R-RC-10：净收累计达标且原状态 pending 时才自动完成，并留存来源与前一状态
        if schedule.get('status') in SCHEDULE_PENDING_STATUSES:
            promised = schedule.get('promised_qty')
            if not _blank(promised) and net > 0:
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET status = ?, completion_source = ?, '
                    'completion_prev_status = ?, updated_at = ? '
                    'WHERE id = ? AND status = ? '
                    'AND promised_qty IS NOT NULL '
                    'AND COALESCE(received_qty, 0) >= promised_qty'
                    % _schedule_table(),
                    [SCHEDULE_STATUS_COMPLETED, COMPLETION_SOURCE_RECEIPT,
                     schedule['status'], now, schedule['id'],
                     schedule['status']])

    def _apply_schedule_reversal(self, schedule: Dict[str, Any], net: Decimal,
                                 now: str) -> None:
        """红字单：净收减回；仅回退由收货置位的完成（R-RC-10）。"""
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET received_qty = COALESCE(received_qty, 0) - ?, '
            'updated_at = ? WHERE id = ?' % _schedule_table(),
            [float(net), now, schedule['id']])
        row = self._load_schedule(schedule['id']) or {}
        promised = row.get('promised_qty')
        if row.get('completion_source') == COMPLETION_SOURCE_RECEIPT \
                and (_blank(promised)
                     or _dec(row.get('received_qty') or 0) < _dec(promised)):
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET status = COALESCE(completion_prev_status, ?), '
                'completion_source = NULL, completion_prev_status = NULL, '
                'updated_at = ? WHERE id = ? '
                "AND completion_source = '%s'"
                % (_schedule_table(), COMPLETION_SOURCE_RECEIPT),
                ['confirmed', now, schedule['id']])

    def recompute_schedule_returned(self, schedule_id: Any,
                                    now: Optional[str] = None) -> Decimal:
        """按已过账退货行聚合重算 returned_qty（幂等，不做增量）。"""
        if _blank(schedule_id):
            return _q4(Decimal('0'))
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(SUM(l.qty_received - l.qty_rejected), 0) AS qty '
            'FROM %s l '
            'JOIN %s r ON r.id = l.receipt_id '
            'JOIN %s t ON t.id = r.document_type_id '
            'WHERE l.schedule_id = ? AND l.status = ? AND r.status = ? '
            'AND t.document_category = ?'
            % (_line_table(), _header_table(), _type_table()),
            [schedule_id, STATUS_POSTED, STATUS_POSTED, DOC_CATEGORY_RETURN])
        value = _q4(_dec(rows[0].get('qty') if rows else 0))
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET returned_qty = ?, updated_at = ? WHERE id = ?'
            % _schedule_table(), [float(value), now or _now(), schedule_id])
        return value
