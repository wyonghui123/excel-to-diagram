# -*- coding: utf-8 -*-
"""integration_route 命中 → 投递记录（spec-rule-model-platform-expansion §6.5 #6 / P1-5）。

用真实 SQLite 建 change_events / change_subscriptions / notification_deliveries /
integration_connection，验证：

    · 规则命中 → 系统级投递行（recipient_key='rule:<key>'，channel=webhook）；
    · 连接基址 + 规则端点拼接为投递 URL；
    · §6.8：同一连接同时被订阅命中 ⇒ 以规则为准，订阅记 duplicate_suppressed。
"""
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema（DDL 由 compat 翻译），SQLite 走临时库
import importlib.util
import os
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, PROJECT_ROOT)

from meta.services.change_event_dispatcher import ChangeEventDispatcher  # noqa: E402
from meta.tests import test_db_support as _tds  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

_OBJECT_TYPE = 'sales_order'
_MIGRATION_SQL = os.path.join(
    PROJECT_ROOT, 'meta', 'migrations', 'add_notification_inbox_tables.sql')
_MIGRATION_V283 = os.path.join(
    PROJECT_ROOT, 'meta', 'migrations', 'v283__notification_rule_delivery.py')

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
        connection_id INTEGER,
        enabled INTEGER DEFAULT 1,
        created_at TEXT
    )
"""

_CONNECTION_DDL = """
    CREATE TABLE IF NOT EXISTS integration_connection (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(200) NOT NULL,
        name VARCHAR(200) NOT NULL,
        channel_type VARCHAR(200) NOT NULL,
        direction VARCHAR(200) NOT NULL DEFAULT 'outbound',
        endpoint VARCHAR(500) NOT NULL,
        auth_type VARCHAR(200) NOT NULL DEFAULT 'none',
        secret_ref VARCHAR(500),
        header_template TEXT,
        timeout_ms INTEGER NOT NULL DEFAULT 15000,
        retry_max INTEGER NOT NULL DEFAULT 5,
        enabled INTEGER NOT NULL DEFAULT 1,
        owner_user_id INTEGER,
        created_at DATETIME NOT NULL,
        updated_at DATETIME NOT NULL
    )
"""

_ROUTE_RULE = {
    'rule_key': 'INT-T-001',
    'type': 'trigger',
    'object_type': _OBJECT_TYPE,
    'priority': 100,
    'trigger': {
        'event_name': 'bo.status_changed',
        'condition': "new.status = 'confirmed'",
    },
    'target': {'connection': 'erp_prod', 'endpoint': '/api/sales-orders',
               'method': 'POST'},
    'payload': {'map': {'sales_order_id': 'new.id',
                        'amount': 'new.gross_amount'}},
    'failure_policy': {'then': 'route'},
}


def _execute_sql_file(adapter, path):
    with open(path, encoding='utf-8') as handle:
        content = handle.read()
    for statement in content.split(';'):
        lines = [ln for ln in statement.splitlines()
                 if not ln.strip().startswith('--')]
        sql = '\n'.join(lines).strip()
        if sql:
            adapter.execute(sql)


def _run_v283(conn):
    spec = importlib.util.spec_from_file_location(
        'v283__notification_rule_delivery', _MIGRATION_V283)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.migrate_conn(conn) is True
    conn.commit()


def _make_ds():
    conn = _tds.new_compat_conn('integration_route.db')
    conn.execute(_CHANGE_EVENTS_DDL)
    conn.execute(_CHANGE_SUBSCRIPTIONS_DDL)
    conn.execute(_CONNECTION_DDL)
    _execute_sql_file(conn, _MIGRATION_SQL)
    conn.commit()
    _run_v283(conn)
    ds = MemDataSource(conn)
    ds.insert('integration_connection', {
        'code': 'erp_prod',
        'name': 'ERP',
        'channel_type': 'webhook',
        'direction': 'outbound',
        'endpoint': 'https://erp.example.com',
        'auth_type': 'none',
        'timeout_ms': 15000,
        'retry_max': 5,
        'enabled': 1,
        'created_at': '2026-11-18T00:00:00',
        'updated_at': '2026-11-18T00:00:00',
    })
    return ds, conn


def _cleanup(ds, conn):
    try:
        conn.close()
    except Exception:
        pass


def _event(event_id=801):
    return {
        'id': event_id,
        'object_type': _OBJECT_TYPE,
        'object_id': 5,
        'event_type': 'state_changed',
        'changed_fields': ['status'],
        'old_values': {'status': 'draft'},
        'new_values': {'id': 5, 'status': 'confirmed', 'gross_amount': 120000},
        'payload': {'status': 'confirmed'},
        'created_at': '2026-11-18T10:00:00',
    }


@pytest.fixture
def route_rule(monkeypatch):
    """载体规则替身 + 不真正发 HTTP（通知规则无声明即不命中）。"""
    monkeypatch.setattr(
        'meta.core.integration_route_evaluator._load_rules',
        lambda: [dict(_ROUTE_RULE)],
    )
    monkeypatch.setattr(
        ChangeEventDispatcher, '_deliver',
        lambda self, sub, event, delivery_id=None: 'delivered',
    )
    yield


def _connection_id(ds):
    rows = ds.find('integration_connection', filters={'code': 'erp_prod'})
    return rows[0]['id']


def test_rule_hit_creates_system_delivery(route_rule):
    ds, conn = _make_ds()
    try:
        connection_id = _connection_id(ds)
        stats = ChangeEventDispatcher(ds).dispatch(801, _event())

        assert stats['matched'] == 1
        assert stats['delivered'] == 1
        rows = ds.find('notification_deliveries', filters={'event_id': 801})
        assert len(rows) == 1
        row = rows[0]
        assert row['recipient_key'] == 'rule:INT-T-001'
        assert row['rule_id'] == 'INT-T-001'
        assert row['subscription_id'] is None
        assert row['channel'] == 'webhook'
        assert row['connection_id'] == connection_id
        assert row['target_type'] == 'system'
        assert row['direction'] == 'outbound'
        assert row['target'] == 'https://erp.example.com/api/sales-orders'
        assert row['status'] == 'delivered'
    finally:
        _cleanup(ds, conn)


def test_subscription_on_rule_connection_is_duplicate_suppressed(route_rule):
    ds, conn = _make_ds()
    try:
        connection_id = _connection_id(ds)
        ds.insert('change_subscriptions', {
            'user_id': 7,
            'object_type': _OBJECT_TYPE,
            'event_types': '["state_changed"]',
            'channel': 'webhook',
            'webhook_url': 'https://legacy.example.com/hook',
            'connection_id': connection_id,
            'enabled': 1,
            'created_at': '2026-11-18T00:00:00',
        })

        stats = ChangeEventDispatcher(ds).dispatch(802, _event(802))

        assert stats['matched'] == 1
        rows = ds.find('notification_deliveries', filters={'event_id': 802})
        assert [row['recipient_key'] for row in rows] == ['rule:INT-T-001']
    finally:
        _cleanup(ds, conn)


def test_join_target_url():
    join = ChangeEventDispatcher._join_target_url
    assert join('https://erp.example.com/', '/api/x') == \
        'https://erp.example.com/api/x'
    assert join('https://erp.example.com', 'https://other.example.com/y') == \
        'https://other.example.com/y'
    assert join('https://erp.example.com', '') == 'https://erp.example.com'
    assert join('', '/api/x') == '/api/x'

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
