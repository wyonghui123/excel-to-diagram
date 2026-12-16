# -*- coding: utf-8 -*-
"""主数据解析（M3 T3-2）：税号 → 组织 / 供应商，以及币种 / 物料 / 单位。

口径（spec §6.1、D-DE-10、S-08 / S-09）：

- 税号唯一真源 = ``party_tax_registrations.registration_number``（C-06），
  不允许用名称模糊匹配，也不允许读不存在的 ``party.tax_no``。
- 每个解析器返回 **0 / 1 / 多命中三态**；多命中一律留空，不猜测。
- 供应商链路：税号 → ``parties`` → ``party_relations(role='vendor')``
  → ``vendor_accounts``；只有唯一命中才回填 id。
"""

from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import tenant_condition

STATUS_NONE = 'none'
STATUS_UNIQUE = 'unique'
STATUS_MULTIPLE = 'multiple'

TABLE_TAX = 'party_tax_registrations'
TABLE_PARTY = 'parties'
TABLE_RELATION = 'party_relations'
TABLE_VENDOR_ACCOUNT = 'vendor_accounts'
TABLE_CURRENCY = 'currencies'
TABLE_ITEM = 'items'
TABLE_UOM = 'uoms'


def _fetch(ds: Any, sql: str, params: tuple) -> List[Dict[str, Any]]:
    cursor = ds.execute(sql, params)
    try:
        rows = cursor.fetchall()
        columns = [item[0] for item in (cursor.description or [])]
    finally:
        close = getattr(cursor, 'close', None)
        if callable(close):
            close()
    return [dict(zip(columns, row)) for row in rows]


def _tenant_scope(table: str, ds: Any, tenant_id: Optional[int],
                  prefix: str = '') -> tuple:
    clause, params = tenant_condition(table, ds, tenant_id, column_prefix=prefix)
    if not clause:
        return '', []
    return ' AND ' + clause, list(params)


def _normalize_tax_no(value: Any) -> str:
    """税号归一化：复用发票号归一化（全角/空格/连字符/大小写）。"""
    from meta.services.document_text_normalize import (
        normalize_supplier_invoice_no,
    )
    return normalize_supplier_invoice_no(value)


def _tax_party_ids(ds: Any, tax_no: Any,
                   tenant_id: Optional[int]) -> List[int]:
    normalized = _normalize_tax_no(tax_no)
    if not normalized:
        return []
    scope, params = _tenant_scope(TABLE_TAX, ds, tenant_id, prefix='t.')
    sql = (
        "SELECT t.party_id FROM party_tax_registrations t "
        "WHERE t.registration_number = ? AND t.status = 'active'" + scope
    )
    rows = _fetch(ds, sql, (normalized, *params))
    return sorted({int(row['party_id']) for row in rows
                   if row.get('party_id') is not None})


def _party_rows(ds: Any, party_ids: List[int], extra_where: str,
                tenant_id: Optional[int]) -> List[Dict[str, Any]]:
    if not party_ids:
        return []
    placeholders = ','.join('?' for _ in party_ids)
    scope, params = _tenant_scope(TABLE_PARTY, ds, tenant_id, prefix='p.')
    sql = (
        "SELECT p.id, p.org_id FROM parties p "
        "WHERE p.id IN (%s) AND p.status = 'active'%s%s"
        % (placeholders, extra_where, scope)
    )
    return _fetch(ds, sql, (*party_ids, *params))


def resolve_org_by_tax_no(
    ds: Any,
    tax_no: Any,
    *,
    tenant_id: Optional[int] = None,
) -> Dict[str, Any]:
    """购买方税号 → 内部组织；0/1/多命中三态（S-08）。"""
    result = {
        'status': STATUS_NONE,
        'org_id': None,
        'party_id': None,
        'candidates': [],
    }
    party_ids = _tax_party_ids(ds, tax_no, tenant_id)
    if not party_ids:
        return result

    matched = _party_rows(
        ds, party_ids, " AND p.source = 'org' AND p.org_id IS NOT NULL",
        tenant_id,
    )
    org_ids = sorted({int(row['org_id']) for row in matched
                      if row.get('org_id') is not None})
    if not org_ids:
        # 税号命中伙伴但不是我方组织 ⇒ 调用方据此判 excluded
        return result
    if len(org_ids) > 1:
        result['status'] = STATUS_MULTIPLE
        result['candidates'] = org_ids
        return result

    result['status'] = STATUS_UNIQUE
    result['org_id'] = org_ids[0]
    result['candidates'] = org_ids
    if len(matched) == 1:
        result['party_id'] = int(matched[0]['id'])
    return result


def resolve_supplier_by_tax_no(
    ds: Any,
    tax_no: Any,
    *,
    tenant_id: Optional[int] = None,
) -> Dict[str, Any]:
    """供应商税号 → ``supplier_party_id`` / ``supplier_account_id``（S-09）。"""
    result = {
        'status': STATUS_NONE,
        'supplier_party_id': None,
        'supplier_account_id': None,
        'candidates': [],
    }
    party_ids = _tax_party_ids(ds, tax_no, tenant_id)
    if not party_ids:
        return result

    matched = _party_rows(
        ds, party_ids, " AND (p.source IS NULL OR p.source <> 'org')",
        tenant_id,
    )
    partner_ids = sorted({int(row['id']) for row in matched
                          if row.get('id') is not None})
    if not partner_ids:
        return result
    if len(partner_ids) > 1:
        result['status'] = STATUS_MULTIPLE
        result['candidates'] = partner_ids
        return result

    party_id = partner_ids[0]
    result['supplier_party_id'] = party_id

    scope, params = _tenant_scope(TABLE_RELATION, ds, tenant_id, prefix='pr.')
    va_scope, va_params = _tenant_scope(
        TABLE_VENDOR_ACCOUNT, ds, tenant_id, prefix='va.')
    sql = (
        "SELECT va.id FROM vendor_accounts va "
        "JOIN party_relations pr ON pr.id = va.relation_id "
        "WHERE pr.party2_id = ? AND pr.role = 'vendor' "
        "AND pr.status = 'active'" + scope + va_scope
    )
    rows = _fetch(ds, sql, (party_id, *params, *va_params))
    account_ids = sorted({int(row['id']) for row in rows
                          if row.get('id') is not None})
    if len(account_ids) == 1:
        result['status'] = STATUS_UNIQUE
        result['supplier_account_id'] = account_ids[0]
    elif len(account_ids) > 1:
        result['status'] = STATUS_MULTIPLE
    result['candidates'] = account_ids or [party_id]
    return result


def _resolve_single(ds: Any, table: str, column: str, value: Any,
                    tenant_id: Optional[int]) -> Optional[int]:
    text = str(value or '').strip()
    if not text:
        return None
    scope, params = _tenant_scope(table, ds, tenant_id, prefix='t.')
    sql = (
        "SELECT t.id FROM %s t WHERE UPPER(t.%s) = ? AND t.status = 'active'%s"
        % (table, column, scope)
    )
    rows = _fetch(ds, sql, (text.upper(), *params))
    ids = sorted({int(row['id']) for row in rows if row.get('id') is not None})
    return ids[0] if len(ids) == 1 else None


def resolve_currency(ds: Any, code: Any, *,
                     tenant_id: Optional[int] = None) -> Optional[int]:
    """币种代码（CNY / USD…）→ id；多命中留空。"""
    return _resolve_single(ds, TABLE_CURRENCY, 'code', code, tenant_id)


def resolve_uom(ds: Any, code: Any, *,
                tenant_id: Optional[int] = None) -> Optional[int]:
    """计量单位代码 → id；多命中留空。"""
    return _resolve_single(ds, TABLE_UOM, 'code', code, tenant_id)


def resolve_item(ds: Any, *, code: Any = None, name: Any = None,
                 tenant_id: Optional[int] = None) -> Optional[int]:
    """物料：先按编码精确匹配，未命中再按名称精确匹配；多命中留空。"""
    item_id = _resolve_single(ds, TABLE_ITEM, 'code', code, tenant_id)
    if item_id is not None:
        return item_id
    return _resolve_single(ds, TABLE_ITEM, 'name', name, tenant_id)