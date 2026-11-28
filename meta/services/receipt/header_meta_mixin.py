# -*- coding: utf-8 -*-
"""ReceiptHeaderMetaMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

import logging
from typing import (
    Any,
    Dict,
    Optional,
)

from meta.services.receipt.constants import (
    DOC_CATEGORIES,
    DOC_CATEGORY_RED,
    DOC_CATEGORY_STANDARD,
    FUNCTION_INVENTORY,
    SOURCE_PURCHASE_ORDER,
)
from meta.services.receipt.common import (
    ReceiptError,
    _blank,
    _type_table,
)

logger = logging.getLogger('meta.services.receipt_service')

class ReceiptHeaderMetaMixin:
    """ReceiptHeaderMetaMixin。"""

    # ------------------------------------------------------------------ 校验
    def _require_document_type(self, type_id: Any) -> Dict[str, Any]:
        if _blank(type_id):
            raise ReceiptError('单据类型必填', field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')
        rows = self.ds.query(
            'SELECT id, code, scope_bo, level, document_category FROM %s '
            'WHERE id = ?' % _type_table(), [type_id])
        if not rows:
            raise ReceiptError('单据类型不存在', field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')
        row = rows[0]
        if row.get('scope_bo') != 'receipt' or row.get('level') != 'header':
            raise ReceiptError('单据类型必须是收货单抬头类型',
                               field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')
        if row.get('document_category') not in DOC_CATEGORIES:
            raise ReceiptError('收货单类型的方向必须是 standard / return / red',
                               field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')
        return row

    def _header_type(self, category: str) -> Dict[str, Any]:
        rows = self.ds.query(
            "SELECT id, code, document_category FROM %s WHERE scope_bo = 'receipt' "
            "AND level = 'header' AND document_category = ? ORDER BY id LIMIT 1"
            % _type_table(), [category])
        if not rows:
            raise ReceiptError(
                '缺少收货单类型（document_category=%s）' % category,
                field_name='document_type_id', rule='RC_DOC_TYPE_INVALID')
        return rows[0]

    def standard_header_type(self) -> Dict[str, Any]:
        return self._header_type(DOC_CATEGORY_STANDARD)

    def _red_header_type(self) -> Dict[str, Any]:
        return self._header_type(DOC_CATEGORY_RED)

    def allocate_reversal_no(self, receipt_id: Any,
                             receipt_date: Optional[str] = None) -> str:
        """红字单取号（R-RC-8：必须在开事务前调用，供 BO Action 用）。"""
        header = self._require_header(receipt_id)
        date = receipt_date or header.get('receipt_date')
        red_no = self.allocate_receipt_no(self._red_header_type()['id'], date)
        if _blank(red_no):
            raise ReceiptError('缺少红字收货单类型或编号序列',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        return red_no

    # ------------------------------------------------------------------ 默认值
    def _legal_entity_of(self, org_id: Any) -> Optional[Any]:
        """沿组织层级上溯 legal_entity 职能组织（INV-IT-2 唯一真源）。

        解析失败（旧库缺职能表 / 测试替身）返回 None，由调用方回退快照。
        """
        if _blank(org_id):
            return None
        try:
            from meta.services.transfer_order_guard_service import (
                TransferOrderGuardService)
            return TransferOrderGuardService(
                self.ds)._resolve_org_legal_entity(org_id)
        except Exception as error:  # noqa: BLE001 - 组织表缺失时回退旧口径
            logger.debug('[receipt] 组织 %s 法人上溯失败: %s', org_id, error)
            return None

    def _apply_header_defaults(self, header: Dict[str, Any],
                               order: Dict[str, Any]) -> Dict[str, Any]:
        """[DP-10 2026-11-22] 抬头默认值按 YAML `defaults:` 声明解析。

        来源是采购订单头，经 extra_context 传入；库存组织推导与全部业务校验
        （法人一致 / 组织职能 / 库位组织）仍留在这里，错误码不变。
        """
        header = self._declared_header_defaults(header, order)
        header['source_doc_type'] = SOURCE_PURCHASE_ORDER
        if _blank(header.get('org_id')):
            raise ReceiptError('无法推导收货方法人（org_id）',
                               field_name='org_id', rule='RC_ORG_REQUIRED')
        # [INV-IT-2 2026-11-19] 收货法人 = 收货组织沿层级上溯的法人；
        # PO 侧以 org_id（采购方法人 / 财务归属）为准，purchase_org_id 只是
        # 采购职能组织（集采时可属其他法人，不参与拦截）；快照仅在上溯失败时回退。
        receiving_le = self._legal_entity_of(header['org_id']) or header['org_id']
        order_org = order.get('org_id') or order.get('purchase_legal_entity_id')
        order_le = self._legal_entity_of(order_org) or order_org
        if not _blank(order_le) and str(receiving_le) != str(order_le):
            raise ReceiptError(
                '收货法人 %s 与采购订单法人 %s 不一致（跨法人采购需走内部购销 ISO）'
                % (receiving_le, order_le),
                field_name='org_id', rule='RC_LEGAL_ENTITY_MISMATCH')
        # TBD-6：PO 来源收货库存组织 = 采购组织（须具备 inventory 职能），否则留空
        if _blank(header.get('inventory_org_id')):
            header['inventory_org_id'] = self._inventory_org_from_purchase(order)
        self._validate_inventory_org(header)
        # TBD-7：收货库位所属组织（org_id 非空时）须等于收货库存组织
        self._validate_location_org(header)
        return header

    def _declared_header_defaults(self, header: Dict[str, Any],
                                  order: Dict[str, Any]) -> Dict[str, Any]:
        try:
            from meta.core.models import registry, resolve_write_anchor
            from meta.core.defaults_resolver import apply_defaults
            from meta.services import default_resolvers  # noqa: F401 - 注册来源

            meta_obj = registry.get('receipt')
            anchor = (resolve_write_anchor(meta_obj) if meta_obj else None) or meta_obj
            if anchor is None:
                return dict(header)
            return apply_defaults(
                anchor, header, mode='create', data_source=self.ds,
                extra_context={'_source_order': order})
        except Exception as e:
            logger.warning('[receipt] 默认值声明解析失败（不阻断创建）: %s', e)
            return dict(header)

    def _inventory_org_from_purchase(self, order: Dict[str, Any]) -> Optional[Any]:
        """采购订单来源的收货库存组织：`purchase_org_id` 具 inventory 职能才取。"""
        purchase_org_id = order.get('purchase_org_id')
        if _blank(purchase_org_id):
            return None
        try:
            if self._inventory_guard()._org_has_function(
                    purchase_org_id, FUNCTION_INVENTORY):
                return purchase_org_id
        except Exception as e:  # noqa: BLE001 - 旧环境 / 替身缺职能表
            logger.debug('[receipt] 读取采购组织 %s 职能失败，留空库存组织: %s',
                         purchase_org_id, e)
        return None
