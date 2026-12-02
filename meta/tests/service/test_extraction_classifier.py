# -*- coding: utf-8 -*-
"""票种 / 辖区 / 标准推断（T1-8）。"""

from meta.services.document_extraction import classifier, constants as C
from meta.services.document_extraction.parsers import xml_cn
from meta.tests.service import extraction_fixtures as fx


def test_classify_digital_special():
    result = xml_cn.parse(data=fx.xml_bytes())
    evidence = classifier.classify(result)
    assert result.doc_subtype == C.DOC_SUBTYPE_DIGITAL_SPECIAL
    assert result.document_standard == C.DOCUMENT_STANDARD_CN_DIGITAL
    assert result.jurisdiction == C.JURISDICTION_CN
    assert evidence['category'] == C.DOCUMENT_CATEGORY_INVOICE
    assert evidence['is_red'] is False


def test_classify_red_invoice():
    result = xml_cn.parse(data=fx.xml_bytes(fx.RED_XML))
    evidence = classifier.classify(result)
    assert evidence['is_red'] is True
    assert evidence['category'] == C.DOCUMENT_CATEGORY_CREDIT_MEMO
    assert 'red_invoice_manual_flow_required' in result.warnings


def test_classify_overseas():
    result = xml_cn.parse(data=fx.xml_bytes(fx.OVERSEAS_XML))
    evidence = classifier.classify(result)
    assert result.jurisdiction != C.JURISDICTION_CN
    assert any(warning.startswith('jurisdiction_unsupported')
               for warning in result.warnings)
    assert evidence['is_red'] is False


def test_classify_unknown_subtype_warns():
    result = xml_cn.parse(data=b'<EInvoice>'
                                b'<InvoiceNumber>24312000000012345678</InvoiceNumber>'
                                b'<RequestTime>2026-11-01</RequestTime>'
                                b'<TotalTax-includedAmount>113.00</TotalTax-includedAmount>'
                                b'</EInvoice>')
    classifier.classify(result)
    assert result.doc_subtype is None
    assert 'doc_subtype_uncertain' in result.warnings