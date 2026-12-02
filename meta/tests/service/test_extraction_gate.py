# -*- coding: utf-8 -*-
"""上传门禁：发票分类允许 XML/OFD/ZIP，且内容必须与扩展名一致（T1-1）。"""

import pytest

from meta.services import attachment_service as svc


def test_invoice_category_allows_document_extensions():
    assert svc._assert_extension('invoice.xml', 'invoice_image') == 'xml'
    assert svc._assert_extension('invoice.ofd', 'invoice_image') == 'ofd'
    assert svc._assert_extension('package.zip', 'invoice_image') == 'zip'
    assert svc._guess_mime('invoice.xml', 'xml', 'invoice_image') == 'application/xml'
    assert svc._guess_mime('invoice.ofd', 'ofd', 'invoice_image') == 'application/ofd'


def test_other_category_still_blocks_xml():
    with pytest.raises(svc.AttachmentError) as exc:
        svc._assert_extension('invoice.xml', 'other')
    assert exc.value.code == 'attachment_invalid_mime'
    with pytest.raises(svc.AttachmentError):
        svc._guess_mime('invoice.xml', 'xml', 'other')


def test_invoice_category_rejects_non_document_extensions():
    with pytest.raises(svc.AttachmentError):
        svc._assert_extension('payload.html', 'invoice_image')
    with pytest.raises(svc.AttachmentError):
        svc._assert_extension('payload.exe', 'invoice_image')


def test_xml_must_look_like_xml():
    svc._assert_magic(b'<?xml version="1.0"?><EInvoice/>', 'xml', 'invoice_image')
    with pytest.raises(svc.AttachmentError):
        # 扫描件改名成 .xml
        svc._assert_magic(b'\xff\xd8\xff\xe0JFIF', 'xml', 'invoice_image')


def test_xml_with_doctype_is_rejected():
    head = (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM '
            b'"file:///c:/windows/win.ini">]><x>&e;</x>')
    with pytest.raises(svc.AttachmentError) as exc:
        svc._assert_magic(head, 'xml', 'invoice_image')
    assert 'DTD' in exc.value.message


def test_ofd_requires_zip_magic():
    svc._assert_magic(b'PK\x03\x04rest', 'ofd', 'invoice_image')
    with pytest.raises(svc.AttachmentError):
        svc._assert_magic(b'%PDF-1.4', 'ofd', 'invoice_image')