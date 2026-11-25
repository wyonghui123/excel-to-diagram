# -*- coding: utf-8 -*-
"""notification 规则收件人投递闭环（v283 + dispatcher）。

规则命中后收件人没有 change_subscriptions 行，dispatcher 以
``recipient_key='user:<id>'`` 落 notification_deliveries 并走同一条投递链。
"""
import importlib.util
import os
import sys
import tempfile

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core import actor_directory
from meta.core.event_names import BO_STATUS_CHANGED
from meta.core.models import registry
from meta.core.sql_adapters import SQLiteAdapter
from meta.core.yaml_loader import parse_rule
from meta.services.change_event_dispatcher import ChangeEventDispatcher
from meta.services.notification_inbox_service import NotificationInboxService

pytestmark = pytest.mark.integration

OBJECT_TYPE = 'demo_notify_dispatch'
_MIGRATION_SQL = os.path.join(
    _PROJECT_ROOT, 'meta', 'migrations', 'add_notification_inbox_tables.sql'
)
_MIGRATION_V283 = os.path.join(
    _PROJECT_ROOT, 'meta', 'migrations', 'v283__notification_rule_delivery.py'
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


def _run_v283(db_path):
    spec = importlib.util.spec_from_file_location(
        'v283__notification_rule_delivery', _MIGRATION_V283)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.migrate(db_path) is True


def _make_ds():
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_file.close()
    adapter = SQLiteAdapter()
    adapter.connect(path=db_file.name)
    adapter.execute(_CHANGE_EVENTS_DDL)
    adapter.execute(_CHANGE_SUBSCRIPTIONS_DDL)
    _execute_sql_file(adapter, _MIGRATION_SQL)
    adapter.commit()
    _run_v283(db_file.name)
    return adapter, db_file.name


def _cleanup(ds, db_path):
    try:
        ds.disconnect()
    except Exception:
        pass
    try:
        os.unlink(db_path)
    except OSError:
        pass


def _rule():
    return parse_rule({
        'id': 'R-D1',
        'name': '大额确认通知',
        'type': 'trigger',
        'source_tags': ['notification'],
        'event_name': BO_STATUS_CHANGED,
        'condition': 'amount >= 1000',
        'channels': ['in_app'],
        'recipients': [{'kind': 'record_owner'}],
        'template': 'bo.status_changed',
        'dedupe': 'per_recipient',
        'priority': 10,
    })


def _event(event_id=301):
    return {
        'id': event_id,
        'object_type': OBJECT_TYPE,
        'object_id': 9,
        'event_type': 'state_changed',
        'changed_fields': ['status'],
        'old_values': {'status': 'draft'},
        'new_values': {'status': 'released', 'amount': 5000, 'created_by': 7},
        'payload': {'status': 'released'},
        'created_at': '2026-11-17T10:00:00',
        'retention_until': '2027-11-17T10:00:00',
    }


@pytest.fixture
def notify_rule(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(
        actor_directory, 'resolve_actor_optional',
        lambda user_id, data_source=None: {'id': int(user_id)},
    )
    registry.register(SimpleNamespace(id=OBJECT_TYPE, rules=[_rule()]))
    yield
    registry.unregister(OBJECT_TYPE)


def test_v283_is_idempotent():
    import sqlite3

    ds, db_path = _make_ds()
    try:
        _run_v283(db_path)  # 重复执行不报错、不丢列
        conn = sqlite3.connect(db_path)
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(notification_deliveries)')}
        indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        conn.close()
        assert 'recipient_key' in columns
        assert 'rule_id' in columns
        assert 'uq_delivery_event_recipient_channel' in indexes
    finally:
        _cleanup(ds, db_path)


def test_rule_recipient_gets_delivery_and_inbox(notify_rule):
    ds, db_path = _make_ds()
    try:
        result = ChangeEventDispatcher(ds).dispatch(301, _event())
        assert result['matched'] == 1
        assert result['delivered'] == 1

        rows = ds.find('notification_deliveries', filters={'event_id': 301})
        assert len(rows) == 1
        delivery = rows[0]
        assert delivery['recipient_key'] == 'user:7'
        assert delivery['rule_id'] == 'R-D1'
        assert delivery['subscription_id'] is None
        assert delivery['channel'] == 'in_app'
        assert delivery['user_id'] == 7
        assert delivery['status'] == 'delivered'

        inbox, total = NotificationInboxService(ds).list(7)
        assert total == 1
        assert inbox[0]['delivery_id'] == delivery['id']
        assert inbox[0]['event_id'] == 301
    finally:
        _cleanup(ds, db_path)


def test_rule_recipient_delivery_is_idempotent(notify_rule):
    ds, db_path = _make_ds()
    try:
        dispatcher = ChangeEventDispatcher(ds)
        assert dispatcher.dispatch(301, _event())['delivered'] == 1
        again = dispatcher.dispatch(301, _event())
        assert again['delivered'] == 1

        rows = ds.find('notification_deliveries', filters={'event_id': 301})
        assert len(rows) == 1
        assert rows[0]['attempts'] == 1
        assert NotificationInboxService(ds).list(7)[1] == 1
    finally:
        _cleanup(ds, db_path)


def test_rule_recipient_redelivers_without_subscription(notify_rule):
    ds, db_path = _make_ds()
    try:
        dispatcher = ChangeEventDispatcher(ds)
        dispatcher.dispatch(301, _event())
        rows = ds.find('notification_deliveries', filters={'event_id': 301})
        # 未执行 v283 前失败的规则投递（failed）可凭 recipient_key 重投
        dispatcher._update_delivery(rows[0]['id'], {
            'status': 'failed', 'attempts': 1, 'next_retry_at': None,
        })
        assert dispatcher.prepare_retry(301) == 1
        stats = dispatcher.redeliver_pending(301, _event(), force=True)
        assert stats['attempted'] == 1
        assert stats['delivered'] == 1
    finally:
        _cleanup(ds, db_path)
