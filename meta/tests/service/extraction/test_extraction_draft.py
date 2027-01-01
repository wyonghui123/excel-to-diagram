# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具 DDL 沿用平台表定义（AUTOINCREMENT），经兼容连接 SQLite/PG 双后端均已验证
"""建草稿（M4 T4-1 / T4-2 / T4-3 / T4-4）。"""

import json
import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v430__document_extraction as v430
from meta.migrations.v252__vendor_invoice_object import HEADER_DDL, LINE_DDL
from meta.services.document_extraction import confidence
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import draft_service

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

MASTER_DDL = (
    'CREATE TABLE IF NOT EXISTS orgs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(40), name VARCHAR(200), '
    "status VARCHAR(20) DEFAULT 'active', tenant_id INTEGER DEFAULT 1);"
    'CREATE TABLE IF NOT EXISTS parties ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(40), name VARCHAR(200), '
    "party_type VARCHAR(30), source VARCHAR(30), org_id INTEGER, "
    "status VARCHAR(20) DEFAULT 'active', tenant_id INTEGER DEFAULT 1);"
    'CREATE TABLE IF NOT EXISTS party_tax_registrations ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, party_id INTEGER NOT NULL, '
    "tax_type VARCHAR(30) DEFAULT 'vat', registration_number VARCHAR(60) NOT NULL, "
    "is_primary INTEGER DEFAULT 0, status VARCHAR(20) DEFAULT 'active', "
    'tenant_id INTEGER DEFAULT 1);'
    'CREATE TABLE IF NOT EXISTS party_relations ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, party1_id INTEGER NOT NULL, '
    'party2_id INTEGER NOT NULL, role VARCHAR(30) NOT NULL, '
    "internal_mark VARCHAR(30), le_org_id INTEGER, status VARCHAR(20) DEFAULT 'active', "
    'tenant_id INTEGER DEFAULT 1);'
    'CREATE TABLE IF NOT EXISTS vendor_accounts ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, relation_id INTEGER NOT NULL, '
    'name VARCHAR(200), tenant_id INTEGER DEFAULT 1);'
    'CREATE TABLE IF NOT EXISTS currencies ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(10), name VARCHAR(50), '
    "status VARCHAR(20) DEFAULT 'active', tenant_id INTEGER DEFAULT 1);"
    'CREATE TABLE IF NOT EXISTS uoms ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(20), name VARCHAR(50), '
    "status VARCHAR(20) DEFAULT 'active', tenant_id INTEGER DEFAULT 1);"
    'CREATE TABLE IF NOT EXISTS items ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(40), name VARCHAR(200), '
    "status VARCHAR(20) DEFAULT 'active', base_uom_id INTEGER, "
    'tenant_id INTEGER DEFAULT 1);'
    'CREATE TABLE IF NOT EXISTS type_definitions ('
    'id INTEGER PRIMARY KEY, code VARCHAR(40), scope_bo VARCHAR(60), '
    'level VARCHAR(20) DEFAULT \'header\', number_sequence_id INTEGER, '
    "status VARCHAR(20) DEFAULT 'active');"
    'CREATE TABLE IF NOT EXISTS number_sequences ('
    'id INTEGER PRIMARY KEY, code VARCHAR(30) UNIQUE, pattern VARCHAR(80), '
    'scope_fields TEXT, date_field VARCHAR(30) DEFAULT \'order_date\', '
    "start_value INTEGER DEFAULT 1, on_exhaust VARCHAR(20) DEFAULT 'error');"
)

BUYER_TAX = '91310000TESTBUYER'
SUPPLIER_TAX = '91310000TESTVENDOR'
TYPE_ID = 9001
SEQUENCE_ID = 9101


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

    conn = _tds.new_compat_conn('extraction_draft.db', tmp_path=tmp_path)
    conn.executescript(ENUM_DDL)
    conn.executescript(MASTER_DDL)
    conn.executescript(HEADER_DDL)
    conn.executescript(LINE_DDL)
    conn.commit()
    assert v269.migrate_conn(conn) is True
    assert v430.migrate_conn(conn) is True
    source = _tds.CompatSchemaDS(conn)
    source.insert('type_definitions', {
        'id': TYPE_ID, 'code': 'VENDOR_INVOICE', 'scope_bo': 'vendor_invoice',
        'level': 'header', 'number_sequence_id': SEQUENCE_ID,
        'status': 'active'})
    source.insert('number_sequences', {
        'id': SEQUENCE_ID, 'code': 'VI', 'pattern': 'VI-{DATE:yyyymm}-{SEQ:4}',
        'scope_fields': '[]', 'date_field': 'invoice_date',
        'start_value': 1, 'on_exhaust': 'error'})
    yield source


def _seed_master(ds):
    org_id = ds.insert('orgs', {'code': 'ORG1', 'name': '我方组织', 'status': 'active'})
    buyer_party = ds.insert('parties', {
        'code': 'PB1', 'name': '我方组织', 'party_type': 'organization',
        'source': 'org', 'org_id': org_id, 'status': 'active'})
    ds.insert('party_tax_registrations', {
        'party_id': buyer_party, 'registration_number': BUYER_TAX,
        'tax_type': 'vat', 'status': 'active'})

    supplier_party = ds.insert('parties', {
        'code': 'PS1', 'name': '测试供应商', 'party_type': 'organization',
        'source': None, 'status': 'active'})
    ds.insert('party_tax_registrations', {
        'party_id': supplier_party, 'registration_number': SUPPLIER_TAX,
        'tax_type': 'vat', 'status': 'active'})
    relation_id = ds.insert('party_relations', {
        'party1_id': supplier_party, 'party2_id': supplier_party, 'role': 'vendor',
        'internal_mark': 'external', 'status': 'active'})
    account_id = ds.insert('vendor_accounts', {
        'relation_id': relation_id, 'name': '默认账户'})

    currency_id = ds.insert('currencies', {'code': 'CNY', 'name': '人民币'})
    uom_id = ds.insert('uoms', {'code': 'EA', 'name': '个'})
    item_id = ds.insert('items', {'code': 'ITEM1', 'name': '办公用品'})
    return {
        'org_id': org_id, 'supplier_party_id': supplier_party,
        'supplier_account_id': account_id, 'currency_id': currency_id,
        'uom_id': uom_id, 'item_id': item_id,
    }


def _attach(ds, marker='c'):
    return ds.insert('attachments', {
        'original_file_name': 'invoice.xml',
        'mime_type': 'application/xml',
        'size_bytes': 10,
        'sha256': marker * 64,
        'storage_key': '',
        'category': 'invoice_image',
        'status': 'active',
        'uploaded_by': 'tester',
        'uploaded_at': '2026-12-02 00:00:00',
    })


def _extraction(ds, attachment_id, master, **overrides):
    data = {
        'attachment_id': attachment_id,
        'attachment_sha256': 'c' * 64,
        'doc_type': 'vendor_invoice',
        'engine': 'xml',
        'engine_version': '1.0',
        'channel': 'xml',
        'status': C.STATUS_SUCCEEDED,
        'doc_subtype': C.DOC_SUBTYPE_DIGITAL_SPECIAL,
        'jurisdiction': C.JURISDICTION_CN,
        'invoice_identity': 'code:12345678',
        'disposition': C.DISPOSITION_AP_DRAFT,
        'buyer_org_id': master['org_id'],
        'verify_status': C.VERIFY_VERIFIED,
        'warnings_json': '[]',
        'raw_json': json.dumps({'inference': {'category': 'invoice'}}),
        'requested_by': 'tester',
        'tenant_id': 1,
    }
    data.update(overrides)
    return ds.insert('attachment_extractions', data)


def _fields(ds, extraction_id, master, **overrides):
    header = {
        'supplier_invoice_no': '12345678',
        'supplier_tax_no': SUPPLIER_TAX,
        'buyer_tax_no': BUYER_TAX,
        'invoice_date': '2026-11-20',
        'currency': 'CNY',
        'net_amount': '100.00',
        'tax_amount': '13.00',
        'gross_amount': '113.00',
        'invoice_code': '044031900111',
        'invoice_subtype': C.DOC_SUBTYPE_DIGITAL_SPECIAL,
        'check_code': '012345678901234567',
    }
    header.update(overrides)
    for key, value in header.items():
        ds.insert('attachment_extraction_fields', {
            'extraction_id': extraction_id, 'field_key': key, 'line_no': 0,
            'field_value': value, 'value_type': 'string', 'confidence': 0.95,
            'is_inferred': 0, 'is_ambiguous': 0, 'tenant_id': 1})
    line = {
        'item_name': '办公用品', 'qty': '2', 'unit_price': '50',
        'tax_rate': '13', 'uom': 'EA',
        'line_net_amount': '100.00', 'line_tax_amount': '13.00',
        'line_gross_amount': '113.00',
    }
    for key, value in line.items():
        ds.insert('attachment_extraction_fields', {
            'extraction_id': extraction_id, 'field_key': key, 'line_no': 1,
            'field_value': value, 'value_type': 'string', 'confidence': 0.95,
            'is_inferred': 0, 'is_ambiguous': 0, 'tenant_id': 1})


@pytest.fixture
def seeded(ds):
    master = _seed_master(ds)
    attachment_id = _attach(ds)
    extraction_id = _extraction(ds, attachment_id, master)
    _fields(ds, extraction_id, master)
    return ds, master, extraction_id


# ------------------------------------------------------------------ 正常路径

def test_precheck_ok(seeded):
    ds, _, extraction_id = seeded
    result = draft_service.precheck(ds, extraction_id, tenant_id=1)
    assert result.ok, result.to_dict()
    assert result.details['confidence_avg'] == pytest.approx(0.95)


def test_create_draft_maps_header_and_lines(seeded):
    ds, master, extraction_id = seeded
    created = draft_service.create_draft(ds, extraction_id, tenant_id=1)

    assert created['created'] is True
    assert created['draft_target_type'] == 'vendor_invoice'
    assert created['invoice_no'].startswith('VI-')
    invoice_id = created['draft_target_id']

    header = ds.query('SELECT * FROM vendor_invoices WHERE id = ?', [invoice_id])[0]
    assert header['invoice_no'] == created['invoice_no']
    assert header['supplier_invoice_no'] == '12345678'
    assert header['supplier_party_id'] == master['supplier_party_id']
    assert header['supplier_account_id'] == master['supplier_account_id']
    assert header['supplier_tax_no'] == SUPPLIER_TAX
    assert header['org_id'] == master['org_id']
    assert header['currency_id'] == master['currency_id']
    assert header['document_type_id'] == TYPE_ID
    assert header['document_category'] == 'invoice'
    assert header['direction'] == 1
    assert header['status'] == 'draft'
    assert header['match_mode'] == 'po_based'
    assert header['match_status'] == 'unmatched'
    assert header['match_pricing_mode'] == 'manual'
    assert header['exchange_rate'] == 1
    assert header['rounding_diff'] == 0
    assert float(header['net_amount']) == pytest.approx(100.0)
    assert float(header['tax_amount']) == pytest.approx(13.0)
    assert float(header['gross_amount']) == pytest.approx(113.0)

    line = ds.query(
        'SELECT * FROM vendor_invoice_lines WHERE invoice_id = ?', [invoice_id])[0]
    assert line['line_no'] == 1
    assert line['item_id'] == master['item_id']
    assert line['uom_id'] == master['uom_id']
    assert line['description'] == '办公用品'
    assert float(line['qty']) == pytest.approx(2.0)
    assert float(line['unit_price']) == pytest.approx(50.0)
    assert float(line['net_amount']) == pytest.approx(100.0)
    assert float(line['tax_amount']) == pytest.approx(13.0)
    assert float(line['gross_amount']) == pytest.approx(113.0)
    assert line['match_status'] == 'unmatched'

    extraction = ds.query(
        'SELECT * FROM attachment_extractions WHERE id = ?', [extraction_id])[0]
    assert extraction['draft_target_type'] == 'vendor_invoice'
    assert extraction['draft_target_id'] == invoice_id
    assert extraction['draft_created_at']
    assert extraction['confidence_avg'] == pytest.approx(0.95)


def test_create_draft_is_idempotent(seeded):
    ds, _, extraction_id = seeded
    first = draft_service.create_draft(ds, extraction_id, tenant_id=1)
    second = draft_service.create_draft(ds, extraction_id, tenant_id=1)

    assert second['created'] is False
    assert second['draft_target_id'] == first['draft_target_id']
    assert second['invoice_no'] == first['invoice_no']
    rows = ds.query('SELECT COUNT(*) AS n FROM vendor_invoices')
    assert int(rows[0]['n']) == 1


# ------------------------------------------------------------------ 阻断场景

def _blocked(ds, extraction_id):
    result = draft_service.precheck(ds, extraction_id, tenant_id=1)
    return result.ok, result.code


def _set_header_field(ds, extraction_id, key, value):
    rows = ds.query(
        'SELECT id FROM attachment_extraction_fields '
        'WHERE extraction_id = ? AND field_key = ? AND line_no = 0',
        [extraction_id, key])
    ds.update('attachment_extraction_fields', int(rows[0]['id']),
              {'field_value': value})


def test_blocks_unverified(seeded):
    ds, master, extraction_id = seeded
    ds.update('attachment_extractions', extraction_id,
              {'verify_status': C.VERIFY_UNVERIFIED})
    ok, code = _blocked(ds, extraction_id)
    assert ok is False
    assert code == C.ERROR_VERIFICATION_REQUIRED


def test_blocks_missing_check_code(seeded):
    ds, _, extraction_id = seeded
    _set_header_field(ds, extraction_id, 'check_code', '')
    ok, code = _blocked(ds, extraction_id)
    assert ok is False
    assert code == C.ERROR_VERIFICATION_FIELDS_MISSING


def test_blocks_unresolved_supplier(seeded):
    ds, master, extraction_id = seeded
    _set_header_field(ds, extraction_id, 'supplier_tax_no', '91310000UNKNOWN')
    ok, code = _blocked(ds, extraction_id)
    assert ok is False
    assert code == C.ERROR_SUPPLIER_UNRESOLVED


def test_blocks_red_invoice(seeded):
    ds, _, extraction_id = seeded
    ds.update('attachment_extractions', extraction_id, {
        'raw_json': json.dumps({'inference': {'category': 'invoice', 'is_red': True}}),
    })
    ok, code = _blocked(ds, extraction_id)
    assert ok is False
    assert code == C.ERROR_RED_INVOICE_MANUAL_FLOW


def test_blocks_duplicate_draft(seeded):
    ds, master, extraction_id = seeded
    draft_service.create_draft(ds, extraction_id, tenant_id=1)

    attachment_id = _attach(ds, 'd')
    other_id = _extraction(
        ds, attachment_id, master,
        attachment_sha256='d' * 64, invoice_identity='code:12345678')
    _fields(ds, other_id, master)

    ok, code = _blocked(ds, other_id)
    assert ok is False
    assert code == C.ERROR_DUPLICATE_INVOICE


# ------------------------------------------------------------------ 告警

def test_amount_mismatch_is_warning_only(seeded):
    ds, _, extraction_id = seeded
    _set_header_field(ds, extraction_id, 'gross_amount', '120.00')
    result = draft_service.precheck(ds, extraction_id, tenant_id=1)
    assert result.ok is True
    assert C.ERROR_AMOUNT_MISMATCH in result.details['warnings']
    assert draft_service.WARN_LINES_TOTAL in result.details['warnings']


# ------------------------------------------------------------------ 置信度

def test_confidence_uses_header_fields_only():
    rows = [
        {'field_key': 'supplier_invoice_no', 'line_no': 0, 'confidence': 1.0},
        {'field_key': 'gross_amount', 'line_no': 0, 'confidence': 0.5},
        {'field_key': 'gross_amount', 'line_no': 1, 'confidence': 0.0},
        {'field_key': 'remark', 'line_no': 0, 'confidence': 1.0},
    ]
    assert confidence.compute_confidence(rows) == pytest.approx(0.375)
    assert confidence.merge_warnings(['a', 'b'], ['b', 'c']) == ['a', 'b', 'c']


def test_draft_tenant_param_stays_required():
    """代码层防复发：租户过滤参数不得回退成可选默认值（漏传会静默跨租户）。"""
    import inspect

    for fn in (draft_service.precheck, draft_service.create_draft):
        param = inspect.signature(fn).parameters.get('tenant_id')
        assert param is not None, f'{fn.__name__} 缺少 tenant_id 参数'
        assert param.default is inspect.Parameter.empty, (
            f'{fn.__name__}.tenant_id 必须必填；给默认值会让租户过滤在漏传时静默失效')
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, (
            f'{fn.__name__}.tenant_id 必须是 keyword-only（调用处显式写出过滤意图）')