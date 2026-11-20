# -*- coding: utf-8 -*-
"""跨法人内部购销 —— 退货 / 折让双腿编排（P2-0 尾项）。

单一事实:
  · 计划与量额守卫在 `internal_trade_policy.plan_return`（纯函数，已存在）；
  · AR 红字委托 `customer_invoice_service.reverse`，AP 红字委托
    `vendor_invoice_match_service.reverse`；本模块不复制任何单据逻辑；
  · 单腿失败 / 找不到对方单据 → status=exception，不自动补平，
    由人工在工作台处理（避免跨模块分布式回滚）。
"""

import logging
from typing import Any, Dict, Optional

from meta.services.internal_trade_policy import plan_return

logger = logging.getLogger(__name__)


class InternalIsoReturnService:
    """pair 内退货 / 折让：下游退货 → 卖方红字 AR → 买方红字 AP。"""

    def __init__(self, data_source=None, customer_invoice_service=None,
                 vendor_invoice_service=None):
        self._ds = data_source
        self._customer_invoice_service = customer_invoice_service
        self._vendor_invoice_service = vendor_invoice_service

    @property
    def customer_invoice_service(self):
        if self._customer_invoice_service is None:
            from meta.services.customer_invoice_service import (
                CustomerInvoiceService,
            )
            self._customer_invoice_service = CustomerInvoiceService(self._ds)
        return self._customer_invoice_service

    @property
    def vendor_invoice_service(self):
        if self._vendor_invoice_service is None:
            from meta.services.vendor_invoice_match_service import (
                VendorInvoiceMatchService,
            )
            self._vendor_invoice_service = VendorInvoiceMatchService(self._ds)
        return self._vendor_invoice_service

    def reverse_pair(self, *, kind: str,
                     ar_invoice_id: Optional[int] = None,
                     ap_invoice_id: Optional[int] = None,
                     counterpart_doc_id: Optional[int] = None,
                     reason: str = '',
                     invoice_date: Optional[str] = None,
                     user_name: str = 'system',
                     requested_qty: Any = None,
                     received_qty: Any = None,
                     returned_qty: Any = None,
                     requested_amount: Any = None,
                     invoiced_amount: Any = None,
                     reversed_amount: Any = None) -> Dict[str, Any]:
        """执行 pair 退货 / 折让；任一侧缺失或失败返回 exception。"""
        # 对家只在双腿齐全时自动推导；单腿调用视为「找不到对方单据」
        if counterpart_doc_id is None and ar_invoice_id and ap_invoice_id:
            counterpart_doc_id = ap_invoice_id
        plan = plan_return(
            kind,
            counterpart_doc_id=counterpart_doc_id,
            requested_qty=requested_qty,
            received_qty=received_qty,
            returned_qty=returned_qty,
            requested_amount=requested_amount,
            invoiced_amount=invoiced_amount,
            reversed_amount=reversed_amount,
        )
        if plan.status == 'exception':
            return {'status': 'exception', 'kind': kind,
                    'reason': plan.reason, 'plan': plan}

        legs: Dict[str, Any] = {}
        if ar_invoice_id:
            try:
                legs['ar'] = self.customer_invoice_service.reverse(
                    ar_invoice_id, reason, invoice_date)
            except Exception as exc:
                logger.warning('[internal_iso] AR reverse failed: %s', exc)
                return {'status': 'exception', 'kind': kind,
                        'reason': 'ar_leg_failed', 'error': str(exc),
                        'legs': legs}
        if ap_invoice_id:
            try:
                legs['ap'] = self.vendor_invoice_service.reverse(
                    ap_invoice_id, reason=reason, invoice_date=invoice_date,
                    user_name=user_name)
            except Exception as exc:
                logger.warning('[internal_iso] AP reverse failed: %s', exc)
                return {'status': 'exception', 'kind': kind,
                        'reason': 'ap_leg_failed', 'error': str(exc),
                        'legs': legs}
        if not legs:
            return {'status': 'exception', 'kind': kind,
                    'reason': 'no_leg_selected', 'legs': legs}
        return {'status': 'completed', 'kind': kind, 'legs': legs}
