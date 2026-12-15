# -*- coding: utf-8 -*-
"""零售 D11 · R5 退货处置 / 退款支付薄适配（D-R82 / D-R84 / D-R90）。

口径:
  · 处置映射唯一实现：``restock → receipts(unrestricted)``、
    ``repair → receipts(inspection)``、``scrap / return_to_vendor → inventory_issues``、
    ``return_to_customer / none → 不出单``（D-R84）；
  · 幂等键 = ``(source_doc_type='retail_return', source_doc_id=return_id,
    source_line_id=return_line_id)``：表头按 ``(source_doc_type, source_doc_id)``
    命中即回放，不产生第二笔库存单据；
  · **不写余额、不写成本**（D-R90）：库存事实只来自既有 ``receipts`` /
    ``inventory_issues``；成本归成本域；
  · 退款支付行 1:N 挂 ``retail_payments(direction='out', retail_return_id,
    original_payment_id, tender_type)``，不重复建支付表（D-R82）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.coercion import now_str
from meta.services.retail_common import tenant_id

SOURCE_DOC_TYPE = 'retail_return'

RECEIPT_TABLE = 'receipts'
RECEIPT_LINE_TABLE = 'receipt_lines'
ISSUE_TABLE = 'inventory_issues'
ISSUE_LINE_TABLE = 'inventory_issue_lines'
PAYMENT_TABLE = 'retail_payments'

ISSUE_TYPE = 'other_issue'
CHARGE_BASIS = 'inventory'

#: 处置 → 单据 / 目标库存状态（其余两档不出单）
DISPOSITION_RECEIPT = {
    'restock': 'unrestricted',
    'repair': 'inspection',
}
DISPOSITION_ISSUE = frozenset({'scrap', 'return_to_vendor'})
DISPOSITION_NO_DOC = frozenset({'return_to_customer', 'none'})
ALL_DISPOSITIONS = frozenset(
    list(DISPOSITION_RECEIPT) + list(DISPOSITION_ISSUE)
    + list(DISPOSITION_NO_DOC))


def _store_org(data_source: Any, store_id: Any) -> Any:
    try:
        rows = data_source.query(
            'SELECT org_id FROM locations WHERE id = ? AND tenant_id = ?',
            [store_id, tenant_id()])
    except Exception:  # noqa: BLE001 - 精简夹具缺表
        return None
    return rows[0].get('org_id') if rows else None


def _find_doc(data_source: Any, table: str, return_id: Any) -> Optional[Dict[str, Any]]:
    try:
        rows = data_source.query(
            'SELECT * FROM %s WHERE source_doc_type = ? AND source_doc_id = ? '
            'AND tenant_id = ? ORDER BY id LIMIT 1' % table,
            [SOURCE_DOC_TYPE, return_id, tenant_id()])
    except Exception:  # noqa: BLE001 - 夹具缺表
        return None
    return dict(rows[0]) if rows else None


def _next_no(prefix: str, return_row: Dict[str, Any]) -> str:
    return '%s-%s-%s' % (prefix, return_row.get('id'),
                         str(return_row.get('return_no') or '')[-12:])


def _create_receipt(data_source: Any, return_row: Dict[str, Any],
                    line_row: Dict[str, Any], stock_status: str,
                    actor: Optional[str]) -> Dict[str, Any]:
    """建 ``receipts`` 草稿（头 + 行）；目标库存状态落 remark 供过账消费。"""
    stamp = now_str()
    existing = _find_doc(data_source, RECEIPT_TABLE, return_row.get('id'))
    if existing:
        return {'doc_type': 'receipt', 'doc_id': existing.get('id'),
                'doc_no': existing.get('receipt_no'),
                'stock_status': stock_status, 'duplicate': True}
    receipt_no = _next_no('RTIN', return_row)
    header = {
        'receipt_no': receipt_no,
        'receipt_date': return_row.get('business_date'),
        'source_doc_type': SOURCE_DOC_TYPE,
        'source_doc_id': return_row.get('id'),
        'source_doc_no': return_row.get('return_no'),
        'org_id': _store_org(data_source, return_row.get('store_id')),
        'deliver_to_location_id': return_row.get('store_id'),
        'received_by': actor,
        'status': 'draft',
        'remark': '[retail_return disposition=%s stock_status=%s] 退货回库单 %s'
                  % (line_row.get('inventory_disposition'), stock_status,
                     return_row.get('return_no') or ''),
        'created_by': actor,
        'created_at': stamp,
        'updated_at': stamp,
        'tenant_id': tenant_id(),
    }
    receipt_id = data_source.insert(RECEIPT_TABLE, header)
    data_source.insert(RECEIPT_LINE_TABLE, {
        'receipt_id': receipt_id,
        'line_no': str(line_row.get('line_no') or 1),
        'source_line_id': line_row.get('id'),
        'item_id': line_row.get('item_id'),
        'uom_id': line_row.get('uom_id'),
        'qty_received': abs(float(line_row.get('quantity') or 0)),
        'status': 'draft',
        'created_by': actor,
        'created_at': stamp,
        'updated_at': stamp,
        'tenant_id': tenant_id(),
    })
    return {'doc_type': 'receipt', 'doc_id': receipt_id, 'doc_no': receipt_no,
            'stock_status': stock_status, 'duplicate': False}


def _create_issue(data_source: Any, return_row: Dict[str, Any],
                  line_row: Dict[str, Any], actor: Optional[str]) -> Dict[str, Any]:
    """建 ``inventory_issues`` 草稿（头 + 行）：报损 / 退回供应商不出可售。"""
    stamp = now_str()
    existing = _find_doc(data_source, ISSUE_TABLE, return_row.get('id'))
    if existing:
        return {'doc_type': 'inventory_issue', 'doc_id': existing.get('id'),
                'doc_no': existing.get('issue_no'), 'stock_status': 'blocked',
                'duplicate': True}
    issue_no = _next_no('RTOUT', return_row)
    header = {
        'issue_no': issue_no,
        'issue_date': return_row.get('business_date'),
        'org_id': _store_org(data_source, return_row.get('store_id')),
        'location_id': return_row.get('store_id'),
        'issue_type': ISSUE_TYPE,
        'source_doc_type': SOURCE_DOC_TYPE,
        'source_doc_id': return_row.get('id'),
        'requested_by': actor,
        'status': 'draft',
        'version': 0,
        'remark': '[retail_return disposition=%s stock_status=blocked] 退货处置出库 %s'
                  % (line_row.get('inventory_disposition'),
                     return_row.get('return_no') or ''),
        'created_by': actor,
        'created_at': stamp,
        'updated_at': stamp,
        'tenant_id': tenant_id(),
    }
    issue_id = data_source.insert(ISSUE_TABLE, header)
    data_source.insert(ISSUE_LINE_TABLE, {
        'inventory_issue_id': issue_id,
        'line_no': line_row.get('line_no') or 1,
        'item_id': line_row.get('item_id'),
        'uom_id': line_row.get('uom_id'),
        'qty': abs(float(line_row.get('quantity') or 0)),
        'from_location_id': return_row.get('store_id'),
        'charge_basis': CHARGE_BASIS,
        'line_status': 'draft',
        'issued_qty': 0,
        'created_at': stamp,
        'updated_at': stamp,
        'tenant_id': tenant_id(),
    })
    return {'doc_type': 'inventory_issue', 'doc_id': issue_id, 'doc_no': issue_no,
            'stock_status': 'blocked', 'duplicate': False}


def post_disposition(data_source: Any, return_row: Dict[str, Any],
                     line_row: Dict[str, Any],
                     actor: Optional[str] = None) -> Dict[str, Any]:
    """单行处置映射（唯一实现，D-R84）；返回单据引用，幂等。"""
    disposition = str(line_row.get('inventory_disposition') or '').strip()
    if disposition not in ALL_DISPOSITIONS:
        raise ValueError('非法库存处置: %r' % disposition)
    if disposition in DISPOSITION_NO_DOC:
        return {'doc_type': None, 'doc_id': None, 'doc_no': None,
                'stock_status': None, 'disposition': disposition,
                'duplicate': False, 'skipped': True}
    if disposition in DISPOSITION_RECEIPT:
        ref = _create_receipt(data_source, return_row, line_row,
                              DISPOSITION_RECEIPT[disposition], actor)
    else:
        ref = _create_issue(data_source, return_row, line_row, actor)
    ref['disposition'] = disposition
    ref['skipped'] = False
    return ref


def reverse_disposition(data_source: Any, original_return_id: Any,
                        reversal_return: Dict[str, Any],
                        actor: Optional[str] = None) -> List[Dict[str, Any]]:
    """冲正原退货单的库存单据（标记 reversed，不新建第二笔事实）。"""
    refs: List[Dict[str, Any]] = []
    stamp = now_str()
    for table, status_col, no_col in (
            (RECEIPT_TABLE, 'status', 'receipt_no'),
            (ISSUE_TABLE, 'status', 'issue_no')):
        existing = _find_doc(data_source, table, original_return_id)
        if not existing:
            continue
        payload = {'status': 'reversed', 'updated_at': stamp}
        if table == RECEIPT_TABLE:
            data_source.update(RECEIPT_TABLE, existing.get('id'), payload)
        else:
            data_source.update(ISSUE_TABLE, existing.get('id'), payload)
        refs.append({
            'doc_type': 'receipt' if table == RECEIPT_TABLE
                        else 'inventory_issue',
            'doc_id': existing.get('id'),
            'doc_no': existing.get(no_col),
            'stock_status': 'blocked' if table == ISSUE_TABLE else 'reversed',
            'reversed': True,
        })
    return refs


def find_existing_payments(data_source: Any,
                           return_id: Any) -> List[Dict[str, Any]]:
    try:
        rows = data_source.query(
            "SELECT * FROM %s WHERE retail_return_id = ? AND direction = 'out' "
            "AND status = 'registered' AND tenant_id = ? ORDER BY line_no, id"
            % PAYMENT_TABLE, [return_id, tenant_id()])
    except Exception:  # noqa: BLE001 - 夹具缺表
        return []
    return [dict(row) for row in rows]


def record_refund_payments(data_source: Any, return_row: Dict[str, Any],
                           payments: List[Dict[str, Any]],
                           actor: Optional[str] = None) -> List[int]:
    """写退款支付行（1:N，幂等）；已存在直接回放原 id。"""
    existing = find_existing_payments(data_source, return_row.get('id'))
    if existing:
        return [row.get('id') for row in existing]
    stamp = now_str()
    ids: List[int] = []
    for index, payment in enumerate(payments or [], start=1):
        payment_id = data_source.insert(PAYMENT_TABLE, {
            'transaction_id': None,
            'line_no': index,
            'direction': 'out',
            'tender_type': payment.get('tender_type'),
            'amount': float(payment.get('amount') or 0),
            'external_ref': payment.get('external_ref'),
            'status': 'registered',
            'authorized_at': None,
            'captured_at': None,
            'original_payment_id': payment.get('original_payment_id'),
            'retail_return_id': return_row.get('id'),
            'created_at': stamp,
            'created_by': actor,
            'tenant_id': tenant_id(),
        })
        ids.append(payment_id)
    return ids
