# -*- coding: utf-8 -*-
"""电子签署 S1：事件时间线（哈希链顺序 + payload/operator 派生 + 租户隔离）。"""

import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v437__e_signature as v437
from meta.services.signature import service


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    sqlite3.connect(str(path)).close()
    assert v437.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _request(ds, tenant_id=1):
    return ds.insert(service.TABLE_REQUEST, {
        'created_at': '2026-12-03 00:00:00',
        'request_no': 'ES-EVENT-1',
        'scene': 'purchase_contract',
        'origin': 'platform',
        'business_object_type': 'purchase_contract',
        'business_object_id': 1001,
        'subject': '事件测试',
        'status': 'draft',
        'auth_level_required': 'face',
        'tenant_id': tenant_id,
    })


def test_events_ordered_with_payload(ds):
    request_id = _request(ds)
    service.record_event(ds, request_id, 'request.created',
                         payload={'requested_by': 'alice'}, tenant_id=1)
    service.record_event(ds, request_id, 'request.submitted',
                         payload={'operator': 'bob'}, tenant_id=1)

    events = service.list_events(ds, request_id, tenant_id=1)
    assert [event['event_type'] for event in events] == [
        'request.created', 'request.submitted']
    assert events[0]['payload'] == {'requested_by': 'alice'}
    assert events[0]['operator'] == 'alice'
    assert events[1]['operator'] == 'bob'
    assert events[0]['event_hash']


def test_events_tenant_isolation(ds):
    request_id = _request(ds)
    service.record_event(ds, request_id, 'request.created', tenant_id=1)
    with pytest.raises(service.SignatureError) as exc:
        service.list_events(ds, request_id, tenant_id=2)
    assert exc.value.status == 404


def test_events_request_not_found(ds):
    with pytest.raises(service.SignatureError) as exc:
        service.list_events(ds, 999999, tenant_id=1)
    assert exc.value.code == 'SIGNATURE_NOT_FOUND'
    assert exc.value.status == 404


# --- P2 PG 兼容（批 65）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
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
