# -*- coding: utf-8 -*-
"""供应商寄售身份解析 —— 寄售判定的唯一入口（SSOT）。

依据: docs/specs/spec-supplier-consignment-2026-11-20.md §3.1 / §13 S1

口径:
  ① 寄售身份**只**来自单据类型元数据：
     `purchase_orders.document_type_id → type_definitions.document_category`
     = 'consignment'；不再用「物料开关 + 供应商」推断（旧逻辑保留为 legacy 灰度）；
  ② `items.consignment_enabled` 降级为白名单：document_type 模式下寄售 PO
     的物料未开白名单 => CONSIGN_ITEM_NOT_ENABLED（不静默降级为自有）；
  ③ 寄售所有权方（owner）唯一来源 = 单据供应商，且必须存在 role='vendor'
     的有效伙伴关系（CONSIGN_OWNER_NOT_VENDOR）；
  ④ 模式由控制参数 `inventory.consignment_identity_mode` 决定：
     legacy（默认）/ document_type。

接线: 由 `receipt_service._post_receipt_inventory` 每行调用，
      实例在过账循环外创建，类型字典查询走进程内缓存。
"""

import logging
from typing import Any, Dict, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

DOCUMENT_CATEGORY_CONSIGNMENT = 'consignment'

IDENTITY_MODE_PARAM = 'inventory.consignment_identity_mode'
IDENTITY_MODE_LEGACY = 'legacy'
IDENTITY_MODE_DOCUMENT_TYPE = 'document_type'
IDENTITY_MODES = (IDENTITY_MODE_LEGACY, IDENTITY_MODE_DOCUMENT_TYPE)

CONSIGN_ITEM_NOT_ENABLED = 'CONSIGN_ITEM_NOT_ENABLED'
CONSIGN_OWNER_NOT_VENDOR = 'CONSIGN_OWNER_NOT_VENDOR'
CONSIGN_MODE_INVALID = 'CONSIGN_MODE_INVALID'


class ConsignmentError(ValueError):
    """寄售身份守卫拒绝写入。`field_name` / `rule` 供前端定位。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule


def _to_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class ConsignmentService:
    """寄售身份 / owner 校验（只读，不写任何业务表）。"""

    def __init__(self, data_source):
        self.ds = data_source
        #: {document_type_id: document_category}，同一实例内复用
        self._category_cache: Dict[int, str] = {}
        self._mode: Optional[str] = None

    # ------------------------------------------------------------------ 基础
    def _scoped_query(self, table: str, sql: str, params=None):
        """单表只读查询追加租户谓词（列探针 fail-open）。"""
        sql, params = apply_tenant_scope(
            sql, list(params or []), table, data_source=self.ds)
        return self.ds.query(sql, params)

    def identity_mode(self) -> str:
        """`inventory.consignment_identity_mode`；非法值回落 legacy。"""
        if self._mode is not None:
            return self._mode
        mode = IDENTITY_MODE_LEGACY
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            value = ControlParameterResolver(self.ds).resolve(
                IDENTITY_MODE_PARAM, {})
            text = str(value or '').strip().lower()
            if text in IDENTITY_MODES:
                mode = text
        except Exception as exc:  # noqa: BLE001 - 单测库无参数表
            logger.debug('[consignment] 读取身份模式失败，按 legacy 处理: %s', exc)
        self._mode = mode
        return mode

    # ------------------------------------------------------------------ 类型
    def document_category(self, document_type_id: Any) -> str:
        """按单据类型 id 取 document_category（进程内缓存）。"""
        type_id = _to_int(document_type_id)
        if not type_id:
            return ''
        if type_id in self._category_cache:
            return self._category_cache[type_id]
        category = ''
        try:
            rows = self._scoped_query(
                'type_definitions',
                'SELECT document_category FROM type_definitions WHERE id = ?',
                [type_id])
        except Exception as exc:  # noqa: BLE001 - 旧库缺表
            logger.debug('[consignment] 读取单据类型失败: %s', exc)
            rows = []
        if rows:
            category = str(rows[0].get('document_category') or '')
        self._category_cache[type_id] = category
        return category

    # ------------------------------------------------------------------ 解析
    def resolve_po_consignment(self, order_id: Any = None,
                               document_type_id: Any = None,
                               supplier_party_id: Any = None) -> Dict[str, Any]:
        """解析采购订单的寄售身份。

        返回 {is_consignment, mode, document_type_id, document_category,
              supplier_party_id, owner_party_id}；校验失败抛 ConsignmentError。
        """
        result = {
            'is_consignment': False,
            'mode': self.identity_mode(),
            'document_type_id': _to_int(document_type_id),
            'document_category': '',
            'supplier_party_id': _to_int(supplier_party_id),
            'owner_party_id': 0,
        }
        # 缺 type 时按订单回读（订单表在 deliveries 视图之后，统一走 purchase_orders）
        if not result['document_type_id'] and _to_int(order_id):
            try:
                rows = self._scoped_query(
                    'purchase_orders',
                    'SELECT document_type_id, supplier_party_id '
                    'FROM purchase_orders WHERE id = ?', [_to_int(order_id)])
            except Exception as exc:  # noqa: BLE001 - 精简夹具
                logger.debug('[consignment] 读取采购订单失败: %s', exc)
                rows = []
            if not rows:
                return result
            result['document_type_id'] = _to_int(rows[0].get('document_type_id'))
            if not result['supplier_party_id']:
                result['supplier_party_id'] = _to_int(
                    rows[0].get('supplier_party_id'))

        if not result['document_type_id']:
            return result

        category = self.document_category(result['document_type_id'])
        result['document_category'] = category
        if category != DOCUMENT_CATEGORY_CONSIGNMENT:
            return result

        result['is_consignment'] = True
        result['owner_party_id'] = result['supplier_party_id']
        self._assert_vendor(result['owner_party_id'])
        return result

    def resolve_receipt_consignment(self, header: Dict[str, Any],
                                    item_id: Any = None) -> Dict[str, Any]:
        """解析收货单（某行）的寄售身份与 owner。

        legacy 模式：供应商 + 物料 consignment_enabled（旧口径，灰度用）；
        document_type 模式：来源采购订单头类型 document_category='consignment'，
        并做物料白名单校验。非寄售单恒返回 owner=0。
        """
        header = header or {}
        supplier_id = _to_int(header.get('supplier_party_id'))
        base = {
            'is_consignment': False,
            'mode': self.identity_mode(),
            'document_type_id': _to_int(header.get('document_type_id')),
            'document_category': '',
            'supplier_party_id': supplier_id,
            'owner_party_id': 0,
        }

        if base['mode'] == IDENTITY_MODE_LEGACY:
            if supplier_id and item_id and self._item_consignment_enabled(item_id):
                base['is_consignment'] = True
                base['owner_party_id'] = supplier_id
            return base

        order_id = header.get('order_id') or header.get('source_doc_id')
        resolved = self.resolve_po_consignment(
            order_id=order_id,
            document_type_id=header.get('document_type_id'),
            supplier_party_id=supplier_id)
        base.update({key: resolved[key] for key in (
            'is_consignment', 'document_type_id', 'document_category',
            'owner_party_id')})
        if not resolved['is_consignment']:
            return base
        if not base['owner_party_id']:
            raise ConsignmentError(
                '寄售收货必须指定供应商（所有权方）',
                field_name='supplier_party_id', rule=CONSIGN_OWNER_NOT_VENDOR)
        if item_id and not self._item_consignment_enabled(item_id):
            raise ConsignmentError(
                '寄售采购订单的物料未开启寄售白名单（items.consignment_enabled=0）',
                field_name='item_id', rule=CONSIGN_ITEM_NOT_ENABLED)
        return base

    # ------------------------------------------------------------------ 校验
    def _item_consignment_enabled(self, item_id: Any) -> bool:
        try:
            from meta.services.stock_segment_service import StockSegmentService
            flags = StockSegmentService(self.ds).item_flags(_to_int(item_id))
            return bool(_to_int(flags.get('consignment_enabled')))
        except Exception as exc:  # noqa: BLE001 - 精简夹具
            logger.debug('[consignment] 读取物料寄售开关失败: %s', exc)
            return False

    def _assert_vendor(self, party_id: int) -> None:
        """owner 必须是有效供应商（role='vendor'；关系表缺失时 fail-open）。"""
        if not party_id:
            raise ConsignmentError(
                '寄售必须指定所有权方（供应商）',
                field_name='supplier_party_id', rule=CONSIGN_OWNER_NOT_VENDOR)
        try:
            rows = self.ds.query(
                "SELECT 1 FROM party_relations WHERE role = 'vendor' "
                "AND COALESCE(status, 'active') = 'active' "
                'AND (party1_id = ? OR party2_id = ?) LIMIT 1',
                [party_id, party_id])
        except Exception as exc:  # noqa: BLE001 - 无关系表时 fail-open
            logger.warning('[consignment] 读取 vendor 关系失败（跳过校验）: %s', exc)
            return
        if not rows:
            raise ConsignmentError(
                '寄售所有权方 %s 无有效的 vendor 关系' % party_id,
                field_name='supplier_party_id', rule=CONSIGN_OWNER_NOT_VENDOR)
