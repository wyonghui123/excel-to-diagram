# -*- coding: utf-8 -*-
"""电子签署 P1：草稿编辑（PATCH）+ 外部托管导入。

覆盖：
  - 草稿可编辑；参与方/文件整体替换后任务重建
  - 非草稿 / 外部托管请求不可编辑
  - 导入落 origin='external'，事件 source='external'（D-ES-14）
  - A-ES-10 外部托管请求发起/撤回抛 NotSupported
"""

import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v437__e_signature as v437
from meta.services.signature import service
from meta.services.signature.providers.base import NotSupported


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    conn = sqlite3.connect(str(path))
    conn.close()
    assert v437.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _participant(name='供应商甲', order_no=1):
    return {
        'role': 'signer',
        'party_type': 'supplier_contact',
        'display_name': name,
        'email': '%s@example.com' % name,
        'auth_level': 'face',
        'order_no': order_no,
    }


def _document(file_name='contract.pdf', **extra):
    doc = {
        'source_attachment_id': 9001,
        'file_name': file_name,
        'mime_type': 'application/pdf',
        'sha256_before': 'b' * 64,
    }
    doc.update(extra)
    return doc


def _payload(**extra):
    payload = {
        'scene': 'purchase_contract',
        'business_object_type': 'purchase_contract',
        'business_object_id': 1001,
        'subject': '测试采购合同签署',
        'auth_level_required': 'face',
        'requested_by': 'tester',
    }
    payload.update(extra)
    return payload


def _draft(ds):
    return service.create_draft(ds, _payload(), [_participant()], [_document()],
                                tenant_id=1)


# ------------------------------------------------------------------ 编辑草稿

def test_update_draft_fields_and_replace_children(ds):
    created = _draft(ds)
    request_id = created['request']['id']
    old_tasks = ds.find(service.TABLE_TASK, {'request_id': request_id})
    old_participants = ds.find(service.TABLE_PARTICIPANT,
                               {'request_id': request_id})
    assert len(old_tasks) == 1

    updated = service.update_draft(
        ds, request_id, {'subject': '修订后的主题', 'remark': '补充说明'},
        participants=[_participant('供应商甲'), _participant('供应商乙', 2)],
        documents=[_document('contract-v2.pdf')],
        tenant_id=1)

    assert updated['request']['subject'] == '修订后的主题'
    assert updated['request']['status'] == 'draft'
    assert len(updated['participants']) == 2
    assert [d['file_name'] for d in updated['documents']] == ['contract-v2.pdf']
    assert len(updated['tasks']) == 2

    remain_ids = {row['id'] for row in old_participants}
    now_ids = {row['id'] for row in updated['participants']}
    assert not (remain_ids & now_ids)


def test_update_draft_rejects_non_draft_and_external(ds, monkeypatch):
    created = _draft(ds)
    request_id = created['request']['id']

    external = service.import_external(
        ds, _payload(origin='external'), [_participant()],
        [_document('external.pdf', source_attachment_id=9002)],
        tenant_id=1)
    external_id = external['request']['id']

    # draft → pending 后不可编辑
    monkeypatch.setattr(service, '_assert_bo_can_start',
                        lambda ds_, request, tenant_id: None)
    provider_id = ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-03 00:00:00',
        'code': 'esign_cn',
        'name': 'e签宝',
        'adapter': 'esign_cn',
        'capabilities_json': '["evidence"]',
        'compliance_json': '["cn_ca"]',
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': 1,
    })
    service.submit_request(ds, request_id, tenant_id=1, provider_id=provider_id)

    with pytest.raises(service.SignatureError) as exc:
        service.update_draft(ds, request_id, {'subject': 'x'}, tenant_id=1)
    assert exc.value.code == 'SIGNATURE_CONFLICT'

    with pytest.raises(service.SignatureError) as exc:
        service.update_draft(ds, external_id, {'subject': 'x'}, tenant_id=1)
    assert exc.value.code == 'SIGNATURE_EXTERNAL_READONLY'


# ------------------------------------------------------------------ 外部导入

def test_import_external_states_events_and_guard(ds):
    imported = service.import_external(
        ds, _payload(origin='external', idempotency_key='erp-1'),
        [_participant()], [_document()], tenant_id=1)
    request_id = imported['request']['id']
    assert imported['request']['origin'] == 'external'
    assert imported['request']['status'] == 'pending'
    assert imported['created'] is True

    events = ds.find(service.TABLE_EVENT, {'request_id': request_id},
                     order_by='id ASC')
    assert [e['event_type'] for e in events] == ['request.created',
                                                 'request.submitted']
    assert all(e['source'] == 'external' for e in events)

    again = service.import_external(
        ds, _payload(origin='external', idempotency_key='erp-1'),
        [_participant()], [_document()], tenant_id=1)
    assert again['request']['id'] == request_id
    assert again['created'] is False

    # A-ES-10：外部托管只同步，不得由平台发起 / 撤回
    with pytest.raises(NotSupported):
        service.submit_request(ds, request_id, tenant_id=1, provider_id=1)
    with pytest.raises(NotSupported):
        service.cancel_request(ds, request_id, tenant_id=1)


def test_import_completed_marks_tasks_and_documents(ds):
    imported = service.import_external(
        ds,
        _payload(origin='external', status='completed',
                 provider_request_id='ERP-COMPLETED-1'),
        [_participant()],
        [_document(signed_attachment_id=9100, sha256_after='c' * 64)],
        tenant_id=1)

    assert imported['request']['status'] == 'completed'
    assert imported['request']['completed_at']
    assert all(task['status'] == 'signed' for task in imported['tasks'])
    doc = imported['documents'][0]
    assert doc['signed_attachment_id'] == 9100
    assert doc['sha256_after'] == 'c' * 64


# ------------------------------------------------------------------ API 层

def _api_module(monkeypatch, ds):
    import meta.api.signature_api as api
    monkeypatch.setattr(api, '_ds', lambda: ds)
    monkeypatch.setattr(api, '_tid', lambda: 1)
    monkeypatch.setattr(api, '_user_name', lambda: 'tester')
    monkeypatch.setattr(api, '_user', lambda: {
        'user_id': 'tester', 'user_name': 'tester', 'is_admin': True})
    return api


def test_api_import_and_patch(ds, monkeypatch):
    from flask import Flask

    api = _api_module(monkeypatch, ds)
    app = Flask(__name__)

    with app.test_request_context('/api/v1/signature_requests/import',
                                  json={'request': _payload(origin='external'),
                                        'participants': [_participant()],
                                        'documents': [_document()]}):
        resp, status = api.import_signature_request.__wrapped__()
    assert status == 201
    request_id = resp.get_json()['data']['request']['id']

    with app.test_request_context('/api/v1/signature_requests/%s' % request_id,
                                  json={'request': {'subject': 'x'}}):
        resp, status = api.update_signature_request.__wrapped__(request_id)
    assert status == 400
    assert resp.get_json()['code'] == 'SIGNATURE_EXTERNAL_READONLY'

    platform = _draft(ds)
    platform_id = platform['request']['id']
    with app.test_request_context('/api/v1/signature_requests/%s' % platform_id,
                                  json={'request': {'subject': '新主题'}}):
        resp = api.update_signature_request.__wrapped__(platform_id)
    assert resp.get_json()['data']['request']['subject'] == '新主题'


def test_api_rebuild_admin_only(ds, monkeypatch):
    from flask import Flask

    api = _api_module(monkeypatch, ds)
    app = Flask(__name__)
    request_id = _draft(ds)['request']['id']

    # 管理员：以事件流（仅 request.created）覆盖被破坏的物化状态
    ds.update(service.TABLE_REQUEST, request_id, {'status': 'completed'})
    with app.test_request_context(
            '/api/v1/signature_requests/%s/rebuild' % request_id):
        resp = api.rebuild_signature_request.__wrapped__(request_id)
    assert resp.get_json()['data']['status'] == 'draft'

    monkeypatch.setattr(api, '_user', lambda: {
        'user_id': 'u', 'user_name': 'u', 'is_admin': False})
    with app.test_request_context(
            '/api/v1/signature_requests/%s/rebuild' % request_id):
        resp, status = api.rebuild_signature_request.__wrapped__(request_id)
    assert status == 403
    assert resp.get_json()['code'] == 'SIGNATURE_FORBIDDEN'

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
