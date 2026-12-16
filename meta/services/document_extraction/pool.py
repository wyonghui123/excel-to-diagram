# -*- coding: utf-8 -*-
"""发票池处置（M3 T3-3）。

唯一写入口：``finalize()`` 内调用一次 ``evaluate_disposition()`` 并写回
``disposition`` / ``disposition_reason`` / ``buyer_org_id`` / ``invoice_identity``；
其他模块只允许读这三列（plan S-03 / S-04 / S-08）。

处置口径（spec §4.4 / §6.3）：

- 非 CN 辖区 → ``unsupported`` + ``overseas_jurisdiction``（D-DE-26）
- 票种不在 P1 白名单 → ``unsupported`` + ``unsupported_subtype``（D-DE-22）
- 购买方税号命中我方组织且供应商唯一 → ``ap_draft``
- 购买方税号存在但未命中任何组织（非本组织）→ ``excluded`` + ``not_our_org``
- 其余（缺税号 / 多命中 / 供应商未匹配）→ ``pending``，留待人工
"""

import logging
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import tenant_condition
from meta.services.document_extraction import confidence as confidence_mod
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import identity, queue, resolvers

logger = logging.getLogger(__name__)

TABLE = 'attachment_extractions'
FIELD_TABLE = 'attachment_extraction_fields'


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


def header_values(ds: Any, extraction_id: int,
                  tenant_id: Optional[int]) -> Dict[str, Any]:
    """读取该抽取记录的票头字段现值（line_no=0）。"""
    clause, extra = tenant_condition(FIELD_TABLE, ds, tenant_id)
    sql = ("SELECT field_key, field_value FROM %s "
           "WHERE extraction_id = ? AND line_no = 0" % FIELD_TABLE)
    params: List[Any] = [extraction_id]
    if clause:
        sql += ' AND ' + clause
        params += extra
    values: Dict[str, Any] = {}
    for row in _fetch(ds, sql, tuple(params)):
        key = row.get('field_key')
        if key and key not in values:
            values[key] = row.get('field_value')
    return values


def evaluate_disposition(
    *,
    doc_subtype: Optional[str],
    jurisdiction: Optional[str],
    buyer_tax_no: Any,
    buyer: Dict[str, Any],
    supplier: Dict[str, Any],
) -> Dict[str, Any]:
    """纯函数：根据辖区 / 票种 / 税号解析结果给出处置。"""
    buyer_org_id = buyer.get('org_id')
    result = {
        'disposition': C.DISPOSITION_PENDING,
        'disposition_reason': None,
        'buyer_org_id': buyer_org_id,
    }

    if jurisdiction not in C.SUPPORTED_JURISDICTIONS:
        result['disposition'] = C.DISPOSITION_UNSUPPORTED
        result['disposition_reason'] = C.DISPOSITION_REASON_OVERSEAS
        return result

    if doc_subtype and doc_subtype not in C.SUPPORTED_DOC_SUBTYPES:
        result['disposition'] = C.DISPOSITION_UNSUPPORTED
        result['disposition_reason'] = C.DISPOSITION_REASON_UNSUPPORTED
        return result

    if buyer.get('status') == resolvers.STATUS_MULTIPLE:
        return result

    if buyer.get('status') != resolvers.STATUS_UNIQUE:
        # 有购买方税号却解析不到任何组织 ⇒ 非本组织发票
        if str(buyer_tax_no or '').strip():
            result['disposition'] = C.DISPOSITION_EXCLUDED
            result['disposition_reason'] = C.DISPOSITION_REASON_NOT_OUR_ORG
        return result

    if supplier.get('status') == resolvers.STATUS_UNIQUE:
        result['disposition'] = C.DISPOSITION_AP_DRAFT
    return result


def finalize(
    ds: Any,
    extraction_id: int,
    *,
    tenant_id: Optional[int] = None,
    jurisdiction: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """成功抽取后评估并写回处置（disposition 唯一写入口）。"""
    row = queue.get(ds, extraction_id)
    if row is None:
        return None

    tid = tenant_id if tenant_id is not None else row.get('tenant_id')
    values = header_values(ds, extraction_id, tid)
    jurisdiction = (jurisdiction or row.get('jurisdiction')
                    or C.JURISDICTION_CN)
    doc_subtype = row.get('doc_subtype') or values.get('invoice_subtype')

    invoice_identity = identity.build_invoice_identity(
        values.get('invoice_code'), values.get('supplier_invoice_no'))
    buyer = resolvers.resolve_org_by_tax_no(
        ds, values.get('buyer_tax_no'), tenant_id=tid)
    supplier = resolvers.resolve_supplier_by_tax_no(
        ds, values.get('supplier_tax_no'), tenant_id=tid)

    decision = evaluate_disposition(
        doc_subtype=doc_subtype,
        jurisdiction=jurisdiction,
        buyer_tax_no=values.get('buyer_tax_no'),
        buyer=buyer,
        supplier=supplier,
    )
    field_clause, field_extra = tenant_condition(FIELD_TABLE, ds, tid)
    field_sql = ("SELECT field_key, line_no, confidence FROM %s "
                 "WHERE extraction_id = ? AND line_no = 0" % FIELD_TABLE)
    field_params: List[Any] = [extraction_id]
    if field_clause:
        field_sql += ' AND ' + field_clause
        field_params += field_extra

    updates = {
        'invoice_identity': invoice_identity,
        'disposition': decision['disposition'],
        'disposition_reason': decision['disposition_reason'],
        'buyer_org_id': decision['buyer_org_id'],
        'confidence_avg': confidence_mod.compute_confidence(
            _fetch(ds, field_sql, tuple(field_params))),
    }
    ds.update(TABLE, extraction_id, updates)
    return updates