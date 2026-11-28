# -*- coding: utf-8 -*-
"""ReceiptLineMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

import logging
from decimal import Decimal
from typing import (
    Any,
    Dict,
    Optional,
)

from meta.services.receipt.constants import (
    COMPLETION_SOURCE_SHORT_CLOSE,
    REJECTION_DISPOSITIONS,
    SCHEDULE_KIND_ALLOWED,
    SCHEDULE_PENDING_STATUSES,
    SOURCE_TRANSFER_ORDER,
    SOURCE_UNORDERED,
    SOURCE_WORK_ORDER,
    STATUS_DRAFT,
    TOLERANCE_PARAM,
    UNDELETABLE_STATUSES,
    UNORDERED_PARAM,
)
from meta.services.receipt.common import (
    ReceiptError,
    _blank,
    _dec,
    _location_table,
    _param_table,
    _param_value_table,
    _party_relation_table,
    _q4,
    _truthy,
)

logger = logging.getLogger('meta.services.receipt_service')

class ReceiptLineMixin:
    """ReceiptLineMixin。"""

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
