# -*- coding: utf-8 -*-
"""ReceiptCreationMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

import logging
from typing import (
    Any,
    Dict,
    List,
    Optional,
)

from meta.core.delivery.lifecycle import apply_transit_defaults
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query
from meta.generated.doc_flow_rules import RULE_ID_TRANSFER_ORDER_LINE_TO_RECEIPT_LINE
from meta.services.receipt.constants import (
    DELIVERY_KIND_BY_CATEGORY,
    SOURCE_TRANSFER_ORDER,
    SOURCE_UNORDERED,
    SOURCE_WORK_ORDER,
    STATUS_DRAFT,
)
from meta.services.receipt.common import (
    ReceiptError,
    _blank,
    _now,
    _write_header_table,
    _write_line_table,
)

logger = logging.getLogger('meta.services.receipt_service')

class ReceiptCreationMixin:
    """ReceiptCreationMixin。"""

    # ------------------------------------------------------------------ 取号
    def allocate_receipt_no(self, document_type_id: Any,
                            receipt_date: Any) -> Optional[str]:
        """按单据类型指向的序列取号（R-RC-8：必须在开事务前调用）。"""
        if _blank(document_type_id) or _blank(receipt_date):
            return None
        from meta.core.doc_flow_conversion import allocate_conversion_number
        from meta.services.document_number_service import DocumentNumberError
        try:
            return allocate_conversion_number(
                self.ds, 'receipt', document_type_id=document_type_id,
                business_date=receipt_date, date_field='receipt_date')
        except DocumentNumberError as error:
            raise ReceiptError(str(error), field_name='receipt_no',
                               rule='RC_NUMBER_REQUIRED') from error

    # ------------------------------------------------------------------ 创建
    def create_receipt(self, header: Dict[str, Any],
                       lines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """创建收货单草稿（头 + 行）；返回 `{'id','receipt_no','status'}`。

        结构校验（R-RC-0 ~ R-RC-4）在此完成；超收与完工判定留到过账
        （条件 UPDATE 原子累加，禁止先查后写）。
        """
        header, order, doc_type = self.prepare_header(header)
        is_transfer = header['source_doc_type'] == SOURCE_TRANSFER_ORDER
        is_work_order = header['source_doc_type'] == SOURCE_WORK_ORDER
        is_unordered = header['source_doc_type'] == SOURCE_UNORDERED
        contract = self._resolve_delivery_contract(header)
        if contract and contract.get('line_bo') == 'delivery_line':
            checked = [self._validate_reverse_delivery_line(
                line, header, doc_type, contract) for line in (lines or [])]
            self._assert_single_source(contract, checked)
            normalized = [self._normalized_reverse_delivery_payload(item)
                          for item in checked]
        elif contract:
            normalized = [
                self._normalized_reverse_payload(
                    self._validate_reverse_line(line, header, doc_type, contract))
                for line in (lines or [])]
        elif is_unordered:
            normalized = [self._validate_unordered_line(line, doc_type)
                          for line in (lines or [])]
        else:
            if is_work_order:
                validator = self._validate_work_order_line
            elif is_transfer:
                validator = self._validate_transfer_line
            else:
                validator = self._validate_line
            normalized = [validator(line, order, doc_type)
                          for line in (lines or [])]

        now = _now()
        source_doc_id = order['id'] if order else int(header.get('source_doc_id') or 0)
        source_doc_no = header.get('source_doc_no') or (
            (order.get('order_no') or order.get('transfer_order_no'))
            if order else None)
        row = {
            'receipt_no': header['receipt_no'],
            'document_type_id': doc_type['id'],
            'receipt_date': header['receipt_date'],
            'actual_arrival_date': header.get('actual_arrival_date'),
            'source_doc_type': header['source_doc_type'],
            'source_doc_id': source_doc_id,
            'source_doc_no': source_doc_no,
            'received_from_party_id': header.get('received_from_party_id'),
            'to_party_id': header.get('to_party_id'),
            'reason_code': header.get('reason_code'),
            'supplier_party_id': header.get('supplier_party_id'),
            'supplier_delivery_no': header.get('supplier_delivery_no'),
            'org_id': header.get('org_id'),
            'purchase_org_id': header.get('purchase_org_id'),
            'inventory_org_id': header.get('inventory_org_id'),
            'deliver_to_location_id': header.get('deliver_to_location_id'),
            'project_id': header.get('project_id'),
            'received_by': header.get('received_by'),
            'status': STATUS_DRAFT,
            'reversal_of_receipt_id': header.get('reversal_of_receipt_id'),
            'remark': header.get('remark'),
            'created_at': now,
            'updated_at': now,
        }
        receipt_id = self._insert_header(row)

        # [T13a] 在途承载模式快照（类型配置 → 单据；显式传参优先）
        _doc_type_code, _direction, _ = self._delivery_fields(row)
        apply_transit_defaults(
            self.ds, receipt_id, document_type_id=doc_type['id'],
            doc_type=_doc_type_code, direction=_direction, explicit=header)

        line_ids = []
        for seq, item in enumerate(normalized, start=1):
            if contract:
                payload = item  # 逆向来源已归一化为行 payload
            elif is_unordered:
                payload = self._normalized_unordered_payload(item)
            elif is_work_order:
                payload = self._normalized_work_order_payload(item)
            elif is_transfer:
                payload = self._normalized_transfer_payload(item)
            else:
                payload = self._normalized_payload(item)
            payload['line_no'] = str(seq)
            line_ids.append(self._insert_line(receipt_id, payload, now))

        logger.info('[receipt] created id=%s no=%s lines=%s',
                    receipt_id, header['receipt_no'], len(normalized))
        return {'id': receipt_id, 'receipt_no': header['receipt_no'],
                'status': STATUS_DRAFT, 'source_doc_id': source_doc_id,
                'line_count': len(normalized), 'line_ids': line_ids}

    def create_from_transfer_order(
            self, transfer_order_id: Any,
            line_ids: Optional[List[Any]] = None) -> Dict[str, Any]:
        """由调拨单发运余量生成草稿收货单（spec §7.2）。

        只取 `qty_shipped - qty_received > 0` 的行，`qty_received` 取余量；
        来源字段按固定映射推导，不直接过账，不写计划行、不调 PO 履约服务。
        取号在事务之外（R-RC-8），随后在同一事务内插入头 / 行。
        """
        transfer_order = self._load_transfer_order(transfer_order_id)
        if transfer_order is None:
            raise ReceiptError('来源调拨单不存在', field_name='source_doc_id',
                               rule='RC_TRANSFER_NOT_FOUND')

        source_lines = self._transfer_open_lines(transfer_order_id, line_ids)
        if not source_lines:
            raise ReceiptError(
                '调拨单没有发运余量 > 0 的行，无法生成收货单',
                field_name='lines', rule='RC_TRANSFER_NO_BALANCE')

        header = {
            'source_doc_type': SOURCE_TRANSFER_ORDER,
            'source_doc_id': transfer_order['id'],
            'receipt_date': _now()[:10],
            'document_type_id': self.standard_header_type()['id'],
            'remark': '调拨单 %s 收货' % (
                transfer_order.get('transfer_order_no') or ''),
        }
        lines = [{'source_line_id': row['id'],
                  'qty_received': float(balance)}
                 for row, balance in source_lines]
        # R-RC-8：先取号（prepare_transfer_header），再开事务插入
        prepared, _order, _doc_type = self.prepare_transfer_header(header)
        with self.ds.transaction():
            result = self.create_receipt(prepared, lines)
            self._write_transfer_edges(lines, result.get('line_ids') or [])
            return result

    def _write_transfer_edges(self, lines, line_ids) -> None:
        """调拨行 → 调拨收货行（attach 模式，失败降级不阻断建单）。"""
        from meta.core.doc_flow_attach import attach_edge
        for source, line_id in zip(lines or [], line_ids or []):
            source_line_id = source.get('source_line_id')
            if source_line_id is None or not line_id:
                continue
            attach_edge(
                self.ds, self.platform_ds,
                RULE_ID_TRANSFER_ORDER_LINE_TO_RECEIPT_LINE,
                source_line_id, line_id,
                float(source.get('qty_received') or 0),
                target_item=str(line_id), unit='',
                derived_by='receipt_service')

    def create_from_work_order(
            self, work_order_id: Any, location_id: Any,
            lines: List[Dict[str, Any]],
            inventory_org_id: Any = None, receipt_date: Any = None,
            document_type_id: Any = None,
            remark: Any = None, org_id: Any = None) -> Dict[str, Any]:
        """由生产工单生成完工收货单草稿（P6c D1/D2）。

        工单无成品数量字段，行内容（成品物料 / 数量 / 序列号）由调用方显式给；
        组织与库位由表头显式提供。取号在事务之外（R-RC-8）。
        """
        header = {
            'source_doc_type': SOURCE_WORK_ORDER,
            'source_doc_id': work_order_id,
            'receipt_date': receipt_date or _now()[:10],
            'document_type_id': document_type_id
            or self.standard_header_type()['id'],
            'org_id': org_id,
            'inventory_org_id': inventory_org_id,
            'deliver_to_location_id': location_id,
            'remark': remark or '生产工单 %s 完工收货' % work_order_id,
        }
        prepared, _order, _doc_type = self.prepare_work_order_header(header)
        with self.ds.transaction():
            return self.create_receipt(prepared, lines)

    # ------------------------------------------------------------------ 持久化
    #: 收货头旧列 → deliveries 列（其余同名列直通）
    _HEADER_WRITE_MAP = {
        'receipt_no': 'delivery_no',
        'receipt_date': 'planned_date',
        'actual_arrival_date': 'arrived_at',
        'supplier_delivery_no': 'asn_no',
        'deliver_to_location_id': 'to_location_id',
        'reversal_of_receipt_id': 'reversal_of_id',
    }

    def _delivery_fields(self, row: Dict[str, Any]):
        """派生统一交付的 (doc_type, direction, title_transfer_point)。"""
        category = None
        if not _blank(row.get('document_type_id')):
            try:
                category = self._require_document_type(
                    row['document_type_id']).get('document_category')
            except ReceiptError:
                category = None
        source = str(row.get('source_doc_type') or '').strip()
        kind = DELIVERY_KIND_BY_CATEGORY.get(category)
        if kind:
            return kind
        if source == SOURCE_TRANSFER_ORDER:
            return 'internal_transfer', 'internal', 'arrival'
        if source == SOURCE_WORK_ORDER:
            return 'purchase_delivery', 'internal', 'arrival'
        if source == 'sales_return':
            return 'sales_return', 'inbound', 'arrival'
        return 'purchase_delivery', 'inbound', 'arrival'

    def _insert_header(self, row: Dict[str, Any]) -> int:
        data: Dict[str, Any] = {}
        for key, value in row.items():
            if key in ('received_from_party_id', 'supplier_party_id'):
                continue
            data[self._HEADER_WRITE_MAP.get(key, key)] = value
        # 统一模型只保留 from_party_id：优先 supplier_party_id，其次来源方
        party = row.get('supplier_party_id')
        if _blank(party):
            party = row.get('received_from_party_id')
        if not _blank(party):
            data['from_party_id'] = party
        doc_type, direction, point = self._delivery_fields(row)
        data['doc_type'] = doc_type
        data['direction'] = direction
        data['title_transfer_point'] = point

        columns = list(data.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            _write_header_table(), ', '.join(columns),
            ', '.join(['?'] * len(columns)))
        cursor = tenant_scoped_execute(self.ds, sql, [data[c] for c in columns])
        return int(getattr(cursor, 'lastrowid', 0) or 0)

    def _insert_line(self, receipt_id: Any, item: Dict[str, Any], now: str) -> int:
        qty_received = float(item.get('qty_received') or 0)
        cursor = tenant_scoped_execute(self.ds, 
            'INSERT INTO %s (delivery_id, line_no, schedule_id, source_line_id, '
            'order_id, order_line_id, item_id, project_task_id, uom_id, '
            'planned_qty, arrived_qty, '
            'rejected_qty, accepted_amount, '
            'rejection_reason_code, rejection_disposition, lot_no, '
            'serial_no, putaway_location_id, status, reversal_of_line_id, '
            'created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
            % _write_line_table(),
            [receipt_id, item.get('line_no'), item.get('schedule_id'),
             item.get('source_line_id'), item.get('order_id'),
             item.get('order_line_id'), item.get('item_id'),
             item.get('project_task_id'), item.get('uom_id'),
             qty_received, qty_received,
             float(item.get('qty_rejected') or 0),
             item.get('accepted_amount'),
             item.get('rejection_reason_code'), item.get('rejection_disposition'),
             item.get('lot_no'), item.get('serial_no'),
             item.get('putaway_location_id'), item.get('status') or STATUS_DRAFT,
             item.get('reversal_of_line_id'), now, now])
        return int(getattr(cursor, 'lastrowid', 0) or 0)

    def _normalized_payload(self, checked: Dict[str, Any],
                            for_update: bool = False) -> Dict[str, Any]:
        line = checked['line']
        order_line = checked['order_line']
        values = {
            'schedule_id': checked['schedule']['id'],
            'order_id': checked['schedule']['order_id'],
            'order_line_id': order_line['id'],
            'item_id': order_line.get('item_id'),
            'uom_id': order_line.get('uom_id'),
            'qty_received': float(line.get('qty_received')),
            'qty_rejected': float(line.get('qty_rejected') or 0),
            'accepted_amount': line.get('accepted_amount'),
            'rejection_reason_code': line.get('rejection_reason_code'),
            'rejection_disposition': line.get('rejection_disposition'),
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'putaway_location_id': line.get('putaway_location_id'),
        }
        return values

    def _normalized_transfer_payload(self, checked: Dict[str, Any],
                                     for_update: bool = False) -> Dict[str, Any]:
        """TO 来源行归一化（spec §7.2：schedule_id / order_id 置空）。"""
        line = checked['line']
        source_line = checked['transfer_line']
        return {
            'schedule_id': None,
            'source_line_id': source_line['id'],
            'order_id': None,
            'order_line_id': None,
            'item_id': source_line.get('item_id'),
            'uom_id': source_line.get('uom_id'),
            'qty_received': float(line.get('qty_received')),
            'qty_rejected': float(line.get('qty_rejected') or 0),
            'rejection_reason_code': line.get('rejection_reason_code'),
            'rejection_disposition': line.get('rejection_disposition'),
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'putaway_location_id': line.get('putaway_location_id'),
        }

    def _normalized_work_order_payload(self, checked: Dict[str, Any]) -> Dict[str, Any]:
        """完工行归一化：schedule / order 字段置空，成品与数量取行内值。"""
        line = checked['line']
        return {
            'schedule_id': None,
            'source_line_id': None,
            'order_id': None,
            'order_line_id': None,
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'qty_received': float(line.get('qty_received')),
            'qty_rejected': float(line.get('qty_rejected') or 0),
            'rejection_reason_code': line.get('rejection_reason_code'),
            'rejection_disposition': line.get('rejection_disposition'),
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'putaway_location_id': line.get('putaway_location_id'),
        }

    def _normalized_unordered_payload(self, checked: Dict[str, Any]) -> Dict[str, Any]:
        """无单收货行归一化：与完工行一致（无 schedule / order 冗余）。"""
        return self._normalized_work_order_payload(checked)
