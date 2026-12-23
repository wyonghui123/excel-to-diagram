# -*- coding: utf-8 -*-
"""message_occurrences：消息历史、去重、确认与收件箱投影（v287）。"""

import importlib.util
import os
import sys
import tempfile

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core.sql_adapters import SQLiteAdapter
from meta.services.change_event_dispatcher import ChangeEventDispatcher
from meta.services.message_recorder import MessageRecorder
from meta.services.notification_inbox_service import NotificationInboxService

pytestmark = pytest.mark.integration

_MIGRATION_SQL = os.path.join(
    _PROJECT_ROOT, 'meta', 'migrations', 'add_notification_inbox_tables.sql')
_MIGRATION_V287 = os.path.join(
    _PROJECT_ROOT, 'meta', 'migrations', 'v287__message_center_messages.py')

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


def _execute_sql_file(adapter, path):
    with open(path, encoding='utf-8') as f:
        content = f.read()
    for statement in content.split(';'):
        lines = [ln for ln in statement.splitlines() if not ln.strip().startswith('--')]
        sql = '\n'.join(lines).strip()
        if sql:
            adapter.execute(sql)


def _run_v287(db_path):
    spec = importlib.util.spec_from_file_location('v287_message_center', _MIGRATION_V287)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.migrate(db_path) is True
    assert module.verify(db_path) is True


def _make_ds():
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_file.close()
    adapter = SQLiteAdapter()
    adapter.connect(path=db_file.name)
    adapter.execute(_CHANGE_EVENTS_DDL)
    _execute_sql_file(adapter, _MIGRATION_SQL)
    adapter.commit()
    _run_v287(db_file.name)
    return adapter


def test_error_message_persisted_and_rendered():
    ds = _make_ds()
    recorder = MessageRecorder(ds)
    ids = recorder.record(
        [{'message_code': 'VAL-0001', 'params': {'field_name': '名称'}}],
        transaction_id='tx-e-1', source='validation',
        object_type='product', object_id=1, user_id=1,
    )
    assert len(ids) == 1
    row = ds.find_by_id('message_occurrences', ids[0])
    assert row['message_type'] == 'E'
    assert row['disposition'] == 'block'
    assert '名称' in row['text']
    assert row['transaction_id'] == 'tx-e-1'


def test_info_message_not_persisted_by_default():
    ds = _make_ds()
    recorder = MessageRecorder(ds)
    ids = recorder.record(
        [{'message_code': 'ACT-0001'}],
        transaction_id='tx-i-1', source='action',
    )
    assert ids == []


def test_batch_info_persisted_with_short_expiry():
    ds = _make_ds()
    recorder = MessageRecorder(ds)
    ids = recorder.record(
        [{'message_code': 'IMP-0201', 'params': {'count': 3}}],
        transaction_id='tx-i-2', source='import',
    )
    assert len(ids) == 1
    row = ds.find_by_id('message_occurrences', ids[0])
    assert row['message_type'] == 'I'
    assert row['expires_at'] is not None


def test_same_transaction_same_message_deduped():
    ds = _make_ds()
    recorder = MessageRecorder(ds)
    message = {'message_code': 'VAL-0001', 'params': {'field_name': '名称'}}
    first = recorder.record(
        [message], transaction_id='tx-d-1', source='validation',
        object_type='product', object_id=1, field_id='name')
    second = recorder.record(
        [message], transaction_id='tx-d-1', source='validation',
        object_type='product', object_id=1, field_id='name')
    assert first == second
    total = ds.execute(
        'SELECT COUNT(*) FROM message_occurrences WHERE transaction_id = ?',
        ('tx-d-1',),
    ).fetchone()[0]
    assert total == 1


def test_acknowledge_is_independent_from_read_at():
    ds = _make_ds()
    recorder = MessageRecorder(ds)
    occurrence_id = recorder.record(
        [{'message_code': 'RUL-0101',
          'params': {'object_name': '订单', 'rule_name': '毛利下限'}}],
        transaction_id='tx-w-1', source='rule', user_id=7,
        object_type='sales_order', object_id=9,
    )[0]

    inbox = NotificationInboxService(ds)
    inbox_id = inbox.create_for_message(
        7, 101, ds.find_by_id('message_occurrences', occurrence_id), body='售价低于成本价')
    assert inbox_id is not None

    assert inbox.acknowledge_message(7, inbox_id) is True
    row = ds.find_by_id('message_occurrences', occurrence_id)
    assert row['acknowledged_at']

    inbox_row = ds.find_by_id('notification_inbox', inbox_id)
    assert inbox_row['message_type'] == 'W'
    assert inbox_row['read_at'] is None
    assert inbox_row['body'] == '售价低于成本价'


def test_message_source_delivery_is_idempotent_and_lands_in_inbox():
    ds = _make_ds()
    recorder = MessageRecorder(ds)
    occurrence_id = recorder.record(
        [{'message_code': 'RUL-0101',
          'params': {'object_name': '订单', 'rule_name': '毛利下限'}}],
        transaction_id='tx-m-1', source='rule', user_id=5,
        object_type='sales_order', object_id=2,
    )[0]
    occurrence = ds.find_by_id('message_occurrences', occurrence_id)

    dispatcher = ChangeEventDispatcher(ds)
    first = dispatcher.dispatch_message(occurrence)
    second = dispatcher.dispatch_message(occurrence)

    assert first['status'] == 'delivered'
    assert first['delivery_id'] == second['delivery_id']
    total = ds.execute(
        "SELECT COUNT(*) FROM notification_deliveries "
        "WHERE source_type = 'message' AND source_id = ?",
        (occurrence_id,),
    ).fetchone()[0]
    assert total == 1

    inbox = ds.find('notification_inbox', filters={'delivery_id': first['delivery_id']})
    assert len(inbox) == 1
    assert inbox[0]['message_type'] == 'W'
    assert inbox[0]['message_occurrence_id'] == occurrence_id


def test_event_status_projection_uses_max_delivered_at():
    ds = _make_ds()
    event_id = ds.insert('change_events', {
        'object_type': 'product', 'object_id': 1, 'event_type': 'updated',
        'status': 'pending', 'retry_count': 0,
    })
    ds.insert('notification_deliveries', {
        'event_id': event_id, 'recipient_key': 'user:1', 'channel': 'in_app',
        'status': 'delivered', 'attempts': 1,
        'delivered_at': '2026-01-01T10:00:00', 'created_at': '2026-01-01T00:00:00',
    })
    ds.insert('notification_deliveries', {
        'event_id': event_id, 'recipient_key': 'user:2', 'channel': 'in_app',
        'status': 'delivered', 'attempts': 1,
        'delivered_at': '2026-01-01T11:00:00', 'created_at': '2026-01-01T00:00:00',
    })
    ds.commit()

    dispatcher = ChangeEventDispatcher(ds)
    dispatcher._mark(event_id, 'delivered')

    event = ds.find_by_id('change_events', event_id)
    assert event['status'] == 'delivered'
    assert event['delivered_at'] == '2026-01-01T11:00:00'
    assert int(event['retry_count'] or 0) == 0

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
