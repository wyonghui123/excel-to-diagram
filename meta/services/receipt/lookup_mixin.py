# -*- coding: utf-8 -*-
"""ReceiptLookupMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

import logging
from typing import (
    Any,
    Dict,
    List,
    Optional,
)

from meta.core.doc_flow_schema import POOL_AP_MATCH
from meta.core.tenant_sql_guard import (
    tenant_condition,
    tenant_scoped_execute,
    tenant_scoped_query,
)
from meta.services.receipt.constants import (
    DOC_CATEGORY_RED,
    DOC_CATEGORY_STANDARD,
    _LINE_COLUMNS,
)
from meta.services.receipt.common import (
    ReceiptError,
    _blank,
    _dec,
    _header_table,
    _line_table,
    _order_line_table,
    _order_table,
    _q4,
    _schedule_table,
    _type_table,
)

logger = logging.getLogger('meta.services.receipt_service')

class ReceiptLookupMixin:
    """ReceiptLookupMixin。"""

    # ------------------------------------------------------------------ 读取
    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(order_id):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, order_no, document_type_id, org_id, purchase_org_id, '
            'purchase_legal_entity_id, supplier_party_id, origin_purchase_order_id, '
            'origin_delivery_id, return_reason, '
            'project_id, deliver_to_location_id FROM %s WHERE id = ?' % _order_table(),
            [order_id])
        return rows[0] if rows else None

    def _load_order_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, order_id, item_id, uom_id FROM %s WHERE id = ?'
            % _order_line_table(), [line_id])
        return rows[0] if rows else None

    # ------------------------------------------------------- 采购退货（D6）
    def _order_category(self, order: Dict[str, Any]) -> Optional[str]:
        """来源采购订单的 document_category（未绑定类型时按 standard）。"""
        type_id = (order or {}).get('document_type_id')
        if _blank(type_id):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT document_category FROM %s WHERE id = ?' % _type_table(),
            [type_id])
        if not rows:
            return None
        return (rows[0].get('document_category') or '').strip() or None

    def _assert_category_consistency(self, order: Dict[str, Any],
                                     doc_type: Dict[str, Any]) -> None:
        """D13：收货单类别必须与来源采购订单类别一致（红字单除外）。"""
        receipt_category = doc_type.get('document_category')
        if receipt_category == DOC_CATEGORY_RED:
            return
        order_category = self._order_category(order) or DOC_CATEGORY_STANDARD
        if order_category != receipt_category:
            raise ReceiptError(
                '收货单类别（%s）与来源采购订单类别（%s）不一致'
                % (receipt_category, order_category),
                field_name='document_type_id', rule='RC_CATEGORY_MISMATCH')

    def _load_transfer_order(self, transfer_order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(transfer_order_id):
            return None
        rows = self._scoped_query(
            'transfer_orders',
            'SELECT id, transfer_order_no, status, legal_entity_id, '
            'from_org_id, to_org_id, to_location_id '
            'FROM transfer_orders WHERE id = ?', [transfer_order_id])
        return rows[0] if rows else None

    def _load_work_order(self, work_order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(work_order_id):
            return None
        rows = self._scoped_query(
            'work_orders',
            'SELECT id, work_order_no, order_type, status '
            'FROM work_orders WHERE id = ?', [work_order_id])
        return rows[0] if rows else None

    def _load_transfer_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        rows = self._scoped_query(
            'transfer_order_lines',
            'SELECT id, transfer_order_id, line_no, item_id, uom_id, qty, '
            'qty_shipped, qty_received, status '
            'FROM transfer_order_lines WHERE id = ?', [line_id])
        return rows[0] if rows else None

    def _transfer_open_lines(self, transfer_order_id: Any,
                             line_ids: Optional[List[Any]] = None,
                             ) -> List[Any]:
        """发运余量 > 0 的调拨行（可限定 line_ids），返回 [(row, balance)]。"""
        rows = self._scoped_query(
            'transfer_order_lines',
            'SELECT id, line_no, item_id, uom_id, qty, qty_shipped, '
            'qty_received, status FROM transfer_order_lines '
            'WHERE transfer_order_id = ? ORDER BY line_no, id',
            [transfer_order_id])
        wanted = {str(x) for x in line_ids} if line_ids else None
        result = []
        for row in rows:
            if str(row.get('status') or '').strip().lower() != 'open':
                continue
            if wanted is not None and str(row['id']) not in wanted:
                continue
            balance = _q4(_dec(row.get('qty_shipped') or 0)
                          - _dec(row.get('qty_received') or 0))
            if balance > 0:
                result.append((row, balance))
        return result

    def _load_schedule(self, schedule_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(schedule_id):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, order_id, line_id, schedule_kind, promised_qty, status, '
            'completion_source, completion_prev_status, '
            'COALESCE(received_qty, 0) AS received_qty, '
            'COALESCE(rejected_qty, 0) AS rejected_qty '
            'FROM %s WHERE id = ?' % _schedule_table(), [schedule_id])
        return rows[0] if rows else None

    def _load_schedule_context(self, line: Dict[str, Any]) -> Dict[str, Any]:
        schedule = self._load_schedule(line.get('schedule_id'))
        net = _q4(_dec(line.get('qty_received') or 0)
                  - _dec(line.get('qty_rejected') or 0))
        return {'line': line, 'schedule': schedule, 'net': net}

    def _require_header(self, receipt_id: Any) -> Dict[str, Any]:
        if _blank(receipt_id):
            raise ReceiptError('收货单 ID 不能为空', field_name='id',
                               rule='RC_NOT_FOUND')
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, receipt_no, document_type_id, receipt_date, '
            'actual_arrival_date, source_doc_type, source_doc_id, source_doc_no, '
            'received_from_party_id, reason_code, '
            'supplier_party_id, supplier_delivery_no, org_id, purchase_org_id, '
            'inventory_org_id, deliver_to_location_id, project_id, received_by, '
            'status, reversal_of_receipt_id FROM %s WHERE id = ?' % _header_table(),
            [receipt_id])
        if not rows:
            raise ReceiptError('收货单不存在', field_name='id',
                               rule='RC_NOT_FOUND')
        return rows[0]

    def _load_lines(self, receipt_id: Any,
                    status: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = self.lines.load(receipt_id, columns=_LINE_COLUMNS)
        if status:
            rows = [row for row in rows if row.get('status') == status]
        return rows

    def _require_line(self, line_id: Any) -> Dict[str, Any]:
        line = self.lines.load_one(line_id, columns=_LINE_COLUMNS)
        if not line:
            raise ReceiptError('收货行不存在', field_name='id', rule='RC_NOT_FOUND')
        return line

    # ------------------------------------------------- R-VI-48 发票占用守卫
    def _blocking_invoice_lines(self, receipt_id: Any) -> List[Any]:
        """返回存在未抵消 `ap_match` 消耗的收货行 ID（R-VI-48 / REV-01）。

        口径与 `v_doc_flow_consumed_qty` 一致（active 的 normal − red）。
        库未启用单据流（无视图）时返回空：不阻断未接入发票域的收货流程。
        """
        line_table = _line_table()
        line_cond, line_params = tenant_condition(line_table, self.ds)
        line_sql = 'SELECT id FROM %s WHERE receipt_id = ?' % line_table
        line_params_all = [receipt_id]
        if line_cond:
            line_sql += ' AND ' + line_cond
            line_params_all.extend(line_params)
        rows = tenant_scoped_query(self.ds, line_sql, line_params_all)
        line_ids = [str(row['id']) for row in rows if row.get('id') is not None]
        if not line_ids:
            return []
        placeholders = ', '.join(['?'] * len(line_ids))
        try:
            consumed = tenant_scoped_query(self.ds, 
                'SELECT source_id, SUM(consumed_qty) AS consumed_qty '
                'FROM v_doc_flow_consumed_qty '
                "WHERE source_bo = 'receipt_line' AND pool = '{0}' "
                'AND source_id IN ({1}) GROUP BY source_id'
                .format(POOL_AP_MATCH, placeholders), line_ids)
        except Exception as error:  # noqa: BLE001 - 未启用单据流的库无此视图
            if 'no such table' not in str(error) and 'does not exist' not in str(error):
                raise
            logger.warning('[receipt] 消耗视图不可读，跳过发票占用校验: %s', error)
            return []
        return [row['source_id'] for row in consumed
                if float(row.get('consumed_qty') or 0) > 1e-6]

    def _blocking_invoice_nos(self, line_ids: List[Any]) -> List[str]:
        """占用发票号（best-effort；发票域未启用 / 无关联边时返回空）。"""
        ids = [str(value) for value in (line_ids or [])]
        if not ids:
            return []
        placeholders = ', '.join(['?'] * len(ids))
        e_cond, e_params = tenant_condition(
            'doc_flow_edges', self.ds, column_prefix='e.')
        l_cond, l_params = tenant_condition(
            'vendor_invoice_lines', self.ds, column_prefix='l.')
        vi_cond, vi_params = tenant_condition(
            'vendor_invoices', self.ds, column_prefix='vi.')
        sql = ('SELECT DISTINCT vi.invoice_no AS invoice_no '
               'FROM doc_flow_edges e '
               'JOIN vendor_invoice_lines l '
               'ON l.id = CAST(e.target_id AS INTEGER) '
               'JOIN vendor_invoices vi ON vi.id = l.invoice_id '
               "WHERE e.source_bo = 'receipt_line' AND e.pool = '{0}' "
               "AND e.status = 'active' AND e.quantity_sign = 'normal' "
               'AND e.source_id IN ({1})'.format(POOL_AP_MATCH, placeholders))
        params = list(ids)
        if e_cond:
            sql += ' AND ' + e_cond
            params.extend(e_params)
        if l_cond:
            sql += ' AND ' + l_cond
            params.extend(l_params)
        if vi_cond:
            sql += ' AND ' + vi_cond
            params.extend(vi_params)
        try:
            rows = tenant_scoped_query(self.ds, sql, params)
        except Exception as error:  # noqa: BLE001 - 采购发票域未启用的库
            logger.warning('[receipt] 无法解析占用发票号: %s', error)
            return []
        return [str(row['invoice_no']) for row in rows if row.get('invoice_no')]
