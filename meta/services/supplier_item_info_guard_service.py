# -*- coding: utf-8 -*-
"""供应商物料信息写入守卫（D11 / D12）。

依据: docs/specs/spec-scm-sales-master-data-2026-12-19.md §3.2.2 写入守卫

守卫只做引用一致性与可换算性，不改写字段、不自动生成价目表：
  1. purchase_uom_id 非空 → 复用 UomConversionGuardService.validate_item_purchase_uom
     校验可换算到该物料 base_uom；
  2. rate_table_id 非空 → 目标价目表须 scope_bo='purchase_order'、status='approved'、
     supplier_party_id 与本记录 supplier_party_id 一致，否则抛
     SUPPLIER_ITEM_INFO_RATE_TABLE_INVALID。

查询失败 / 目标行取不到（由 value_help strict 兜底存在性）一律 fail-open。
"""

import logging
from typing import Any, Dict, Optional

from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.uom_conversion_guard_service import (
    UomConversionGuardError,
    UomConversionGuardService,
)

logger = logging.getLogger(__name__)

RATE_TABLE_INVALID = 'SUPPLIER_ITEM_INFO_RATE_TABLE_INVALID'


class SupplierItemInfoGuardError(ValueError):
    """供应商物料信息写前守卫拒绝。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule


class SupplierItemInfoGuardService:
    """供应商物料信息写前校验。"""

    RATE_TABLE_TABLE = 'rate_tables'

    def __init__(self, data_source):
        self.ds = data_source

    def validate_write(self, data: Dict[str, Any]) -> None:
        if not isinstance(data, dict):
            return
        self._validate_purchase_uom(data)
        self._validate_rate_table(data)

    # ---------- 采购单位可换算（D11） ----------

    def _validate_purchase_uom(self, data: Dict[str, Any]) -> None:
        purchase_uom_id = data.get('purchase_uom_id')
        if purchase_uom_id in (None, ''):
            return
        item_id = data.get('item_id')
        if item_id in (None, ''):
            return  # 必填校验由框架承担
        try:
            UomConversionGuardService(self.ds).validate_item_purchase_uom(
                item_id, purchase_uom_id)
        except UomConversionGuardError as error:
            raise SupplierItemInfoGuardError(
                str(error), field_name='purchase_uom_id',
                rule='purchase_uom_incompatible')

    # ---------- rate_table 指针一致性（D3） ----------

    def _validate_rate_table(self, data: Dict[str, Any]) -> None:
        rate_table_id = data.get('rate_table_id')
        if rate_table_id in (None, ''):
            return
        row = self._fetch_rate_table(rate_table_id)
        if not row:
            return  # 目标行取不到 → 交由 value_help strict 存在性校验

        scope_bo = row.get('scope_bo')
        status = row.get('status')
        table_supplier = row.get('supplier_party_id')
        record_supplier = data.get('supplier_party_id')

        if str(scope_bo or '') != 'purchase_order':
            raise SupplierItemInfoGuardError(
                '默认采购价目表必须是采购价目表（scope_bo=purchase_order），'
                f'当前作用域为 {scope_bo}',
                field_name='rate_table_id', rule=RATE_TABLE_INVALID)
        if str(status or '') != 'approved':
            raise SupplierItemInfoGuardError(
                f'默认采购价目表未审批通过（status={status}），不能引用',
                field_name='rate_table_id', rule=RATE_TABLE_INVALID)
        if (record_supplier in (None, '')
                or str(table_supplier) != str(record_supplier)):
            raise SupplierItemInfoGuardError(
                '默认采购价目表的供应商与本记录供应商不一致，不能引用',
                field_name='rate_table_id', rule=RATE_TABLE_INVALID)

    def _fetch_rate_table(self, rate_table_id: Any) -> Optional[Dict[str, Any]]:
        try:
            rows = tenant_scoped_query(
                self.ds,
                "SELECT id, code, scope_bo, status, supplier_party_id"
                f" FROM {self.RATE_TABLE_TABLE} WHERE id = ? AND tenant_id = ?",
                [rate_table_id, int(current_tenant_id())])
        except Exception as error:  # 查询失败 / 旧库缺列 → fail-open
            logger.warning(
                '[supplier_item_info_guard] 读取价目表失败: %s', error)
            return None
        return dict(rows[0]) if rows else None
