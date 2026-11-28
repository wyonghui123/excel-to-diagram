# -*- coding: utf-8 -*-
"""ReceiptInventoryGuardMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

import logging
from typing import (
    Any,
    Dict,
)

from meta.services.receipt.constants import (
    FUNCTION_INVENTORY,
)
from meta.services.receipt.common import (
    ReceiptError,
    _blank,
)

logger = logging.getLogger('meta.services.receipt_service')

class ReceiptInventoryGuardMixin:
    """ReceiptInventoryGuardMixin。"""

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
