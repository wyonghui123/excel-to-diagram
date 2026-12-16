# -*- coding: utf-8 -*-
"""跨法人内部购销 —— 匹配重算与差异清单（P2-4）。

单一事实:
  · 匹配算法唯一实现在 `vendor_invoice_match_service.match()`，本模块只做编排；
  · 清单为只读派生，不落表、不回填存量；
  · 存量 pair 查询一律以 `source_purchase_order_id` 非空为前提（T-4-3）。
"""

import logging
from typing import Any, Dict, List

from meta.core.tenant_sql_guard import tenant_scoped_query

logger = logging.getLogger(__name__)

EPS = 1e-9

INVOICE_ACTIVE_STATUSES = ('draft', 'submitted', 'posted')
SO_CLOSED_STATUS = 'closed'


class InternalIsoMatchService:
    """pair 维度重算与三类差异清单（在途 / 短收 / 超开）。"""

    def __init__(self, data_source=None, match_service=None):
        self._ds = data_source
        self._match_service = match_service

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def match_service(self):
        if self._match_service is None:
            from meta.core.contracts import finance
            self._match_service = finance.vendor_invoice_match_service(self.ds)
        return self._match_service

    # ------------------------------------------------------------------ 重算
    def recompute(self, purchase_order_id: int) -> Dict[str, Any]:
        """重算该 pair 下全部有效采购发票；单张失败不阻断其余。"""
        pair = self._pair_context(purchase_order_id)
        results: List[Dict[str, Any]] = []
        failed: List[Dict[str, Any]] = []
        for invoice_id in self._invoice_ids(purchase_order_id):
            try:
                results.append(self.match_service.match(invoice_id))
            except Exception as exc:  # 单张失败进 failed，由调用方决定是否阻断
                logger.warning('[internal_iso] recompute invoice %s failed: %s',
                               invoice_id, exc)
                failed.append({'invoice_id': invoice_id, 'error': str(exc)})
        return {
            'purchase_order_id': purchase_order_id,
            'sales_order_id': pair.get('sales_order_id'),
            'invoices': results,
            'failed': failed,
        }

    # ------------------------------------------------------------------ 清单
    def list_exceptions(self, purchase_order_id: int) -> Dict[str, Any]:
        """三类派生差异：在途（发货>收货）/ 短收（已完结且收货<发货）/ 超开（开票>履约）。"""
        pair = self._pair_context(purchase_order_id)
        rows = self._line_rows(purchase_order_id)
        arrival = self._is_arrival(pair)
        in_transit: List[Dict[str, Any]] = []
        short_received: List[Dict[str, Any]] = []
        over_invoiced: List[Dict[str, Any]] = []
        for row in rows:
            shipped = _f(row.get('shipped_qty'))
            received = _f(row.get('received_qty'))
            invoiced = (_f(row.get('invoiced_po_qty'))
                        + _f(row.get('invoiced_shipment_qty')))
            basis = received if arrival else shipped
            item = {
                'sales_order_line_id': row.get('sales_order_line_id'),
                'line_no': row.get('line_no'),
                'shipped_qty': shipped,
                'received_qty': received,
                'invoiced_qty': invoiced,
                'fulfillment_basis': 'received' if arrival else 'shipped',
            }
            if shipped - received > EPS:
                in_transit.append({**item, 'delta': shipped - received})
                if _s(row.get('so_status')) == SO_CLOSED_STATUS:
                    short_received.append({**item, 'delta': shipped - received})
            if invoiced - basis > EPS:
                over_invoiced.append({**item, 'delta': invoiced - basis})
        return {
            'purchase_order_id': purchase_order_id,
            'sales_order_id': pair.get('sales_order_id'),
            'in_transit': in_transit,
            'short_received': short_received,
            'over_invoiced': over_invoiced,
        }

    # ---------------------------------------------------------------- 内部查询
    def _pair_context(self, purchase_order_id: int) -> Dict[str, Any]:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, status, org_id FROM sales_orders '
            'WHERE source_purchase_order_id = ? LIMIT 1', [purchase_order_id])
        so = dict(rows[0]) if rows else {}
        return {
            'purchase_order_id': purchase_order_id,
            'sales_order_id': so.get('id'),
            'status': so.get('status'),
            'org_id': so.get('org_id'),
        }

    def _is_arrival(self, pair: Dict[str, Any]) -> bool:
        if not pair.get('sales_order_id'):
            return False
        from meta.services.internal_trade_policy import (
            ar_quantity_basis,
            resolve_title_transfer_point_from_param,
        )
        point = resolve_title_transfer_point_from_param(
            self.ds, org_id=pair.get('org_id'))
        return ar_quantity_basis(point) == 'received'

    def _invoice_ids(self, purchase_order_id: int) -> List[int]:
        po_rows = tenant_scoped_query(
            self.ds,
            'SELECT DISTINCT h.id FROM vendor_invoices h '
            'JOIN vendor_invoice_lines l ON l.invoice_id = h.id '
            'LEFT JOIN purchase_order_schedules ps ON ps.id = l.schedule_id '
            'LEFT JOIN receipt_lines rl ON rl.id = l.receipt_line_id '
            'LEFT JOIN purchase_order_lines pl '
            '  ON pl.id = COALESCE(ps.line_id, rl.order_line_id) '
            'WHERE pl.order_id = ? AND h.status NOT IN (\'cancelled\', \'reversed\') '
            'ORDER BY h.id', [purchase_order_id])
        ship_rows = tenant_scoped_query(
            self.ds,
            'SELECT DISTINCT h.id FROM vendor_invoices h '
            'JOIN vendor_invoice_lines l ON l.invoice_id = h.id '
            'JOIN shipment_lines sv ON sv.id = l.shipment_line_id '
            'JOIN sales_order_lines sl ON sl.id = sv.order_line_id '
            'WHERE sl.source_purchase_order_id = ? '
            "AND h.status NOT IN ('cancelled', 'reversed') "
            'ORDER BY h.id', [purchase_order_id])
        ids = {int(r['id']) for r in list(po_rows) + list(ship_rows) if r.get('id')}
        return sorted(ids)

    def _line_rows(self, purchase_order_id: int) -> List[Dict[str, Any]]:
        sql = (
            'SELECT sl.id AS sales_order_line_id, sl.line_no, '
            '       sl.source_purchase_order_line_id AS purchase_order_line_id, '
            '       so.status AS so_status, '
            '       (SELECT COALESCE(SUM(rl.qty_received), 0) '
            '          FROM receipt_lines rl '
            '          JOIN receipts r ON r.id = rl.receipt_id '
            '          JOIN purchase_order_schedules ps ON ps.id = rl.schedule_id '
            "         WHERE ps.line_id = sl.source_purchase_order_line_id "
            "           AND r.status = 'posted') AS received_qty, "
            '       (SELECT COALESCE(SUM(COALESCE(sv.shipped_qty, sv.qty)), 0) '
            '          FROM shipment_lines sv '
            '          JOIN deliveries d ON d.id = sv.delivery_id '
            '         WHERE sv.order_line_id = sl.id '
            "           AND d.status IN ('shipped', 'arrived', 'posted', 'closed')) "
            '         AS shipped_qty, '
            '       (SELECT COALESCE(SUM(l.qty), 0) '
            '          FROM vendor_invoice_lines l '
            '          JOIN vendor_invoices h ON h.id = l.invoice_id '
            '          JOIN purchase_order_schedules ps2 ON ps2.id = l.schedule_id '
            '         WHERE ps2.line_id = sl.source_purchase_order_line_id '
            "           AND h.status IN ('draft', 'submitted', 'posted')) "
            '         AS invoiced_po_qty, '
            '       (SELECT COALESCE(SUM(l.qty), 0) '
            '          FROM vendor_invoice_lines l '
            '          JOIN vendor_invoices h ON h.id = l.invoice_id '
            '          JOIN shipment_lines sv2 ON sv2.id = l.shipment_line_id '
            '         WHERE sv2.order_line_id = sl.id '
            "           AND h.status IN ('draft', 'submitted', 'posted')) "
            '         AS invoiced_shipment_qty '
            'FROM sales_order_lines sl '
            'JOIN sales_orders so ON so.id = sl.order_id '
            'WHERE sl.source_purchase_order_id = ? '
            'ORDER BY sl.line_no'
        )
        return [dict(r) for r in tenant_scoped_query(
            self.ds, sql, [purchase_order_id])]


def _f(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _s(value: Any) -> str:
    return '' if value is None else str(value)
