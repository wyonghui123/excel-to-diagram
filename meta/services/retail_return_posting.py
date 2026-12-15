# -*- coding: utf-8 -*-
"""零售 D11 · R5 退货处置 / 退款支付薄适配（D-R82 / D-R84 / D-R90 / §12.7.14）。

口径:
  · 处置映射唯一实现：``restock → 回库(unrestricted)``、
    ``repair → 回库(inspection)``、``scrap / return_to_vendor → 出库(blocked)``、
    ``return_to_customer / none → 不出单``（D-R84）；
  · 落账走元数据物理写锚点（D-R91）：回库写 ``deliveries`` + ``delivery_lines``
    （doc_type='retail_return'，receipts / receipt_lines 只读视图自动投影），
    报损写 ``inventory_issues`` + ``inventory_issue_lines``；不写只读视图；
  · 目标库存状态结构化落 ``target_stock_status``（D-R92），禁止编码在 remark；
  · 表头按 ``(source_doc_type, source_doc_id)`` 唯一、明细按 ``source_line_id``
    行级幂等（D-R93）：同一退货单的多行合并进同一表头，逐行不丢；
  · 冲正（D-R91）：草稿单据置 ``cancelled``（原单保留），已过账单据拒绝直接改状态；
  · **不写余额、不写成本**（D-R90）：库存事实只来自既有入库 / 出库单据；成本归成本域；
  · 退款支付行 1:N 挂 ``retail_payments(direction='out', retail_return_id,
    original_payment_id, tender_type)``，不重复建支付表（D-R82）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from meta.core.coercion import now_str
from meta.services.retail_common import tenant_id

SOURCE_DOC_TYPE = 'retail_return'

RECEIPT_HEADER_TABLE = 'deliveries'
RECEIPT_LINE_TABLE = 'delivery_lines'
RECEIPT_DOC_TYPE = 'retail_return'
ISSUE_TABLE = 'inventory_issues'
ISSUE_LINE_TABLE = 'inventory_issue_lines'
PAYMENT_TABLE = 'retail_payments'

ISSUE_TYPE = 'other_issue'
CHARGE_BASIS = 'inventory'
BLOCKED_STOCK_STATUS = 'blocked'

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

CANCELLABLE_STATUSES = frozenset({'draft', 'released', 'shipped', 'arrived'})


def _store_org(data_source: Any, store_id: Any) -> Any:
    try:
        rows = data_source.query(
            'SELECT org_id FROM locations WHERE id = ? AND tenant_id = ?',
            [store_id, tenant_id()])
    except Exception:  # noqa: BLE001 - 精简夹具缺表
        return None
    return rows[0].get('org_id') if rows else None


def _query_one(data_source: Any, sql: str, params: List[Any]) -> Optional[Dict[str, Any]]:
    try:
        rows = data_source.query(sql, params)
    except Exception:  # noqa: BLE001 - 夹具缺表
        return None
    return dict(rows[0]) if rows else None


def _find_doc(data_source: Any, table: str, return_id: Any) -> Optional[Dict[str, Any]]:
    """按业务单头查未取消的库存单据表头（表头级唯一，D-R93）。"""
    clauses = ['source_doc_type = ?', 'source_doc_id = ?', 'tenant_id = ?']
    params: List[Any] = [SOURCE_DOC_TYPE, return_id, tenant_id()]
    if table == RECEIPT_HEADER_TABLE:
        clauses.append('doc_type = ?')
        params.append(RECEIPT_DOC_TYPE)
    sql = ('SELECT * FROM %s WHERE %s '
           "AND COALESCE(status, '') <> 'cancelled' ORDER BY id LIMIT 1"
           % (table, ' AND '.join(clauses)))
    return _query_one(data_source, sql, params)


def _find_line(data_source: Any, table: str, header_col: str,
               header_id: Any, source_line_id: Any) -> Optional[Dict[str, Any]]:
    """按明细 source_line_id 查既有行（行级幂等，D-R93）。"""
    if not source_line_id:
        return None
    return _query_one(
        data_source,
        'SELECT * FROM %s WHERE %s = ? AND source_line_id = ? '
        'AND tenant_id = ? ORDER BY id LIMIT 1'
        % (table, header_col),
        [header_id, source_line_id, tenant_id()])


def _next_line_no(data_source: Any, table: str, header_col: str,
                  header_id: Any) -> int:
    row = _query_one(
        data_source,
        'SELECT COALESCE(MAX(line_no), 0) + 1 AS next_no FROM %s WHERE %s = ?'
        % (table, header_col), [header_id]) or {}
    return int(row.get('next_no') or 1)


def _next_no(prefix: str, return_row: Dict[str, Any]) -> str:
    return '%s-%s-%s' % (prefix, return_row.get('id'),
                         str(return_row.get('return_no') or '')[-12:])


def _ensure_receipt_header(data_source: Any, return_row: Dict[str, Any],
                           actor: Optional[str]) -> Tuple[Dict[str, Any], bool]:
    existing = _find_doc(data_source, RECEIPT_HEADER_TABLE, return_row.get('id'))
    if existing:
        return existing, True
    stamp = now_str()
    header = {
        'delivery_no': _next_no('RTIN', return_row),
        'doc_type': RECEIPT_DOC_TYPE,
        'direction': 'inbound',
        'document_category': 'return',
        'source_doc_type': SOURCE_DOC_TYPE,
        'source_doc_id': return_row.get('id'),
        'source_doc_no': return_row.get('return_no'),
        'org_id': _store_org(data_source, return_row.get('store_id')),
        'to_location_id': return_row.get('store_id'),
        'planned_date': return_row.get('business_date'),
        'received_by': actor,
        'status': 'draft',
        'remark': '零售退货回库单 %s' % (return_row.get('return_no') or ''),
        'created_by': actor,
        'created_at': stamp,
        'updated_at': stamp,
        'tenant_id': tenant_id(),
    }
    header_id = data_source.insert(RECEIPT_HEADER_TABLE, header)
    return dict(header, id=header_id), False


def _create_receipt_line(data_source: Any, return_row: Dict[str, Any],
                         line_row: Dict[str, Any], stock_status: str,
                         actor: Optional[str]) -> Dict[str, Any]:
    """回库行落 ``delivery_lines``（目标库存状态结构化，行级幂等）。"""
    header, header_existed = _ensure_receipt_header(
        data_source, return_row, actor)
    delivery_id = header.get('id')
    source_line_id = line_row.get('id')
    existing_line = _find_line(
        data_source, RECEIPT_LINE_TABLE, 'delivery_id', delivery_id,
        source_line_id)
    if existing_line:
        return {'doc_type': 'receipt', 'doc_id': delivery_id,
                'doc_no': header.get('delivery_no'),
                'stock_status': existing_line.get('target_stock_status')
                or stock_status,
                'duplicate': True, 'header_duplicate': header_existed}
    stamp = now_str()
    qty = abs(float(line_row.get('quantity') or 0))
    line_no = _next_line_no(data_source, RECEIPT_LINE_TABLE, 'delivery_id',
                            delivery_id)
    data_source.insert(RECEIPT_LINE_TABLE, {
        'delivery_id': delivery_id,
        'line_no': line_no,
        'source_line_id': source_line_id,
        'item_id': line_row.get('item_id'),
        'uom_id': line_row.get('uom_id'),
        'planned_qty': qty,
        'arrived_qty': qty,
        'status': 'draft',
        'target_stock_status': stock_status,
        'created_by': actor,
        'created_at': stamp,
        'updated_at': stamp,
        'tenant_id': tenant_id(),
    })
    return {'doc_type': 'receipt', 'doc_id': delivery_id,
            'doc_no': header.get('delivery_no'),
            'stock_status': stock_status,
            'duplicate': False,
            'header_duplicate': header_existed}


def _ensure_issue_header(data_source: Any, return_row: Dict[str, Any],
                         actor: Optional[str]) -> Tuple[Dict[str, Any], bool]:
    existing = _find_doc(data_source, ISSUE_TABLE, return_row.get('id'))
    if existing:
        return existing, True
    stamp = now_str()
    header = {
        'issue_no': _next_no('RTOUT', return_row),
        'issue_date': return_row.get('business_date'),
        'org_id': _store_org(data_source, return_row.get('store_id')),
        'location_id': return_row.get('store_id'),
        'issue_type': ISSUE_TYPE,
        'source_doc_type': SOURCE_DOC_TYPE,
        'source_doc_id': return_row.get('id'),
        'requested_by': actor,
        'status': 'draft',
        'version': 0,
        'remark': '退货处置出库 %s' % (return_row.get('return_no') or ''),
        'created_by': actor,
        'created_at': stamp,
        'updated_at': stamp,
        'tenant_id': tenant_id(),
    }
    header_id = data_source.insert(ISSUE_TABLE, header)
    return dict(header, id=header_id), False


def _create_issue_line(data_source: Any, return_row: Dict[str, Any],
                       line_row: Dict[str, Any],
                       actor: Optional[str]) -> Dict[str, Any]:
    """报损 / 退回供应商行落 ``inventory_issue_lines``（行级幂等）。"""
    header, header_existed = _ensure_issue_header(
        data_source, return_row, actor)
    issue_id = header.get('id')
    source_line_id = line_row.get('id')
    existing_line = _find_line(
        data_source, ISSUE_LINE_TABLE, 'inventory_issue_id', issue_id,
        source_line_id)
    if existing_line:
        return {'doc_type': 'inventory_issue', 'doc_id': issue_id,
                'doc_no': header.get('issue_no'),
                'stock_status': existing_line.get('target_stock_status')
                or BLOCKED_STOCK_STATUS,
                'duplicate': True, 'header_duplicate': header_existed}
    stamp = now_str()
    line_no = _next_line_no(data_source, ISSUE_LINE_TABLE,
                            'inventory_issue_id', issue_id)
    data_source.insert(ISSUE_LINE_TABLE, {
        'inventory_issue_id': issue_id,
        'line_no': line_no,
        'source_line_id': source_line_id,
        'item_id': line_row.get('item_id'),
        'uom_id': line_row.get('uom_id'),
        'qty': abs(float(line_row.get('quantity') or 0)),
        'from_location_id': return_row.get('store_id'),
        'charge_basis': CHARGE_BASIS,
        'line_status': 'draft',
        'issued_qty': 0,
        'target_stock_status': BLOCKED_STOCK_STATUS,
        'created_at': stamp,
        'updated_at': stamp,
        'tenant_id': tenant_id(),
    })
    return {'doc_type': 'inventory_issue', 'doc_id': issue_id,
            'doc_no': header.get('issue_no'),
            'stock_status': BLOCKED_STOCK_STATUS,
            'duplicate': False, 'header_duplicate': header_existed}


def post_disposition(data_source: Any, return_row: Dict[str, Any],
                     line_row: Dict[str, Any],
                     actor: Optional[str] = None) -> Dict[str, Any]:
    """单行处置映射（唯一实现，D-R84）；返回单据引用，行级幂等。"""
    disposition = str(line_row.get('inventory_disposition') or '').strip()
    if disposition not in ALL_DISPOSITIONS:
        raise ValueError('非法库存处置: %r' % disposition)
    if disposition in DISPOSITION_NO_DOC:
        return {'doc_type': None, 'doc_id': None, 'doc_no': None,
                'stock_status': None, 'disposition': disposition,
                'duplicate': False, 'skipped': True}
    if disposition in DISPOSITION_RECEIPT:
        ref = _create_receipt_line(data_source, return_row, line_row,
                                   DISPOSITION_RECEIPT[disposition], actor)
    else:
        ref = _create_issue_line(data_source, return_row, line_row, actor)
    ref['disposition'] = disposition
    ref['skipped'] = False
    return ref


def _cancel_doc(data_source: Any, table: str, doc: Dict[str, Any],
                stamp: str) -> None:
    status = str(doc.get('status') or 'draft').strip()
    if status not in CANCELLABLE_STATUSES:
        raise ValueError(
            '库存单据 %s(id=%s) 已处于 %s，须走库存域冲销（D-R91）'
            % (table, doc.get('id'), status))
    payload: Dict[str, Any] = {'status': 'cancelled', 'updated_at': stamp}
    if table == RECEIPT_HEADER_TABLE:
        payload['cancelled_at'] = stamp
    data_source.update(table, doc.get('id'), payload)


def reverse_disposition(data_source: Any, original_return_id: Any,
                        reversal_return: Dict[str, Any],
                        actor: Optional[str] = None) -> List[Dict[str, Any]]:
    """冲正原退货单的库存单据（草稿取消，不新建第二笔事实，D-R91）。"""
    refs: List[Dict[str, Any]] = []
    stamp = now_str()
    for table, doc_type, no_col in (
            (RECEIPT_HEADER_TABLE, 'receipt', 'delivery_no'),
            (ISSUE_TABLE, 'inventory_issue', 'issue_no')):
        existing = _find_doc(data_source, table, original_return_id)
        if not existing:
            continue
        _cancel_doc(data_source, table, existing, stamp)
        refs.append({
            'doc_type': doc_type,
            'doc_id': existing.get('id'),
            'doc_no': existing.get(no_col),
            'stock_status': None,
            'reversed': True,
            'duplicate': False,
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
