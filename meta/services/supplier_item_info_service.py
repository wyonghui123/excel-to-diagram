# -*- coding: utf-8 -*-
"""供应商物料信息只读解析（D12）。

依据: docs/specs/spec-scm-sales-master-data-2026-12-19.md §3.2.3

解析口径：
  - 过滤 status='active' + supplier_party_id + item_id（supplier_account_id 不进键，D5/D12）；
  - 有效期按业务日期（含当日）：(valid_from 为空或 <= on_date) 且 (valid_to 为空或 >= on_date)；
  - 采购组织优先级：精确 purchase_org_id 优先于空值（全组织通用），仅在最高优先级集合内取数；
  - 同优先级命中 > 1 条 → fail-closed 抛 SupplierItemInfoConflictError（不静默取 id 最大）。

P2 再由请购 / 采购订单 / 寻源接入本解析；P1 只提供只读契约，不改任何单据行为（D9）。
"""

from datetime import date
from typing import Any, Dict, Optional

from meta.core.tenant_sql_guard import tenant_condition, tenant_scoped_query

TABLE = 'supplier_item_infos'
CONFLICT_CODE = 'SUPPLIER_ITEM_INFO_CONFLICT'

_RESULT_FIELDS = (
    'id', 'code', 'supplier_party_id', 'supplier_account_id', 'item_id',
    'purchase_org_id', 'purchase_uom_id', 'lead_time_days', 'min_order_qty',
    'order_multiple', 'rate_table_id', 'valid_from', 'valid_to', 'status',
)


class SupplierItemInfoConflictError(ValueError):
    """同优先级命中多条启用有效记录（fail-closed）。"""

    def __init__(self, message: str, rule: str = CONFLICT_CODE):
        super().__init__(message)
        self.rule = rule
        self.code = CONFLICT_CODE


class SupplierItemInfoService:
    """供应商-物料采购信息记录的只读解析。"""

    @staticmethod
    def resolve(ds, *, supplier_party_id: Any, item_id: Any,
                purchase_org_id: Any = None, on_date: Any = None,
                tenant_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """按供应商+物料+组织+业务日期解析唯一启用记录；无记录返回 None。"""
        if supplier_party_id in (None, '') or item_id in (None, ''):
            return None

        business_date = _normalize_date(on_date)
        columns = ', '.join(_RESULT_FIELDS)
        sql = (
            "SELECT {columns} FROM {table} "
            "WHERE supplier_party_id = ? AND item_id = ? AND status = 'active' "
            "AND (valid_from IS NULL OR valid_from = '' OR valid_from <= ?) "
            "AND (valid_to IS NULL OR valid_to = '' OR valid_to >= ?)"
        ).format(columns=columns, table=TABLE)
        params = [supplier_party_id, item_id,
                  business_date + ' 23:59:59', business_date]

        clause, tenant_params = tenant_condition(
            TABLE, ds, tenant_id=tenant_id)
        if clause:
            sql += ' AND ' + clause
            params.extend(tenant_params)

        rows = tenant_scoped_query(ds, sql, params, tenant_id=tenant_id) or []
        if not rows:
            return None

        rows = [dict(row) for row in rows]
        has_org = purchase_org_id not in (None, '')
        exact = [row for row in rows
                 if has_org and str(row.get('purchase_org_id')) == str(purchase_org_id)]
        candidates = exact if exact else [
            row for row in rows if row.get('purchase_org_id') in (None, '')]

        if not candidates:
            return None
        if len(candidates) > 1:
            raise SupplierItemInfoConflictError(
                '供应商 {supplier} + 物料 {item} 在组织范围 {org} 命中 {count} 条'
                '启用有效记录，无法唯一解析（请收窄有效期或停用重复记录）'.format(
                    supplier=supplier_party_id, item=item_id,
                    org=purchase_org_id if has_org else '全组织通用',
                    count=len(candidates)))
        return {field: candidates[0].get(field) for field in _RESULT_FIELDS}


def _normalize_date(value: Any) -> str:
    """业务日期归一为 YYYY-MM-DD；缺省取当天。"""
    if value in (None, ''):
        return date.today().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    return text[:10] if len(text) >= 10 else text
