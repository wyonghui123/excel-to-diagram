# -*- coding: utf-8 -*-
"""PDF 文本层解析器（T1-6）。"""

import pytest

from meta.services.document_extraction import constants as C
from meta.services.document_extraction.parsers import base, pdf_text
from meta.tests.service import extraction_fixtures as fx


def _fields(result):
    return {field.key: field for field in result.fields}


def test_pdf_text_header_hit_rate():
    result = pdf_text.parse(data=fx.text_pdf_bytes())
    fields = _fields(result)
    required = ('supplier_invoice_no', 'invoice_date', 'gross_amount',
                'supplier_tax_no', 'supplier_name', 'buyer_name',
                'buyer_tax_no', 'net_amount', 'tax_amount')
    hit = [key for key in required if key in fields]
    assert len(hit) / len(required) >= 0.95
    assert fields['supplier_invoice_no'].value == '24312000000012345678'
    assert fields['invoice_date'].value == '2026-11-01'
    assert fields['gross_amount'].value == '113.00'
    assert fields['supplier_invoice_no'].confidence == 0.95


def test_pdf_no_text_raises():
    with pytest.raises(base.ParseError) as exc:
        pdf_text.parse(data=fx.scanned_pdf_bytes())
    assert exc.value.error_code == C.ERROR_NO_TEXT


def test_pdf_bbox_normalized():
    result = pdf_text.parse(data=fx.text_pdf_bytes())
    bbox = _fields(result)['supplier_invoice_no'].bbox
    assert bbox is not None
    assert all(0.0 <= part <= 1.0 for part in bbox)