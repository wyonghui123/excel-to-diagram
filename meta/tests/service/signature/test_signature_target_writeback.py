# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具 ENUM_DDL 经 new_compat_conn 翻译（AUTOINCREMENT 由兼容层改写为 PG IDENTITY），双后端已验证。
"""电子签署 P1：签署件回写（D-ES-08）。

覆盖：
  - 请求 completed 后下载签署件 → 新建 attachments + attachment_links（signed）
  - 回填 signature_documents.signed_attachment_id / sha256_after
  - 幂等：重复事件不产生第二份附件
  - 适配器未接入（NotSupported）时跳过，不伪造附件
"""

import hashlib
from io import BytesIO

import pytest
from werkzeug.datastructures import FileStorage

from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v437__e_signature as v437
from meta.services import attachment_service, attachment_storage
from meta.services.signature import providers as provider_registry
from meta.services.signature import service
from meta.services.signature.providers.base import RateLimit, SignatureProviderAdapter
from meta.tests import test_db_support as _tds

TARGET_TABLE = 'purchase_contracts'
BO_ID = 1001
SIGNED_PDF = b'%PDF-1.4\nsigned-by-vendor\n'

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
    """返回固定签署件字节的假适配器（不触网）。"""

    NAME = 'fake'

    def capabilities(self):
        return {'evidence', 'remind'}

    def rate_limit(self):
        return RateLimit(per_hour=100, burst_per_30s=10, retry_after=1)

    def create_request(self, ds, request, participants, documents, *, tenant_id):
        return 'fake-%s' % request['request_no']

    def download_signed(self, ds, request, document, *, tenant_id):
        return SIGNED_PDF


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


def _seed_provider(ds, adapter='fake'):
    return ds.insert(service.TABLE_PROVIDER, {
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


def _ensure_source_attachment(ds, attachment_id, sha256_before):
    """提交前附件必须真实存在（D-ES-03 提交时以附件指纹为真源）。"""
    if ds.find_by_id('attachments', attachment_id):
        return
    ds.insert('attachments', {
        'id': attachment_id,
        'created_at': '2026-12-03 00:00:00',
        'created_by': 'tester',
        'original_file_name': 'contract.pdf',
        'display_name': 'contract',
        'mime_type': 'application/pdf',
        'size_bytes': 1,
        'sha256': sha256_before,
        'storage_backend': 'fs',
        'storage_key': 'test/%s.pdf' % attachment_id,
        'category': 'contract',
        'status': 'active',
        'scan_status': 'unchecked',
        'uploaded_by': 'tester',
        'uploaded_at': '2026-12-03 00:00:00',
    })
    ds.insert('attachment_links', {
        'attachment_id': attachment_id,
        'target_type': 'purchase_contract',
        'target_id': BO_ID,
        'link_role': 'contract',
        'status': 'active',
    })


def _submitted(ds, adapter='fake', source_attachment_id=9001,
               sha256_before='b' * 64):
    _ensure_source_attachment(ds, source_attachment_id, sha256_before)
    provider_id = _seed_provider(ds, adapter=adapter)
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
            'source_attachment_id': source_attachment_id,
            'file_name': 'contract.pdf',
            'mime_type': 'application/pdf',
            'sha256_before': sha256_before,
        }],
        tenant_id=1)
    submitted = service.submit_request(ds, created['request']['id'],
                                       tenant_id=1)
    return submitted


def _sign(ds, submitted, occurred='2026-12-03 10:00:00'):
    task = submitted['tasks'][0]
    return service.record_event(
        ds, submitted['request']['id'], 'task.signed', task_id=task['id'],
        source='platform', occurred_at=occurred, tenant_id=1)


def _documents(ds):
    return ds.find(service.TABLE_DOCUMENT, {'tenant_id': 1}, order_by='id ASC')


def test_completed_writes_signed_attachment(ds, tmp_path):
    _use_fake_adapter()
    submitted = _submitted(ds)
    _sign(ds, submitted)

    request = ds.find_by_id(service.TABLE_REQUEST, submitted['request']['id'])
    assert request['status'] == 'completed'

    docs = _documents(ds)
    assert len(docs) == 1
    doc = docs[0]
    assert doc['signed_attachment_id']
    assert doc['sha256_after'] == hashlib.sha256(SIGNED_PDF).hexdigest()

    attachments = ds.find('attachments', {'id': doc['signed_attachment_id']})
    assert len(attachments) == 1
    assert attachments[0]['sha256'] == doc['sha256_after']

    links = ds.find('attachment_links', {
        'attachment_id': doc['signed_attachment_id'],
        'target_type': 'purchase_contract',
        'target_id': BO_ID,
        'link_role': 'signed',
        'status': 'active',
    })
    assert len(links) == 1


def test_writeback_is_idempotent(ds):
    _use_fake_adapter()
    submitted = _submitted(ds)
    _sign(ds, submitted)
    # 重复回调（同一事件）不新增事件，也不重复回写
    _sign(ds, submitted, occurred='2026-12-03 10:00:00')

    signed_id = _documents(ds)[0]['signed_attachment_id']
    assert len(ds.find('attachments', {'id': signed_id})) == 1
    assert len(ds.find('attachment_links', {
        'target_type': 'purchase_contract', 'target_id': BO_ID,
        'link_role': 'signed', 'status': 'active'})) == 1


def test_not_supported_skips_without_fake_attachment(ds):
    # esign_cn 为 P0 桩：download_signed 抛 NotSupported，不得伪造附件
    submitted = _submitted(ds, adapter='esign_cn')
    before = len(ds.find('attachments', {}))
    _sign(ds, submitted)

    doc = _documents(ds)[0]
    assert not doc['signed_attachment_id']
    assert not doc['sha256_after']
    assert len(ds.find('attachments', {})) == before
    # 源文件在 create_draft 前已真实挂接（FR-A6），这里只断言没有新增
    # 签署件（link_role='signed'）回挂。
    assert len(ds.find('attachment_links', {'target_type': 'purchase_contract',
                                            'link_role': 'signed'})) == 0


def test_original_attachment_bytes_unchanged(ds):
    """A-ES-05：签署回写只新增附件行，原始文件字节与哈希不变。"""
    _use_fake_adapter()
    original = b'%PDF-1.4\noriginal-content\n'
    digest = hashlib.sha256(original).hexdigest()
    uploaded = attachment_service.upload_and_link(
        FileStorage(stream=BytesIO(original), filename='contract.pdf',
                    content_type='application/pdf'),
        'purchase_contract', BO_ID, link_role='supporting', category='contract',
        display_name='contract',
        user={'user_id': 'tester', 'is_admin': True}, tenant_id=1)
    source_id = uploaded['attachment']['id']

    submitted = _submitted(ds, source_attachment_id=source_id,
                           sha256_before=digest)
    _sign(ds, submitted)

    meta, _path = attachment_service.open_content(
        source_id, target_type='purchase_contract', target_id=BO_ID,
        user={'user_id': 'tester', 'is_admin': True})
    data = b''.join(attachment_storage.get_storage().iter_chunks(
        meta['storage_key']))
    assert data == original
    assert meta['sha256'] == digest

    doc = _documents(ds)[0]
    assert doc['signed_attachment_id']
    assert doc['signed_attachment_id'] != source_id

# --- P2 PG 兼容（批 64）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
