# -*- coding: utf-8 -*-
"""发票池与门禁（M3 T3-1 / T3-2 / T3-3）。"""

import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v430__document_extraction as v430
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import identity, pool, resolvers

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
)

BUYER_TAX = '91310000TESTBUYER'
SUPPLIER_TAX = '91310000TESTVENDOR'


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'extraction_pool.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(ENUM_DDL)
        conn.executescript(MASTER_DDL)
        conn.commit()
    finally:
        conn.close()
    assert v269.migrate(path) is True
    assert v430.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _seed_org(ds, *, code=BUYER_TAX, org_name='我方组织', org_code='ORG1',
              party_code='PB1'):
    org_id = ds.insert('orgs', {
        'code': org_code, 'name': org_name, 'status': 'active'})
    party_id = ds.insert('parties', {
        'code': party_code, 'name': org_name, 'party_type': 'organization',
        'source': 'org', 'org_id': org_id, 'status': 'active'})
    ds.insert('party_tax_registrations', {
        'party_id': party_id, 'registration_number': code,
        'tax_type': 'vat', 'status': 'active'})
    return org_id, party_id


def _seed_supplier(ds, *, tax_no=SUPPLIER_TAX, name='测试供应商',
                   account_name='默认账户'):
    party_id = ds.insert('parties', {
        'code': 'PS1', 'name': name, 'party_type': 'organization',
        'source': None, 'status': 'active'})
    ds.insert('party_tax_registrations', {
        'party_id': party_id, 'registration_number': tax_no,
        'tax_type': 'vat', 'status': 'active'})
    relation_id = ds.insert('party_relations', {
        'party1_id': party_id, 'party2_id': party_id, 'role': 'vendor',
        'internal_mark': 'external', 'status': 'active'})
    account_id = ds.insert('vendor_accounts', {
        'relation_id': relation_id, 'name': account_name})
    return party_id, account_id


def _attach(ds):
    return ds.insert('attachments', {
        'original_file_name': 'invoice.xml',
        'mime_type': 'application/xml',
        'size_bytes': 10,
        'sha256': 'c' * 64,
        'storage_key': '',
        'category': 'invoice_image',
        'status': 'active',
        'uploaded_by': 'tester',
        'uploaded_at': '2026-12-02 00:00:00',
    })


def _extraction(ds, attachment_id, **overrides):
    payload = {
        'attachment_id': attachment_id,
        'attachment_sha256': 'c' * 64,
        'engine': 'rapidocr',
        'engine_version': '1.0',
        'channel': C.CHANNEL_XML,
        'jurisdiction': C.JURISDICTION_CN,
        'doc_subtype': C.DOC_SUBTYPE_DIGITAL_SPECIAL,
        'status': C.STATUS_SUCCEEDED,
        'tenant_id': 1,
    }
    payload.update(overrides)
    return ds.insert('attachment_extractions', payload)


def _field(ds, extraction_id, key, value):
    ds.insert('attachment_extraction_fields', {
        'extraction_id': extraction_id,
        'field_key': key,
        'line_no': 0,
        'field_value': value,
        'value_type': C.VALUE_TYPE_STRING,
        'tenant_id': 1,
    })


# ------------------------------------------------------------------ identity

def test_identity_normalizes_same_invoice_formats():
    a = identity.build_invoice_identity('044031900111', ' 1234-5678 ')
    b = identity.build_invoice_identity('044031900111', '１２３４５６７８')
    assert a == b == '044031900111-12345678'
    assert identity.build_invoice_identity('044031900111', '   ') is None


# ------------------------------------------------------------------ resolvers

def test_resolve_org_unique_none_multiple(ds):
    org_id, party_id = _seed_org(ds)
    hit = resolvers.resolve_org_by_tax_no(ds, BUYER_TAX, tenant_id=1)
    assert hit['status'] == resolvers.STATUS_UNIQUE
    assert hit['org_id'] == org_id and hit['party_id'] == party_id

    miss = resolvers.resolve_org_by_tax_no(ds, 'NO-SUCH-TAX', tenant_id=1)
    assert miss['status'] == resolvers.STATUS_NONE
    assert miss['org_id'] is None

    second_org = ds.insert('orgs', {
        'code': 'ORG2', 'name': '第二组织', 'status': 'active'})
    second_party = ds.insert('parties', {
        'code': 'PB2', 'name': '第二组织', 'source': 'org',
        'org_id': second_org, 'status': 'active'})
    ds.insert('party_tax_registrations', {
        'party_id': second_party, 'registration_number': BUYER_TAX,
        'status': 'active'})
    multi = resolvers.resolve_org_by_tax_no(ds, BUYER_TAX, tenant_id=1)
    assert multi['status'] == resolvers.STATUS_MULTIPLE
    assert multi['org_id'] is None


def test_resolve_supplier_unique_and_master_lookup(ds):
    party_id, account_id = _seed_supplier(ds)
    hit = resolvers.resolve_supplier_by_tax_no(ds, SUPPLIER_TAX, tenant_id=1)
    assert hit['status'] == resolvers.STATUS_UNIQUE
    assert hit['supplier_party_id'] == party_id
    assert hit['supplier_account_id'] == account_id

    ds.insert('currencies', {'code': 'CNY', 'name': '人民币'})
    ds.insert('uoms', {'code': 'EA', 'name': '个'})
    ds.insert('items', {'code': 'ITEM01', 'name': '办公用品'})
    assert resolvers.resolve_currency(ds, 'cny', tenant_id=1) is not None
    assert resolvers.resolve_uom(ds, 'EA', tenant_id=1) is not None
    assert resolvers.resolve_item(ds, code='item01', tenant_id=1) is not None
    assert resolvers.resolve_currency(ds, 'USD', tenant_id=1) is None


# ------------------------------------------------------------------ 处置评估

def test_evaluate_disposition_states_and_reasons():
    unique_buyer = {'status': resolvers.STATUS_UNIQUE, 'org_id': 7}
    none_buyer = {'status': resolvers.STATUS_NONE, 'org_id': None}
    multi_buyer = {'status': resolvers.STATUS_MULTIPLE, 'org_id': None}
    unique_supplier = {'status': resolvers.STATUS_UNIQUE}
    none_supplier = {'status': resolvers.STATUS_NONE}

    base = dict(doc_subtype=C.DOC_SUBTYPE_DIGITAL_SPECIAL,
                jurisdiction=C.JURISDICTION_CN, buyer_tax_no=BUYER_TAX)

    overseas = pool.evaluate_disposition(
        doc_subtype=C.DOC_SUBTYPE_DIGITAL_SPECIAL, jurisdiction='US',
        buyer_tax_no=BUYER_TAX, buyer=unique_buyer, supplier=unique_supplier)
    assert overseas['disposition'] == C.DISPOSITION_UNSUPPORTED
    assert overseas['disposition_reason'] == C.DISPOSITION_REASON_OVERSEAS

    subtype = pool.evaluate_disposition(
        doc_subtype='train_ticket', jurisdiction=C.JURISDICTION_CN,
        buyer_tax_no=BUYER_TAX, buyer=unique_buyer, supplier=unique_supplier)
    assert subtype['disposition'] == C.DISPOSITION_UNSUPPORTED
    assert subtype['disposition_reason'] == C.DISPOSITION_REASON_UNSUPPORTED

    excluded = pool.evaluate_disposition(
        buyer=none_buyer, supplier=none_supplier, **base)
    assert excluded['disposition'] == C.DISPOSITION_EXCLUDED
    assert excluded['disposition_reason'] == C.DISPOSITION_REASON_NOT_OUR_ORG

    pending_multi = pool.evaluate_disposition(
        buyer=multi_buyer, supplier=unique_supplier, **base)
    assert pending_multi['disposition'] == C.DISPOSITION_PENDING

    pending_supplier = pool.evaluate_disposition(
        buyer=unique_buyer, supplier=none_supplier, **base)
    assert pending_supplier['disposition'] == C.DISPOSITION_PENDING

    ready = pool.evaluate_disposition(
        buyer=unique_buyer, supplier=unique_supplier, **base)
    assert ready['disposition'] == C.DISPOSITION_AP_DRAFT
    assert ready['buyer_org_id'] == 7


def test_finalize_writes_identity_buyer_and_disposition(ds):
    org_id, _ = _seed_org(ds)
    _seed_supplier(ds)
    attachment_id = _attach(ds)
    extraction_id = _extraction(ds, attachment_id)

    _field(ds, extraction_id, 'invoice_code', '044031900111')
    _field(ds, extraction_id, 'supplier_invoice_no', '12345678')
    _field(ds, extraction_id, 'buyer_tax_no', BUYER_TAX)
    _field(ds, extraction_id, 'supplier_tax_no', SUPPLIER_TAX)

    updates = pool.finalize(ds, extraction_id, tenant_id=1)
    assert updates['invoice_identity'] == '044031900111-12345678'
    assert updates['buyer_org_id'] == org_id
    assert updates['disposition'] == C.DISPOSITION_AP_DRAFT

    row = ds.find_by_id('attachment_extractions', extraction_id)
    assert row['invoice_identity'] == '044031900111-12345678'
    assert row['disposition'] == C.DISPOSITION_AP_DRAFT
    assert row['buyer_org_id'] == org_id


def test_finalize_excludes_non_our_org(ds):
    attachment_id = _attach(ds)
    extraction_id = _extraction(ds, attachment_id)
    _field(ds, extraction_id, 'invoice_code', '044031900111')
    _field(ds, extraction_id, 'supplier_invoice_no', '87654321')
    _field(ds, extraction_id, 'buyer_tax_no', '91310000SOMEONEELSE')

    updates = pool.finalize(ds, extraction_id, tenant_id=1)
    assert updates['disposition'] == C.DISPOSITION_EXCLUDED
    assert updates['disposition_reason'] == C.DISPOSITION_REASON_NOT_OUR_ORG
    assert updates['buyer_org_id'] is None