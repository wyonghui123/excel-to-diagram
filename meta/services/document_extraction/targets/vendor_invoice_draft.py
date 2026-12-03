# -*- coding: utf-8 -*-
"""vendor_invoice 草稿目标适配器：委托 draft_service，行为零变更。"""

from meta.services.document_extraction import draft_service

from .base import DraftTargetAdapter

NAME = 'vendor_invoice_draft'


class VendorInvoiceDraftAdapter(DraftTargetAdapter):
    name = NAME

    def precheck(self, ds, extraction_id: int, *, tenant_id: int):
        return draft_service.precheck(ds, extraction_id, tenant_id=tenant_id)

    def create(self, ds, extraction_id: int, *, tenant_id: int,
               user_name=None):
        return draft_service.create_draft(
            ds, extraction_id, tenant_id=tenant_id, user_name=user_name)