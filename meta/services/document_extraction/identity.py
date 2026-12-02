# -*- coding: utf-8 -*-
"""发票幂等身份键（M3 T3-1）。

唯一入口 ``build_invoice_identity()``，业务模块禁止内联拼接（plan S-04）。

P1 仅中国境内票：身份键 = ``发票代码-发票号码``；无发票代码时只取号码。
两段都复用 ``normalize_supplier_invoice_no``（R-VI-14 归一化口径），
保证同一张票的不同版式（XML / OFD / PDF / OCR）得到相同 identity。
"""

from typing import Any, Optional

from meta.services.document_text_normalize import (
    normalize_supplier_invoice_no,
)

# 与 attachment_extractions.invoice_identity VARCHAR(80) 一致
MAX_LENGTH = 80


def build_invoice_identity(
    invoice_code: Any,
    supplier_invoice_no: Any,
) -> Optional[str]:
    """构造 CN 发票身份键；发票号码为空返回 None（不可作为幂等键）。"""
    number = normalize_supplier_invoice_no(supplier_invoice_no)
    if not number:
        return None
    code = normalize_supplier_invoice_no(invoice_code)
    identity = '%s-%s' % (code, number) if code else number
    return identity[:MAX_LENGTH]