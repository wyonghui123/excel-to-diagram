# -*- coding: utf-8 -*-
"""单据业务指纹（compute_source_fingerprint v1）—— 日志/特批唯一复用口径。

指纹只覆盖业务字段：
  doc_type / id / customer_account_id / sales_org_id / currency_id /
  带符号 gross_amount / 行与来源关系摘要
明确排除（不参与计算，因此流程变化/重审/改状态不会改变指纹）：
  action / status / approval_status / updated_at
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.customer_credit.common import to_dec, q4_str

FINGERPRINT_VERSION = 'v1'

_SOURCE_DOC_TYPE_ALIASES = {
    'sales_order': 'sales_order',
    'customer_invoice': 'customer_invoice',
}


def _norm_int(value: Any) -> Optional[int]:
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _norm_line(line: Dict[str, Any]) -> Dict[str, str]:
    return {
        'id': '' if line.get('id') in (None, '') else str(line.get('id')),
        'gross_amount': q4_str(line.get('gross_amount') or 0),
        'source_doc_type': str(line.get('source_doc_type') or ''),
        'source_doc_id': '' if line.get('source_doc_id') in (None, '')
                          else str(line.get('source_doc_id')),
        'source_line_id': '' if line.get('source_line_id') in (None, '')
                           else str(line.get('source_line_id')),
    }


def compute_source_fingerprint(source_doc: Dict[str, Any]) -> str:
    """唯一指纹函数：输入单据业务事实（dict），输出 sha256 hex。

    source_doc 约定键：
      doc_type 或 source_doc_type: 'sales_order' | 'customer_invoice'
      id / source_doc_id
      customer_account_id, sales_org_id, currency_id
      gross_amount（带符号）, direction（可选）, document_category（可选）
      lines: [{id, gross_amount, source_doc_type, source_doc_id, source_line_id}]
    """
    raw_type = str(source_doc.get('doc_type')
                   or source_doc.get('source_doc_type') or '').strip()
    doc_type = _SOURCE_DOC_TYPE_ALIASES.get(raw_type, raw_type)
    lines: List[Dict[str, str]] = [
        _norm_line(item) for item in (source_doc.get('lines') or [])
        if isinstance(item, dict)
    ]
    lines.sort(key=lambda x: (
        x['id'], x['source_doc_type'], x['source_doc_id'],
        x['source_line_id'], x['gross_amount']))
    payload = {
        'schema_version': 1,
        'fingerprint_version': FINGERPRINT_VERSION,
        'doc_type': doc_type,
        'id': _norm_int(source_doc.get('id')
                        if source_doc.get('id') is not None
                        else source_doc.get('source_doc_id')),
        'customer_account_id': _norm_int(source_doc.get('customer_account_id')),
        'sales_org_id': _norm_int(source_doc.get('sales_org_id')),
        'currency_id': _norm_int(source_doc.get('currency_id')),
        'gross_amount': q4_str(source_doc.get('gross_amount') or 0),
        'direction': _norm_int(source_doc.get('direction')),
        'document_category': str(source_doc.get('document_category') or ''),
        'lines': lines,
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                           separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def load_source_doc(ds, source_doc_type: str, source_doc_id: Any) -> Dict[str, Any]:
    """从事实源加载指纹输入（只读、确定性排序）。"""
    doc_type = _SOURCE_DOC_TYPE_ALIASES.get(str(source_doc_type or ''))
    if doc_type is None:
        from meta.services.customer_credit.common import CustomerCreditError
        raise CustomerCreditError(
            'CREDIT_SOURCE_DOC_INVALID',
            '不支持的源单类型: %r' % (source_doc_type,))
    try:
        doc_id = int(source_doc_id)
    except (TypeError, ValueError):
        from meta.services.customer_credit.common import CustomerCreditError
        raise CustomerCreditError(
            'CREDIT_SOURCE_DOC_INVALID', '源单 ID 非法: %r' % (source_doc_id,))

    if doc_type == 'sales_order':
        row_sql, row_params = apply_tenant_scope(
            'SELECT * FROM sales_orders WHERE id = ?', [doc_id],
            'sales_orders', data_source=ds)
        rows = ds.query(row_sql, tuple(row_params))
        if not rows:
            from meta.services.customer_credit.common import CustomerCreditError
            raise CustomerCreditError(
                'CREDIT_SOURCE_NOT_FOUND', '销售订单不存在: %s' % doc_id)
        header = rows[0]
        line_sql, line_params = apply_tenant_scope(
            'SELECT id, gross_amount FROM sales_order_lines WHERE order_id = ? '
            'ORDER BY id', [doc_id], 'sales_order_lines', data_source=ds)
        line_rows = ds.query(line_sql, tuple(line_params))
    else:
        row_sql, row_params = apply_tenant_scope(
            'SELECT * FROM customer_invoices WHERE id = ?', [doc_id],
            'customer_invoices', data_source=ds)
        rows = ds.query(row_sql, tuple(row_params))
        if not rows:
            from meta.services.customer_credit.common import CustomerCreditError
            raise CustomerCreditError(
                'CREDIT_SOURCE_NOT_FOUND', '客户发票不存在: %s' % doc_id)
        header = rows[0]
        line_sql, line_params = apply_tenant_scope(
            'SELECT id, gross_amount, source_doc_type, source_doc_id, '
            'source_line_id FROM customer_invoice_lines WHERE invoice_id = ? '
            'ORDER BY id', [doc_id], 'customer_invoice_lines', data_source=ds)
        line_rows = ds.query(line_sql, tuple(line_params))

    effective_gross = header.get('gross_amount')
    if effective_gross in (None, ''):
        effective_gross = sum((to_dec(ln.get('gross_amount') or 0)
                               for ln in (line_rows or [])), Decimal('0'))
    payload = {
        'doc_type': doc_type,
        'id': doc_id,
        'customer_account_id': header.get('customer_account_id'),
        'sales_org_id': header.get('sales_org_id'),
        'currency_id': header.get('currency_id'),
        'gross_amount': effective_gross,
        'direction': header.get('direction'),
        'document_category': header.get('document_category'),
        'lines': list(line_rows or []),
    }
    payload['fingerprint'] = compute_source_fingerprint(payload)
    payload['header'] = header
    payload['line_rows'] = list(line_rows or [])
    return payload


__all__ = [
    'FINGERPRINT_VERSION', 'compute_source_fingerprint', 'load_source_doc',
]
