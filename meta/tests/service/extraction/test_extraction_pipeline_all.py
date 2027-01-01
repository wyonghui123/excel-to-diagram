# ALLOW_RAW_SQL: 本文件含裸 SQL 建 enum / 主数据表与抽取队列断言，守卫豁免
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具 DDL 沿用平台表定义（AUTOINCREMENT），经兼容连接 SQLite/PG 双后端均已验证
"""文档抽取流水线合并测试（能力化 / 队列 / 发票池 / API）。

覆盖:
  · P1 抽取能力化：YAML 枚举 parity + DocumentProfile 加载校验
  · M2 T2-1/T2-2 抽取队列状态机 + worker 外壳
  · M3 T3-1/T3-2/T3-3 发票池与门禁
  · M2 T2-3/T2-4 抽取 API：路由 + 权限 + 最小业务写
"""

import sqlite3
from pathlib import Path

import pytest
import yaml
from flask import Flask

from meta.api.extraction_api import extraction_bp
from meta.core.datasource import get_data_source
from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v430__document_extraction as v430
from meta.services import attachment_service
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import identity, pool, queue
from meta.services.document_extraction import profile as profile_mod
from meta.services.document_extraction import resolvers
from meta.services.document_extraction.parsers import xml_cn
from meta.services.document_extraction.targets import (
    available,
    get_adapter,
    validate_profiles,
)
from meta.services.document_extraction.worker import ExtractionWorker
from meta.services.token_blacklist_service import token_blacklist_service
from meta.services.token_service import TokenService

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

    conn = _tds.new_compat_conn('extraction_pipeline.db', tmp_path=tmp_path)
    conn.executescript(ENUM_DDL)
    conn.executescript(MASTER_DDL)
    conn.commit()
    assert v269.migrate_conn(conn) is True
    assert v430.migrate_conn(conn) is True
    yield _tds.CompatSchemaDS(conn)


# ── P1 抽取能力化：YAML 枚举 parity + DocumentProfile ─────────────────────

ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = ROOT / 'meta' / 'schemas' / 'attachment_extraction.yaml'

# YAML 字段 id → constants 枚举元组
ENUM_FIELDS = {
    'doc_type': C.DOC_TYPES,
    'channel': C.CHANNELS,
    'doc_subtype': C.DOC_SUBTYPES,
    'jurisdiction': C.SUPPORTED_JURISDICTIONS,
    'disposition': C.DISPOSITIONS,
    'verify_status': C.VERIFY_STATUSES,
    'verify_channel': C.VERIFY_CHANNELS,
    'deduction_status': C.DEDUCTION_STATUSES,
    'status': C.STATUSES,
}

# 这两个字段当前是自由输入（不枚举展示），允许 YAML 无 options
FIELDS_WITHOUT_OPTIONS = {'doc_subtype', 'jurisdiction'}


def _schema_fields():
    with open(SCHEMA_PATH, 'r', encoding='utf-8') as fp:
        data = yaml.safe_load(fp)
    return {field['id']: field for field in data['fields']}


def test_yaml_enum_options_match_constants():
    fields = _schema_fields()
    missing = []
    for field_id, expected in ENUM_FIELDS.items():
        field = fields.get(field_id)
        assert field is not None, 'YAML 缺少字段 %s' % field_id
        options = (field.get('ui') or {}).get('options') or []
        if not options:
            missing.append(field_id)
            continue
        values = {item['value'] for item in options}
        assert values == set(expected), (
            '字段 %s 枚举漂移：YAML=%r constants=%r'
            % (field_id, sorted(values), sorted(expected)))
    assert set(missing) == FIELDS_WITHOUT_OPTIONS, (
        '未声明 options 的枚举字段发生变化：%r' % sorted(missing))


def test_vendor_invoice_profile_matches_constants():
    prof = profile_mod.get_profile(C.DOC_TYPE_VENDOR_INVOICE)
    assert prof.doc_type == C.DOC_TYPE_VENDOR_INVOICE
    assert set(prof.channels) == set(C.CHANNELS)
    assert set(prof.jurisdictions) <= set(C.SUPPORTED_JURISDICTIONS)
    assert set(prof.subtypes) == set(C.DOC_SUBTYPES)
    assert set(prof.attachment_categories) <= set(
        C.EXTRACTION_ATTACHMENT_CATEGORIES)
    assert set(prof.required_fields) <= set(C.HEADER_FIELD_KEYS)
    # invoice_subtype 由分类器派生，不来自票面标签解析
    assert set(prof.aliases_for('header')) == (
        set(C.HEADER_FIELD_KEYS) - {'invoice_subtype'})
    assert set(prof.aliases_for('line')) == set(C.LINE_FIELD_KEYS)


def test_xml_parser_reads_profile_aliases():
    prof = profile_mod.get_profile(C.DOC_TYPE_VENDOR_INVOICE)
    assert xml_cn.HEADER_ALIASES == prof.aliases_for('header')
    assert xml_cn.LINE_ALIASES == prof.aliases_for('line')
    assert xml_cn.REQUIRED_KEYS == prof.required_fields


def test_profiles_reference_registered_adapters():
    validate_profiles()
    assert 'vendor_invoice_draft' in available()
    prof = profile_mod.get_profile(C.DOC_TYPE_VENDOR_INVOICE)
    assert get_adapter(prof.draft_target.adapter).name == 'vendor_invoice_draft'
    with pytest.raises(ValueError):
        get_adapter('not_registered')


def test_profile_fails_fast_on_unknown_key(tmp_path):
    source = (ROOT / 'meta' / 'config' / 'document_profiles'
              / 'vendor_invoice.yaml')
    data = yaml.safe_load(source.read_text(encoding='utf-8'))
    data['unexpected_key'] = 1
    target = tmp_path / 'broken.yaml'
    target.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')
    with pytest.raises(profile_mod.ProfileError):
        profile_mod.load_profile(str(target))


def test_profile_fails_fast_on_bad_value_type(tmp_path):
    source = (ROOT / 'meta' / 'config' / 'document_profiles'
              / 'vendor_invoice.yaml')
    data = yaml.safe_load(source.read_text(encoding='utf-8'))
    data['field_dictionary']['header']['gross_amount']['value_type'] = 'money'
    target = tmp_path / 'broken.yaml'
    target.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')
    with pytest.raises(profile_mod.ProfileError):
        profile_mod.load_profile(str(target))


# ── M2 T2-1/T2-2 抽取队列状态机 + worker 外壳 ─────────────────────────────

SHA = 'a' * 64


def _insert_attachment(ds, *, sha=SHA, category='invoice_image',
                       name='invoice.xml'):
    return ds.insert('attachments', {
        'original_file_name': name,
        'mime_type': 'application/xml',
        'size_bytes': 10,
        'sha256': sha,
        'storage_key': '',
        'category': category,
        'status': 'active',
        'uploaded_by': 'tester',
        'uploaded_at': '2026-12-02 00:00:00',
    })


def _enqueue(ds, **kwargs):
    attachment_id = _insert_attachment(ds, **kwargs)
    attachment = ds.find_by_id('attachments', attachment_id)
    return queue.enqueue_for_attachment(ds, attachment, tenant_id=1)


def test_enqueue_dedupes_active_row(ds):
    first = _enqueue(ds)
    assert first['created'] is True
    assert first['status'] == C.STATUS_QUEUED

    second = _enqueue(ds)
    assert second['created'] is False
    assert second['id'] == first['id']
    assert len(queue.list_for_attachment(ds, 1, 1)) == 1


def test_enqueue_force_resets_same_row(ds):
    first = _enqueue(ds)
    row = queue.claim_next(ds)
    queue.finish_success(ds, row, {'fields': [
        {'key': 'invoice_number', 'line_no': 0, 'value': '1'}]})
    assert queue.get(ds, first['id'])['status'] == C.STATUS_SUCCEEDED

    forced = queue.enqueue(ds, attachment_id=1, attachment_sha256=SHA,
                           file_name='invoice.xml', tenant_id=1, force=True)
    assert forced['created'] is False
    assert forced['id'] == first['id']
    assert forced['status'] == C.STATUS_QUEUED
    assert queue.get(ds, first['id'])['attempts'] == 0
    left = ds.execute('SELECT COUNT(*) FROM attachment_extraction_fields '
                      'WHERE extraction_id = ?', (first['id'],)).fetchone()
    assert left[0] == 0


def test_enqueue_skips_non_invoice_category(ds):
    result = _enqueue(ds, category='other')
    assert result.get('skipped') == 'category'
    assert queue.list_for_attachment(ds, 1, 1) == []


def test_claim_next_is_exclusive(ds):
    _enqueue(ds)
    row = queue.claim_next(ds)
    assert row['status'] == C.STATUS_RUNNING
    assert row['attempts'] == 1
    assert queue.claim_next(ds) is None


def test_finish_success_writes_fields(ds):
    _enqueue(ds)
    row = queue.claim_next(ds)
    result = {
        'channel': C.CHANNEL_XML,
        'engine': 'xml_cn',
        'engine_version': '1',
        'jurisdiction': C.JURISDICTION_CN,
        'page_count': 1,
        'warnings': [],
        'raw': {'ok': True},
        'fields': [
            {'key': 'invoice_number', 'line_no': 0,
             'value': '12345678', 'value_type': C.VALUE_TYPE_STRING,
             'confidence': 1.0},
            {'key': 'line_net_amount', 'line_no': 1,
             'value': '100.00', 'value_type': C.VALUE_TYPE_NUMBER,
             'confidence': 1.0},
        ],
    }
    queue.finish_success(ds, row, result, duration_ms=12)

    header = queue.get(ds, row['id'])
    assert header['status'] == C.STATUS_SUCCEEDED
    assert header['duration_ms'] == 12
    assert header['raw_json'] == '{"ok": true}'
    fields = ds.execute(
        'SELECT * FROM attachment_extraction_fields WHERE extraction_id = ? '
        'ORDER BY line_no', (row['id'],)).fetchall()
    assert len(fields) == 2


def test_finish_failure_retries_then_fails(ds):
    _enqueue(ds)

    row = queue.claim_next(ds)
    queue.finish_failure(ds, row, C.ERROR_TIMEOUT, 't/o')
    assert queue.get(ds, row['id'])['status'] == C.STATUS_QUEUED

    row = queue.claim_next(ds)
    queue.finish_failure(ds, row, C.ERROR_TIMEOUT, 't/o')
    assert queue.get(ds, row['id'])['status'] == C.STATUS_QUEUED

    row = queue.claim_next(ds)
    queue.finish_failure(ds, row, C.ERROR_TIMEOUT, 't/o')
    header = queue.get(ds, row['id'])
    assert header['status'] == C.STATUS_FAILED
    assert header['attempts'] == C.MAX_ATTEMPTS


def test_finish_failure_non_retryable(ds):
    _enqueue(ds)
    row = queue.claim_next(ds)
    queue.finish_failure(ds, row, C.ERROR_NO_TEXT, 'no text')
    assert queue.get(ds, row['id'])['status'] == C.STATUS_FAILED


def test_requeue_stale_running(ds):
    _enqueue(ds)
    row = queue.claim_next(ds)
    ds.update(queue.TABLE, row['id'],
              {'started_at': '2000-01-01 00:00:00'})
    assert queue.requeue_stale(ds) == 1
    assert queue.get(ds, row['id'])['status'] == C.STATUS_QUEUED


def test_cancel_queued_and_terminal(ds):
    _enqueue(ds)
    cancelled = queue.cancel(ds, 1)
    assert cancelled['status'] == C.STATUS_CANCELLED
    again = queue.cancel(ds, 1)
    assert again['status'] == C.STATUS_CANCELLED


def test_cancel_running_rejected(ds):
    _enqueue(ds)
    queue.claim_next(ds)
    with pytest.raises(queue.QueueError) as exc:
        queue.cancel(ds, 1)
    assert exc.value.status == 409


def _existing_file(tmp_path):
    path = tmp_path / 'invoice.xml'
    path.write_text('<Invoice />', encoding='utf-8')
    return str(path)


def test_worker_run_once_marks_succeeded(ds, tmp_path, monkeypatch):
    from meta.services.document_extraction import worker as worker_module

    path = _existing_file(tmp_path)
    monkeypatch.setattr(worker_module, '_storage_path', lambda key: path)
    _enqueue(ds)
    calls = []

    def runner(file_path, file_name, ocr_enabled, timeout):
        calls.append((file_path, file_name, ocr_enabled, timeout))
        return {'ok': True, 'result': {'fields': [], 'page_count': 1,
                                       'warnings': [], 'raw': {}}}

    worker = ExtractionWorker(ds, runner=runner, ocr_enabled=False,
                              timeout_sec=5)
    assert worker.run_once()['claimed'] == 1
    assert calls and calls[0][1] == 'invoice.xml'
    assert queue.get(ds, 1)['status'] == C.STATUS_SUCCEEDED


def test_worker_timeout_retries(ds, tmp_path, monkeypatch):
    from meta.services.document_extraction import worker as worker_module

    path = _existing_file(tmp_path)
    monkeypatch.setattr(worker_module, '_storage_path', lambda key: path)
    _enqueue(ds)

    def runner(file_path, file_name, ocr_enabled, timeout):
        return {'ok': False, 'error_code': C.ERROR_TIMEOUT,
                'error_message': 'timeout'}

    worker = ExtractionWorker(ds, runner=runner)
    assert worker.run_once()['failed'] == 1
    header = queue.get(ds, 1)
    assert header['status'] == C.STATUS_QUEUED
    assert header['error_code'] == C.ERROR_TIMEOUT


def test_worker_real_child_parses_xml(ds, tmp_path, monkeypatch):
    """端到端：真实子进程协议（stdin/stdout）解析 XML 发票。"""
    from meta.services.document_extraction import worker as worker_module
    from meta.tests.service import extraction_fixtures as fx

    path = tmp_path / 'invoice.xml'
    path.write_bytes(fx.xml_bytes())
    monkeypatch.setattr(worker_module, '_storage_path', lambda key: str(path))
    _enqueue(ds)

    worker = ExtractionWorker(ds, timeout_sec=60, ocr_enabled=False)
    assert worker.run_once()['succeeded'] == 1

    header = queue.get(ds, 1)
    assert header['status'] == C.STATUS_SUCCEEDED
    assert header['channel'] == C.CHANNEL_XML
    keys = [r[0] for r in ds.execute(
        'SELECT field_key FROM attachment_extraction_fields '
        'WHERE extraction_id = ?', (1,)).fetchall()]
    assert 'supplier_invoice_no' in keys


def test_worker_missing_file_fails(ds):
    _enqueue(ds)
    worker = ExtractionWorker(ds, runner=lambda *a: {'ok': True, 'result': {}})
    assert worker.run_once()['failed'] == 1
    header = queue.get(ds, 1)
    assert header['status'] == C.STATUS_FAILED
    assert header['error_code'] == C.ERROR_UNREADABLE


# ── M3 T3-1/T3-2/T3-3 发票池与门禁 ────────────────────────────────────────

BUYER_TAX = '91310000TESTBUYER'
SUPPLIER_TAX = '91310000TESTVENDOR'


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


def _pool_attach(ds):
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


def _pool_extraction(ds, attachment_id, **overrides):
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


def test_identity_normalizes_same_invoice_formats():
    a = identity.build_invoice_identity('044031900111', ' 1234-5678 ')
    b = identity.build_invoice_identity('044031900111', '１２３４５６７８')
    assert a == b == '044031900111-12345678'
    assert identity.build_invoice_identity('044031900111', '   ') is None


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
    attachment_id = _pool_attach(ds)
    extraction_id = _pool_extraction(ds, attachment_id)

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
    attachment_id = _pool_attach(ds)
    extraction_id = _pool_extraction(ds, attachment_id)
    _field(ds, extraction_id, 'invoice_code', '044031900111')
    _field(ds, extraction_id, 'supplier_invoice_no', '87654321')
    _field(ds, extraction_id, 'buyer_tax_no', '91310000SOMEONEELSE')

    updates = pool.finalize(ds, extraction_id, tenant_id=1)
    assert updates['disposition'] == C.DISPOSITION_EXCLUDED
    assert updates['disposition_reason'] == C.DISPOSITION_REASON_NOT_OUR_ORG
    assert updates['buyer_org_id'] is None


# ── M2 T2-3/T2-4 抽取 API ────────────────────────────────────────────────

AUTH = {'Authorization': 'Bearer test-token'}


@pytest.fixture
def env(tmp_path, monkeypatch):
    from meta.tests import test_db_support as _tds

    conn = _tds.new_compat_conn('extraction_api.db', tmp_path=tmp_path)
    conn.executescript(ENUM_DDL)
    conn.commit()
    assert v269.migrate_conn(conn) is True
    assert v430.migrate_conn(conn) is True
    ds = _tds.CompatSchemaDS(conn)
    attachment_service.init_attachment_service(ds)

    current = {'user': {'user_id': 1, 'username': 'tester'}}
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(current['user'])))
    monkeypatch.setattr(token_blacklist_service, 'is_blacklisted',
                        lambda token: False)

    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(extraction_bp)
    return app, ds, current


def _api_attach(ds, *, uploaded_by='tester', sha='b' * 64,
                category='invoice_image'):
    return ds.insert('attachments', {
        'original_file_name': 'invoice.xml',
        'mime_type': 'application/xml',
        'size_bytes': 10,
        'sha256': sha,
        'storage_key': '',
        'category': category,
        'status': 'active',
        'uploaded_by': uploaded_by,
        'uploaded_at': '2026-12-02 00:00:00',
    })


def test_enqueue_202_then_200(env):
    app, ds, _ = env
    attachment_id = _api_attach(ds)
    client = app.test_client()

    first = client.post('/api/v1/attachments/%d/extractions' % attachment_id,
                        headers=AUTH, json={})
    assert first.status_code == 202
    data = first.get_json()['data']
    assert data['created'] is True
    assert data['status'] == C.STATUS_QUEUED
    assert data['extraction_id'] == data['id']

    second = client.post('/api/v1/attachments/%d/extractions' % attachment_id,
                         headers=AUTH, json={})
    assert second.status_code == 200
    assert second.get_json()['data']['id'] == data['id']


def test_enqueue_rejects_non_invoice(env):
    app, ds, _ = env
    attachment_id = _api_attach(ds, category='other')
    resp = app.test_client().post(
        '/api/v1/attachments/%d/extractions' % attachment_id,
        headers=AUTH, json={})
    assert resp.status_code == 400
    assert resp.get_json()['code'] == 'extraction_not_eligible'


def test_list_detail_cancel(env):
    app, ds, _ = env
    attachment_id = _api_attach(ds)
    client = app.test_client()
    extraction_id = client.post(
        '/api/v1/attachments/%d/extractions' % attachment_id,
        headers=AUTH, json={}).get_json()['data']['id']

    listed = client.get(
        '/api/v1/attachments/%d/extractions' % attachment_id, headers=AUTH)
    assert listed.status_code == 200
    assert len(listed.get_json()['data']['items']) == 1

    detail = client.get('/api/v1/extractions/%d' % extraction_id, headers=AUTH)
    body = detail.get_json()['data']
    assert body['precheck'] is None
    assert body['extraction']['id'] == extraction_id

    cancelled = client.post('/api/v1/extractions/%d/cancel' % extraction_id,
                            headers=AUTH, json={})
    assert cancelled.status_code == 200
    assert cancelled.get_json()['data']['status'] == C.STATUS_CANCELLED


def test_fields_and_patch(env):
    app, ds, _ = env
    attachment_id = _api_attach(ds)
    client = app.test_client()
    extraction_id = client.post(
        '/api/v1/attachments/%d/extractions' % attachment_id,
        headers=AUTH, json={}).get_json()['data']['id']

    row = queue.claim_next(ds)
    queue.finish_success(ds, row, {
        'channel': C.CHANNEL_XML,
        'fields': [{'key': 'invoice_number', 'line_no': 0,
                    'value': '123', 'value_type': C.VALUE_TYPE_STRING,
                    'confidence': 1.0}],
    })

    fields = client.get('/api/v1/extractions/%d/fields' % extraction_id,
                        headers=AUTH).get_json()['data']['items']
    assert len(fields) == 1

    patched = client.patch(
        '/api/v1/extractions/%d/fields/%d' % (extraction_id, fields[0]['id']),
        headers=AUTH, json={'field_value': '456'})
    assert patched.status_code == 200
    assert patched.get_json()['data']['field_value'] == '456'
    assert patched.get_json()['data']['corrected_by'] == 'tester'


def test_verification_and_import(env):
    app, ds, _ = env
    attachment_id = _api_attach(ds)
    client = app.test_client()
    extraction_id = client.post(
        '/api/v1/attachments/%d/extractions' % attachment_id,
        headers=AUTH, json={}).get_json()['data']['id']

    verified = client.post('/api/v1/extractions/%d/verification' % extraction_id,
                           headers=AUTH,
                           json={'verify_status': C.VERIFY_VERIFIED})
    assert verified.status_code == 200
    assert verified.get_json()['data']['verify_status'] == C.VERIFY_VERIFIED

    imported = client.post('/api/v1/extractions/verification/import',
                           headers=AUTH,
                           json={'rows': [{'extraction_id': extraction_id,
                                           'verify_status': C.VERIFY_VERIFIED},
                                          {'extraction_id': 99999}]})
    body = imported.get_json()['data']
    assert body['succeeded'] == 1
    assert body['failed'] == 1
    assert body['items'][1]['code'] == 'extraction_not_found'


def test_forbidden_does_not_write(env):
    app, ds, current = env
    attachment_id = _api_attach(ds, uploaded_by='tester')
    client = app.test_client()

    ok_resp = client.post('/api/v1/attachments/%d/extractions' % attachment_id,
                          headers=AUTH, json={})
    assert ok_resp.status_code == 202

    current['user'] = {'user_id': 2, 'username': 'other'}
    denied = client.post('/api/v1/attachments/%d/extractions' % attachment_id,
                         headers=AUTH, json={})
    assert denied.status_code == 403
    assert len(queue.list_for_attachment(ds, attachment_id, 1)) == 1


def test_draft_stub_requires_verification(env):
    app, ds, _ = env
    attachment_id = _api_attach(ds)
    client = app.test_client()
    extraction_id = client.post(
        '/api/v1/attachments/%d/extractions' % attachment_id,
        headers=AUTH, json={}).get_json()['data']['id']

    resp = client.post('/api/v1/extractions/%d/draft' % extraction_id,
                       headers=AUTH, json={})
    assert resp.status_code == 409
    assert resp.get_json()['code'] == C.ERROR_NOT_READY


def test_deleted_attachment_extractions_are_inaccessible(env):
    """FR-DE-012：附件删除后，其抽取记录不可再通过 API 访问。"""
    app, ds, _ = env
    attachment_id = _api_attach(ds, uploaded_by='tester')
    client = app.test_client()
    created = client.post('/api/v1/attachments/%d/extractions' % attachment_id,
                          headers=AUTH, json={})
    assert created.status_code == 202
    extraction_id = created.get_json()['data']['id']

    ds.update('attachments', attachment_id, {'status': 'deleted'})

    listed = client.get('/api/v1/attachments/%d/extractions' % attachment_id,
                        headers=AUTH)
    assert listed.status_code == 404
    detail = client.get('/api/v1/extractions/%d' % extraction_id, headers=AUTH)
    assert detail.status_code == 404