# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具 ENUM_DDL 经 new_compat_conn 翻译（AUTOINCREMENT 由兼容层改写为 PG IDENTITY），双后端已验证。
"""电子签署 P1：证据包（D-ES-11）。

覆盖：
  - 终态请求生成 ready 包：manifest + files 哈希 + 事件范围 + attachments 行
  - 离线校验通过；篡改事件流后校验失败
  - 非终态请求拒绝生成
  - 适配器未接入签署件 / 厂商存证时标注缺失，不伪造
  - 生成失败落 failed 行并记 evidence.failed
"""

import hashlib
import json
import zipfile
from io import BytesIO

import pytest

from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v437__e_signature as v437
from meta.services import attachment_service, attachment_storage
from meta.services.signature import evidence
from meta.services.signature import providers as provider_registry
from meta.services.signature import service
from meta.services.signature.providers.base import (NotSupported, RateLimit,
                                                    SignatureProviderAdapter)
from meta.tests import test_db_support as _tds

TARGET_TABLE = 'purchase_contracts'
BO_ID = 1001
SIGNED_PDF = b'%PDF-1.4\nsigned-by-vendor\n'
VENDOR_EVIDENCE = b'vendor-cert-chain-and-timestamp'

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

TARGET_DDL = (
    'CREATE TABLE IF NOT EXISTS %s ('
    'id INTEGER PRIMARY KEY, tenant_id INTEGER, status VARCHAR(50), '
    'approval_status VARCHAR(50))' % TARGET_TABLE
)


class FakeAdapter(SignatureProviderAdapter):
    NAME = 'fake'

    def capabilities(self):
        return {'evidence', 'remind'}

    def rate_limit(self):
        return RateLimit(per_hour=100, burst_per_30s=10, retry_after=1)

    def create_request(self, ds, request, participants, documents, *, tenant_id):
        return 'fake-%s' % request['request_no']

    def download_signed(self, ds, request, document, *, tenant_id):
        return SIGNED_PDF

    def download_evidence(self, ds, request, *, tenant_id):
        return VENDOR_EVIDENCE


def _ensure_registry():
    from meta.core.models import registry
    if not registry._initialized:
        from meta.core.yaml_loader import (register_from_directory,
                                           get_yaml_schema_dir)
        register_from_directory(get_yaml_schema_dir())


@pytest.fixture
def ds(tmp_path, monkeypatch):
    storage_root = tmp_path / 'storage'
    storage_root.mkdir()
    monkeypatch.setenv('ATTACHMENT_STORAGE_ROOT', str(storage_root))
    monkeypatch.setenv('ATTACHMENT_MAX_FILE_SIZE_MB', '5')
    monkeypatch.setenv('ATTACHMENT_MAX_PER_TARGET', '0')
    attachment_storage.reset()

    conn = _tds.new_compat_conn('signature.db', tmp_path=tmp_path)
    conn.executescript(ENUM_DDL)
    conn.commit()
    assert v269.migrate_conn(conn) is True
    assert v437.migrate_conn(conn) is True

    _ensure_registry()
    data_source = conn
    data_source.execute(TARGET_DDL)
    data_source.insert(TARGET_TABLE, {
        'id': BO_ID, 'tenant_id': 1, 'status': 'active',
        'approval_status': 'approved'})
    data_source.commit()

    attachment_service._table_cache.clear()
    attachment_service.init_attachment_service(data_source)
    try:
        yield data_source
    finally:
        attachment_service.init_attachment_service(None)
        attachment_service._table_cache.clear()
        attachment_storage.reset()
        provider_registry._ADAPTERS.pop(FakeAdapter.NAME, None)
        provider_registry._cache.pop(FakeAdapter.NAME, None)
        conn.close()


def _use_fake_adapter():
    provider_registry._ADAPTERS[FakeAdapter.NAME] = FakeAdapter
    provider_registry._cache.pop(FakeAdapter.NAME, None)


def _ensure_source_attachment(ds, attachment_id=9001, sha256='b' * 64):
    """FR-A6 / D-ES-03：签署文件必须真实存在且已挂接到业务对象。"""
    if not ds.find_by_id(service.TABLE_ATTACHMENT, attachment_id):
        ds.insert(service.TABLE_ATTACHMENT, {
            'id': attachment_id,
            'created_at': '2026-12-03 00:00:00',
            'created_by': 'tester',
            'original_file_name': 'contract.pdf',
            'display_name': 'contract',
            'mime_type': 'application/pdf',
            'size_bytes': 1,
            'sha256': sha256,
            'storage_backend': 'fs',
            'storage_key': 'test/%s.pdf' % attachment_id,
            'category': 'contract',
            'status': 'active',
            'scan_status': 'unchecked',
            'uploaded_by': 'tester',
            'uploaded_at': '2026-12-03 00:00:00',
        })
        ds.insert(service.TABLE_ATTACHMENT_LINK, {
            'attachment_id': attachment_id,
            'target_type': 'purchase_contract',
            'target_id': BO_ID,
            'link_role': 'contract',
            'status': 'active',
        })
        ds.commit()


def _submitted(ds, adapter='fake', complete=True):
    _ensure_source_attachment(ds)
    provider_id = ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-03 00:00:00',
        'code': adapter,
        'name': '假服务商',
        'adapter': adapter,
        'capabilities_json': '["evidence","remind"]',
        'compliance_json': '["cn_ca"]',
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': 1,
    })
    created = service.create_draft(
        ds,
        {
            'scene': 'purchase_contract',
            'business_object_type': 'purchase_contract',
            'business_object_id': BO_ID,
            'subject': '测试采购合同签署',
            'auth_level_required': 'face',
            'provider_id': provider_id,
            'requested_by': 'tester',
        },
        [{
            'role': 'signer',
            'party_type': 'supplier_contact',
            'display_name': '供应商甲',
            'email': 'a@example.com',
            'auth_level': 'face',
            'order_no': 1,
        }],
        [{
            'source_attachment_id': 9001,
            'file_name': 'contract.pdf',
            'mime_type': 'application/pdf',
            'sha256_before': 'b' * 64,
        }],
        tenant_id=1)
    submitted = service.submit_request(ds, created['request']['id'],
                                       tenant_id=1)
    if complete:
        task = submitted['tasks'][0]
        service.record_event(ds, submitted['request']['id'], 'task.signed',
                             task_id=task['id'], source='platform',
                             occurred_at='2026-12-03 10:00:00', tenant_id=1)
    return submitted


def _read_bundle(ds, bundle):
    detail = ds.find_by_id(service.TABLE_REQUEST, bundle['request_id'])
    attachment, path = attachment_service.open_content(
        bundle['attachment_id'],
        target_type=detail['business_object_type'],
        target_id=detail['business_object_id'],
        user={'user_id': 'system', 'is_admin': True})
    with open(path, 'rb') as handle:
        return handle.read()


def test_generates_ready_bundle_and_verifies(ds):
    _use_fake_adapter()
    submitted = _submitted(ds)
    bundle = evidence.create_bundle(ds, submitted['request']['id'],
                                    tenant_id=1)

    assert bundle['status'] == 'ready'
    assert bundle['attachment_id']
    assert bundle['sha256']
    manifest = bundle['manifest']
    assert manifest['events']['count'] >= 3
    assert manifest['missing'] == []
    assert [item['path'] for item in manifest['files']] == [
        'events.json', 'documents/doc-%s-contract.pdf'
        % bundle['manifest']['documents'][0]['id'], 'provider/evidence.bin']

    payload = _read_bundle(ds, bundle)
    assert hashlib.sha256(payload).hexdigest() == bundle['sha256']
    result = evidence.verify_bundle(payload, expected_sha256=bundle['sha256'])
    assert result['ok'], result['errors']
    assert result['warnings'] == []

    links = ds.find('attachment_links', {
        'attachment_id': bundle['attachment_id'],
        'target_type': 'purchase_contract', 'target_id': BO_ID,
        'link_role': 'evidence', 'status': 'active'})
    assert len(links) == 1

    events = ds.find(service.TABLE_EVENT,
                     {'request_id': submitted['request']['id'],
                      'event_type': 'evidence.ready'})
    assert len(events) == 1


def test_verify_detects_tampered_events(ds):
    _use_fake_adapter()
    submitted = _submitted(ds)
    bundle = evidence.create_bundle(ds, submitted['request']['id'],
                                    tenant_id=1)
    payload = _read_bundle(ds, bundle)

    with zipfile.ZipFile(BytesIO(payload)) as zf:
        entries = {name: zf.read(name) for name in zf.namelist()}
    events = json.loads(entries['events.json'].decode('utf-8'))
    events[0]['payload']['tampered'] = True
    entries['events.json'] = json.dumps(events, ensure_ascii=False,
                                        indent=2).encode('utf-8')
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)

    result = evidence.verify_bundle(buffer.getvalue())
    assert not result['ok']
    assert any('events.json' in err for err in result['errors'])


def test_rejects_non_terminal_request(ds):
    _use_fake_adapter()
    submitted = _submitted(ds, complete=False)
    with pytest.raises(service.Conflict):
        evidence.create_bundle(ds, submitted['request']['id'], tenant_id=1)


def test_missing_signed_and_provider_evidence_marked(ds):
    # esign_cn 为 P0 桩：签署件与厂商存证均不可下载 → 只标注缺失
    submitted = _submitted(ds, adapter='esign_cn')
    bundle = evidence.create_bundle(ds, submitted['request']['id'],
                                    tenant_id=1)

    assert bundle['status'] == 'ready'
    manifest = bundle['manifest']
    assert set(manifest['missing']) == {'provider_evidence',
                                        'signed_document:%s'
                                        % manifest['documents'][0]['id']}
    assert manifest['documents'][0]['signed_file'] is None
    assert [item['path'] for item in manifest['files']] == ['events.json']

    result = evidence.verify_bundle(_read_bundle(ds, bundle))
    assert result['ok'], result['errors']
    assert result['warnings']


def test_failure_records_failed_bundle(ds, monkeypatch):
    _use_fake_adapter()
    submitted = _submitted(ds)

    def _boom(*args, **kwargs):
        raise RuntimeError('storage down')

    monkeypatch.setattr(evidence.attachment_service, 'upload_and_link', _boom)
    bundle = evidence.create_bundle(ds, submitted['request']['id'],
                                    tenant_id=1)

    assert bundle['status'] == 'failed'
    assert not bundle['attachment_id']
    events = ds.find(service.TABLE_EVENT,
                     {'request_id': submitted['request']['id'],
                      'event_type': 'evidence.failed'})
    assert len(events) == 1


# ------------------------------------------------------------------ API 层

def _api_module(monkeypatch, ds):
    import meta.api.signature_api as api
    monkeypatch.setattr(api, '_ds', lambda: ds)
    monkeypatch.setattr(api, '_tid', lambda: 1)
    monkeypatch.setattr(api, '_user_name', lambda: 'tester')
    monkeypatch.setattr(api, '_user', lambda: {
        'user_id': 'tester', 'user_name': 'tester', 'is_admin': True})
    return api


def test_api_generates_and_downloads_bundle(ds, monkeypatch):
    from flask import Flask

    _use_fake_adapter()
    submitted = _submitted(ds)
    api = _api_module(monkeypatch, ds)
    app = Flask(__name__)

    with app.test_request_context('/api/v1/signature_requests/%s/evidence'
                                  % submitted['request']['id']):
        resp, status = api.create_signature_evidence.__wrapped__(
            submitted['request']['id'])
    assert status == 201
    bundle = resp.get_json()['data']
    assert bundle['status'] == 'ready'

    with app.test_request_context('/api/v1/signature_evidence/%s/download'
                                  % bundle['id']):
        download = api.download_signature_evidence.__wrapped__(bundle['id'])
    payload = download.get_data()
    assert download.status_code == 200
    assert payload[:2] == b'PK'
    assert hashlib.sha256(payload).hexdigest() == bundle['sha256']
    assert 'attachment' in download.headers['Content-Disposition']


def test_api_evidence_failure_and_download_conflict(ds, monkeypatch):
    from flask import Flask

    _use_fake_adapter()
    submitted = _submitted(ds)
    api = _api_module(monkeypatch, ds)
    app = Flask(__name__)

    def _boom(*args, **kwargs):
        raise RuntimeError('storage down')

    monkeypatch.setattr(evidence.attachment_service, 'upload_and_link', _boom)
    with app.test_request_context('/api/v1/signature_requests/%s/evidence'
                                  % submitted['request']['id']):
        resp, status = api.create_signature_evidence.__wrapped__(
            submitted['request']['id'])
    assert status == 500
    assert resp.get_json()['code'] == 'SIGNATURE_EVIDENCE_FAILED'

    rows = ds.find(evidence.TABLE_BUNDLE,
                   {'request_id': submitted['request']['id']})
    assert rows[0]['status'] == 'failed'

    with app.test_request_context('/api/v1/signature_evidence/%s/download'
                                  % rows[0]['id']):
        resp, status = api.download_signature_evidence.__wrapped__(
            rows[0]['id'])
    assert status == 409
    assert resp.get_json()['code'] == 'SIGNATURE_CONFLICT'

# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
