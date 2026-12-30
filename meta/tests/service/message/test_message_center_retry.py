# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具通过 new_compat_conn 翻译 SQLite DDL 到 PG，双后端已验证
"""消息中心 P1-c：投递状态语义 + 幂等重试

覆盖 spec §11 P1-c 验收：
- A8  手动 retry：仅重置 failed/skipped；delivered 不动；attempts 单调；重复点击只产生一次新尝试
- A9  投递状态可解释：status_reason = no_subscriber / partial / all_failed / all_skipped
- 自动重试退避：1m / 5m / 15m / 1h，5 次后终态
- 发布幂等：change_events.idempotency_key 唯一
"""

import os
import sys
from datetime import datetime, timedelta

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.tests.test_db_support import new_compat_conn
from meta.services.change_event_dispatcher import (
    ChangeEventDispatcher,
    MAX_DELIVERY_ATTEMPTS,
    STATUS_REASON_ALL_FAILED,
    STATUS_REASON_NO_SUBSCRIBER,
    STATUS_REASON_PARTIAL,
)
from meta.services.change_notification_service import (
    ChangeEventRequest,
    ChangeNotificationService,
)

pytestmark = pytest.mark.integration

NOTIF_URL = '/api/v1/notifications'

_MIGRATION_SQL = os.path.join(
    _PROJECT_ROOT, 'meta', 'migrations', 'add_notification_inbox_tables.sql'
)

_CHANGE_EVENTS_DDL = """
    CREATE TABLE IF NOT EXISTS change_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        object_type TEXT NOT NULL,
        object_id INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        changed_fields TEXT,
        old_values TEXT,
        new_values TEXT,
        payload TEXT,
        channels TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        status_reason TEXT,
        idempotency_key TEXT,
        retry_count INTEGER DEFAULT 0,
        created_at TEXT,
        delivered_at TEXT,
        audit_log_id INTEGER,
        retention_until TEXT
    )
"""

_CHANGE_SUBSCRIPTIONS_DDL = """
    CREATE TABLE IF NOT EXISTS change_subscriptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        object_type TEXT NOT NULL,
        event_types TEXT,
        channel TEXT DEFAULT 'in_app',
        filter_condition TEXT,
        webhook_url TEXT,
        webhook_secret TEXT,
        enabled INTEGER DEFAULT 1,
        created_at TEXT
    )
"""


def _execute_sql_file(adapter, path):
    with open(path, encoding='utf-8') as f:
        content = f.read()
    for statement in content.split(';'):
        lines = [ln for ln in statement.splitlines() if not ln.strip().startswith('--')]
        sql = '\n'.join(lines).strip()
        if sql:
            adapter.execute(sql)


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)


def _make_ds(subscriptions=None, include_dead=False):
    conn = new_compat_conn('message_center.db')
    conn.execute(_CHANGE_EVENTS_DDL)
    conn.execute(_CHANGE_SUBSCRIPTIONS_DDL)
    _execute_sql_file(conn, _MIGRATION_SQL)
    if include_dead:
        from meta.migrations import v291__notification_delivery_dead_status as v291
        conn.execute('DROP TABLE notification_deliveries')
        conn.execute(v291.DELIVERIES_DDL.replace(v291.STAGING, v291.TABLE))
        for _name, sql in v291.INDEXES:
            conn.execute(sql)
    for sub in subscriptions or []:
        conn.insert('change_subscriptions', sub)
    conn.commit()
    return conn, None


def _cleanup(ds, db_path):
    try:
        ds.close()
    except Exception:
        pass


def _sub(user_id=7, channel='in_app', webhook_url=None):
    return {
        'user_id': user_id,
        'object_type': 'work_order',
        'event_types': '["state_changed"]',
        'channel': channel,
        'webhook_url': webhook_url,
        'webhook_secret': None,
        'filter_condition': '{}',
        'enabled': 1,
        'created_at': '2026-11-14T10:00:00',
    }


def _seed_event(ds, event_id=101):
    ds.insert('change_events', {
        'id': event_id,
        'object_type': 'work_order',
        'object_id': 5,
        'event_type': 'state_changed',
        'changed_fields': '["status"]',
        'old_values': '{"status": "draft"}',
        'new_values': '{"status": "released"}',
        'payload': '{"status": "released"}',
        'channels': '["in_app"]',
        'status': 'pending',
        'retry_count': 0,
        'created_at': '2026-11-14T10:00:00',
        'retention_until': '2027-11-14T10:00:00',
    })


def _event(event_id=101):
    return {
        'id': event_id,
        'object_type': 'work_order',
        'object_id': 5,
        'event_type': 'state_changed',
        'changed_fields': ['status'],
        'old_values': {'status': 'draft'},
        'new_values': {'status': 'released'},
        'payload': {'status': 'released'},
        'channels': ['in_app'],
        'created_at': '2026-11-14T10:00:00',
        'retention_until': '2027-11-14T10:00:00',
    }


def _get_event(ds, event_id=101):
    return ds.find_by_id('change_events', event_id)


def _get_deliveries(ds, event_id=101):
    return ds.find('notification_deliveries', filters={'event_id': event_id}) or []


def _seed_failed_delivery(ds, event_id=101, user_id=7, attempts=1, next_retry_at=None):
    subscription = ds.find('change_subscriptions', filters={'user_id': user_id}, limit=1)
    subscription_id = subscription[0]['id'] if subscription else 1
    return ds.insert('notification_deliveries', {
        'event_id': event_id,
        'subscription_id': subscription_id,
        'user_id': user_id,
        'channel': 'webhook',
        'target': 'https://example.com/hook',
        'status': 'failed',
        'attempts': attempts,
        'last_error': 'boom',
        'next_retry_at': next_retry_at,
        'delivered_at': None,
        'created_at': datetime.now().isoformat(),
    })


# ---------------------------------------------------------------- 状态语义

@pytest.mark.parametrize('_', [0])
def test_no_subscriber_marks_delivered_with_reason(_):
    ds, db_path = _make_ds(subscriptions=[])
    try:
        _seed_event(ds)
        result = ChangeEventDispatcher(ds).dispatch(101, _event())
        assert result['matched'] == 0
        event = _get_event(ds)
        assert event['status'] == 'delivered'
        assert event['status_reason'] == STATUS_REASON_NO_SUBSCRIBER
    finally:
        _cleanup(ds, db_path)


@pytest.mark.parametrize('_', [0])
def test_partial_delivery_marks_delivered_partial(_, monkeypatch):
    ds, db_path = _make_ds(subscriptions=[
        _sub(user_id=7, channel='in_app'),
        _sub(user_id=8, channel='webhook', webhook_url='https://example.com/hook'),
    ])
    try:
        _seed_event(ds)
        monkeypatch.setattr(
            ChangeEventDispatcher, '_deliver_webhook',
            lambda self, sub, event: 'failed',
        )
        result = ChangeEventDispatcher(ds).dispatch(101, _event())
        assert result['delivered'] == 1
        assert result['failed'] == 1

        event = _get_event(ds)
        assert event['status'] == 'delivered'
        assert event['status_reason'] == STATUS_REASON_PARTIAL

        failed = [d for d in _get_deliveries(ds) if d['channel'] == 'webhook'][0]
        assert failed['status'] == 'failed'
        assert failed['attempts'] == 1
        assert failed['next_retry_at']
    finally:
        _cleanup(ds, db_path)


@pytest.mark.parametrize('_', [0])
def test_all_failed_marks_failed_and_schedules_backoff(_, monkeypatch):
    ds, db_path = _make_ds(subscriptions=[
        _sub(user_id=8, channel='webhook', webhook_url='https://example.com/hook'),
    ])
    try:
        _seed_event(ds)
        monkeypatch.setattr(
            ChangeEventDispatcher, '_deliver_webhook',
            lambda self, sub, event: 'failed',
        )
        before = datetime.now()
        ChangeEventDispatcher(ds).dispatch(101, _event())

        event = _get_event(ds)
        assert event['status'] == 'failed'
        assert event['status_reason'] == STATUS_REASON_ALL_FAILED
        # v2.2（FR-15）：retry_count 为废弃投影，不再随失败递增；
        # 尝试次数的唯一真源是 delivery.attempts
        assert event['retry_count'] == 0

        delivery = _get_deliveries(ds)[0]
        assert delivery['status'] == 'failed'
        assert delivery['attempts'] == 1
        assert delivery['last_error']
        next_retry = delivery['next_retry_at']
        if not isinstance(next_retry, str):
            next_retry = next_retry.isoformat(sep=' ')
        scheduled = datetime.fromisoformat(next_retry)
        delta = (scheduled - before).total_seconds()
        assert 50 <= delta <= 70, f'首次重试应约 60 秒后，实际 {delta}'
    finally:
        _cleanup(ds, db_path)


def test_retry_backoff_schedule():
    assert ChangeEventDispatcher.retry_delay_seconds(1) == 60
    assert ChangeEventDispatcher.retry_delay_seconds(2) == 300
    assert ChangeEventDispatcher.retry_delay_seconds(3) == 900
    assert ChangeEventDispatcher.retry_delay_seconds(4) == 3600
    assert ChangeEventDispatcher.retry_delay_seconds(MAX_DELIVERY_ATTEMPTS) is None
    assert ChangeEventDispatcher.retry_delay_seconds(0) is None


# ---------------------------------------------------------------- 手动重试

@pytest.mark.parametrize('_', [0])
def test_manual_retry_only_resets_failed_part(_, monkeypatch):
    ds, db_path = _make_ds(subscriptions=[
        _sub(user_id=7, channel='in_app'),
        _sub(user_id=8, channel='webhook', webhook_url='https://example.com/hook'),
    ])
    try:
        _seed_event(ds)
        monkeypatch.setattr(
            ChangeEventDispatcher, '_deliver_webhook',
            lambda self, sub, event: 'failed',
        )
        dispatcher = ChangeEventDispatcher(ds)
        dispatcher.dispatch(101, _event())

        monkeypatch.setattr(
            ChangeEventDispatcher, '_deliver_webhook',
            lambda self, sub, event: 'delivered',
        )
        assert dispatcher.prepare_retry(101) == 1

        inbox_delivery = [d for d in _get_deliveries(ds) if d['channel'] == 'in_app'][0]
        webhook_delivery = [d for d in _get_deliveries(ds) if d['channel'] == 'webhook'][0]
        assert inbox_delivery['status'] == 'delivered'
        assert webhook_delivery['status'] == 'pending'

        stats = dispatcher.redeliver_pending(101, _get_event(ds), force=True)
        assert stats['attempted'] == 1
        assert stats['delivered'] == 1

        webhook_delivery = [d for d in _get_deliveries(ds) if d['channel'] == 'webhook'][0]
        assert webhook_delivery['status'] == 'delivered'
        assert webhook_delivery['attempts'] == 2
        event = _get_event(ds)
        assert event['status'] == 'delivered'
        assert event['status_reason'] is None
    finally:
        _cleanup(ds, db_path)


@pytest.mark.parametrize('_', [0])
def test_manual_retry_attempts_monotonic(_, monkeypatch):
    ds, db_path = _make_ds(subscriptions=[
        _sub(user_id=8, channel='webhook', webhook_url='https://example.com/hook'),
    ])
    try:
        _seed_event(ds)
        monkeypatch.setattr(
            ChangeEventDispatcher, '_deliver_webhook',
            lambda self, sub, event: 'failed',
        )
        dispatcher = ChangeEventDispatcher(ds)
        dispatcher.dispatch(101, _event())
        assert _get_deliveries(ds)[0]['attempts'] == 1

        for expected in (2, 3):
            dispatcher.prepare_retry(101)
            dispatcher.redeliver_pending(101, _get_event(ds), force=True)
            assert _get_deliveries(ds)[0]['attempts'] == expected
    finally:
        _cleanup(ds, db_path)


@pytest.mark.parametrize('_', [0])
def test_auto_retry_due_deliveries(_, monkeypatch):
    ds, db_path = _make_ds(subscriptions=[
        _sub(user_id=8, channel='webhook', webhook_url='https://example.com/hook'),
    ])
    try:
        _seed_event(ds)
        past = (datetime.now() - timedelta(minutes=1)).isoformat()
        delivery_id = _seed_failed_delivery(ds, attempts=1, next_retry_at=past)

        monkeypatch.setattr(
            ChangeEventDispatcher, '_deliver_webhook',
            lambda self, sub, event: 'delivered',
        )
        stats = ChangeEventDispatcher(ds).retry_due_deliveries()
        assert stats['events'] == 1
        assert stats['attempted'] == 1
        assert stats['delivered'] == 1

        delivery = ds.find_by_id('notification_deliveries', delivery_id)
        assert delivery['status'] == 'delivered'
        assert delivery['attempts'] == 2
    finally:
        _cleanup(ds, db_path)


# ---------------------------------------------------------------- HTTP 端点

def _headers_for(user_id, permissions=()):
    from meta.services.auth_provider import UserInfo
    from meta.services.token_service import TokenService

    user = UserInfo(
        user_id=str(user_id),
        username=f'user{user_id}',
        display_name=f'User {user_id}',
        email=f'user{user_id}@test.com',
        roles=[],
        permissions=list(permissions),
    )
    token, _ = TokenService.create_token(user)
    return {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {token}',
        'X-User-Id': str(user_id),
        'X-User-Name': f'user{user_id}',
    }


@pytest.fixture
def retry_api(monkeypatch):
    from meta.api import notification_api

    ds, db_path = _make_ds(subscriptions=[
        _sub(user_id=7, channel='webhook', webhook_url='https://example.com/hook'),
    ])
    _seed_event(ds)
    _seed_failed_delivery(ds, user_id=7, attempts=1, next_retry_at=None)
    monkeypatch.setattr(notification_api, 'ds', ds)
    monkeypatch.setattr(notification_api, '_retry_debounce', {})
    yield ds
    _cleanup(ds, db_path)


class TestRetryAPI:
    """POST /events/<id>/retry：归属校验 + 幂等 + 状态重置。"""

    def test_admin_retry_then_debounced(self, api_client, admin_headers, retry_api, monkeypatch):
        monkeypatch.setattr(
            ChangeEventDispatcher, '_deliver_webhook',
            lambda self, sub, event: 'delivered',
        )
        resp = api_client.post(f'{NOTIF_URL}/events/101/retry', json={}, headers=admin_headers)
        assert resp.status_code == 200
        data = resp.get_json()['data']
        assert data['reset'] == 1
        assert data['attempted'] == 1
        assert data['delivered'] == 1
        assert data['debounced'] is False

        delivery = _get_deliveries(retry_api)[0]
        assert delivery['status'] == 'delivered'
        assert delivery['attempts'] == 2

        again = api_client.post(f'{NOTIF_URL}/events/101/retry', json={}, headers=admin_headers)
        assert again.status_code == 200
        second = again.get_json()['data']
        assert second['debounced'] is True
        assert second['attempted'] == 0
        assert _get_deliveries(retry_api)[0]['attempts'] == 2

    def test_non_owner_forbidden(self, api_client, retry_api):
        resp = api_client.post(
            f'{NOTIF_URL}/events/101/retry', json={}, headers=_headers_for(8)
        )
        assert resp.status_code == 403

    def test_retry_all_permission_allowed(self, api_client, retry_api, monkeypatch):
        monkeypatch.setattr(
            ChangeEventDispatcher, '_deliver_webhook',
            lambda self, sub, event: 'delivered',
        )
        resp = api_client.post(
            f'{NOTIF_URL}/events/101/retry', json={},
            headers=_headers_for(9, permissions=['notification:retry:all']),
        )
        assert resp.status_code == 200
        assert resp.get_json()['data']['attempted'] == 1

    def test_missing_event_404(self, api_client, admin_headers, retry_api):
        resp = api_client.post(f'{NOTIF_URL}/events/999999/retry', json={}, headers=admin_headers)
        assert resp.status_code == 404


# ---------------------------------------------------------------- 发布幂等

@pytest.mark.parametrize('_', [0])
def test_publish_idempotency_key_dedupes_events(_):
    ds, db_path = _make_ds(subscriptions=[])
    try:
        service = ChangeNotificationService(ds)
        request = ChangeEventRequest(
            object_type='work_order',
            object_id=5,
            event_type='state_changed',
            force=True,
            new_data={'status': 'released'},
            idempotency_key='evt-unique-1',
        )
        first = service.publish_event(request)
        second = service.publish_event(request)

        assert first.success is True
        assert second.success is True
        assert first.event_id == second.event_id == 1
        assert len(ds.find('change_events')) == 1
    finally:
        _cleanup(ds, db_path)


# ---------------------------------------------------------------- 失败策略（P1-7）

def _make_dead_ds(subscriptions=None):
    """建库时直接使用含终态 dead 的投递表结构。"""
    return _make_ds(subscriptions=subscriptions, include_dead=True)


def _seed_webhook_delivery(ds, *, attempts=1, created_at=None, status='sending'):
    return ds.insert('notification_deliveries', {
        'event_id': 101,
        'subscription_id': 1,
        'recipient_key': 'sub:1',
        'channel': 'webhook',
        'target': 'https://example.com/hook',
        'status': status,
        'attempts': attempts,
        'last_error': 'boom',
        'next_retry_at': None,
        'delivered_at': None,
        'created_at': created_at or datetime.now().isoformat(),
    })


def test_http_status_classification():
    """4xx（408/429 除外）为永久错误；5xx / 408 / 429 可重试。"""
    retryable = ChangeEventDispatcher.is_retryable_status
    assert retryable(400) is False
    assert retryable(404) is False
    assert retryable(422) is False
    assert retryable(408) is True
    assert retryable(429) is True
    assert retryable(500) is True
    assert retryable(503) is True
    assert retryable(None) is True


@pytest.mark.parametrize('_', [0])
def test_permanent_error_marks_dead(_):
    ds, db_path = _make_dead_ds(subscriptions=[
        _sub(user_id=8, channel='webhook', webhook_url='https://example.com/hook'),
    ])
    try:
        _seed_event(ds)
        delivery_id = _seed_webhook_delivery(ds)
        dispatcher = ChangeEventDispatcher(ds)
        dispatcher._permanent = True
        dispatcher._last_error = 'HTTP 400'
        dispatcher._close_delivery(delivery_id, 'failed', 1)

        delivery = ds.find_by_id('notification_deliveries', delivery_id)
        assert delivery['status'] == 'dead'
        assert delivery['next_retry_at'] is None
        assert 'HTTP 400' in delivery['last_error']
    finally:
        _cleanup(ds, db_path)


@pytest.mark.parametrize('_', [0])
def test_exhausted_attempts_marks_dead(_):
    ds, db_path = _make_dead_ds(subscriptions=[
        _sub(user_id=8, channel='webhook', webhook_url='https://example.com/hook'),
    ])
    try:
        _seed_event(ds)
        delivery_id = _seed_webhook_delivery(ds, attempts=MAX_DELIVERY_ATTEMPTS)
        dispatcher = ChangeEventDispatcher(ds)
        dispatcher._close_delivery(
            delivery_id, 'failed', MAX_DELIVERY_ATTEMPTS)
        delivery = ds.find_by_id('notification_deliveries', delivery_id)
        assert delivery['status'] == 'dead'
        assert delivery['next_retry_at'] is None
    finally:
        _cleanup(ds, db_path)


@pytest.mark.parametrize('_', [0])
def test_aged_delivery_is_expired_by_retry_due(_):
    ds, db_path = _make_dead_ds(subscriptions=[
        _sub(user_id=8, channel='webhook', webhook_url='https://example.com/hook'),
    ])
    try:
        _seed_event(ds)
        old = (datetime.now() - timedelta(hours=25)).isoformat()
        delivery_id = _seed_webhook_delivery(
            ds, attempts=1, created_at=old, status='failed')
        stats = ChangeEventDispatcher(ds).retry_due_deliveries()

        assert stats['attempted'] == 0
        delivery = ds.find_by_id('notification_deliveries', delivery_id)
        assert delivery['status'] == 'dead'
        assert delivery['next_retry_at'] is None
    finally:
        _cleanup(ds, db_path)


@pytest.mark.parametrize('_', [0])
def test_manual_retry_accepts_dead(_):
    ds, db_path = _make_dead_ds(subscriptions=[
        _sub(user_id=8, channel='webhook', webhook_url='https://example.com/hook'),
    ])
    try:
        _seed_event(ds)
        delivery_id = _seed_webhook_delivery(ds, attempts=5, status='dead')
        assert ChangeEventDispatcher(ds).prepare_retry(101) == 1
        delivery = ds.find_by_id('notification_deliveries', delivery_id)
        assert delivery['status'] == 'pending'
    finally:
        _cleanup(ds, db_path)


def test_v291_migration_is_idempotent_and_verified():
    """v291 重建投递表：结构幂等、索引齐全，且 dead 可写入。"""
    from meta.migrations import v291__notification_delivery_dead_status as v291

    ds, db_path = _make_dead_ds(subscriptions=[])
    try:
        _execute_sql_file(ds, _MIGRATION_SQL)
        indexes = {row[1] for row in ds.execute(
            "PRAGMA index_list('notification_deliveries')")}
        for name, _sql in v291.INDEXES:
            assert name in indexes
        delivery_id = ds.insert('notification_deliveries', {
            'event_id': 101,
            'recipient_key': 'sub:1',
            'channel': 'webhook',
            'status': 'dead',
            'attempts': 5,
            'created_at': datetime.now().isoformat(),
        })
        assert ds.find_by_id(
            'notification_deliveries', delivery_id)['status'] == 'dead'
    finally:
        _cleanup(ds, db_path)

# --- P2 PG 兼容（批 70）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
