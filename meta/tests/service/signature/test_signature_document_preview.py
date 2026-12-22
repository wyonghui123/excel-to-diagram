# -*- coding: utf-8 -*-
"""电子签署 S1：签署件预览（登录态鉴权 + 签署页 token 授权）。

覆盖：
  - get_document 的租户隔离
  - 已签附件优先于原始附件
  - 签署页 token 只能取本请求下的文件（跨请求 403）
  - inline 下载头
"""

import json
import sqlite3

import pytest
from flask import Flask

from meta.core.datasource import get_data_source
from meta.migrations import v437__e_signature as v437
from meta.services import attachment_service
from meta.services.signature import service
from meta.api import signature_api


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    sqlite3.connect(str(path)).close()
    assert v437.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _seed_provider(ds, code='esign_cn'):
    return ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-03 00:00:00',
        'code': code,
        'name': 'e签宝',
        'adapter': 'esign_cn',
        'capabilities_json': json.dumps(['evidence', 'remind']),
        'compliance_json': '["cn_ca"]',
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': 1,
    })


@pytest.fixture
def app():
    return Flask(__name__)


def _request(ds, tenant_id=1, request_no='ES-DOC-1'):
    return ds.insert(service.TABLE_REQUEST, {
        'created_at': '2026-12-03 00:00:00',
        'request_no': request_no,
        'scene': 'purchase_contract',
        'origin': 'platform',
        'business_object_type': 'purchase_contract',
        'business_object_id': 1001,
        'subject': '文件预览',
        'status': 'draft',
        'auth_level_required': 'face',
        'tenant_id': tenant_id,
    })


def _document(ds, request_id, tenant_id=1, source_id=11, signed_id=None,
              file_name='合同.pdf'):
    return ds.insert(service.TABLE_DOCUMENT, {
        'created_at': '2026-12-03 00:00:00',
        'request_id': request_id,
        'version_no': 1,
        'source_attachment_id': source_id,
        'signed_attachment_id': signed_id,
        'file_name': file_name,
        'mime_type': 'application/pdf',
        'status': 'pending',
        'page_count': 3,
        'tenant_id': tenant_id,
    })


class _FakeStorage:
    def local_path(self, key):
        return 'C:/fake/%s' % key

    def iter_chunks(self, key):
        yield b'%PDF-1.4'


def test_get_document_tenant_isolation(ds):
    request_id = _request(ds)
    document_id = _document(ds, request_id)

    document, request_row = service.get_document(ds, document_id, tenant_id=1)
    assert document['id'] == document_id
    assert request_row['id'] == request_id

    with pytest.raises(service.SignatureError) as exc:
        service.get_document(ds, document_id, tenant_id=2)
    assert exc.value.status == 404


def test_get_document_missing(ds):
    with pytest.raises(service.SignatureError) as exc:
        service.get_document(ds, 999999, tenant_id=1)
    assert exc.value.status == 404


def test_signed_attachment_preferred_and_inline(ds, app, monkeypatch):
    request_id = _request(ds)
    document_id = _document(ds, request_id, signed_id=99)
    captured = {}

    def fake_get(attachment_id):
        captured['attachment_id'] = attachment_id
        return {
            'status': 'active',
            'storage_key': 'signature/signed.pdf',
            'size_bytes': 8,
            'mime_type': 'application/pdf',
        }

    monkeypatch.setattr(attachment_service, '_get_attachment', fake_get)
    monkeypatch.setattr(signature_api, 'get_storage', lambda: _FakeStorage())

    document, request_row = service.get_document(ds, document_id, tenant_id=1)
    with app.test_request_context():
        response = signature_api._serve_document(
            document, request_row, user=None, inline=True)

    assert captured['attachment_id'] == 99
    assert response.status_code == 200
    assert 'inline' in response.headers['Content-Disposition']


def test_sign_token_rejects_foreign_document(ds, app, monkeypatch):
    monkeypatch.setattr(signature_api, '_ds', lambda: ds)
    provider_id = _seed_provider(ds)
    first = service.create_draft(
        ds,
        {'scene': 'purchase_contract',
         'business_object_type': 'purchase_contract',
         'business_object_id': 1001,
         'provider_id': provider_id,
         'subject': '请求一'},
        [{'role': 'signer', 'party_type': 'external_email',
          'display_name': '张三', 'email': 'a@example.com'}],
        [{'source_attachment_id': 11, 'file_name': 'a.pdf'}],
        tenant_id=1)
    submitted = service.submit_request(ds, first['request']['id'], tenant_id=1)
    token = submitted['sign_links'][0]['token']

    second = _request(ds, request_no='ES-DOC-2')
    foreign_document = _document(ds, second)

    with app.test_request_context():
        response, status = signature_api.signature_sign_document(
            token, foreign_document)
    assert status == 403


def test_sign_token_allows_own_document(ds, app, monkeypatch):
    monkeypatch.setattr(signature_api, '_ds', lambda: ds)
    monkeypatch.setattr(attachment_service, '_get_attachment', lambda _id: None)
    provider_id = _seed_provider(ds)
    created = service.create_draft(
        ds,
        {'scene': 'purchase_contract',
         'business_object_type': 'purchase_contract',
         'business_object_id': 1001,
         'provider_id': provider_id,
         'subject': '请求一'},
        [{'role': 'signer', 'party_type': 'external_email',
          'display_name': '张三', 'email': 'a@example.com'}],
        [{'source_attachment_id': 11, 'file_name': 'a.pdf'}],
        tenant_id=1)
    submitted = service.submit_request(ds, created['request']['id'], tenant_id=1)
    token = submitted['sign_links'][0]['token']
    own_document = ds.find(service.TABLE_DOCUMENT,
                           {'request_id': created['request']['id']})[0]

    with app.test_request_context():
        response, status = signature_api.signature_sign_document(
            token, own_document['id'])
    # 归属校验通过，失败原因只能是附件缺失（而非 403）
    assert status == 404
    assert response.get_json()['code'] == 'SIGNATURE_FILE_MISSING'

# --- P2 PG 兼容（批 71）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
