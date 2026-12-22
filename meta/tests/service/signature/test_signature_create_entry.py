# -*- coding: utf-8 -*-
"""电子签署 P1 收口：发起入口与已签文件。

覆盖：
  - ``/signature/scenes`` 下发挂载/创建页所需的 additive 字段
  - 列表支持 ``business_object_id`` 过滤（服务层 + API 参数解析）
  - 签署文件必须来自业务对象已挂接附件（create/update/submit 三处）
  - 详情派生 ``signed_available`` / ``signed_file_name``
  - ``variant=signed|source`` 强制取件；非法 variant 400，无已签件 404
"""

import sqlite3

import pytest
from flask import Flask

from meta.api import signature_api
from meta.core.datasource import get_data_source
from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v437__e_signature as v437
from meta.services import attachment_service
from meta.services.signature import service


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    sqlite3.connect(str(path)).close()
    assert v437.migrate(path) is True
    assert v269.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _participant(name='供应商甲'):
    return {'role': 'signer', 'party_type': 'supplier_contact',
            'display_name': name, 'email': '%s@example.com' % name,
            'auth_level': 'face'}


def _payload(**extra):
    payload = {
        'scene': 'purchase_contract',
        'business_object_type': 'purchase_contract',
        'business_object_id': 1001,
        'subject': '发起入口测试',
        'auth_level_required': 'face',
    }
    payload.update(extra)
    return payload


def _seed_provider(ds, tenant_id=1, code='esign_cn'):
    return ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-04 00:00:00',
        'code': code,
        'name': 'e签宝',
        'adapter': 'esign_cn',
        'capabilities_json': '["evidence"]',
        'compliance_json': '["cn_ca"]',
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': tenant_id,
    })


def _attachment(ds, *, name='contract.pdf', display_name=None,
                sha='a' * 64):
    return ds.insert(service.TABLE_ATTACHMENT, {
        'original_file_name': name,
        'display_name': display_name,
        'mime_type': 'application/pdf',
        'size_bytes': 10,
        'sha256': sha,
        'storage_key': 'k/%s' % name,
        'status': 'active',
        'uploaded_by': 'tester',
        'uploaded_at': '2026-12-04 00:00:00',
    })


def _link(ds, attachment_id, *, target_id=1001,
          target_type='purchase_contract', link_role='contract'):
    return ds.insert(service.TABLE_ATTACHMENT_LINK, {
        'attachment_id': attachment_id,
        'target_type': target_type,
        'target_id': target_id,
        'link_role': link_role,
        'status': 'active',
    })


def _doc(attachment_id, file_name='contract.pdf', sha='a' * 64):
    return {'source_attachment_id': attachment_id, 'file_name': file_name,
            'mime_type': 'application/pdf', 'sha256_before': sha}


def _raw_request(ds, *, tenant_id=1, request_no='ES-ENTRY-1',
                 business_object_id=1001, status='draft'):
    return ds.insert(service.TABLE_REQUEST, {
        'created_at': '2026-12-04 00:00:00',
        'request_no': request_no,
        'scene': 'purchase_contract',
        'origin': 'platform',
        'business_object_type': 'purchase_contract',
        'business_object_id': business_object_id,
        'subject': '入口测试',
        'status': status,
        'auth_level_required': 'face',
        'tenant_id': tenant_id,
    })


def _raw_document(ds, request_id, *, source_id, signed_id=None,
                  file_name='合同.pdf', tenant_id=1, version_no=1):
    return ds.insert(service.TABLE_DOCUMENT, {
        'created_at': '2026-12-04 00:00:00',
        'request_id': request_id,
        'version_no': version_no,
        'source_attachment_id': source_id,
        'signed_attachment_id': signed_id,
        'file_name': file_name,
        'mime_type': 'application/pdf',
        'status': 'pending',
        'page_count': 3,
        'tenant_id': tenant_id,
    })


def _prepare_api(monkeypatch, ds):
    monkeypatch.setattr(signature_api, '_ds', lambda: ds)
    monkeypatch.setattr(signature_api, '_tid', lambda: 1)
    monkeypatch.setattr(signature_api, '_user_name', lambda: 'tester')
    monkeypatch.setattr(signature_api, '_user', lambda: {
        'user_id': 'tester', 'user_name': 'tester', 'is_admin': True,
        'permissions': ['*']})


# ------------------------------------------------------------------ 场景档案

def test_scenes_expose_business_object_and_defaults(ds):
    app = Flask(__name__)
    with app.test_request_context('/api/v1/signature/scenes'):
        resp = signature_api.list_signature_scenes.__wrapped__()
    items = resp.get_json()['data']['items']
    scene = [item for item in items
             if item['code'] == 'purchase_contract'][0]

    assert scene['business_object'] == 'purchase_contract'
    assert scene['require_approved'] is True
    assert {p['party_type'] for p in scene['participants']} == {
        'internal_user', 'supplier_contact'}
    assert [d['attachment_role'] for d in scene['documents']] == ['contract']


# ------------------------------------------------------------------ 列表过滤

def test_list_requests_filters_by_business_object_id(ds, monkeypatch):
    _raw_request(ds, request_no='ES-ENTRY-1', business_object_id=1001)
    _raw_request(ds, request_no='ES-ENTRY-2', business_object_id=1002)
    _raw_request(ds, request_no='ES-ENTRY-3', business_object_id=1001,
                 tenant_id=2)

    rows, total = service.list_requests(ds, tenant_id=1,
                                        business_object_id=1001)
    assert total == 1
    assert rows[0]['request_no'] == 'ES-ENTRY-1'

    _prepare_api(monkeypatch, ds)
    app = Flask(__name__)
    with app.test_request_context(
            '/api/v1/signature_requests?business_object_id=1001'):
        resp = signature_api.list_signature_requests.__wrapped__()
    payload = resp.get_json()['data']
    assert payload['total'] == 1
    assert payload['items'][0]['request_no'] == 'ES-ENTRY-1'

    # 非法值忽略而非报错（AC-A5.2）
    with app.test_request_context(
            '/api/v1/signature_requests?business_object_id=abc'):
        resp = signature_api.list_signature_requests.__wrapped__()
    assert resp.get_json()['data']['total'] == 2


# ------------------------------------------------------------ 附件挂接校验

def test_documents_must_be_linked_to_business_object(ds):
    linked = _attachment(ds, name='linked.pdf')
    _link(ds, linked)
    unlinked = _attachment(ds, name='unlinked.pdf', sha='b' * 64)
    provider_id = _seed_provider(ds)

    with pytest.raises(service.SignatureError) as exc:
        service.create_draft(
            ds, _payload(provider_id=provider_id), [_participant()],
            [_doc(unlinked, 'unlinked.pdf', 'b' * 64)], tenant_id=1)
    assert exc.value.code == 'SIGNATURE_INVALID'
    assert 'unlinked.pdf' in exc.value.message

    draft = service.create_draft(
        ds, _payload(provider_id=provider_id), [_participant()],
        [_doc(linked)], tenant_id=1)
    request_id = draft['request']['id']

    # update：整体替换文件同样受挂接约束
    with pytest.raises(service.SignatureError) as exc:
        service.update_draft(ds, request_id, {}, documents=[
            _doc(unlinked, 'unlinked.pdf', 'b' * 64)], tenant_id=1)
    assert exc.value.code == 'SIGNATURE_INVALID'

    updated = service.update_draft(ds, request_id, {},
                                   documents=[_doc(linked)], tenant_id=1)
    document_id = updated['documents'][0]['id']

    # submit：绕过前端直接改库也不能提交未挂接附件
    ds.update(service.TABLE_DOCUMENT, document_id,
              {'source_attachment_id': unlinked})
    with pytest.raises(service.SignatureError) as exc:
        service.submit_request(ds, request_id, tenant_id=1)
    assert exc.value.code == 'SIGNATURE_INVALID'
    assert ds.find_by_id(service.TABLE_REQUEST, request_id)['status'] == 'draft'

    ds.update(service.TABLE_DOCUMENT, document_id,
              {'source_attachment_id': linked})
    submitted = service.submit_request(ds, request_id, tenant_id=1)
    assert submitted['request']['status'] == 'pending'


# ------------------------------------------------------- 已签文件派生与取件

class _FakeStorage:
    def local_path(self, key):
        return 'C:/fake/%s' % key

    def iter_chunks(self, key):
        yield b'%PDF-1.4'


def test_signed_availability_and_variant_download(ds, monkeypatch):
    request_id = _raw_request(ds)
    source_att = _attachment(ds, name='source.pdf')
    signed_att = _attachment(ds, name='signed.pdf',
                             display_name='已签合同.pdf')
    signed_doc = _raw_document(ds, request_id, source_id=source_att,
                               signed_id=signed_att)
    plain_doc = _raw_document(ds, request_id, source_id=source_att,
                              file_name='附件二.pdf', version_no=2)

    detail = service.get_request_detail(ds, request_id, tenant_id=1)
    docs = {doc['id']: doc for doc in detail['documents']}
    assert docs[signed_doc]['signed_available'] is True
    assert docs[signed_doc]['signed_file_name'] == '已签合同.pdf'
    assert docs[plain_doc]['signed_available'] is False
    assert docs[plain_doc]['signed_file_name'] is None

    captured = {}

    def fake_open(attachment_id, **kwargs):
        captured['id'] = attachment_id
        return ({'storage_key': 'sig', 'size_bytes': 8,
                 'mime_type': 'application/pdf'}, 'C:/fake/sig')

    monkeypatch.setattr(attachment_service, 'open_content', fake_open)
    monkeypatch.setattr(signature_api, 'get_storage', lambda: _FakeStorage())
    _prepare_api(monkeypatch, ds)
    app = Flask(__name__)

    with app.test_request_context(
            '/api/v1/signature_documents/%s/content?variant=signed' % signed_doc):
        resp = signature_api.download_signature_document.__wrapped__(signed_doc)
    assert captured['id'] == signed_att
    assert resp.get_data() == b'%PDF-1.4'
    assert 'attachment' in resp.headers['Content-Disposition']

    with app.test_request_context(
            '/api/v1/signature_documents/%s/content?variant=source' % signed_doc):
        signature_api.download_signature_document.__wrapped__(signed_doc)
    assert captured['id'] == source_att

    # 无已签件时强制 signed → 404
    with app.test_request_context(
            '/api/v1/signature_documents/%s/content?variant=signed' % plain_doc):
        resp, status = signature_api.download_signature_document.__wrapped__(
            plain_doc)
    assert status == 404
    assert resp.get_json()['code'] == 'SIGNATURE_FILE_MISSING'

    # 非法 variant → 400
    with app.test_request_context(
            '/api/v1/signature_documents/%s/content?variant=foo' % signed_doc):
        resp, status = signature_api.download_signature_document.__wrapped__(
            signed_doc)
    assert status == 400
    assert resp.get_json()['code'] == 'SIGNATURE_INVALID'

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
