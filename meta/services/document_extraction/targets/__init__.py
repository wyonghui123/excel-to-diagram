# -*- coding: utf-8 -*-
"""草稿目标适配器注册表（adapter 键 → 实例）。

新增目标 BO：实现 ``DraftTargetAdapter`` 子类并在 ``_ADAPTERS`` 注册，
再在对应 ``document_profiles/*.yaml`` 的 ``draft_target.adapter`` 引用即可。
"""

from typing import Dict, Tuple

from meta.services.document_extraction.targets import vendor_invoice_draft
from meta.services.document_extraction.targets.base import DraftTargetAdapter

_ADAPTERS: Dict[str, DraftTargetAdapter] = {
    vendor_invoice_draft.NAME: vendor_invoice_draft.VendorInvoiceDraftAdapter(),
}


def get_adapter(name: str) -> DraftTargetAdapter:
    adapter = _ADAPTERS.get(name)
    if adapter is None:
        raise ValueError('未注册的草稿目标适配器: %s' % name)
    return adapter


def available() -> Tuple[str, ...]:
    return tuple(_ADAPTERS)


def validate_profiles() -> None:
    """校验所有 profile 引用的 adapter 均已注册（测试/启动自检用）。"""
    from meta.services.document_extraction import profile

    for prof in profile.iter_profiles():
        if prof.draft_target.adapter not in _ADAPTERS:
            raise ValueError(
                'profile %s 引用了未注册适配器: %s'
                % (prof.doc_type, prof.draft_target.adapter))