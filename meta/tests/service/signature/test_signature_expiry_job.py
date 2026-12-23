# -*- coding: utf-8 -*-
"""电子签署 P1 收口：全租户到期收敛作业（``signature_expiry``）。

覆盖：
  - 一次调度收敛全部租户，二次调度幂等
  - 未到期 / 非进行中请求不受影响
  - 单租户异常隔离（failed_tenants 记录，不中断其他租户）
  - Handler 成功/失败口径，轮询 Handler 不再承担到期收敛
"""

import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.handlers import signature_handlers
from meta.handlers.signature_handlers import (
    SignatureExpiryHandler,
    SignatureStatusPollHandler,
)
from meta.jobs import signature_jobs
from meta.migrations import v437__e_signature as v437
from meta.services.signature import service


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    sqlite3.connect(str(path)).close()
    assert v437.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _request(ds, *, tenant_id=1, request_no='ES-EXP-1', status='pending',
             expires_at='2000-01-01 00:00:00', business_object_id=1001):
    return ds.insert(service.TABLE_REQUEST, {
        'created_at': '2026-12-04 00:00:00',
        'request_no': request_no,
        'scene': 'purchase_contract',
        'origin': 'platform',
        'business_object_type': 'purchase_contract',
        'business_object_id': business_object_id,
        'subject': '到期收敛测试',
        'status': status,
        'auth_level_required': 'face',
        'expires_at': expires_at,
        'tenant_id': tenant_id,
    })


def test_run_expire_converges_all_tenants_and_is_idempotent(ds):
    first = _request(ds, tenant_id=1, request_no='ES-EXP-1')
    second = _request(ds, tenant_id=2, request_no='ES-EXP-2',
                      status='in_progress')

    stats = signature_jobs.run_expire(ds)
    assert stats['tenants'] == 2
    assert stats['scanned'] == 2
    assert stats['expired'] == 2
    assert stats['failed_tenants'] == []
    assert ds.find_by_id(service.TABLE_REQUEST, first)['status'] == 'expired'
    assert ds.find_by_id(service.TABLE_REQUEST, second)['status'] == 'expired'

    again = signature_jobs.run_expire(ds)
    assert again == {'tenants': 0, 'scanned': 0, 'expired': 0,
                     'failed_tenants': []}


def test_run_expire_skips_not_due_and_terminal(ds):
    not_due = _request(ds, request_no='ES-EXP-3',
                       expires_at='2999-01-01 00:00:00')
    no_expiry = _request(ds, request_no='ES-EXP-4', expires_at=None)
    completed = _request(ds, request_no='ES-EXP-5', status='completed')
    draft = _request(ds, request_no='ES-EXP-6', status='draft')

    stats = signature_jobs.run_expire(ds)
    assert stats['scanned'] == 0
    assert stats['expired'] == 0
    for request_id in (not_due, no_expiry, completed, draft):
        row = ds.find_by_id(service.TABLE_REQUEST, request_id)
        assert row['status'] != 'expired'


def test_run_expire_isolates_tenant_failure(ds, monkeypatch):
    ok_request = _request(ds, tenant_id=1, request_no='ES-EXP-7')
    bad_request = _request(ds, tenant_id=2, request_no='ES-EXP-8')
    real = service.expire_due_requests

    def flaky(ds_, *, tenant_id, **kwargs):
        if tenant_id == 2:
            raise RuntimeError('tenant 2 broken')
        return real(ds_, tenant_id=tenant_id, **kwargs)

    monkeypatch.setattr(service, 'expire_due_requests', flaky)

    stats = signature_jobs.run_expire(ds)
    assert stats['tenants'] == 2
    assert stats['expired'] == 1
    assert stats['failed_tenants'] == [2]
    assert ds.find_by_id(service.TABLE_REQUEST, ok_request)['status'] == 'expired'
    assert ds.find_by_id(service.TABLE_REQUEST, bad_request)['status'] == 'pending'


def test_expiry_handler_reports_success_and_failed_tenants(ds, monkeypatch):
    _request(ds, request_no='ES-EXP-9')

    success = SignatureExpiryHandler(data_source=ds).execute({}, {})
    assert success.success is True
    assert success.data['expired'] == 1

    monkeypatch.setattr(signature_handlers, 'run_expire', lambda ds_: {
        'tenants': 2, 'scanned': 0, 'expired': 0, 'failed_tenants': [7]})
    failed = SignatureExpiryHandler(data_source=ds).execute({}, {})
    assert failed.success is False
    assert '7' in failed.error

    monkeypatch.setattr(signature_handlers, 'run_expire',
                        lambda ds_: (_ for _ in ()).throw(RuntimeError('boom')))
    broken = SignatureExpiryHandler(data_source=ds).execute({}, {})
    assert broken.success is False
    assert 'boom' in broken.error


def test_status_poll_handler_no_longer_expires(ds, monkeypatch):
    monkeypatch.setattr(service, 'expire_due_requests',
                        lambda *a, **k: pytest.fail('轮询不应触发到期收敛'))
    monkeypatch.setattr(service, 'poll_pending',
                        lambda ds_, *, tenant_id, limit: {
                            'scanned': 0, 'applied': 0, 'failed': 0})

    result = SignatureStatusPollHandler(data_source=ds).execute(
        {'tenant_id': 1}, {})
    assert result.success is True
    assert result.data['tenant_id'] == 1


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
