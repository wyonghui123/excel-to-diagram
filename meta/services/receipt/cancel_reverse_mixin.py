# -*- coding: utf-8 -*-
"""ReceiptCancelReverseMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

import logging
from typing import (
    Any,
    Dict,
    Optional,
)

from meta.core.delivery.lifecycle import (
    DeliveryStateError,
    advance_milestone,
    delivery_facts,
    table_columns,
)
from meta.core.doc_flow_reversal import release_target_edges
from meta.services.receipt.constants import (
    DOC_CATEGORY_RED,
    DOC_CATEGORY_RETURN,
    SOURCE_TRANSFER_ORDER,
    SOURCE_UNORDERED,
    SOURCE_WORK_ORDER,
    STATUS_CANCELLED,
    STATUS_DRAFT,
    STATUS_POSTED,
    STATUS_REVERSED,
)
from meta.services.receipt.common import (
    ReceiptError,
    _blank,
    _dec,
    _header_table,
    _line_table,
    _now,
    _q4,
    _write_header_table,
    _write_line_table,
)

logger = logging.getLogger('meta.services.receipt_service')

class ReceiptCancelReverseMixin:
    """ReceiptCancelReverseMixin。"""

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

    def _reversal_exists(self, receipt_id: Any) -> bool:
        rows = self.ds.query(
            'SELECT 1 FROM %s WHERE reversal_of_receipt_id = ? '
            'AND status <> ? LIMIT 1' % _header_table(),
            [receipt_id, STATUS_CANCELLED])
        return bool(rows)
