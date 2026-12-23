# -*- coding: utf-8 -*-
"""电子签署 P0：回调幂等 / 状态物化 / 事件链 / 重建。

覆盖验收：
  A-ES-01 重复回调不增事件
  A-ES-02 清空状态后 rebuild 可恢复
  A-ES-06 同文档并行请求被拒
  A-ES-08 能力超集拒绝
  D-ES-14 外部托管请求不可发起
"""

import hashlib
import hmac
import json
import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v437__e_signature as v437
from meta.services.signature import providers as registry
from meta.services.signature import service
from meta.services.signature.providers.base import CallbackVerificationError, NotSupported

SECRET = 'test-secret'


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    conn = sqlite3.connect(str(path))
    conn.close()
    assert v437.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _seed_provider(ds, code='esign_cn'):
    return ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-03 00:00:00',
        'code': code,
        'name': 'e签宝',
        'adapter': 'esign_cn',
        'capabilities_json': '["evidence","remind"]',
        'compliance_json': '["cn_ca"]',
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': 1,
    })


def _draft(ds, provider_id=None, origin='platform', idem=None):
    return service.create_draft(
        ds,
        {
            'scene': 'purchase_contract',
            'origin': origin,
            'business_object_type': 'purchase_contract',
            'business_object_id': 1001,
            'subject': '测试采购合同签署',
            'auth_level_required': 'face',
            'idempotency_key': idem,
            'provider_id': provider_id,
            'requested_by': 'tester',
        },
        [{
            'role': 'signer',
            'party_type': 'supplier_contact',
            'display_name': '供应商甲',
            'email': 'a@example.com',
            'mobile': '13800000000',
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


def _signed_callback(provider_request_id, event_id='evt-1', action='SIGNED',
                     task_id='T1', occurred='2026-12-03 10:00:00'):
    body = json.dumps({
        'eventId': event_id,
        'action': action,
        'requestId': provider_request_id,
        'taskId': task_id,
        'occurredAt': occurred,
        'ip': '10.0.0.1',
        'userAgent': 'pytest',
    }).encode('utf-8')
    signature = hmac.new(SECRET.encode('utf-8'), body, hashlib.sha256).hexdigest()
    return {'X-Esign-Signature': signature}, body


def _events(ds):
    return ds.find(service.TABLE_EVENT, {'tenant_id': 1}, order_by='id ASC')


def test_callback_idempotent_and_completes(ds, monkeypatch):
    monkeypatch.setenv('ESIGN_CN_CALLBACK_SECRET', SECRET)
    provider_id = _seed_provider(ds)
    created = _draft(ds, provider_id=provider_id)
    request_id = created['request']['id']

    submitted = service.submit_request(ds, request_id, tenant_id=1)
    assert submitted['request']['status'] == 'pending'
    provider_request_id = submitted['request']['provider_request_id']
    assert provider_request_id.startswith('mock-esign-')

    task = submitted['tasks'][0]
    ds.update(service.TABLE_TASK, task['id'], {'provider_task_id': 'T1'})

    headers, body = _signed_callback(provider_request_id)
    first = service.handle_callback(ds, 'esign_cn', headers, body, tenant_id=1)
    assert first['duplicate'] is False

    detail = service.get_request_detail(ds, request_id, tenant_id=1)
    assert detail['request']['status'] == 'completed'
    assert detail['tasks'][0]['status'] == 'signed'
    assert detail['tasks'][0]['sign_ip'] == '10.0.0.1'
    event_count = len(_events(ds))

    for _ in range(5):
        again = service.handle_callback(ds, 'esign_cn', headers, body, tenant_id=1)
        assert again['duplicate'] is True
    assert len(_events(ds)) == event_count


def test_event_hash_chain(ds, monkeypatch):
    monkeypatch.setenv('ESIGN_CN_CALLBACK_SECRET', SECRET)
    provider_id = _seed_provider(ds)
    created = _draft(ds, provider_id=provider_id)
    request_id = created['request']['id']
    service.submit_request(ds, request_id, tenant_id=1)

    events = _events(ds)
    assert len(events) >= 2
    assert events[0]['prev_hash'] in (None, '')
    for prev, current in zip(events, events[1:]):
        assert current['prev_hash'] == prev['event_hash']
        expected = hashlib.sha256(
            ('%s|%s|%s' % (current['prev_hash'], current['payload_hash'],
                           current['occurred_at'])).encode('utf-8')).hexdigest()
        assert current['event_hash'] == expected


def test_rebuild_recovers_status(ds, monkeypatch):
    monkeypatch.setenv('ESIGN_CN_CALLBACK_SECRET', SECRET)
    provider_id = _seed_provider(ds)
    created = _draft(ds, provider_id=provider_id)
    request_id = created['request']['id']
    submitted = service.submit_request(ds, request_id, tenant_id=1)
    task_id = submitted['tasks'][0]['id']
    ds.update(service.TABLE_TASK, task_id, {'provider_task_id': 'T1'})

    headers, body = _signed_callback(submitted['request']['provider_request_id'])
    service.handle_callback(ds, 'esign_cn', headers, body, tenant_id=1)

    # 人为破坏物化状态，验证事件仍是真源
    ds.update(service.TABLE_REQUEST, request_id,
              {'status': 'pending', 'completed_at': None})
    ds.update(service.TABLE_TASK, task_id, {'status': 'pending', 'signed_at': None})

    rebuilt = service.rebuild_status(ds, request_id, tenant_id=1)
    assert rebuilt['status'] == 'completed'
    detail = service.get_request_detail(ds, request_id, tenant_id=1)
    assert detail['tasks'][0]['status'] == 'signed'


def test_invalid_signature_writes_nothing(ds, monkeypatch):
    monkeypatch.setenv('ESIGN_CN_CALLBACK_SECRET', SECRET)
    provider_id = _seed_provider(ds)
    created = _draft(ds, provider_id=provider_id)
    service.submit_request(ds, created['request']['id'], tenant_id=1)
    before = len(_events(ds))

    _, body = _signed_callback('mock-esign-X')
    with pytest.raises(CallbackVerificationError):
        service.handle_callback(ds, 'esign_cn',
                                {'X-Esign-Signature': 'deadbeef'}, body, tenant_id=1)
    assert len(_events(ds)) == before


def test_external_origin_cannot_submit(ds):
    provider_id = _seed_provider(ds)
    created = _draft(ds, provider_id=provider_id, origin='external')
    with pytest.raises(NotSupported):
        service.submit_request(ds, created['request']['id'], tenant_id=1)


def test_duplicate_idempotency_key_returns_same_request(ds):
    first = _draft(ds, idem='IDEM-1')
    second = _draft(ds, idem='IDEM-1')
    assert second['created'] is False
    assert second['request']['id'] == first['request']['id']


def test_parallel_active_request_on_same_document_rejected(ds):
    provider_id = _seed_provider(ds)
    first = _draft(ds, provider_id=provider_id)
    service.submit_request(ds, first['request']['id'], tenant_id=1)

    second = _draft(ds, provider_id=provider_id)
    with pytest.raises(service.Conflict):
        service.submit_request(ds, second['request']['id'], tenant_id=1)


def test_capability_superset_rejected():
    with pytest.raises(registry.ProviderError):
        registry.validate_capabilities('esign_cn', ['evidence', 'batch'])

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
