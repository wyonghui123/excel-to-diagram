# -*- coding: utf-8 -*-
"""收货单服务 —— 草稿创建、过账、取消、整单红冲。

依据: docs/specs/spec-receipt-object-model-2026-11-01.md
      §3 / §4 对象模型 · §5.3 不变量 R-RC-0~18 · §6 过账 6 步 · §6.1 分配拆分
      · §7 整单红冲

口径:
  · 唯一写入口：计划行 `received_qty`（净收）/ `rejected_qty`（拒收）只由本服务
    过账与红冲回写；PO `fulfillment_status` **只调用**
    `PurchaseOrderFulfillmentService.recompute_order` 派生（INV-1），本服务禁止直写。
  · `received_qty` = 净收（≈ Oracle ACCEPTED），`rejected_qty` 独立累加，两者不混算
    （R-RC-18）。
  · 超收用「条件 UPDATE 原子累加」判定，`rowcount = 0` 即拒绝（R-RC-5 禁止先查后写）；
    容差来自控制参数 `receipt_over_tolerance_percent`（百分数，0 = 不允许超收）。
  · 需求分配：标准单按「PO 分配剩余量占比」拆分（§6.1）；红字单按原单分配逐行取负
    （§7）。PO 分配与收货分配分段计数，不相加（§6.2）。
  · 整单红冲 = 新建红字单（`document_category='return'`）并自动过账，红字行数量
    保持正数、净量贡献为负；原单全部冲销后置 `reversed`（§7）。
  · 取号必须在事务之外（R-RC-8 / 编号引擎硬约束）。事务边界由调用方控制：
    BO Action 用 `framework.transaction()` 包住 `post` / `cancel`，本服务不自行提交。
  · 来源分两支：`purchase_order`（计划行 / 分配 / PO 履约）与 `transfer_order`
    （调拨行发运余量 / TO 收货回写）；TO 来源不写 `purchase_order_schedules`、
    不调 PO 履约服务。

覆写 `_load_*` / `_insert_*` 即可注入测试数据。
"""

import logging
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from meta.core.doc_flow_reversal import release_target_edges
from meta.core.doc_flow_schema import POOL_AP_MATCH
from meta.core.line_items import LineItems
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.core.delivery.lifecycle import (
    DeliveryStateError,
    advance_milestone,
    apply_transit_defaults,
    delivery_facts,
    load_type_config,
    table_columns,
)
from meta.core.delivery.posting_policy import receipt_plan

from meta.services.receipt.constants import (
    _LINE_COLUMNS,
    FUNCTION_INVENTORY,
    SOURCE_PURCHASE_ORDER,
    SOURCE_TRANSFER_ORDER,
    SOURCE_WORK_ORDER,
    SOURCE_UNORDERED,
    SOURCE_SUPPORTED,
    REVERSE_MODE_PARAM,
    REVERSE_MODE_SHIPMENT,
    REVERSE_MODE_RECEIPT,
    UNORDERED_PARAM,
    UNORDERED_TXN_TYPE,
    UNORDERED_REASONS,
    DOC_CATEGORY_STANDARD,
    DOC_CATEGORY_RETURN,
    DOC_CATEGORY_RED,
    DOC_CATEGORIES,
    DELIVERY_KIND_BY_CATEGORY,
    INVENTORY_DIRECTION_BY_CONTRACT,
    INBOUND_EDGE_RULE,
    STATUS_DRAFT,
    STATUS_POSTED,
    STATUS_REVERSED,
    STATUS_CANCELLED,
    SCHEDULE_KIND_DELIVERY,
    SCHEDULE_KIND_SERVICE,
    SCHEDULE_KIND_ALLOWED,
    SCHEDULE_PENDING_STATUSES,
    SCHEDULE_STATUS_COMPLETED,
    COMPLETION_SOURCE_RECEIPT,
    COMPLETION_SOURCE_SHORT_CLOSE,
    REJECTION_DISPOSITIONS,
    TOLERANCE_PARAM,
    INSPECTION_MODE_PARAM,
    UNDELETABLE_STATUSES,
    _Q4,
)

from meta.services.receipt.common import (
    _table_name,
    _header_table,
    _line_table,
    _write_header_table,
    _write_line_table,
    _schedule_table,
    _order_table,
    _order_line_table,
    _allocation_table,
    _type_table,
    _location_table,
    _party_relation_table,
    _param_table,
    _param_value_table,
    _org_table,
    _org_function_table,
    ReceiptError,
    _now,
    _blank,
    _truthy,
    _dec,
    _q4,
)

from meta.services.receipt.access_mixin import ReceiptAccessMixin
from meta.services.receipt.prepare_mixin import ReceiptPrepareMixin
from meta.services.receipt.header_meta_mixin import ReceiptHeaderMetaMixin
from meta.services.receipt.reverse_prepare_mixin import ReceiptReversePrepareMixin
from meta.services.receipt.creation_mixin import ReceiptCreationMixin
from meta.services.receipt.posting_mixin import ReceiptPostingMixin
from meta.services.receipt.inventory_posting_mixin import ReceiptInventoryPostingMixin
from meta.services.receipt.cancel_reverse_mixin import ReceiptCancelReverseMixin
from meta.services.receipt.quality_mixin import ReceiptQualityMixin
from meta.services.receipt.serial_mixin import ReceiptSerialMixin
from meta.services.receipt.line_mixin import ReceiptLineMixin
from meta.services.receipt.inventory_guard_mixin import ReceiptInventoryGuardMixin
from meta.services.receipt.allocation_mixin import ReceiptAllocationMixin
from meta.services.receipt.lookup_mixin import ReceiptLookupMixin

__all__ = [
    '_LINE_COLUMNS',
    'FUNCTION_INVENTORY',
    'SOURCE_PURCHASE_ORDER',
    'SOURCE_TRANSFER_ORDER',
    'SOURCE_WORK_ORDER',
    'SOURCE_UNORDERED',
    'SOURCE_SUPPORTED',
    'REVERSE_MODE_PARAM',
    'REVERSE_MODE_SHIPMENT',
    'REVERSE_MODE_RECEIPT',
    'UNORDERED_PARAM',
    'UNORDERED_TXN_TYPE',
    'UNORDERED_REASONS',
    'DOC_CATEGORY_STANDARD',
    'DOC_CATEGORY_RETURN',
    'DOC_CATEGORY_RED',
    'DOC_CATEGORIES',
    'DELIVERY_KIND_BY_CATEGORY',
    'INVENTORY_DIRECTION_BY_CONTRACT',
    'INBOUND_EDGE_RULE',
    'STATUS_DRAFT',
    'STATUS_POSTED',
    'STATUS_REVERSED',
    'STATUS_CANCELLED',
    'SCHEDULE_KIND_DELIVERY',
    'SCHEDULE_KIND_SERVICE',
    'SCHEDULE_KIND_ALLOWED',
    'SCHEDULE_PENDING_STATUSES',
    'SCHEDULE_STATUS_COMPLETED',
    'COMPLETION_SOURCE_RECEIPT',
    'COMPLETION_SOURCE_SHORT_CLOSE',
    'REJECTION_DISPOSITIONS',
    'TOLERANCE_PARAM',
    'INSPECTION_MODE_PARAM',
    'UNDELETABLE_STATUSES',
    '_Q4',
    '_table_name',
    '_header_table',
    '_line_table',
    '_write_header_table',
    '_write_line_table',
    '_schedule_table',
    '_order_table',
    '_order_line_table',
    '_allocation_table',
    '_type_table',
    '_location_table',
    '_party_relation_table',
    '_param_table',
    '_param_value_table',
    '_org_table',
    '_org_function_table',
    'ReceiptError',
    '_now',
    '_blank',
    '_truthy',
    '_dec',
    '_q4',
    'ReceiptService',
]

logger = logging.getLogger(__name__)


class ReceiptService(ReceiptAccessMixin, ReceiptPrepareMixin, ReceiptHeaderMetaMixin, ReceiptReversePrepareMixin, ReceiptCreationMixin, ReceiptPostingMixin, ReceiptInventoryPostingMixin, ReceiptCancelReverseMixin, ReceiptQualityMixin, ReceiptSerialMixin, ReceiptLineMixin, ReceiptInventoryGuardMixin, ReceiptAllocationMixin, ReceiptLookupMixin):
    """收货单创建、过账、取消与整单红冲。"""

    """收货单创建、过账、取消与整单红冲。"""

    def __init__(self, data_source=None, platform_data_source=None):
        self._ds = data_source
        # 平台库（doc_flow_rule）；单库部署时与 self.ds 相同
        self._platform_ds = platform_data_source
        self._line_items: Optional[LineItems] = None


    # ------------------------------------------------------------------ 取消
    def cancel(self, receipt_id: Any) -> Dict[str, Any]:
        """draft → cancelled，行一并取消（R-RC-13 草稿才可删 / 可废）。"""
        header = self._require_header(receipt_id)
        facts = delivery_facts(self.ds, receipt_id) or {}
        if header['status'] == STATUS_CANCELLED or facts.get('cancelled_at'):
            return {'id': header['id'], 'status': STATUS_CANCELLED,
                    'idempotent': True}
        if header['status'] != STATUS_DRAFT:
            raise ReceiptError('仅草稿收货单可取消', field_name='status',
                               rule='RC_STATE_INVALID')
        now = _now()
        with self.ds.transaction():
            if 'cancelled_at' in table_columns(self.ds, _write_header_table()):
                try:
                    advance_milestone(
                        self.ds, receipt_id, {'cancelled_at': now},
                        allowed_from=(STATUS_DRAFT,))
                except DeliveryStateError as error:
                    raise ReceiptError('仅草稿收货单可取消',
                                       field_name='status',
                                       rule='RC_STATE_INVALID') from error
            else:
                self.ds.execute(
                    'UPDATE %s SET status = ?, updated_at = ? WHERE id = ?'
                    % _write_header_table(),
                    [STATUS_CANCELLED, now, header['id']])
            self.ds.execute(
                'UPDATE %s SET status = ?, updated_at = ? WHERE delivery_id = ?'
                % _write_line_table(),
                [STATUS_CANCELLED, now, header['id']])
            line_ids = [row['id'] for row in self.ds.query(
                'SELECT id FROM %s WHERE receipt_id = ?' % _line_table(),
                [header['id']])]
            release_target_edges(self.ds, 'receipt_line', line_ids,
                                 reversed_by='receipt_service.cancel')
        return {'id': header['id'], 'status': STATUS_CANCELLED}

    # ------------------------------------------------------------------ 红冲
    def reverse(self, receipt_id: Any, receipt_date: Optional[str] = None,
                receipt_no: Optional[str] = None,
                remark: Optional[str] = None) -> Dict[str, Any]:
        """整单红冲：由 ReversalOrchestrator 按 receipt.yaml 声明执行（D3）。

        调用前须确保不在事务中（取号 R-RC-8）；红字单过账、写面回退与原单置位
        在同一事务内由编排器持有（外层事务嵌套时透传）。
        """
        header = self._require_header(receipt_id)
        facts = delivery_facts(self.ds, receipt_id) or {}
        if header['status'] != STATUS_POSTED and not facts.get('posted_at'):
            raise ReceiptError('仅已过账收货单可冲销', field_name='status',
                               rule='RC_STATE_INVALID')
        source_type = header.get('source_doc_type')
        if source_type not in (SOURCE_TRANSFER_ORDER, SOURCE_WORK_ORDER):
            original_type = self._require_document_type(
                header.get('document_type_id'))
            if original_type['document_category'] == DOC_CATEGORY_RED:
                raise ReceiptError('红字收货单不可再冲销', field_name='status',
                                   rule='RC_REVERSAL_INVALID')
        if self._reversal_exists(header['id']):
            raise ReceiptError('该收货单已存在红字单，禁止重复冲销',
                               field_name='status', rule='RC_REVERSAL_EXISTS')

        # R-VI-48 / REV-01：已被采购发票 3-way 匹配占用的收货行不可红冲
        blocking_lines = self._blocking_invoice_lines(header['id'])
        if blocking_lines:
            lines_text = ','.join(str(value) for value in blocking_lines)
            invoice_nos = self._blocking_invoice_nos(blocking_lines)
            message = (
                '收货单行 {0} 已被采购发票 {1} 匹配占用，请先红冲对应发票后再红冲收货单'
                .format(lines_text, ','.join(invoice_nos))
                if invoice_nos else
                '收货单行 {0} 已被采购发票匹配占用，请先红冲对应发票后再红冲收货单'
                .format(lines_text))
            raise ReceiptError(message, field_name='receipt_line_id',
                               rule='RC_CONSUMED_BY_VENDOR_INVOICE')

        # R-RC-8：取号必须在开事务前完成（编排器内不再取号）
        if _blank(receipt_no):
            receipt_no = self.allocate_reversal_no(header['id'], receipt_date)

        from meta.core.reversal_orchestrator import ReversalError, execute
        from meta.services.quality_inspection_service import (
            QualityInspectionService)
        from meta.services.quality_decision import QualityError
        try:
            with self.ds.transaction():
                # §5.5：先作废 pending 检验；in_progress / 有结果 → 409 阻断冲销
                if self._quality_tables_ready():
                    QualityInspectionService(self.ds).void_for_source(
                        'receipt', header['id'])
                outcome = execute(
                    self.ds, schema_id='receipt', doc_id=header['id'],
                    reason=remark or ('红冲 %s' % header.get('receipt_no')),
                    params={'receipt_date': receipt_date,
                            'receipt_no': receipt_no,
                            'remark': remark})
        except ReversalError as error:
            raise self._map_reversal_error(error) from error
        except QualityError as error:
            raise ReceiptError(str(error), field_name='status',
                               rule=error.code) from error

        document = outcome.document or {}
        result = {
            'id': header['id'],
            'status': STATUS_REVERSED,
            'reversal_receipt_id': document.get('id'),
            'reversal_receipt_no': document.get('no'),
            'order_ids': list(document.get('order_ids') or []),
        }
        if source_type == SOURCE_TRANSFER_ORDER:
            result['transfer_order_id'] = header.get('source_doc_id')
        elif source_type == SOURCE_WORK_ORDER:
            result['work_order_id'] = header.get('source_doc_id')
        return result

    @staticmethod
    def _map_reversal_error(error) -> 'ReceiptError':
        """编排器错误码 → 收货域错误码（前端仍按 RC_* 分支）。"""
        code = str(getattr(error, 'code', '') or '')
        rule = str(getattr(error, 'rule', '') or '')
        field_name = str(getattr(error, 'field_name', '') or '')
        if code == 'REVERSAL_STATE_INVALID':
            return ReceiptError('仅已过账收货单可冲销', field_name='status',
                                rule='RC_STATE_INVALID')
        if rule:
            return ReceiptError(str(error), field_name=field_name, rule=rule)
        return ReceiptError(str(error), field_name=field_name or 'status',
                            rule='RC_REVERSE_FAILED')

    def create_reversal_document(self, receipt_id: Any,
                                 receipt_date: Optional[str] = None,
                                 receipt_no: Optional[str] = None,
                                 remark: Optional[str] = None,
                                 ) -> Dict[str, Any]:
        """D3 创建器：新建红字收货单（PO / TO / WO 三分支）。

        只负责单据事实：红字头 + 行、负分配 / 计划行回退 / TO 回写、红字过账、
        原单行置 reversed；库存 / 边 / HU / 序列号写面与抬头状态由平台执行。
        """
        header = self._require_header(receipt_id)
        source_type = header.get('source_doc_type')
        if source_type == SOURCE_TRANSFER_ORDER:
            return self._create_transfer_reversal_document(
                header, receipt_date, receipt_no, remark)
        if source_type == SOURCE_WORK_ORDER:
            return self._create_direct_reversal_document(
                header, receipt_date, receipt_no, remark)
        if source_type == SOURCE_UNORDERED:
            return self._create_direct_reversal_document(
                header, receipt_date, receipt_no, remark,
                source_type=SOURCE_UNORDERED)
        return self._create_purchase_reversal_document(
            header, receipt_date, receipt_no, remark)

    def _create_purchase_reversal_document(
            self, header: Dict[str, Any],
            receipt_date: Optional[str] = None,
            receipt_no: Optional[str] = None,
            remark: Optional[str] = None) -> Dict[str, Any]:
        """红字头 + 行 + 负分配 + 计划行回退指令（投影由平台执行）。

        计划行是可选上下文：采购退货带退货 PO 计划行，销售退货收货行没有；
        净量为 0 的行（全部拒收）不产生红字行：拒收是独立事实，
        不属于净收冲销范围。
        """
        return_type = self._red_header_type()
        date = receipt_date or header.get('receipt_date') or _now()
        red_no = receipt_no
        if _blank(red_no):
            raise ReceiptError('缺少红字收货单类型或编号序列',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')

        original_lines = self._load_lines(header['id'], status=STATUS_POSTED)
        source_items = [self._load_schedule_context(line)
                        for line in original_lines]
        source_items = [item for item in source_items if item['net'] > 0]
        if not source_items:
            raise ReceiptError('原单没有可冲销的净收行', field_name='lines',
                               rule='RC_REVERSAL_INVALID')

        now = _now()
        tol = self._tolerance_ratio(header)
        original_category = self._require_document_type(
            header.get('document_type_id'))['document_category']
        is_return_origin = original_category == DOC_CATEGORY_RETURN
        red_row = {
            'receipt_no': red_no,
            'document_type_id': return_type['id'],
            'receipt_date': date,
            'actual_arrival_date': header.get('actual_arrival_date'),
            'source_doc_type': header.get('source_doc_type'),
            'source_doc_id': header.get('source_doc_id'),
            'source_doc_no': header.get('source_doc_no'),
            'supplier_party_id': header.get('supplier_party_id'),
            'supplier_delivery_no': header.get('supplier_delivery_no'),
            'org_id': header.get('org_id'),
            'purchase_org_id': header.get('purchase_org_id'),
            'inventory_org_id': header.get('inventory_org_id'),
            'deliver_to_location_id': header.get('deliver_to_location_id'),
            'project_id': header.get('project_id'),
            'received_by': header.get('received_by'),
            'status': STATUS_DRAFT,
            'reversal_of_receipt_id': header['id'],
            'remark': remark or ('红冲 %s' % header.get('receipt_no')),
            'created_at': now,
            'updated_at': now,
        }
        red_id = self._insert_header(red_row)

        order_ids = set()
        schedules = []
        returned_schedules = set()
        for item in source_items:
            line = item['line']
            schedule = item['schedule']
            net = item['net']
            red_line = {
                'line_no': line['line_no'],
                'schedule_id': line['schedule_id'],
                'source_line_id': line.get('source_line_id'),
                'order_id': line.get('order_id'),
                'order_line_id': line.get('order_line_id'),
                'item_id': line['item_id'],
                'uom_id': line['uom_id'],
                'qty_received': _q4(net),
                'qty_rejected': 0,
                'rejection_reason_code': None,
                'rejection_disposition': None,
                'lot_no': line.get('lot_no'),
                'serial_no': line.get('serial_no'),
                'putaway_location_id': line.get('putaway_location_id'),
                'status': STATUS_DRAFT,
                'reversal_of_line_id': line['id'],
            }
            red_line_id = self._insert_line(red_id, red_line, now)
            red_line['id'] = red_line_id

            # 退货单未写需求分配，其红字单同样不写负分配；
            # 无计划行的逆向收货（销售退货）既无负分配也无计划行回退。
            if not is_return_origin and schedule is not None:
                self._write_reversal_allocations(
                    red_line, red_id, schedule, tol, now)
            # 采购计划行才驱动 PO 履约投影；销售退货收货行无计划行，不参与。
            if schedule is not None and not _blank(schedule.get('order_id')):
                order_ids.add(schedule['order_id'])
            if is_return_origin:
                # 退货出库红冲：returned_qty 由投影按已过账行重算（幂等）
                if schedule is not None:
                    returned_schedules.add(schedule['id'])
            elif schedule is not None:
                schedules.append({'schedule_id': schedule['id'],
                                  'net': float(_q4(net))})

        self._post_red_receipt(red_row, red_id, now)
        self._mark_original_lines_reversed(header['id'], now)
        logger.info('[receipt] red document original=%s red=%s lines=%s',
                    header['id'], red_id, len(source_items))
        return {'id': red_id, 'no': red_no, 'replay': False,
                'line_ids': [item['line']['id'] for item in source_items],
                'schedules': schedules,
                'returned_schedules': [{'schedule_id': schedule_id}
                                       for schedule_id in sorted(returned_schedules)],
                'order_ids': sorted(order_ids),
                'transaction_date': date}

    def _post_red_receipt(self, red_row: Dict[str, Any], red_id: Any,
                          now: str) -> None:
        """红字单自动过账（行 + 头）。"""
        self._mark_lines_posted(red_id, now)
        self._mark_header_posted(red_id, red_row.get('actual_arrival_date'), now)

    def _mark_original_lines_reversed(self, receipt_id: Any, now: str) -> None:
        """原单全部已过账行置 reversed（抬头状态由编排器推进）。"""
        self.ds.execute(
            'UPDATE %s SET status = ?, updated_at = ? WHERE delivery_id = ? '
            'AND status = ?' % _write_line_table(),
            [STATUS_REVERSED, now, receipt_id, STATUS_POSTED])

    def apply_schedule_reversal(self, schedule_id: Any, net: Any,
                                now: Optional[str] = None) -> bool:
        """投影入口：按红字单净收量回退计划行已收量（R-RC-10）。"""
        schedule = self._load_schedule(schedule_id)
        if not schedule:
            return False
        self._apply_schedule_reversal(schedule, _q4(_dec(net or 0)),
                                      now or _now())
        return True

    def _create_transfer_reversal_document(
            self, header: Dict[str, Any],
            receipt_date: Optional[str] = None,
            receipt_no: Optional[str] = None,
            remark: Optional[str] = None) -> Dict[str, Any]:
        """TO 来源：红字头 + 行 + 反向扣减 TO 行 `qty_received`。"""
        return_type = self._red_header_type()
        date = receipt_date or header.get('receipt_date') or _now()
        red_no = receipt_no
        if _blank(red_no):
            raise ReceiptError('缺少红字收货单类型或编号序列',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')

        original_lines = self._load_lines(header['id'], status=STATUS_POSTED)
        source_items = []
        for line in original_lines:
            if _blank(line.get('source_line_id')):
                continue
            net = _q4(_dec(line.get('qty_received') or 0)
                      - _dec(line.get('qty_rejected') or 0))
            if net > 0:
                source_items.append((line, net))
        if not source_items:
            raise ReceiptError('原单没有可冲销的净收行', field_name='lines',
                               rule='RC_REVERSAL_INVALID')

        now = _now()
        red_row = {
            'receipt_no': red_no,
            'document_type_id': return_type['id'],
            'receipt_date': date,
            'actual_arrival_date': header.get('actual_arrival_date'),
            'source_doc_type': SOURCE_TRANSFER_ORDER,
            'source_doc_id': header.get('source_doc_id'),
            'source_doc_no': header.get('source_doc_no'),
            'supplier_party_id': None,
            'supplier_delivery_no': header.get('supplier_delivery_no'),
            'org_id': header.get('org_id'),
            'purchase_org_id': None,
            'inventory_org_id': header.get('inventory_org_id'),
            'deliver_to_location_id': header.get('deliver_to_location_id'),
            'project_id': header.get('project_id'),
            'received_by': header.get('received_by'),
            'status': STATUS_DRAFT,
            'reversal_of_receipt_id': header['id'],
            'remark': remark or ('红冲 %s' % header.get('receipt_no')),
            'created_at': now,
            'updated_at': now,
        }
        red_id = self._insert_header(red_row)

        for seq, (line, net) in enumerate(source_items, start=1):
            red_line = {
                'line_no': line.get('line_no') or str(seq),
                'schedule_id': None,
                'source_line_id': line.get('source_line_id'),
                'order_id': None,
                'order_line_id': None,
                'item_id': line['item_id'],
                'uom_id': line['uom_id'],
                'qty_received': _q4(net),
                'qty_rejected': 0,
                'lot_no': line.get('lot_no'),
                'serial_no': line.get('serial_no'),
                'putaway_location_id': line.get('putaway_location_id'),
                'status': STATUS_DRAFT,
                'reversal_of_line_id': line['id'],
            }
            self._insert_line(red_id, red_line, now)

        updates = [{'line_id': line.get('source_line_id'),
                    'qty_received': float(net)}
                   for line, net in source_items]
        from meta.services.transfer_order_service import (
            TransferOrderError, TransferOrderService)
        try:
            TransferOrderService(self.ds).reverse_receipt(
                header.get('source_doc_id'), updates)
        except TransferOrderError as e:
            raise ReceiptError(e.message, field_name=e.field_name,
                               rule=e.rule or 'RC_TRANSFER_REVERSE_FAILED')

        self._post_red_receipt(red_row, red_id, now)
        self._mark_original_lines_reversed(header['id'], now)

        logger.info('[receipt] red document original=%s red=%s lines=%s',
                    header['id'], red_id, len(source_items))
        return {'id': red_id, 'no': red_no, 'replay': False,
                'line_ids': [line['id'] for line, _ in source_items],
                'schedules': [], 'returned_schedules': [], 'order_ids': [],
                'transaction_date': date}

    def _create_direct_reversal_document(
            self, header: Dict[str, Any],
            receipt_date: Optional[str] = None,
            receipt_no: Optional[str] = None,
            remark: Optional[str] = None,
            source_type: str = SOURCE_WORK_ORDER) -> Dict[str, Any]:
        """工单 / 无单来源：红字头 + 行（库存回退由平台写面按原单事件执行）。

        谱系与 document_serial_links 不解除（与 P6a D13 一致）。
        """
        return_type = self._red_header_type()
        date = receipt_date or header.get('receipt_date') or _now()
        red_no = receipt_no
        if _blank(red_no):
            raise ReceiptError('缺少红字收货单类型或编号序列',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')

        original_lines = self._load_lines(header['id'], status=STATUS_POSTED)
        source_items = []
        for line in original_lines:
            net = _q4(_dec(line.get('qty_received') or 0)
                      - _dec(line.get('qty_rejected') or 0))
            if net > 0:
                source_items.append((line, net))
        if not source_items:
            raise ReceiptError('原单没有可冲销的净收行', field_name='lines',
                               rule='RC_REVERSAL_INVALID')

        now = _now()
        red_row = {
            'receipt_no': red_no,
            'document_type_id': return_type['id'],
            'receipt_date': date,
            'actual_arrival_date': header.get('actual_arrival_date'),
            'source_doc_type': source_type,
            'source_doc_id': header.get('source_doc_id'),
            'source_doc_no': header.get('source_doc_no'),
            'received_from_party_id': header.get('received_from_party_id'),
            'reason_code': header.get('reason_code'),
            'supplier_party_id': None,
            'supplier_delivery_no': header.get('supplier_delivery_no'),
            'org_id': header.get('org_id'),
            'purchase_org_id': None,
            'inventory_org_id': header.get('inventory_org_id'),
            'deliver_to_location_id': header.get('deliver_to_location_id'),
            'project_id': header.get('project_id'),
            'received_by': header.get('received_by'),
            'status': STATUS_DRAFT,
            'reversal_of_receipt_id': header['id'],
            'remark': remark or ('红冲 %s' % header.get('receipt_no')),
            'created_at': now,
            'updated_at': now,
        }
        red_id = self._insert_header(red_row)

        for seq, (line, net) in enumerate(source_items, start=1):
            red_line = {
                'line_no': line.get('line_no') or str(seq),
                'schedule_id': None,
                'source_line_id': None,
                'order_id': None,
                'order_line_id': None,
                'item_id': line['item_id'],
                'uom_id': line['uom_id'],
                'qty_received': _q4(net),
                'qty_rejected': 0,
                'lot_no': line.get('lot_no'),
                'serial_no': line.get('serial_no'),
                'putaway_location_id': line.get('putaway_location_id'),
                'status': STATUS_DRAFT,
                'reversal_of_line_id': line['id'],
            }
            self._insert_line(red_id, red_line, now)

        self._post_red_receipt(red_row, red_id, now)
        self._mark_original_lines_reversed(header['id'], now)

        logger.info('[receipt] red document %s original=%s red=%s lines=%s',
                    source_type, header['id'], red_id, len(source_items))
        return {'id': red_id, 'no': red_no, 'replay': False,
                'line_ids': [line['id'] for line, _ in source_items],
                'schedules': [], 'returned_schedules': [], 'order_ids': [],
                'transaction_date': date}

    # ------------------------------------------------------------ 质量建检
    def _resolve_serial_id(self, org_id: Any, item_id: Any,
                           serial_no: Any) -> Optional[int]:
        """收货行 serial_no → 序列 id（无匹配返回 None，不阻断过账）。"""
        if _blank(serial_no) or _blank(item_id):
            return None
        rows = self._scoped_query(
            'serial_numbers',
            'SELECT id FROM serial_numbers WHERE item_id = ? AND serial_no = ?',
            [item_id, serial_no])
        return rows[0]['id'] if rows else None

    def _quality_tables_ready(self) -> bool:
        """质量表未部署（老库 / 精简测试库）时静默跳过建检。"""
        try:
            rows = self.ds.query(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                "('items', 'inspections', 'inspection_lines')", [])
        except Exception as exc:  # noqa: BLE001
            logger.debug('[receipt] 质量表探测失败: %s', exc)
            return False
        return len(rows) >= 3

    def _resolve_inspection_required(self, item_id: Any,
                                     header: Dict[str, Any]) -> bool:
        """三值解析（§17.11.5）：force_on / force_off / inherit→items 列。"""
        try:
            rows = self._scoped_query(
                'items',
                'SELECT inspection_required, item_group_id FROM items WHERE id = ?',
                [item_id])
        except Exception as exc:  # noqa: BLE001 - v344a 前无该列
            logger.debug('[receipt] 读取物料检验开关失败: %s', exc)
            return False
        if not rows:
            return False
        item = rows[0]
        mode = 'inherit'
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            mode = ControlParameterResolver(self.ds).resolve(
                INSPECTION_MODE_PARAM,
                {'org_id': header.get('inventory_org_id') or header.get('org_id'),
                 'document_type_id': header.get('document_type_id'),
                 'item_group_id': item.get('item_group_id')})
        except Exception as exc:  # noqa: BLE001 - 参数表缺失时按物料默认值
            logger.debug('[receipt] 读取检验模式失败，回落 inherit: %s', exc)
        mode = str(mode or 'inherit').strip().lower()
        if mode == 'force_on':
            return True
        if mode == 'force_off':
            return False
        return bool(item.get('inspection_required'))

    def _create_quality_inspections(self, header: Dict[str, Any],
                                    checked: List[Dict[str, Any]]) -> None:
        """收货过账内建检（同事务；服务行 / 零净收 / 无落点均跳过）。"""
        from meta.services.quality_inspection_service import (
            QualityInspectionService)
        from meta.services.quality_decision import QualityError

        if not self._quality_tables_ready():
            return
        org_id = header.get('inventory_org_id') or header.get('org_id')
        service_item_ids = self._service_item_ids(
            [(item.get('line') or {}).get('item_id') for item in checked])
        rows = []
        for item in checked:
            line = item.get('line') or {}
            net = float(item.get('net') or 0)
            if net <= 0:
                continue
            if str(line.get('item_id')) in service_item_ids:
                continue
            if (item.get('schedule') or {}).get('schedule_kind') == \
                    SCHEDULE_KIND_SERVICE:
                continue
            if not self._resolve_inspection_required(line.get('item_id'), header):
                continue
            batch_id = self._resolve_batch_id(
                org_id, line.get('item_id'), line.get('lot_no'))
            serial_id = self._resolve_serial_id(
                org_id, line.get('item_id'), line.get('serial_no'))
            if batch_id is None and serial_id is None and line.get('id') is None:
                # T0-25：无库存落点（批次 / 序列 / 来源行）不建单
                continue
            rows.append({
                'line_id': line.get('id'), 'org_id': org_id,
                'item_id': line.get('item_id'), 'batch_id': batch_id,
                'serial_id': serial_id, 'uom_id': line.get('uom_id'),
                'net_qty': net, 'supplier_id': header.get('supplier_id'),
                'supplier_site_id': header.get('supplier_site_id'),
                'inspection_required': True,
                'receipt_no': header.get('receipt_no'),
            })
        if not rows:
            return
        try:
            QualityInspectionService(self.ds).create_from_receipt(
                header['id'], user_id=header.get('created_by'), lines=rows)
        except QualityError as error:
            # no_plan_policy=block / 重复未完结 → 抛业务错误，整单回滚
            raise ReceiptError(str(error), field_name='quality',
                               rule=error.code) from error


    def _resolve_batch_id(self, org_id: Any, item_id: Any,
                          lot_no: Any) -> Optional[int]:
        """收货行 lot_no → 批次 id（无匹配则返回 None，不阻断过账）。"""
        if not lot_no or _blank(org_id) or _blank(item_id):
            return None
        rows = self._scoped_query(
            'batches',
            'SELECT id FROM batches WHERE item_id = ? AND org_id = ? '
            'AND batch_no = ?', [item_id, org_id, lot_no])
        return rows[0]['id'] if rows else None

    # ------------------------------------------------------------------ 序列号（P6a）
    def _item_serial_flags(self, item_id: Any) -> Dict[str, Any]:
        if _blank(item_id):
            return {}
        rows = self._scoped_query(
            'items',
            'SELECT serial_tracked, require_on_receipt FROM items WHERE id = ?',
            [item_id])
        return rows[0] if rows else {}

    def _has_serial_tracked(self, checked: Any) -> bool:
        from meta.services.serial_number_service import serial_schema_ready
        if not serial_schema_ready(self.ds):
            return False
        for item in checked or []:
            line = item.get('line') or {}
            if str(line.get('serial_no') or '').strip():
                return True
            if self._item_serial_flags(line.get('item_id')).get('serial_tracked'):
                return True
        return False

    def _validate_serial_tracking(self, header: Dict[str, Any],
                                  checked: Any) -> None:
        """§6.1 收货前置：require_on_receipt 时 link 数必须等于净收数量。"""
        if not self._has_serial_tracked(checked):
            return
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).precheck_receipt(header['id'])
        except SerialNumberError as error:
            raise ReceiptError(str(error), field_name=error.field_name or 'serial_no',
                               rule=error.rule or 'SERIAL_RECEIPT_COUNT_MISMATCH')

    def _register_receipt_serials(self, header: Dict[str, Any],
                                  checked: Any) -> None:
        if not self._has_serial_tracked(checked):
            return
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).register_receipt(header['id'])
        except SerialNumberError as error:
            raise ReceiptError(str(error), field_name=error.field_name or 'serial_no',
                               rule=error.rule or 'SERIAL_RECEIPT_REGISTER_FAILED')

    def _serial_ready(self) -> bool:
        from meta.services.serial_number_service import serial_schema_ready
        return serial_schema_ready(self.ds)

    def _hu_ready(self) -> bool:
        from meta.services.handling_unit_service import hu_schema_ready
        return hu_schema_ready(self.ds)

    def _register_receipt_hus(self, header: Dict[str, Any]) -> None:
        """P6a-2 §11.5：过账后按行 hu_no 建箱 / 装箱；表缺失时 no-op。"""
        if not self._hu_ready():
            return
        from meta.services.handling_unit_service import (
            HandlingUnitError, HandlingUnitService,
        )
        try:
            HandlingUnitService(self.ds).pack_receipt(header['id'])
        except HandlingUnitError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'hu_no',
                rule=error.rule or 'HU_PACK_FAILED')

    def _precheck_transfer_receipt_serials(self, transfer_order_id: Any,
                                           receipt_id: Any) -> None:
        """TO 来源收货前置：在途号数量必须等于净收数量。"""
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).precheck_transfer_receipt(
                transfer_order_id, receipt_id)
        except SerialNumberError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'serial_no',
                rule=error.rule or 'SERIAL_TRANSFER_COUNT_MISMATCH')

    def _register_transfer_receipt_serials(self, transfer_order_id: Any,
                                           receipt_id: Any) -> None:
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).register_transfer_receipt(
                transfer_order_id, receipt_id)
        except SerialNumberError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'serial_no',
                rule=error.rule or 'SERIAL_TRANSFER_REGISTER_FAILED')

    def _precheck_work_order_serials(self, work_order_id: Any,
                                     receipt_id: Any) -> None:
        """完工前置：成品录号完整性 + 组件号合法性（D7）。"""
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).precheck_completion(
                work_order_id, receipt_id)
        except SerialNumberError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'serial_no',
                rule=error.rule or 'SERIAL_COMPLETION_INVALID')

    def _register_completion_serials(self, work_order_id: Any,
                                     receipt_id: Any,
                                     event_key: Any = None) -> None:
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).register_completion(
                work_order_id, receipt_id, event_key)
        except SerialNumberError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'serial_no',
                rule=error.rule or 'SERIAL_COMPLETION_REGISTER_FAILED')

    # ------------------------------------------------------------------ 行校验
    def validate_new_line(self, payload: Dict[str, Any],
                          receipt_id: Any = None) -> Dict[str, Any]:
        """校验新建收货行并返回归一化冗余列（供守卫回填）。"""
        header = self._require_header(receipt_id or payload.get('receipt_id'))
        if header['status'] in UNDELETABLE_STATUSES:
            raise ReceiptError('已过账 / 已冲销的收货单禁止新增行',
                               field_name='status',
                               rule='RC_POSTED_IMMUTABLE')
        doc_type = self._require_document_type(header.get('document_type_id'))
        contract = self._resolve_delivery_contract(header)
        if contract and contract.get('line_bo') == 'delivery_line':
            return self._normalized_reverse_delivery_payload(
                self._validate_reverse_delivery_line(
                    payload, header, doc_type, contract))
        if contract:
            return self._normalized_reverse_payload(
                self._validate_reverse_line(payload, header, doc_type, contract))
        if header.get('source_doc_type') == SOURCE_UNORDERED:
            return self._normalized_unordered_payload(
                self._validate_unordered_line(payload, doc_type))
        if header.get('source_doc_type') == SOURCE_WORK_ORDER:
            order = self._load_work_order(header.get('source_doc_id'))
            if order is None:
                raise ReceiptError('来源生产工单不存在',
                                   field_name='source_doc_id',
                                   rule='RC_WORK_ORDER_INVALID')
            return self._normalized_work_order_payload(
                self._validate_work_order_line(payload, order, doc_type))
        if header.get('source_doc_type') == SOURCE_TRANSFER_ORDER:
            order = self._load_transfer_order(header.get('source_doc_id'))
            if order is None:
                raise ReceiptError('来源调拨单不存在',
                                   field_name='source_doc_id',
                                   rule='RC_TRANSFER_NOT_FOUND')
            return self._normalized_transfer_payload(
                self._validate_transfer_line(payload, order, doc_type))
        order = self._load_order(header.get('source_doc_id'))
        if order is None:
            raise ReceiptError('来源采购订单不存在', field_name='source_doc_id',
                               rule='RC_ORDER_NOT_FOUND')
        return self._normalized_payload(self._validate_line(payload, order, doc_type))

    def update_line(self, line_id: Any, patch: Dict[str, Any]) -> Dict[str, Any]:
        """校验行编辑并返回归一化冗余列（供守卫回填到写入口径）。

        仅草稿抬头可编辑；已过账行禁止改数量 / 计划行（R-RC-6）。
        """
        line = self._require_line(line_id)
        header = self._require_header(line['receipt_id'])
        patch = dict(patch or {})
        if line['status'] != STATUS_DRAFT \
                or header['status'] != STATUS_DRAFT:
            raise ReceiptError('已过账 / 已冲销的行禁止修改',
                               field_name='qty_received',
                               rule='RC_POSTED_IMMUTABLE')
        merged = dict(line)
        merged.update({k: v for k, v in patch.items()
                       if k in ('schedule_id', 'source_line_id', 'qty_received',
                                'qty_rejected', 'rejection_reason_code',
                                'rejection_disposition', 'lot_no', 'serial_no',
                                'putaway_location_id')})
        doc_type = self._require_document_type(header.get('document_type_id'))
        contract = self._resolve_delivery_contract(header)
        if contract and contract.get('line_bo') == 'delivery_line':
            return self._normalized_reverse_delivery_payload(
                self._validate_reverse_delivery_line(
                    merged, header, doc_type, contract))
        if contract:
            normalized = self._validate_reverse_line(
                merged, header, doc_type, contract)
            return self._normalized_reverse_payload(normalized)
        if header.get('source_doc_type') == SOURCE_UNORDERED:
            normalized = self._validate_unordered_line(merged, doc_type)
            return self._normalized_unordered_payload(normalized)
        if header.get('source_doc_type') == SOURCE_TRANSFER_ORDER:
            order = self._load_transfer_order(header.get('source_doc_id'))
            if order is None:
                raise ReceiptError('来源调拨单不存在',
                                   field_name='source_doc_id',
                                   rule='RC_TRANSFER_NOT_FOUND')
            normalized = self._validate_transfer_line(merged, order, doc_type)
            return self._normalized_transfer_payload(normalized)
        order = self._load_order(header.get('source_doc_id'))
        normalized = self._validate_line(merged, order, doc_type)
        return self._normalized_payload(normalized, for_update=True)

    def assert_deletable(self, receipt_id: Any) -> None:
        header = self._require_header(receipt_id)
        if header['status'] in UNDELETABLE_STATUSES:
            raise ReceiptError('已过账 / 已冲销的收货单禁止删除',
                               field_name='status', rule='RC_POSTED_IMMUTABLE')

    def assert_line_deletable(self, line_id: Any) -> None:
        """R-RC-6：已过账 / 已冲销的行禁止删除。"""
        line = self._require_line(line_id)
        header = self._require_header(line['receipt_id'])
        if header['status'] in UNDELETABLE_STATUSES \
                or line['status'] != STATUS_DRAFT:
            raise ReceiptError('已过账 / 已冲销的行禁止删除',
                               field_name='status', rule='RC_POSTED_IMMUTABLE')


    # ------------------------------------------------------------------ 需求分配
    def _write_allocations(self, line: Dict[str, Any], receipt_id: Any,
                           schedule: Dict[str, Any], net: Decimal,
                           tol: Decimal, now: str) -> None:
        """标准单：按 PO 分配剩余量占比拆分（§6.1）。"""
        planned = self._po_allocations(schedule['id'])
        if not planned:
            # 计划行未挂需求分配（如人工建单）⇒ 无需求可追溯，跳过而不拦截
            return
        received = self._received_net_by_demand(schedule['id'])
        remaining = []
        total = Decimal('0')
        for row in planned:
            left = _dec(row.get('qty') or 0) - received.get(row['demand_line_id'], Decimal('0'))
            if left <= 0:
                continue
            remaining.append((row, left))
            total += left
        if total <= 0:
            raise ReceiptError('计划行的需求分配剩余量为 0，无法继续分配',
                               field_name='schedule_id', rule='RC_ALLOC_EXHAUSTED')
        cap = total + _dec(schedule.get('promised_qty') or 0) * tol
        if net > cap:
            raise ReceiptError('收货分配超过 PO 分配剩余量（可分配 %s）' % total,
                               field_name='qty_received', rule='RC_ALLOC_OVER')

        allocated = Decimal('0')
        for idx, (row, left) in enumerate(remaining):
            if idx == len(remaining) - 1:
                part = _q4(net - allocated)
            else:
                part = _q4(net * left / total)
                allocated += part
            self._insert_allocation(row, receipt_id, line, schedule, part, now)

    def _write_reversal_allocations(self, line: Dict[str, Any], red_receipt_id: Any,
                                    schedule: Dict[str, Any], tol: Decimal,
                                    now: str) -> None:
        """红字单：按原行分配逐行取负（§7）。"""
        if not line.get('reversal_of_line_id'):
            return
        source_rows = self.ds.query(
            "SELECT * FROM %s WHERE target_bo = 'receipt' "
            'AND target_line_id = ? ORDER BY id' % _allocation_table(),
            [line['reversal_of_line_id']])
        for row in source_rows:
            self._insert_allocation(row, red_receipt_id, line, schedule,
                                    -_q4(_dec(row.get('qty') or 0)), now)

    def _po_allocations(self, schedule_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            "SELECT * FROM %s WHERE target_bo = 'purchase_order' "
            "AND target_schedule_id = ? AND status = 'active' ORDER BY id"
            % _allocation_table(), [schedule_id])

    def _received_net_by_demand(self, schedule_id: Any) -> Dict[Any, Decimal]:
        rows = self.ds.query(
            "SELECT demand_line_id, COALESCE(SUM(qty), 0) AS total FROM %s "
            "WHERE target_bo = 'receipt' AND target_schedule_id = ? "
            'GROUP BY demand_line_id' % _allocation_table(), [schedule_id])
        return {row['demand_line_id']: _dec(row.get('total') or 0) for row in rows}

    def _insert_allocation(self, source: Dict[str, Any], receipt_id: Any,
                           line: Dict[str, Any], schedule: Dict[str, Any],
                           qty: Decimal, now: str) -> None:
        """整行复制 PO 分配的需求 / 成本字段，只换 target_* 与 qty。"""
        self.ds.execute(
            'INSERT INTO %s (demand_bo, demand_id, demand_line_id, demand_line_no, '
            'demand_need_date, project_id, project_task_id, target_bo, target_id, '
            'target_line_id, target_schedule_id, qty, uom_id, allocated_amount, '
            'cost_center_id, expense_account_code, asset_category_code, '
            'charge_basis, status, created_at, updated_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'receipt', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "'active', ?, ?)" % _allocation_table(),
            [source.get('demand_bo'), source.get('demand_id'),
             source.get('demand_line_id'), source.get('demand_line_no'),
             source.get('demand_need_date'), source.get('project_id'),
             source.get('project_task_id'), receipt_id, line.get('id'),
             schedule['id'], float(qty), source.get('uom_id'),
             source.get('allocated_amount'), source.get('cost_center_id'),
             source.get('expense_account_code'),
             source.get('asset_category_code'),
             source.get('charge_basis') or 'inventory', now, now])


    def _validate_line(self, line: Dict[str, Any], order: Dict[str, Any],
                       doc_type: Dict[str, Any],
                       for_post: bool = False) -> Dict[str, Any]:
        """R-RC-1 ~ R-RC-4 / R-RC-15 / R-RC-17 + 冗余列一致性。"""
        line = dict(line or {})
        source_type = 'purchase_order'
        schedule_id = line.get('schedule_id')
        if _blank(schedule_id):
            raise ReceiptError(
                'PO 来源的收货行必须挂到货计划行',
                field_name='schedule_id', rule='RC_SCHEDULE_INVALID')
        schedule = self._load_schedule(schedule_id)
        if schedule is None:
            raise ReceiptError('计划行不存在', field_name='schedule_id',
                               rule='RC_SCHEDULE_INVALID')
        if schedule.get('schedule_kind') not in SCHEDULE_KIND_ALLOWED:
            raise ReceiptError('收货行只能挂到货 / 服务计划行',
                               field_name='schedule_id', rule='RC_SCHEDULE_INVALID')
        if for_post and schedule.get('status') not in SCHEDULE_PENDING_STATUSES:
            raise ReceiptError('计划行状态不可收货（需 planned / confirmed）',
                               field_name='schedule_id', rule='RC_SCHEDULE_INVALID')
        if schedule.get('completion_source') == COMPLETION_SOURCE_SHORT_CLOSE:
            raise ReceiptError('计划行已短收结案，禁止再收货',
                               field_name='schedule_id', rule='RC_SCHEDULE_CLOSED')
        if schedule.get('order_id') != order['id']:
            raise ReceiptError('计划行不属于该收货单的来源订单',
                               field_name='schedule_id', rule='RC_SCHEDULE_INVALID')

        order_line = self._load_order_line(schedule.get('line_id'))
        if order_line is None:
            raise ReceiptError('计划行对应的订单行不存在',
                               field_name='schedule_id', rule='RC_SCHEDULE_INVALID')
        for field, expected in (('order_line_id', order_line['id']),
                                ('order_id', order['id']),
                                ('item_id', order_line.get('item_id')),
                                ('uom_id', order_line.get('uom_id'))):
            if _blank(line.get(field)) or _blank(expected):
                continue
            if int(line[field]) != int(expected):
                raise ReceiptError(
                    '收货行 %s 与计划行反查结果不一致' % field,
                    field_name=field, rule='RC_LINE_MISMATCH')

        received = _dec(line.get('qty_received'), 'qty_received')
        if received <= 0:
            raise ReceiptError('收货数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        rejected = _dec(line.get('qty_rejected') or 0, 'qty_rejected')
        if rejected < 0 or rejected > received:
            raise ReceiptError('拒收数量须在 0 ~ 收货数量之间',
                               field_name='qty_rejected', rule='RC_QTY_INVALID')
        if rejected > 0:
            if _blank(line.get('rejection_reason_code')):
                raise ReceiptError('存在拒收时必须填拒收原因',
                                   field_name='rejection_reason_code',
                                   rule='RC_REJECTION_INCOMPLETE')
            if _blank(line.get('rejection_disposition')):
                raise ReceiptError('存在拒收时必须填拒收处置',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
            if line['rejection_disposition'] not in REJECTION_DISPOSITIONS:
                raise ReceiptError('拒收处置取值非法',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
        self._assert_location_active(line.get('putaway_location_id'))

        return {
            'line': line,
            'schedule': schedule,
            'order_line': order_line,
            'net': _q4(received - rejected),
            'rejected': _q4(rejected),
        }

    def _validate_transfer_line(self, line: Dict[str, Any],
                                transfer_order: Dict[str, Any],
                                doc_type: Dict[str, Any],
                                for_post: bool = False) -> Dict[str, Any]:
        """TO 来源行校验（spec §7.2）：`source_line_id` 反查 + 通用数量校验。

        不要求 `schedule_id` / `order_id`；不校验供应商、超收容差等 PO 专属口径。
        """
        line = dict(line or {})
        source_line_id = line.get('source_line_id')
        if _blank(source_line_id):
            raise ReceiptError(
                '调拨单来源的收货行必须挂调拨行（source_line_id）',
                field_name='source_line_id', rule='RC_TRANSFER_LINE_INVALID')
        source_line = self._load_transfer_line(source_line_id)
        if source_line is None:
            raise ReceiptError('调拨行不存在', field_name='source_line_id',
                               rule='RC_TRANSFER_LINE_INVALID')
        if str(source_line.get('transfer_order_id')) != str(transfer_order['id']):
            raise ReceiptError('调拨行不属于该收货单的来源调拨单',
                               field_name='source_line_id',
                               rule='RC_TRANSFER_LINE_INVALID')
        if str(source_line.get('status') or '').strip().lower() != 'open':
            raise ReceiptError('调拨行已关闭 / 已取消，禁止收货',
                               field_name='source_line_id',
                               rule='RC_TRANSFER_LINE_CLOSED')

        for field, expected in (('item_id', source_line.get('item_id')),
                                ('uom_id', source_line.get('uom_id'))):
            if _blank(line.get(field)) or _blank(expected):
                continue
            if str(line[field]) != str(expected):
                raise ReceiptError(
                    '收货行 %s 与调拨行反查结果不一致' % field,
                    field_name=field, rule='RC_LINE_MISMATCH')

        received = _dec(line.get('qty_received'), 'qty_received')
        if received <= 0:
            raise ReceiptError('收货数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        rejected = _dec(line.get('qty_rejected') or 0, 'qty_rejected')
        if rejected < 0 or rejected > received:
            raise ReceiptError('拒收数量须在 0 ~ 收货数量之间',
                               field_name='qty_rejected', rule='RC_QTY_INVALID')
        if rejected > 0:
            if _blank(line.get('rejection_reason_code')):
                raise ReceiptError('存在拒收时必须填拒收原因',
                                   field_name='rejection_reason_code',
                                   rule='RC_REJECTION_INCOMPLETE')
            if _blank(line.get('rejection_disposition')):
                raise ReceiptError('存在拒收时必须填拒收处置',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
            if line['rejection_disposition'] not in REJECTION_DISPOSITIONS:
                raise ReceiptError('拒收处置取值非法',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
        self._assert_location_active(line.get('putaway_location_id'))

        return {
            'line': line,
            'transfer_line': source_line,
            'order_line': source_line,
            'schedule': None,
            'net': _q4(received - rejected),
            'rejected': _q4(rejected),
        }

    def _validate_work_order_line(self, line: Dict[str, Any],
                                  work_order: Dict[str, Any],
                                  doc_type: Dict[str, Any],
                                  for_post: bool = False) -> Dict[str, Any]:
        """生产工单来源行校验（P6c）：成品物料与数量由调用方显式给出。"""
        line = dict(line or {})
        if _blank(line.get('item_id')):
            raise ReceiptError('完工收货行必须指定成品物料',
                               field_name='item_id',
                               rule='RC_WORK_ORDER_LINE_INVALID')
        received = _dec(line.get('qty_received'), 'qty_received')
        if received <= 0:
            raise ReceiptError('收货数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        rejected = _dec(line.get('qty_rejected') or 0, 'qty_rejected')
        if rejected < 0 or rejected > received:
            raise ReceiptError('拒收数量须在 0 ~ 收货数量之间',
                               field_name='qty_rejected', rule='RC_QTY_INVALID')
        if rejected > 0:
            if _blank(line.get('rejection_reason_code')):
                raise ReceiptError('存在拒收时必须填拒收原因',
                                   field_name='rejection_reason_code',
                                   rule='RC_REJECTION_INCOMPLETE')
            if _blank(line.get('rejection_disposition')):
                raise ReceiptError('存在拒收时必须填拒收处置',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
            if line['rejection_disposition'] not in REJECTION_DISPOSITIONS:
                raise ReceiptError('拒收处置取值非法',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
        self._assert_location_active(line.get('putaway_location_id'))
        return {
            'line': line,
            'work_order': work_order,
            'order_line': None,
            'schedule': None,
            'net': _q4(received - rejected),
            'rejected': _q4(rejected),
        }

    def _validate_unordered_line(self, line: Dict[str, Any],
                                 doc_type: Dict[str, Any] = None,
                                 for_post: bool = False) -> Dict[str, Any]:
        """无单收货行校验：不引用上游行 / 计划行，物料与单位由行内显式给出。

        Oracle 双开关中，组织参数在抬头校验，物料标志在本方法校验。
        """
        line = dict(line or {})
        if _blank(line.get('item_id')):
            raise ReceiptError('无单收货行必须指定物料', field_name='item_id',
                               rule='RC_UNORDERED_LINE_INVALID')
        if _blank(line.get('uom_id')):
            raise ReceiptError('无单收货行必须指定单位', field_name='uom_id',
                               rule='RC_UNORDERED_LINE_INVALID')
        received = _dec(line.get('qty_received'), 'qty_received')
        if received <= 0:
            raise ReceiptError('收货数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        rejected = _dec(line.get('qty_rejected') or 0, 'qty_rejected')
        if rejected < 0 or rejected > received:
            raise ReceiptError('拒收数量须在 0 ~ 收货数量之间',
                               field_name='qty_rejected', rule='RC_QTY_INVALID')
        if rejected > 0:
            if _blank(line.get('rejection_reason_code')):
                raise ReceiptError('存在拒收时必须填拒收原因',
                                   field_name='rejection_reason_code',
                                   rule='RC_REJECTION_INCOMPLETE')
            if _blank(line.get('rejection_disposition')):
                raise ReceiptError('存在拒收时必须填拒收处置',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
            if line['rejection_disposition'] not in REJECTION_DISPOSITIONS:
                raise ReceiptError('拒收处置取值非法',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
        self._assert_item_unordered_allowed(line['item_id'])
        self._assert_location_active(line.get('putaway_location_id'))
        return {
            'line': line,
            'order_line': None,
            'schedule': None,
            'net': _q4(received - rejected),
            'rejected': _q4(rejected),
        }

    def _unordered_enabled(self, org_id: Any) -> bool:
        """组织参数 `allow_unordered_receipt`；未定义或未开启一律视为关闭。

        优先取本组织参数值，未配置则回落参数默认值（默认 false）。
        """
        try:
            rows = self.ds.query(
                'SELECT id, default_value FROM %s WHERE code = ? AND status = ?'
                % _param_table(), [UNORDERED_PARAM, 'active'])
            if not rows:
                return False
            value = rows[0].get('default_value')
            if not _blank(org_id):
                scoped = self.ds.query(
                    'SELECT value FROM %s WHERE control_parameter_id = ? '
                    "AND status = 'active' AND org_id = ? ORDER BY id DESC LIMIT 1"
                    % _param_value_table(), [rows[0]['id'], org_id])
                if scoped and not _blank(scoped[0].get('value')):
                    value = scoped[0]['value']
            return _truthy(value)
        except Exception as e:  # noqa: BLE001 - 单测库无参数表
            logger.debug('[receipt] 读取无单收货参数失败，按关闭处理: %s', e)
            return False

    def _assert_item_unordered_allowed(self, item_id: Any) -> None:
        """物料标志 `allow_unordered_receipt` 必须开启（Oracle 双开关之一）。"""
        try:
            rows = self._scoped_query(
                'items',
                'SELECT allow_unordered_receipt FROM items WHERE id = ?',
                [item_id])
        except Exception as e:  # noqa: BLE001 - 旧环境尚未加列
            logger.warning('[receipt] 读取物料无单收货开关失败: %s', e)
            raise ReceiptError('物料表缺少「允许无单收货」开关，请先执行迁移',
                               field_name='item_id',
                               rule='RC_UNORDERED_DISABLED') from e
        if not rows or not _truthy(rows[0].get('allow_unordered_receipt')):
            raise ReceiptError('物料未开启「允许无单收货」',
                               field_name='item_id',
                               rule='RC_UNORDERED_DISABLED')

    def _assert_location_active(self, location_id: Any) -> None:
        """R-RC-15：指定入库库位必须启用；库表缺失时 fail-open。"""
        if _blank(location_id):
            return
        try:
            rows = self.ds.query(
                'SELECT status FROM %s WHERE id = ?' % _location_table(),
                [location_id])
        except Exception as e:  # noqa: BLE001 - 旧环境无 locations 表
            logger.warning('[receipt] 读取库位失败（跳过校验）: %s', e)
            return
        if rows and rows[0].get('status') != 'active':
            raise ReceiptError('入库库位未启用', field_name='putaway_location_id',
                               rule='RC_LOCATION_INVALID')

    def _require_vendor(self, header: Dict[str, Any]) -> None:
        """PO 来源过账校验供应商 vendor 关系（同 R-PO-8）。"""
        party_id = header.get('supplier_party_id')
        if _blank(party_id):
            raise ReceiptError('采购收货必须指定供应商',
                               field_name='supplier_party_id',
                               rule='RC_SUPPLIER_REQUIRED')
        try:
            rows = self.ds.query(
                "SELECT 1 FROM %s WHERE role = 'vendor' "
                "AND COALESCE(status, 'active') = 'active' "
                'AND (party1_id = ? OR party2_id = ?) LIMIT 1'
                % _party_relation_table(), [party_id, party_id])
        except Exception as e:  # noqa: BLE001 - 无关系表时 fail-open
            logger.warning('[receipt] 读取 vendor 关系失败（跳过校验）: %s', e)
            return
        if not rows:
            raise ReceiptError(
                '供应商 %s 无有效的 vendor 关系' % party_id,
                field_name='supplier_party_id',
                rule='RC_SUPPLIER_RELATION_MISSING')

    # ------------------------------------------------------------------ 容差
    def _tolerance_ratio(self, header: Optional[Dict[str, Any]] = None) -> Decimal:
        """`receipt_over_tolerance_percent`（百分数）→ 倍数（5 → 0.05）。

        统一走 ControlParameterResolver：按法人 / 单据类型匹配参数行，
        具体度由 specificity_rank 决定；无命中行时回落 default_value。
        """
        percent = None
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            header = header or {}
            percent = ControlParameterResolver(self.ds).resolve(
                TOLERANCE_PARAM,
                {'org_id': header.get('org_id'),
                 'document_type_id': header.get('document_type_id')})
        except Exception as e:  # noqa: BLE001 - 单测库无参数表
            logger.debug('[receipt] 读取超收容差失败，按 0 处理: %s', e)
        try:
            return _dec(percent or 0) / Decimal('100')
        except ReceiptError:
            return Decimal('0')


    def _inventory_guard(self):
        """复用调拨守卫的组织读取 / 上溯口径（不重写法人与职能解析）。"""
        from meta.services.transfer_order_guard_service import (
            TransferOrderGuardService)
        return TransferOrderGuardService(self.ds)

    def _validate_inventory_org(self, header: Dict[str, Any]) -> None:
        """TBD-6：收货库存组织非空时校验（存在且启用 / 库存职能 / 法人一致）。"""
        inventory_org_id = header.get('inventory_org_id')
        if _blank(inventory_org_id):
            return
        guard = self._inventory_guard()
        try:
            org = guard._load_org(inventory_org_id)
        except Exception as e:  # noqa: BLE001 - 旧环境 / 替身缺组织表
            logger.debug('[receipt] 读取组织 %s 失败，跳过库存组织校验: %s',
                         inventory_org_id, e)
            return
        status = str((org or {}).get('status') or '').strip().lower()
        if org is None or (status and status != 'active'):
            raise ReceiptError(
                '收货库存组织 %s 不存在或未启用' % inventory_org_id,
                field_name='inventory_org_id', rule='RC_INVENTORY_ORG_INVALID')
        if not guard._org_has_function(inventory_org_id, FUNCTION_INVENTORY):
            raise ReceiptError(
                '收货库存组织 %s 不具备库存职能' % inventory_org_id,
                field_name='inventory_org_id',
                rule='RC_INVENTORY_ORG_NOT_INVENTORY')
        legal_entity_id = guard._resolve_org_legal_entity(inventory_org_id)
        if _blank(legal_entity_id) \
                or str(legal_entity_id) != str(header.get('org_id')):
            raise ReceiptError(
                '收货库存组织 %s 所属法人 %s 与收货单法人 %s 不一致'
                % (inventory_org_id, legal_entity_id, header.get('org_id')),
                field_name='inventory_org_id',
                rule='RC_INVENTORY_ORG_LEGAL_MISMATCH')

    def _validate_location_org(self, header: Dict[str, Any]) -> None:
        """TBD-7：收货库位 `locations.org_id` 非空时须等于收货库存组织。

        库存组织为空时回退收货法人 `org_id`；库位未归属（NULL）或旧库缺列放行。
        """
        location_id = header.get('deliver_to_location_id')
        if _blank(location_id):
            return
        inventory_org_id = header.get('inventory_org_id')
        if _blank(inventory_org_id):
            inventory_org_id = header.get('org_id')
        if _blank(inventory_org_id):
            return
        try:
            rows = self._scoped_query(
                'locations',
                'SELECT id, org_id FROM locations WHERE id = ?', [location_id])
        except Exception as e:  # noqa: BLE001 - 旧库缺 org_id 列不阻断
            logger.debug('[receipt] 读取库位 %s 归属失败，跳过校验: %s',
                         location_id, e)
            return
        if not rows:
            return
        location_org = rows[0].get('org_id')
        if _blank(location_org):
            return
        if str(location_org) != str(inventory_org_id):
            raise ReceiptError(
                '收货库位 %s 所属组织 %s 与收货库存组织 %s 不一致'
                % (location_id, location_org, inventory_org_id),
                field_name='deliver_to_location_id',
                rule='RC_LOCATION_ORG_MISMATCH')


    def _serial_infra_ready(self) -> bool:
        """序列号基础设施是否就绪（部分轻量替身库不含该域，直接 no-op）。"""
        rows = self.ds.query(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
            "('items', 'serial_numbers', 'serial_number_transactions', "
            "'serial_number_links')")
        return len(rows) == 4

    def _precheck_receipt_return_serials(self, header: Dict[str, Any]) -> None:
        if not self._serial_infra_ready():
            return
        from meta.services.serial_number_service import SerialNumberService
        SerialNumberService(self.ds).precheck_receipt_return(header['id'])

    def _register_receipt_return_serials(self, header: Dict[str, Any],
                                         txns: Dict[int, Any]) -> None:
        if not self._serial_infra_ready():
            return
        from meta.services.serial_number_service import SerialNumberService
        SerialNumberService(self.ds).register_receipt_return(header['id'], txns)


    def _reversal_exists(self, receipt_id: Any) -> bool:
        rows = self.ds.query(
            'SELECT 1 FROM %s WHERE reversal_of_receipt_id = ? '
            'AND status <> ? LIMIT 1' % _header_table(),
            [receipt_id, STATUS_CANCELLED])
        return bool(rows)
