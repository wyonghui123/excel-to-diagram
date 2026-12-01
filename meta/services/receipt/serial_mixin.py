# -*- coding: utf-8 -*-
"""ReceiptSerialMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

from typing import (
    Any,
    Dict,
    List,
    Optional,
)

from meta.services.receipt.common import (
    ReceiptError,
    _blank,
)

class ReceiptSerialMixin:
    """ReceiptSerialMixin。"""

    # ------------------------------------------------------------ 质量建检
    def _resolve_serial_id(self, org_id: Any, item_id: Any,
                           serial_no: Any) -> Optional[int]:
        """收货行 serial_no → 序列 id（走 SSOT 幂等建号；失败返回 None，不阻断过账）。"""
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService, normalize_serial_no,
        )
        serial_no = normalize_serial_no(serial_no)
        if _blank(serial_no) or _blank(item_id):
            return None
        try:
            row = SerialNumberService(self.ds).create_or_get({
                'item_id': item_id, 'org_id': org_id,
                'serial_no': serial_no, 'source_type': 'received'})
        except SerialNumberError:
            return None
        return row.get('id') if row else None

    def _resolve_batch_id(self, org_id: Any, item_id: Any,
                          lot_no: Any, qty: Any = None,
                          produced_at: Any = None) -> Optional[int]:
        """收货行 lot_no → 批次 id（唯一解析入口，必要时按采购来源建批）。

        口径（spec-batch-domain FR-03 / FR-05）:
          · 非批次物料：忽略 lot_no，强制 batch_id=0；
          · 批次物料且 lot_no 为空 → BATCH_REQUIRED（阻断过账）；
          · 批次物料且有 lot_no：解析失败时自动建批 source='purchase'。
        """
        if _blank(item_id):
            return None
        if not self._item_batch_tracked(item_id):
            return None
        if _blank(lot_no):
            raise ReceiptError(
                '批次物料收货必须填写批号（lot_no）。',
                field_name='lot_no', rule='BATCH_REQUIRED')
        if _blank(org_id):
            return None
        from meta.services.batch_write_service import BatchWriteService
        from meta.services.batch_service import BatchError
        writer = BatchWriteService(self.ds)
        batch = writer.resolve(item_id, org_id, lot_no)
        if batch:
            return batch.get('id')
        try:
            batch = writer.create_or_get({
                'batch_no': lot_no, 'item_id': item_id, 'org_id': org_id,
                'qty': qty, 'source': 'purchase', 'produced_at': produced_at})
        except BatchError as error:
            raise ReceiptError(str(error), field_name=error.field_name or 'lot_no',
                               rule=error.rule or 'BATCH_CREATE_FAILED')
        return batch.get('id')

    def _item_batch_tracked(self, item_id: Any) -> bool:
        if _blank(item_id):
            return False
        try:
            rows = self._scoped_query(
                'items',
                'SELECT batch_tracked FROM items WHERE id = ?', [item_id])
        except Exception:  # noqa: BLE001 - 精简夹具缺列
            return False
        if not rows:
            return False
        return bool(int(rows[0].get('batch_tracked') or 0))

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

    def _register_sales_return_serials(self, header: Dict[str, Any],
                                       checked: List[Dict[str, Any]],
                                       txns: Dict[int, Any]) -> None:
        """[M3 T-18] 销售退货（receipt 模式）：按来源行锚点登记序列退回。

        退货交货行的序列号在发运确认时未登记（mode=receipt），此处用收货
        库存事务（`receipt:<id>:post`）作锚点，交给序列服务统一校验/落账。
        """
        if not self._serial_ready():
            return
        source_doc_id = header.get('source_doc_id')
        if _blank(source_doc_id):
            return
        mapping: Dict[int, Any] = {}
        for item in checked or []:
            line = item.get('line') or {}
            source_line_id = line.get('source_line_id')
            txn_id = txns.get(line.get('id'))
            if not _blank(source_line_id) and not _blank(txn_id):
                mapping[int(source_line_id)] = txn_id
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).register_sales_return(
                int(source_doc_id), mapping)
        except SerialNumberError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'serial_no',
                rule=error.rule or 'SERIAL_RETURN_REGISTER_FAILED')
