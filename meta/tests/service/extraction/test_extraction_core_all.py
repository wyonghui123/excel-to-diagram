# ALLOW_RAW_SQL: 本文件含裸 SQL 建 enum 表 / 校验抽取迁移，守卫豁免
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具 DDL 沿用平台表定义（AUTOINCREMENT），经兼容连接 SQLite/PG 双后端均已验证
"""文档抽取核心合并测试（常量 / 门禁 / 归档 / 路由 / 解析器 / 分类 / 查验 / 指标）。

覆盖:
  · T0-1 常量冻结与数据类型契约
  · T1-1 上传门禁：扩展名 / 魔数 / DOCTYPE
  · T1-3 ZIP 电子凭证包安全解包
  · T1-2 通道路由：魔数优先 / PDF 文本层 / ZIP 包
  · T1-4/T1-5 XML / OFD 解析器
  · T1-6 PDF 文本层解析器
  · T1-7 OCR 兜底通道
  · T1-8 票种 / 辖区 / 标准推断
  · M3 T3-4 查验登记 / 批量导入
  · M6 T6-1 运行指标聚合
"""

import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v430__document_extraction as v430
from meta.services import attachment_service as svc
from meta.services.document_extraction import archive, classifier, compliance
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import metrics, router
from meta.services.document_extraction.parsers import base, ocr_cn, ofd_cn, pdf_text, xml_cn
from meta.services.document_extraction.types import (
    ParsedField,
    ParseResult,
    PrecheckResult,
)
from meta.tests.service import extraction_fixtures as fx


# ── T0-1 常量冻结与数据类型契约 ────────────────────────────────────────────

def _assert_unique(name, values):
    assert len(values) == len(set(values)), '%s 存在重复值: %r' % (name, values)


def test_enum_values_unique():
    for name in (
        'DOC_TYPES', 'CHANNELS', 'STATUSES', 'DISPOSITIONS', 'VERIFY_STATUSES',
        'VERIFY_CHANNELS', 'DEDUCTION_STATUSES', 'VALUE_TYPES', 'DOC_SUBTYPES',
        'SUPPORTED_JURISDICTIONS', 'SUPPORTED_DOCUMENT_STANDARDS',
        'ERROR_CODES', 'RETRYABLE_ERROR_CODES', 'HEADER_FIELD_KEYS',
        'LINE_FIELD_KEYS',
    ):
        _assert_unique(name, getattr(C, name))


def test_enum_sets_match_yaml_contract():
    assert set(C.STATUSES) == {
        'queued', 'running', 'succeeded', 'failed', 'cancelled', 'skipped'}
    assert set(C.DISPOSITIONS) == {
        'pending', 'ap_draft', 'expense', 'excluded', 'unsupported'}
    assert set(C.VERIFY_STATUSES) == {
        'unverified', 'verified', 'mismatch', 'voided', 'error'}
    assert set(C.DEDUCTION_STATUSES) == {
        'none', 'pre_selected', 'selected', 'not_deductible'}
    assert set(C.CHANNELS) == {'xml', 'ofd', 'pdf_text', 'ocr'}
    assert set(C.VALUE_TYPES) == {'string', 'number', 'date', 'code'}


def test_active_statuses_match_dedup_index():
    """uq_extraction_dedup 的 WHERE 条件必须是这三个状态。"""
    assert C.ACTIVE_STATUSES == ('queued', 'running', 'succeeded')
    assert set(C.ACTIVE_STATUSES) <= set(C.STATUSES)
    assert set(C.FINAL_STATUSES) | set(C.ACTIVE_STATUSES) == set(C.STATUSES)


def test_error_codes_and_retry_policy():
    assert set(C.RETRYABLE_ERROR_CODES) <= set(C.ERROR_CODES)
    assert set(C.RETRYABLE_ERROR_CODES) == {
        'extraction_timeout', 'extraction_engine_crash'}
    assert C.ERROR_RED_INVOICE_MANUAL_FLOW in C.ERROR_CODES
    assert C.MAX_ATTEMPTS == 3


def test_field_keys_disjoint_and_complete():
    assert set(C.HEADER_FIELD_KEYS).isdisjoint(C.LINE_FIELD_KEYS)
    assert set(C.FIELD_KEYS) == set(C.HEADER_FIELD_KEYS) | set(C.LINE_FIELD_KEYS)
    # 置信度权重涉及的头字段必须都在字段字典内
    assert set(C.CONFIDENCE_WEIGHTS) <= set(C.HEADER_FIELD_KEYS)
    for key in ('supplier_invoice_no', 'supplier_tax_no', 'gross_amount',
                'invoice_date', 'currency'):
        assert key in C.HEADER_FIELD_KEYS


def test_confidence_weights_sum_to_one():
    assert pytest.approx(sum(C.CONFIDENCE_WEIGHTS.values())) == 1.0
    assert C.CONFIDENCE_HIGH > C.CONFIDENCE_REVIEW > 0
    assert set(C.CONFIDENCE_BY_CHANNEL) == set(C.CHANNELS)


def test_type_code_mapping():
    assert (C.DOCUMENT_CATEGORY_TO_TYPE_CODE[C.DOCUMENT_CATEGORY_INVOICE]
            == 'VENDOR_INVOICE')
    assert (C.DOCUMENT_CATEGORY_TO_TYPE_CODE[C.DOCUMENT_CATEGORY_CREDIT_MEMO]
            == 'VENDOR_CREDIT_MEMO')
    assert set(C.TYPE_CODE_DIRECTION) == set(
        C.DOCUMENT_CATEGORY_TO_TYPE_CODE.values())
    assert C.TYPE_CODE_DIRECTION['VENDOR_INVOICE'] == 1
    assert C.TYPE_CODE_DIRECTION['VENDOR_CREDIT_MEMO'] == -1


def test_p1_whitelist_only_cn_vat_invoices():
    assert C.SUPPORTED_DOC_SUBTYPES == C.DOC_SUBTYPES
    assert C.SUPPORTED_JURISDICTIONS == ('CN',)
    assert set(C.SUPPORTED_DOCUMENT_STANDARDS) == {'CN_DIGITAL', 'CN_PAPER'}


def test_parsed_field_defaults():
    f = ParsedField(key='gross_amount', value='113.00',
                    value_type=C.VALUE_TYPE_NUMBER, confidence=0.95)
    assert f.line_no == 0
    assert f.is_inferred is False
    assert f.bbox is None
    data = f.to_dict()
    assert data['key'] == 'gross_amount'
    assert data['value_type'] == 'number'


def test_parse_result_serializes_fields():
    result = ParseResult(
        channel=C.CHANNEL_XML,
        engine='xml_cn',
        engine_version='1.0',
        fields=[ParsedField(key='currency', value='CNY')],
        warnings=['fields_missing:remarks'],
        page_count=1,
    )
    data = result.to_dict()
    assert data['doc_type'] == 'vendor_invoice'
    assert data['jurisdiction'] == 'CN'
    assert data['fields'][0]['key'] == 'currency'
    assert data['warnings'] == ['fields_missing:remarks']


def test_precheck_result_to_dict():
    result = PrecheckResult(ok=False, code=C.ERROR_RED_INVOICE_MANUAL_FLOW,
                            message='红字票请走原红字流程',
                            details={'doc_subtype': 'digital_special'})
    data = result.to_dict()
    assert data['ok'] is False
    assert data['code'] == 'red_invoice_manual_flow'
    assert data['details']['doc_subtype'] == 'digital_special'


# ── T1-1 上传门禁 ─────────────────────────────────────────────────────────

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


# ── T1-3 ZIP 电子凭证包安全解包 ───────────────────────────────────────────

def _archive_write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_extract_first_prefers_xml(tmp_path):
    data = fx.zip_bytes({'a.pdf': b'%PDF-1.4', 'b.xml': b'<EInvoice/>'})
    path = _archive_write(tmp_path, 'package.zip', data)
    member = archive.extract_first(path)
    assert member.name == 'b.xml'
    assert member.kind == 'xml'
    assert member.data == b'<EInvoice/>'


def test_reject_path_traversal(tmp_path):
    data = fx.zip_bytes({'../evil.xml': b'<x/>'})
    path = _archive_write(tmp_path, 'evil.zip', data)
    with pytest.raises(archive.ArchiveError) as exc:
        archive.extract_first(path)
    assert exc.value.code == 'archive_path_traversal'


def test_reject_too_many_members(tmp_path):
    data = fx.zip_bytes({'f%d.xml' % i: b'<x/>' for i in range(archive.MAX_MEMBERS + 1)})
    path = _archive_write(tmp_path, 'many.zip', data)
    with pytest.raises(archive.ArchiveError) as exc:
        archive.extract_first(path)
    assert exc.value.code == 'archive_too_many_members'


def test_reject_compression_bomb(tmp_path):
    data = fx.zip_bytes({'big.xml': b'A' * (2 * 1024 * 1024)})
    path = _archive_write(tmp_path, 'bomb.zip', data)
    with pytest.raises(archive.ArchiveError) as exc:
        archive.extract_first(path)
    assert exc.value.code == 'archive_bomb'


def test_reject_no_supported_member(tmp_path):
    data = fx.zip_bytes({'readme.txt': b'hello'})
    path = _archive_write(tmp_path, 'plain.zip', data)
    with pytest.raises(archive.ArchiveError) as exc:
        archive.extract_first(path)
    assert exc.value.code == 'archive_no_supported_member'


def test_router_reports_archive_error(tmp_path):
    data = fx.zip_bytes({'readme.txt': b'hello'})
    path = _archive_write(tmp_path, 'plain.zip', data)
    decision = router.route(path, file_name='plain.zip')
    assert decision.error_code == 'archive_no_supported_member'


# ── T1-2 通道路由 ────────────────────────────────────────────────────────

def _router_write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path), name


def test_route_xml(tmp_path):
    path, name = _router_write(tmp_path, 'invoice.xml', fx.xml_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_XML
    assert decision.error_code is None


def test_route_ofd(tmp_path):
    path, name = _router_write(tmp_path, 'invoice.ofd', fx.ofd_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_OFD
    assert decision.container == 'ofd'


def test_route_text_pdf(tmp_path):
    path, name = _router_write(tmp_path, 'invoice.pdf', fx.text_pdf_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_PDF_TEXT
    assert decision.page_count == 1


def test_route_scanned_pdf_to_ocr(tmp_path):
    path, name = _router_write(tmp_path, 'scan.pdf', fx.scanned_pdf_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_OCR
    assert 'pdf_no_text_layer' in decision.warnings


def test_route_image_to_ocr(tmp_path):
    path, name = _router_write(tmp_path, 'photo.jpg', fx.jpg_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_OCR


def test_route_zip_package_picks_xml(tmp_path):
    path, name = _router_write(tmp_path, 'voucher.zip', fx.package_bytes())
    decision = router.route(path, file_name=name)
    assert decision.channel == C.CHANNEL_XML
    assert decision.container == 'zip'
    assert decision.member_name == 'invoice.xml'
    assert decision.data.startswith(b'<?xml')


def test_route_unreadable(tmp_path):
    path, name = _router_write(tmp_path, 'blob.bin', b'\x00\x01\x02hello')
    decision = router.route(path, file_name=name)
    assert decision.error_code == C.ERROR_UNREADABLE


def test_route_pdf_page_limit(tmp_path):
    path, name = _router_write(tmp_path, 'invoice.pdf', fx.text_pdf_bytes())
    decision = router.route(path, file_name=name, max_pages=0)
    assert decision.error_code == C.ERROR_PDF_PAGE_LIMIT


# ── T1-4/T1-5 XML / OFD 解析器 ────────────────────────────────────────────

def _xml_fields(result):
    return {field.key: field for field in result.fields if field.line_no == 0}


def _xml_lines(result):
    return [field for field in result.fields if field.line_no > 0]


def test_xml_header_and_lines():
    result = xml_cn.parse(data=fx.xml_bytes())
    fields = _xml_fields(result)
    assert result.channel == C.CHANNEL_XML
    assert fields['supplier_invoice_no'].value == '24312000000012345678'
    assert fields['invoice_date'].value == '2026-11-01'
    assert fields['gross_amount'].value == '113.00'
    assert fields['supplier_tax_no'].value == '91310000MA1K000001'
    assert fields['buyer_name'].value == '示例采购有限公司'
    assert fields['gross_amount'].confidence == 1.0
    lines = _xml_lines(result)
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
    fields = _xml_fields(result)
    assert result.channel == C.CHANNEL_OFD
    assert result.page_count == 1
    assert fields['supplier_invoice_no'].value == '24312000000012345678'
    assert fields['invoice_date'].value == '2026-11-01'
    assert fields['gross_amount'].value == '113.00'
    bbox = fields['supplier_invoice_no'].bbox
    assert bbox is not None
    assert all(0.0 <= part <= 1.0 for part in bbox)
    assert fields['supplier_invoice_no'].confidence == 0.95


# ── T1-6 PDF 文本层解析器 ─────────────────────────────────────────────────

def _pdf_fields(result):
    return {field.key: field for field in result.fields}


def test_pdf_text_header_hit_rate():
    result = pdf_text.parse(data=fx.text_pdf_bytes())
    fields = _pdf_fields(result)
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
    bbox = _pdf_fields(result)['supplier_invoice_no'].bbox
    assert bbox is not None
    assert all(0.0 <= part <= 1.0 for part in bbox)


# ── T1-7 OCR 兜底通道 ────────────────────────────────────────────────────

def _engine_available() -> bool:
    try:
        import rapidocr  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def test_ocr_disabled_raises(monkeypatch):
    monkeypatch.setenv('EXTRACTION_OCR_ENABLED', '0')
    with pytest.raises(base.ParseError) as exc:
        ocr_cn.parse(data=fx.jpg_bytes(), file_name='photo.jpg')
    assert exc.value.error_code == C.ERROR_NO_TEXT
    assert 'disabled' in str(exc.value).lower() or '禁用' in str(exc.value)


@pytest.mark.skipif(not _engine_available(), reason='OCR 引擎未安装')
def test_ocr_image_extracts_fields(monkeypatch):
    monkeypatch.setenv('EXTRACTION_OCR_ENABLED', '1')
    result = ocr_cn.parse(data=fx.jpg_bytes(), file_name='photo.jpg')
    assert result.channel == C.CHANNEL_OCR
    assert result.engine == 'rapidocr'


# ── T1-8 票种 / 辖区 / 标准推断 ───────────────────────────────────────────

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


# ── 共享迁移库 fixture（查验登记 / 运行指标） ──────────────────────────────

ENUM_DDL = (
    'CREATE TABLE IF NOT EXISTS enum_types ('
    'id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL, '
    "category VARCHAR(200) NOT NULL CHECK (category IN ('system', 'business')), "
    'mutability VARCHAR(200) NOT NULL, description TEXT, created_at DATETIME);'
    'CREATE TABLE IF NOT EXISTS enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id VARCHAR(200) NOT NULL, '
    'code VARCHAR(200) NOT NULL, name VARCHAR(200) NOT NULL, '
    'sort_order INTEGER DEFAULT 0, is_system INTEGER DEFAULT 0, '
    'is_active INTEGER DEFAULT 1, created_at DATETIME);'
)


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture
def ds(tmp_path):
    from meta.tests import test_db_support as _tds

    conn = _tds.new_compat_conn('extraction_compliance.db', tmp_path=tmp_path)
    conn.executescript(ENUM_DDL)
    conn.commit()
    assert v269.migrate_conn(conn) is True
    assert v430.migrate_conn(conn) is True
    yield _tds.CompatSchemaDS(conn)


# ── M3 T3-4 查验登记 / 批量导入 ───────────────────────────────────────────

IDENTITY_A = '044031900111-12345678'
IDENTITY_B = '044031900222-87654321'


def _compliance_attach(ds, sha):
    return ds.insert('attachments', {
        'original_file_name': 'invoice.xml',
        'mime_type': 'application/xml',
        'size_bytes': 10,
        'sha256': sha,
        'storage_key': '',
        'category': 'invoice_image',
        'status': 'active',
        'uploaded_by': 'tester',
        'uploaded_at': '2026-12-02 00:00:00',
    })


def _compliance_extraction(ds, *, sha, version, invoice_identity=None):
    attachment_id = _compliance_attach(ds, sha)
    return ds.insert('attachment_extractions', {
        'attachment_id': attachment_id,
        'attachment_sha256': sha,
        'engine': 'rapidocr',
        'engine_version': version,
        'channel': C.CHANNEL_XML,
        'jurisdiction': C.JURISDICTION_CN,
        'invoice_identity': invoice_identity,
        'status': C.STATUS_SUCCEEDED,
        'tenant_id': 1,
    })


def test_verification_fans_out_to_same_identity(ds):
    first = _compliance_extraction(ds, sha='1' * 64, version='1',
                                   invoice_identity=IDENTITY_A)
    second = _compliance_extraction(ds, sha='2' * 64, version='2',
                                    invoice_identity=IDENTITY_A)
    other = _compliance_extraction(ds, sha='3' * 64, version='3',
                                   invoice_identity=IDENTITY_B)

    touched = compliance.apply_verification(
        ds, ds.find_by_id('attachment_extractions', first),
        {'verify_status': C.VERIFY_VERIFIED}, C.VERIFY_CHANNEL_MANUAL,
        tenant_id=1)

    assert sorted(touched) == sorted([first, second])
    for extraction_id in (first, second):
        row = ds.find_by_id('attachment_extractions', extraction_id)
        assert row['verify_status'] == C.VERIFY_VERIFIED
        assert row['verify_channel'] == C.VERIFY_CHANNEL_MANUAL
        assert row['verified_at']
    untouched = ds.find_by_id('attachment_extractions', other)
    assert untouched['verify_status'] == C.VERIFY_UNVERIFIED


def test_verification_without_identity_only_updates_self(ds):
    solo = _compliance_extraction(ds, sha='4' * 64, version='4',
                                  invoice_identity=None)
    touched = compliance.apply_verification(
        ds, ds.find_by_id('attachment_extractions', solo),
        {'verify_status': C.VERIFY_MISMATCH}, C.VERIFY_CHANNEL_MANUAL,
        tenant_id=1)
    assert touched == [solo]
    row = ds.find_by_id('attachment_extractions', solo)
    assert row['verify_status'] == C.VERIFY_MISMATCH
    assert row['verified_at']


def test_invalid_verify_status_rejected(ds):
    extraction_id = _compliance_extraction(ds, sha='5' * 64, version='5',
                                           invoice_identity=IDENTITY_A)
    with pytest.raises(compliance.ComplianceError) as exc:
        compliance.apply_verification(
            ds, ds.find_by_id('attachment_extractions', extraction_id),
            {'verify_status': 'maybe'}, C.VERIFY_CHANNEL_MANUAL, tenant_id=1)
    assert exc.value.code == 'data_invalid'
    assert exc.value.status == 400


def test_find_rows_by_identity_is_tenant_scoped(ds):
    first = _compliance_extraction(ds, sha='6' * 64, version='6',
                                   invoice_identity=IDENTITY_A)
    _compliance_extraction(ds, sha='7' * 64, version='7',
                           invoice_identity=IDENTITY_B)

    rows = compliance.find_rows_by_identity(ds, IDENTITY_A, tenant_id=1)
    assert [int(row['id']) for row in rows] == [first]
    assert compliance.find_rows_by_identity(ds, 'none', tenant_id=1) == []


# ── M6 T6-1 运行指标聚合 ─────────────────────────────────────────────────

def _metrics_attach(ds, marker):
    return ds.insert('attachments', {
        'original_file_name': 'invoice%s.xml' % marker,
        'mime_type': 'application/xml',
        'size_bytes': 10,
        'sha256': marker * 64,
        'storage_key': '',
        'category': 'invoice_image',
        'status': 'active',
        'uploaded_by': 'tester',
        'uploaded_at': '2026-12-02 00:00:00',
    })


def _metrics_extraction(ds, marker, status, channel, duration=None,
                        error_code=None, drafted=False):
    attachment_id = _metrics_attach(ds, marker)
    return ds.insert('attachment_extractions', {
        'attachment_id': attachment_id,
        'attachment_sha256': marker * 64,
        'doc_type': 'vendor_invoice',
        'engine': 'test',
        'engine_version': '1.0',
        'channel': channel,
        'status': status,
        'error_code': error_code,
        'duration_ms': duration,
        'draft_target_type': 'vendor_invoice' if drafted else None,
        'draft_target_id': 100 + ord(marker) if drafted else None,
        'requested_by': 'tester',
        'created_at': '2026-12-02 00:00:00',
        'tenant_id': 1,
    })


def _correct_header(ds, extraction_id):
    ds.insert('attachment_extraction_fields', {
        'extraction_id': extraction_id, 'field_key': 'gross_amount',
        'line_no': 0, 'field_value': '113', 'value_type': 'number',
        'confidence': 0.9, 'is_inferred': 0, 'is_ambiguous': 0,
        'corrected_by': 'tester', 'corrected_at': '2026-12-02 01:00:00',
        'tenant_id': 1})


def test_summary_counts_and_channels(ds):
    _metrics_extraction(ds, 'a', C.STATUS_SUCCEEDED, 'xml', 100, drafted=True)
    _metrics_extraction(ds, 'b', C.STATUS_SUCCEEDED, 'xml', 300)
    _metrics_extraction(ds, 'c', C.STATUS_SUCCEEDED, 'ocr', 500, drafted=True)
    _metrics_extraction(ds, 'd', C.STATUS_FAILED, 'ocr', 200,
                        error_code='extraction_timeout')
    _metrics_extraction(ds, 'e', C.STATUS_FAILED, 'ocr', 900,
                        error_code='extraction_timeout')

    data = metrics.summary(ds)
    assert data['total'] == 5
    assert data['succeeded'] == 3
    assert data['failed'] == 2
    assert data['success_rate'] == pytest.approx(0.6)
    assert data['by_status'] == {C.STATUS_SUCCEEDED: 3, C.STATUS_FAILED: 2}

    xml = next(c for c in data['channels'] if c['channel'] == 'xml')
    assert xml['total'] == 2
    assert xml['success_rate'] == 1.0
    assert xml['avg_duration_ms'] == 200.0
    assert xml['p50_ms'] == 100
    assert xml['p95_ms'] == 300

    ocr = next(c for c in data['channels'] if c['channel'] == 'ocr')
    assert ocr['total'] == 3
    assert ocr['succeeded'] == 1
    assert ocr['failed'] == 2

    assert data['failures'][0]['error_code'] == 'extraction_timeout'
    assert data['failures'][0]['count'] == 2
    assert data['failures'][0]['share'] == pytest.approx(0.4)


def test_stp_counts_untouched_drafts(ds):
    first = _metrics_extraction(ds, 'a', C.STATUS_SUCCEEDED, 'xml', 100,
                                drafted=True)
    _correct_header(ds, first)
    _metrics_extraction(ds, 'b', C.STATUS_SUCCEEDED, 'xml', 100, drafted=True)
    _metrics_extraction(ds, 'c', C.STATUS_SUCCEEDED, 'ocr', 100)

    data = metrics.summary(ds)
    assert data['draft_created'] == 2
    assert data['stp']['untouched_drafts'] == 1
    assert data['stp']['rate'] == pytest.approx(1 / 3, abs=1e-4)


def test_date_range_filters(ds):
    _metrics_extraction(ds, 'a', C.STATUS_SUCCEEDED, 'xml', 100)

    data = metrics.summary(ds, date_from='2000-01-01', date_to='2000-01-02')
    assert data['total'] == 0