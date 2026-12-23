# -*- coding: utf-8 -*-
"""电子签署 P1 收口：失败补偿动作（``signature_request:fail``）。

覆盖：
  - 失败原因必填：服务层 400，且不落事件、状态不变
  - 仅 pending/in_progress 可置失败；外部托管 409；跨租户 404
  - ``request.failed`` 事件 payload 记录 reason，任务级联 skipped
  - ``allowed_actions`` 的 fail 由 can_fail（权限码）开关驱动
  - API 路由受 ``signature_request:fail`` 权限码保护（403）
"""

import json
import sqlite3

import pytest
from flask import Flask, g

from meta.api import signature_api
from meta.core.datasource import get_data_source
from meta.jobs import signature_jobs  # noqa: F401 - 确保作业模块可导入
from meta.migrations import v437__e_signature as v437
from meta.services.signature import service
from meta.services.signature import ui as signature_ui


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    sqlite3.connect(str(path)).close()
    assert v437.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _seed_provider(ds, tenant_id=1, code='esign_cn'):
    existing = ds.find(service.TABLE_PROVIDER,
                       {'tenant_id': tenant_id, 'code': code})
    if existing:
        return existing[0]['id']
    return ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-04 00:00:00',
        'code': code,
        'name': 'e签宝',
        'adapter': 'esign_cn',
        'capabilities_json': json.dumps(['evidence', 'remind']),
        'compliance_json': '["cn_ca"]',
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': tenant_id,
    })


def _payload(request_no='ES-FAIL-1', **extra):
    payload = {
        'scene': 'purchase_contract',
        'business_object_type': 'purchase_contract',
        'business_object_id': 1001,
        'subject': '失败补偿测试',
        'auth_level_required': 'face',
        'request_no': request_no,
    }
    payload.update(extra)
    return payload


def _participant(name='供应商甲'):
    return {'role': 'signer', 'party_type': 'supplier_contact',
            'display_name': name, 'email': '%s@example.com' % name,
            'auth_level': 'face'}


def _document(file_name='contract.pdf', source_id=11):
    return {'source_attachment_id': source_id, 'file_name': file_name,
            'mime_type': 'application/pdf'}


def _pending(ds, tenant_id=1, request_no='ES-FAIL-1'):
    provider_id = _seed_provider(ds, tenant_id=tenant_id)
    created = service.create_draft(
        ds, _payload(request_no, provider_id=provider_id),
        [_participant()], [_document()], tenant_id=tenant_id)
    request_id = created['request']['id']
    service.submit_request(ds, request_id, tenant_id=tenant_id)
    return request_id


def _events(ds, request_id, tenant_id=1):
    return ds.find(service.TABLE_EVENT,
                   {'request_id': request_id, 'tenant_id': tenant_id},
                   order_by='id ASC')


# ------------------------------------------------------------------ 原因必填

def test_fail_requires_reason_and_writes_nothing(ds):
    request_id = _pending(ds)
    before = len(_events(ds, request_id))

    for bad_reason in (None, '', '   '):
        with pytest.raises(service.SignatureError) as exc:
            service.fail_request(ds, request_id, tenant_id=1,
                                 reason=bad_reason)
        assert exc.value.code == 'SIGNATURE_INVALID'
        assert exc.value.status == 400

    request = ds.find_by_id(service.TABLE_REQUEST, request_id)
    assert request['status'] == 'pending'
    assert len(_events(ds, request_id)) == before


def test_fail_records_reason_event_and_skips_tasks(ds):
    request_id = _pending(ds)

    detail = service.fail_request(ds, request_id, tenant_id=1,
                                  reason='  厂商接口不可恢复  ')
    assert detail['request']['status'] == 'failed'
    assert all(task['status'] == 'skipped' for task in detail['tasks'])

    failed_event = [e for e in _events(ds, request_id)
                    if e['event_type'] == 'request.failed'][-1]
    assert failed_event['source'] == 'manual'
    assert json.loads(failed_event['payload_json'])['reason'] == '厂商接口不可恢复'


# ------------------------------------------------------------------ 状态/租户

def test_fail_rejects_draft_and_terminal(ds):
    created = service.create_draft(ds, _payload(), [_participant()],
                                   [_document()], tenant_id=1)
    draft_id = created['request']['id']

    with pytest.raises(service.SignatureError) as exc:
        service.fail_request(ds, draft_id, tenant_id=1, reason='x')
    assert exc.value.code == 'SIGNATURE_CONFLICT'
    assert exc.value.status == 409

    pending_id = _pending(ds, request_no='ES-FAIL-2')
    service.fail_request(ds, pending_id, tenant_id=1, reason='第一次失败')
    with pytest.raises(service.SignatureError) as exc:
        service.fail_request(ds, pending_id, tenant_id=1, reason='重复失败')
    assert exc.value.status == 409

    # 终态 completed 同样拒绝
    pending_id2 = _pending(ds, request_no='ES-FAIL-3')
    ds.update(service.TABLE_REQUEST, pending_id2, {'status': 'completed'})
    with pytest.raises(service.SignatureError) as exc:
        service.fail_request(ds, pending_id2, tenant_id=1, reason='x')
    assert exc.value.status == 409


def test_fail_cross_tenant_is_404(ds):
    request_id = _pending(ds, tenant_id=1)

    with pytest.raises(service.SignatureError) as exc:
        service.fail_request(ds, request_id, tenant_id=2, reason='x')
    assert exc.value.code == 'SIGNATURE_NOT_FOUND'
    assert exc.value.status == 404


def test_fail_rejects_external_request(ds):
    imported = service.import_external(
        ds, _payload('ES-FAIL-EXT', origin='external'), [_participant()],
        [_document('external.pdf', source_id=12)], tenant_id=1)
    request_id = imported['request']['id']

    with pytest.raises(service.SignatureError) as exc:
        service.fail_request(ds, request_id, tenant_id=1, reason='外部托管失败')
    assert exc.value.code == 'SIGNATURE_CONFLICT'
    assert exc.value.status == 409


# ------------------------------------------------------------------ 动作清单

def test_allowed_actions_follow_can_fail(ds):
    request_id = _pending(ds)
    request = ds.find_by_id(service.TABLE_REQUEST, request_id)

    without = signature_ui.allowed_actions(ds, request, tenant_id=1)
    assert 'fail' not in [action['id'] for action in without]

    with_perm = signature_ui.allowed_actions(ds, request, tenant_id=1,
                                             can_fail=True)
    fail_action = [action for action in with_perm if action['id'] == 'fail'][0]
    assert fail_action['label'] == '置为失败'
    assert fail_action['confirm'] is True
    assert fail_action['prompt']['field'] == 'reason'
    assert fail_action['prompt']['required'] is True

    # 外部托管请求即便有权限也不出现 fail
    external = ds.insert(service.TABLE_REQUEST, {
        'created_at': '2026-12-04 00:00:00',
        'request_no': 'ES-FAIL-EXT-2',
        'scene': 'purchase_contract',
        'origin': 'external',
        'business_object_type': 'purchase_contract',
        'business_object_id': 1001,
        'subject': '外部托管',
        'status': 'pending',
        'auth_level_required': 'face',
        'tenant_id': 1,
    })
    external_request = ds.find_by_id(service.TABLE_REQUEST, external)
    external_actions = signature_ui.allowed_actions(
        ds, external_request, tenant_id=1, can_fail=True)
    assert 'fail' not in [action['id'] for action in external_actions]


# ------------------------------------------------------------------ API 权限

def _prepare_api(monkeypatch, ds):
    monkeypatch.setattr(signature_api, '_ds', lambda: ds)
    monkeypatch.setattr(signature_api, '_tid', lambda: 1)
    monkeypatch.setattr(signature_api, '_user_name', lambda: 'ops')
    monkeypatch.setattr(signature_api, '_user', lambda: {
        'user_id': 'ops', 'user_name': 'ops', 'is_admin': False,
        'permissions': ['signature_request:fail']})


def test_fail_api_requires_permission(ds, monkeypatch):
    monkeypatch.setenv('PLATFORM_PERMISSION_GATE', 'strict')
    _prepare_api(monkeypatch, ds)
    request_id = _pending(ds)
    app = Flask(__name__)

    with app.test_request_context(
            '/api/v1/signature_requests/%s/fail' % request_id,
            json={'reason': '无权限尝试'}):
        g.current_user = {'user_id': 'reader', 'user_name': 'reader',
                          'permissions': ['signature_request:read']}
        resp, status = signature_api.fail_signature_request.__wrapped__(
            request_id)
    assert status == 403
    assert resp.get_json()['code'] == 'forbidden'

    with app.test_request_context(
            '/api/v1/signature_requests/%s/fail' % request_id,
            json={'reason': '接口超时'}):
        g.current_user = {'user_id': 'ops', 'user_name': 'ops',
                          'permissions': ['signature_request:fail']}
        resp = signature_api.fail_signature_request.__wrapped__(request_id)
    payload = resp.get_json()
    assert payload['data']['request']['status'] == 'failed'


def test_fail_api_reason_required(ds, monkeypatch):
    _prepare_api(monkeypatch, ds)
    request_id = _pending(ds)
    app = Flask(__name__)

    with app.test_request_context(
            '/api/v1/signature_requests/%s/fail' % request_id,
            json={}):
        g.current_user = {'user_id': 'ops', 'user_name': 'ops',
                          'permissions': ['signature_request:fail']}
        resp, status = signature_api.fail_signature_request.__wrapped__(
            request_id)
    assert status == 400
    assert resp.get_json()['code'] == 'SIGNATURE_INVALID'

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
