# -*- coding: utf-8 -*-
"""XML / OFD 解析器：头字段、行项目、日期金额归一化、安全拒绝（T1-4/T1-5）。"""

import pytest

from meta.services.document_extraction import constants as C
from meta.services.document_extraction.parsers import base, ofd_cn, xml_cn
from meta.tests.service import extraction_fixtures as fx


def _fields(result):
    return {field.key: field for field in result.fields if field.line_no == 0}


def _lines(result):
    return [field for field in result.fields if field.line_no > 0]


def test_xml_header_and_lines():
    result = xml_cn.parse(data=fx.xml_bytes())
    fields = _fields(result)
    assert result.channel == C.CHANNEL_XML
    assert fields['supplier_invoice_no'].value == '24312000000012345678'
    assert fields['invoice_date'].value == '2026-11-01'
    assert fields['gross_amount'].value == '113.00'
    assert fields['supplier_tax_no'].value == '91310000MA1K000001'
    assert fields['buyer_name'].value == '示例采购有限公司'
    assert fields['gross_amount'].confidence == 1.0
    lines = _lines(result)
    assert lines and lines[0].line_no == 1
    line_map = {field.key: field.value for field in lines}
    assert line_map['item_name'] == '技术服务费'
    assert line_map['line_net_amount'] == '100.00'


def test_xml_rejects_doctype():
    with pytest.raises(base.ParseError) as exc:
        xml_cn.parse(data=fx.xml_bytes(fx.DOCTYPE_XML))
    assert exc.value.error_code == C.ERROR_BAD_XML


def test_xml_required_missing_warning():
    result = xml_cn.parse(data=b'<EInvoice><SellerName>A</SellerName></EInvoice>')
    assert 'fields_missing:gross_amount' in result.warnings


def test_ofd_rejects_doctype():
    payload = fx.zip_bytes({'Doc_0/Pages/Page_0/Content.xml': fx.DOCTYPE_XML})
    with pytest.raises(base.ParseError) as exc:
        ofd_cn.parse(data=payload)
    assert exc.value.error_code == C.ERROR_BAD_XML


def test_ofd_header_and_bbox():
    result = ofd_cn.parse(data=fx.ofd_bytes())
    fields = _fields(result)
    assert result.channel == C.CHANNEL_OFD
    assert result.page_count == 1
    assert fields['supplier_invoice_no'].value == '24312000000012345678'
    assert fields['invoice_date'].value == '2026-11-01'
    assert fields['gross_amount'].value == '113.00'
    bbox = fields['supplier_invoice_no'].bbox
    assert bbox is not None
    assert all(0.0 <= part <= 1.0 for part in bbox)
    assert fields['supplier_invoice_no'].confidence == 0.95