# -*- coding: utf-8 -*-
"""电子签署 P1：兜底轮询 + 催办（spec §4.5 / §6）。

覆盖：
  - query_status 差异以 source='poll' 落事件；重复事件幂等
  - 新鲜请求跳过轮询；适配器不支持时跳过而非报错
  - poll_pending 只扫描进行中、非外部托管请求
  - 催办调用适配器；外部托管 / 终态请求拒绝
"""

import sqlite3
from datetime import datetime

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v437__e_signature as v437
from meta.services.signature import providers as provider_registry
from meta.services.signature import service
from meta.services.signature.providers.base import (CallbackEvent, NotSupported,
                                                    RateLimit,
                                                    SignatureProviderAdapter)


class PollAdapter(SignatureProviderAdapter):
    NAME = 'poll_fake'

    queue = []
    reminded = 0

    def capabilities(self):
        return {'query', 'remind', 'evidence'}

    def rate_limit(self):
        return RateLimit(per_hour=1000, burst_per_30s=100, retry_after=1)

    def create_request(self, ds, request, participants, documents, *, tenant_id):
        return 'poll-%s' % request['request_no']

    def cancel_request(self, ds, request, *, tenant_id):
        return None

    def remind(self, ds, request, *, tenant_id):
        type(self).reminded += 1

    def query_status(self, ds, request, *, tenant_id):
        events, type(self).queue = type(self).queue, []
        return events

    def download_signed(self, ds, request, document, *, tenant_id):
        raise NotSupported('poll_fake 不提供签署件')

    def download_evidence(self, ds, request, *, tenant_id):
        return None


class NoQueryAdapter(PollAdapter):
    NAME = 'no_query'

    def capabilities(self):
        return {'remind'}

    def query_status(self, ds, request, *, tenant_id):
        raise NotImplementedError('no_query 不支持轮询')


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    conn = sqlite3.connect(str(path))
    conn.close()
    assert v437.migrate(path) is True
    data_source = get_data_source('sqlite', database=str(path))
    for adapter in (PollAdapter, NoQueryAdapter):
        provider_registry._ADAPTERS[adapter.NAME] = adapter
        provider_registry._cache.pop(adapter.NAME, None)
    PollAdapter.queue = []
    PollAdapter.reminded = 0
    try:
        yield data_source
    finally:
        for adapter in (PollAdapter, NoQueryAdapter):
            provider_registry._ADAPTERS.pop(adapter.NAME, None)
            provider_registry._cache.pop(adapter.NAME, None)


def _draft(ds):
    provider_id = ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-03 00:00:00',
        'code': 'poll_fake',
        'name': '假服务商',
        'adapter': 'poll_fake',
        'capabilities_json': '["query","remind","evidence"]',
        'compliance_json': '["cn_ca"]',
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': 1,
    })
    return service.create_draft(
        ds,
        {
            'scene': 'purchase_contract',
            'business_object_type': 'purchase_contract',
            'business_object_id': 1001,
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


def _submitted(ds):
    created = _draft(ds)
    submitted = service.submit_request(ds, created['request']['id'], tenant_id=1)
    task = submitted['tasks'][0]
    ds.update(service.TABLE_TASK, task['id'], {'provider_task_id': 'T1'})
    return submitted


def _event(event_type='task.viewed', event_id='poll-1'):
    return CallbackEvent(event_type=event_type, provider_event_id=event_id,
                         occurred_at=datetime(2026, 12, 3, 10, 0, 0),
                         payload={'via': 'poll'}, provider_task_id='T1')


# ------------------------------------------------------------------ 轮询

def test_poll_applies_events_and_dedupes(ds):
    submitted = _submitted(ds)
    request_id = submitted['request']['id']

    PollAdapter.queue = [_event('task.viewed', 'poll-view')]
    first = service.poll_request(ds, request_id, tenant_id=1, force=True)
    assert first['skipped'] is False
    assert first['applied'] == ['task.viewed']

    # 同一 provider_event_id 再投递 → 幂等
    PollAdapter.queue = [_event('task.viewed', 'poll-view')]
    second = service.poll_request(ds, request_id, tenant_id=1, force=True)
    assert second['applied'] == []
    assert second['duplicates'] == 1

    events = ds.find(service.TABLE_EVENT,
                     {'request_id': request_id, 'source': 'poll'})
    assert len(events) == 1

    # task.signed → 请求终态
    PollAdapter.queue = [_event('task.signed', 'poll-signed')]
    service.poll_request(ds, request_id, tenant_id=1, force=True)
    detail = service.get_request_detail(ds, request_id, tenant_id=1)
    assert detail['request']['status'] == 'completed'


def test_poll_skips_fresh_and_unsupported(ds):
    submitted = _submitted(ds)
    request_id = submitted['request']['id']

    fresh = service.poll_request(ds, request_id, tenant_id=1)
    assert fresh['skipped'] is True
    assert fresh['reason'] == 'fresh'

    # 改造为不支持 query_status 的适配器
    ds.update(service.TABLE_PROVIDER,
              submitted['request']['provider_id'], {'adapter': 'no_query'})
    unsupported = service.poll_request(ds, request_id, tenant_id=1, force=True)
    assert unsupported['skipped'] is True
    assert unsupported['reason'] == 'unsupported'


def test_poll_pending_scans_and_remind(ds):
    submitted = _submitted(ds)
    request_id = submitted['request']['id']

    PollAdapter.queue = [_event('task.viewed', 'poll-batch')]
    batch = service.poll_pending(ds, tenant_id=1, stale_minutes=0)
    assert batch['scanned'] == 1
    assert batch['applied'] == 1

    reminded = service.remind_request(ds, request_id, tenant_id=1)
    assert reminded['reminded'] is True
    assert PollAdapter.reminded == 1


def test_external_import_not_polled(ds):
    provider_id = ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-03 00:00:00',
        'code': 'poll_fake',
        'name': '假服务商',
        'adapter': 'poll_fake',
        'capabilities_json': '["query","remind"]',
        'compliance_json': '["cn_ca"]',
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': 1,
    })
    imported = service.import_external(
        ds,
        {
            'scene': 'purchase_contract',
            'origin': 'external',
            'business_object_type': 'purchase_contract',
            'business_object_id': 1001,
            'subject': '外部托管签署',
            'auth_level_required': 'face',
            'provider_id': provider_id,
            'requested_by': 'tester',
        },
        [{'role': 'signer', 'party_type': 'supplier_contact',
          'display_name': '供应商甲', 'auth_level': 'face', 'order_no': 1}],
        [{'source_attachment_id': 9002, 'file_name': 'external.pdf',
          'mime_type': 'application/pdf', 'sha256_before': 'd' * 64}],
        tenant_id=1)
    request_id = imported['request']['id']

    with pytest.raises(NotSupported):
        service.poll_request(ds, request_id, tenant_id=1, force=True)
    with pytest.raises(NotSupported):
        service.remind_request(ds, request_id, tenant_id=1)

    batch = service.poll_pending(ds, tenant_id=1, stale_minutes=0)
    assert batch['scanned'] == 0


# ------------------------------------------------------------------ 调度作业

def test_handler_polls_pending(ds):
    from meta.handlers.signature_handlers import SignatureStatusPollHandler

    _submitted(ds)
    result = SignatureStatusPollHandler().execute(
        {'limit': 10, 'tenant_id': 1}, {'data_source': ds})
    assert result.success is True
    assert result.data['tenant_id'] == 1
    assert result.data['scanned'] == 1


def test_handler_requires_data_source():
    from meta.handlers.signature_handlers import SignatureStatusPollHandler

    result = SignatureStatusPollHandler().execute({}, {})
    assert result.success is False
    assert 'data_source' in result.error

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
