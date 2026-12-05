# -*- coding: utf-8 -*-
"""vendor_invoice_match 子包：VendorInvoiceMatchService 组合门面。"""
from __future__ import annotations

from meta.services.vendor_invoice_match.helpers import *  # noqa: F401,F403
from meta.services.vendor_invoice_match.helpers import __all__ as _helpers_all
from meta.services.vendor_invoice_match.base import LoadMixin
from meta.services.vendor_invoice_match.policies import PolicyMixin
from meta.services.vendor_invoice_match.lifecycle import LifecycleMixin
from meta.services.vendor_invoice_match.schedules import ScheduleMixin
from meta.services.vendor_invoice_match.validation import ValidationMixin
from meta.services.vendor_invoice_match.matching import MatchingMixin
from meta.services.vendor_invoice_match.adjustments import AdjustmentMixin
from meta.services.vendor_invoice_match.persistence import PersistenceMixin

__all__ = list(_helpers_all) + [
    'VendorInvoiceMatchService',
    'LoadMixin',
    'PolicyMixin',
    'LifecycleMixin',
    'ScheduleMixin',
    'ValidationMixin',
    'MatchingMixin',
    'AdjustmentMixin',
    'PersistenceMixin',
]


class VendorInvoiceMatchService(
        LoadMixin,
        PolicyMixin,
        LifecycleMixin,
        ScheduleMixin,
        ValidationMixin,
        MatchingMixin,
        AdjustmentMixin,
        PersistenceMixin
):
    """采购发票匹配 / 提交 / 过账服务。"""

    def __init__(self, data_source=None, platform_data_source=None):
        self._ds = data_source
        self._platform_ds = platform_data_source
        self._line_type_cache: Dict[Any, str] = {}
