# -*- coding: utf-8 -*-
"""通道路由：魔数优先、PDF 文本层探测、ZIP 电子凭证包（T1-2）。"""

import pytest

from meta.services.document_extraction import constants as C
from meta.services.document_extraction import router
from meta.tests.service import extraction_fixtures as fx


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path), name


def test_route_xml(tmp_path):
    path, name = _write(tmp_path, 'invoice.xml', fx.xml_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_XML
    assert decision.error_code is None


def test_route_ofd(tmp_path):
    path, name = _write(tmp_path, 'invoice.ofd', fx.ofd_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_OFD
    assert decision.container == 'ofd'


def test_route_text_pdf(tmp_path):
    path, name = _write(tmp_path, 'invoice.pdf', fx.text_pdf_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_PDF_TEXT
    assert decision.page_count == 1


def test_route_scanned_pdf_to_ocr(tmp_path):
    path, name = _write(tmp_path, 'scan.pdf', fx.scanned_pdf_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_OCR
    assert 'pdf_no_text_layer' in decision.warnings


def test_route_image_to_ocr(tmp_path):
    path, name = _write(tmp_path, 'photo.jpg', fx.jpg_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_OCR


def test_route_zip_package_picks_xml(tmp_path):
    path, name = _write(tmp_path, 'voucher.zip', fx.package_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_XML
    assert decision.container == 'zip'
    assert decision.member_name == 'invoice.xml'
    assert decision.data.startswith(b'<?xml')


def test_route_unreadable(tmp_path):
    path, name = _write(tmp_path, 'blob.bin', b'\x00\x01\x02hello')
    decision = router.route(path, file_name=name)
    assert decision.error_code == C.ERROR_UNREADABLE


def test_route_pdf_page_limit(tmp_path):
    path, name = _write(tmp_path, 'invoice.pdf', fx.text_pdf_bytes())
    decision = router.route(path, file_name=name, max_pages=0)
    assert decision.error_code == C.ERROR_PDF_PAGE_LIMIT