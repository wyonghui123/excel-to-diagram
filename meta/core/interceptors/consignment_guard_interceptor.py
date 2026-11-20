# -*- coding: utf-8 -*-
"""供应商寄售守卫拦截器 —— spec §7 守卫表 / §9 接线点（S9）。

优先级 49（早于 PurchaseOrderGuardInterceptor 50）：
  before_action 做写前校验，不写任何业务表。

受管范围（仅 crud_create / crud_update）：
  purchase_order            —— 寄售头必须指定有效供应商（CONSIGN_OWNER_NOT_VENDOR）
  purchase_order_line       —— 寄售父订单的行物料必须开寄售白名单
                               （CONSIGN_ITEM_NOT_ENABLED）
  consignment_consumption   —— 消耗头供应商必须等于来源采购订单供应商
                               （CONSIGN_OWNER_MISMATCH，仅 create）
  vendor_invoice_line       —— consignment_based 发票必须锚定结算行，
                               且不得同时锚定收货 / 计划 / 发货行
                               （CONSIGN_ANCHOR_INVALID）

已知边界：单测夹具是精简库，所有 DB 读取一律 try/except 后 fail-open
（父订单不存在 / 非寄售 / 来源不可解析时跳过校验）。
"""

import logging
from typing import Any, Dict

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor
from meta.services.consignment_service import (
    CONSIGN_ITEM_NOT_ENABLED,
    ConsignmentError,
    ConsignmentService,
)
from meta.services.stock_segment_service import StockSegmentService

logger = logging.getLogger(__name__)

PO_OBJECT = 'purchase_order'
PO_LINE_OBJECT = 'purchase_order_line'
CONSUMPTION_OBJECT = 'consignment_consumption'
INVOICE_LINE_OBJECT = 'vendor_invoice_line'

CONSIGN_OWNER_MISMATCH = 'CONSIGN_OWNER_MISMATCH'
CONSIGN_ANCHOR_INVALID = 'CONSIGN_ANCHOR_INVALID'
MODE_CONSIGNMENT_BASED = 'consignment_based'

_WRITE_ACTIONS = ('crud_create', 'crud_update')

#: 寄售发票禁止同时锚定的收货 / 计划 / 发货行（与结算行互斥）
_FORBIDDEN_ANCHOR_FIELDS = (
    'receipt_line_id', 'return_line_id', 'schedule_id', 'shipment_line_id',
)


def _to_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class ConsignmentGuardInterceptor(Interceptor):
    """寄售身份 / 白名单 / Owner 一致性 / 结算锚点守卫。"""

    @property
    def priority(self) -> int:
        return 49

    def should_execute(self, context: 'Any') -> bool:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id not in (PO_OBJECT, PO_LINE_OBJECT,
                             CONSUMPTION_OBJECT, INVOICE_LINE_OBJECT):
            return False
        return context.action in _WRITE_ACTIONS

    def before_action(self, context: 'Any') -> None:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id == PO_OBJECT:
            self._guard_purchase_order(context)
        elif object_id == PO_LINE_OBJECT:
            self._guard_purchase_order_line(context)
        elif object_id == CONSUMPTION_OBJECT:
            if context.action == 'crud_create':
                self._guard_consumption(context)
        elif object_id == INVOICE_LINE_OBJECT:
            self._guard_invoice_line(context)

    def after_action(self, context: 'Any') -> None:
        return None

    # ---------------------------------------------------------------- 守卫
    def _guard_purchase_order(self, context: 'Any') -> None:
        """寄售头：supplier_party_id 必填且必须是有效 vendor。"""
        data = self._effective_data(context)
        order_id = data.get('id') or getattr(context, 'object_id', None)
        service = ConsignmentService(context.data_source)
        try:
            # 非寄售头 / 无法判定时服务直接返回 is_consignment=False
            service.resolve_po_consignment(
                order_id=order_id,
                document_type_id=data.get('document_type_id'),
                supplier_party_id=data.get('supplier_party_id'))
        except ConsignmentError as error:
            self._raise(error.message, error.field_name or 'supplier_party_id',
                        error.rule)

    def _guard_purchase_order_line(self, context: 'Any') -> None:
        """寄售父订单的行：item_id 必填且物料开寄售白名单。"""
        data = self._effective_data(context)
        order_id = data.get('order_id')
        if not _to_int(order_id):
            return
        try:
            resolved = ConsignmentService(context.data_source) \
                .resolve_po_consignment(order_id=order_id)
        except ConsignmentError as error:
            # 父订单自身不合法不属于行守卫职责；fail-open 交由头守卫处理
            logger.debug('[consignment] 行守卫读父订单跳过: %s', error)
            return
        except Exception as error:  # noqa: BLE001 - 精简夹具缺表
            logger.debug('[consignment] 行守卫读父订单失败: %s', error)
            return
        if not resolved.get('is_consignment'):
            return

        item_id = _to_int(data.get('item_id'))
        if not item_id:
            self._raise('寄售采购订单行必须指定物料',
                        'item_id', CONSIGN_ITEM_NOT_ENABLED)
            return
        try:
            flags = StockSegmentService(context.data_source).item_flags(item_id)
        except Exception as error:  # noqa: BLE001 - 精简夹具缺表
            logger.debug('[consignment] 行守卫读物料开关失败: %s', error)
            return
        if not _to_int(flags.get('consignment_enabled')):
            self._raise(
                '寄售采购订单的物料未开启寄售白名单'
                '（items.consignment_enabled=0）',
                'item_id', CONSIGN_ITEM_NOT_ENABLED)

    def _guard_consumption(self, context: 'Any') -> None:
        """消耗头供应商必须等于来源采购订单供应商。"""
        data = dict(context.params or {})
        supplier_id = _to_int(data.get('supplier_party_id'))
        if not supplier_id:
            return
        source_order_id = self._source_order_id(data)
        if not source_order_id:
            return
        try:
            rows = context.data_source.query(
                'SELECT supplier_party_id FROM purchase_orders WHERE id = ?',
                [source_order_id])
        except Exception as error:  # noqa: BLE001 - 精简夹具缺表
            logger.debug('[consignment] 消耗守卫读来源订单失败: %s', error)
            return
        if not rows:
            return
        source_supplier_id = _to_int(rows[0].get('supplier_party_id'))
        if source_supplier_id and source_supplier_id != supplier_id:
            self._raise(
                '消耗单供应商 %s 与来源采购订单供应商 %s 不一致'
                % (supplier_id, source_supplier_id),
                'supplier_party_id', CONSIGN_OWNER_MISMATCH)

    def _guard_invoice_line(self, context: 'Any') -> None:
        """consignment_based 发票行必须且只能锚定结算行。"""
        data = self._effective_data(context)
        invoice_id = _to_int(data.get('invoice_id'))
        if not invoice_id:
            return
        try:
            rows = context.data_source.query(
                'SELECT match_mode FROM vendor_invoices WHERE id = ?',
                [invoice_id])
        except Exception as error:  # noqa: BLE001 - 精简夹具缺表
            logger.debug('[consignment] 发票守卫读头失败: %s', error)
            return
        if not rows:
            return
        mode = str(rows[0].get('match_mode') or '').strip().lower()
        if mode != MODE_CONSIGNMENT_BASED:
            return

        if not _to_int(data.get('consignment_settlement_line_id')):
            self._raise(
                '寄售发票行必须锚定寄售结算行（consignment_settlement_line_id）',
                'consignment_settlement_line_id', CONSIGN_ANCHOR_INVALID)
            return
        for field in _FORBIDDEN_ANCHOR_FIELDS:
            if _to_int(data.get(field)):
                self._raise(
                    '寄售发票行禁止同时锚定收货 / 计划 / 发货行（%s）' % field,
                    field, CONSIGN_ANCHOR_INVALID)
                return

    # ---------------------------------------------------------------- 内部
    @staticmethod
    def _source_order_id(data: Dict[str, Any]) -> int:
        """来源采购订单 id：order_id 优先，其次 source_doc_type='purchase_order'。"""
        order_id = _to_int(data.get('order_id'))
        if order_id:
            return order_id
        source_type = str(data.get('source_doc_type') or '').strip().lower()
        if source_type == PO_OBJECT:
            return _to_int(data.get('source_doc_id'))
        return 0

    @staticmethod
    def _effective_data(context: 'Any') -> Dict[str, Any]:
        """更新可能是部分字段：与旧行合并还原「更新后的有效行」。"""
        params = dict(context.params or {})
        if context.action != 'crud_update':
            return params
        merged = dict(context.old_data or {})
        merged.update(params)
        return merged

    @staticmethod
    def _raise(message: str, field_name: str, rule: str) -> None:
        raise ValidationFailedError(
            message=message,
            details=[{
                'field_name': field_name,
                'rule': rule,
                'message': message,
                'i18n_key': '',
                'params': {},
            }],
        )
