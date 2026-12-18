# -*- coding: utf-8 -*-
"""P1-g：Task 桥接（FR-13 / A15 / A16）

覆盖:
- 正向：action_required 订阅的站内消息落库后派生待办任务，inbox.task_id ↔ task.meta.inbox_id 互指
- 幂等：同一 inbox 重复触发只产生一条任务
- 降级：任务写入失败不影响消息（收件箱行保留）
- 反向：任务事件（SLA 越线 / 完成）发布 change_events(object_type='task')，payload 带 task_id/link
"""

import json
import os
import sys
import tempfile

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core.sql_adapters import SQLiteAdapter
from meta.core.task_tick import _publish_task_events
from meta.services.change_event_dispatcher import (
    ChangeEventDispatcher,
    _message_action_required,
)
from meta.services.notification_task_bridge import (
    NotificationTaskBridge,
    inbox_task_id,
)
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.integration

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

_SUBSCRIPTIONS_DDL = """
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
        action_required INTEGER DEFAULT 0,
        created_at TEXT
    )
"""

_TASKS_DDL = """
    CREATE TABLE IF NOT EXISTS tasks (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        description TEXT,
        type TEXT NOT NULL DEFAULT 'story',
        status TEXT NOT NULL DEFAULT 'pending',
        priority TEXT DEFAULT 'P2',
        app_id TEXT,
        executor_type TEXT NOT NULL,
        executor_assignee TEXT,
        assign_policy TEXT,
        inputs TEXT,
        doc_ref TEXT,
        doc_ref_type TEXT,
        doc_ref_id TEXT,
        meta TEXT,
        created_by TEXT,
        created_at TEXT,
        attempt INTEGER DEFAULT 0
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


def _make_ds():
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_file.close()
    adapter = _tds.new_compat_conn()
    adapter.connect(path=db_file.name)
    adapter.execute(_CHANGE_EVENTS_DDL)
    adapter.execute(_SUBSCRIPTIONS_DDL)
    adapter.execute(_TASKS_DDL)
    _execute_sql_file(adapter, _MIGRATION_SQL)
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


def _seed_inbox(ds, user_id=7, object_type='work_order', object_id=5):
    return ds.insert('notification_inbox', {
        'user_id': user_id,
        'delivery_id': 0,
        'event_id': 0,
        'object_type': object_type,
        'object_id': object_id,
        'event_type': 'state_changed',
        'title': '工单状态变更',
        'body': '工单 WO-1 已发布',
        'link': '/objects/work_order/5',
        'task_id': None,
        'read_at': None,
        'dismissed_at': None,
        'created_at': '2026-11-16T10:00:00',
        'retention_until': '2027-11-16T10:00:00',
    })


def _task_rows(ds):
    return ds.execute('SELECT * FROM tasks').fetchall()


class TestCreateTaskForInbox:
    def test_creates_task_and_links_both_sides(self):
        ds, path = _make_ds()
        try:
            inbox_id = _seed_inbox(ds)
            task_id = NotificationTaskBridge(ds).create_task_for_inbox(inbox_id)

            assert task_id == inbox_task_id(inbox_id)
            rows = _task_rows(ds)
            assert len(rows) == 1
            row = ds.find_by_id('tasks', task_id)
            assert row['status'] == 'ready'
            assert row['type'] == 'approval'
            assert row['executor_type'] == 'human'
            assert row['executor_assignee'] == '7'
            assert row['doc_ref'] == 'work_order:5'
            meta = json.loads(row['meta'])
            assert meta['inbox_id'] == inbox_id
            # 收件箱回指任务
            inbox = ds.find_by_id('notification_inbox', inbox_id)
            assert inbox['task_id'] == task_id
        finally:
            _cleanup(ds, path)

    def test_idempotent_repeat(self):
        ds, path = _make_ds()
        try:
            inbox_id = _seed_inbox(ds)
            bridge = NotificationTaskBridge(ds)
            first = bridge.create_task_for_inbox(inbox_id)
            second = bridge.create_task_for_inbox(inbox_id)
            assert first == second
            assert len(_task_rows(ds)) == 1
        finally:
            _cleanup(ds, path)

    def test_degradation_when_task_insert_fails(self):
        ds, path = _make_ds()
        try:
            inbox_id = _seed_inbox(ds)
            ds.execute('DROP TABLE tasks')

            task_id = NotificationTaskBridge(ds).create_task_for_inbox(inbox_id)

            assert task_id is None
            # 消息本身不受影响
            assert ds.find_by_id('notification_inbox', inbox_id) is not None
        finally:
            _cleanup(ds, path)

    def test_missing_inbox_returns_none(self):
        ds, path = _make_ds()
        try:
            assert NotificationTaskBridge(ds).create_task_for_inbox(99999) is None
        finally:
            _cleanup(ds, path)


class TestDispatcherHook:
    def _sub(self, action_required):
        return {
            'id': 1,
            'user_id': 7,
            'object_type': 'work_order',
            'channel': 'in_app',
            'action_required': action_required,
        }

    def _event(self):
        return {
            'id': 101,
            'object_type': 'work_order',
            'object_id': 5,
            'event_type': 'state_changed',
            'payload': {'status': 'released'},
            'created_at': '2026-11-16T10:00:00',
        }

    def test_action_required_creates_task(self):
        ds, path = _make_ds()
        try:
            dispatcher = ChangeEventDispatcher(ds)
            status = dispatcher._deliver_in_app(self._sub(1), self._event(), 55)

            assert status == 'delivered'
            rows = _task_rows(ds)
            assert len(rows) == 1
            inbox = ds.execute(
                'SELECT task_id FROM notification_inbox WHERE delivery_id = 55'
            ).fetchone()
            assert inbox[0] == rows[0][0]
        finally:
            _cleanup(ds, path)

    def test_without_action_required_no_task(self):
        ds, path = _make_ds()
        try:
            dispatcher = ChangeEventDispatcher(ds)
            status = dispatcher._deliver_in_app(self._sub(0), self._event(), 56)

            assert status == 'delivered'
            assert _task_rows(ds) == []
        finally:
            _cleanup(ds, path)


class TestMessageActionRequired:
    """消息来源：occurrence 显式标记优先，其次读消息目录 action_required。"""

    def test_occurrence_flag(self):
        assert _message_action_required({'action_required': 1}) is True
        assert _message_action_required({'action_required': 'true'}) is True
        assert _message_action_required({}) is False

    def test_catalog_flag(self, tmp_path, monkeypatch):
        catalog_file = tmp_path / 'message_catalog.yaml'
        catalog_file.write_text(
            'messages:\n'
            '  - code: RUL-0101\n'
            '    type: W\n'
            '    kind: feedback\n'
            '    disposition: warn_ack\n'
            '    source: rule\n'
            '    persist: always\n'
            '    action_required: true\n'
            '    text:\n'
            '      zh-CN: "风险：{rule_name}"\n'
            '    tokens: [rule_name]\n'
            '  - code: VAL-0001\n'
            '    type: E\n'
            '    kind: feedback\n'
            '    disposition: block\n'
            '    source: validation\n'
            '    persist: always\n'
            '    text:\n'
            '      zh-CN: "{field_name} 为必填项"\n'
            '    tokens: [field_name]\n',
            encoding='utf-8',
        )
        from meta.core import message_catalog as catalog_module
        catalog = catalog_module.load_catalog(catalog_file)
        monkeypatch.setattr(catalog_module, 'get_catalog', lambda: catalog)

        assert _message_action_required({'message_code': 'RUL-0101'}) is True
        assert _message_action_required({'message_code': 'VAL-0001'}) is False


class TestTaskEventFlow:
    def test_publish_task_event_writes_task_event(self):
        ds, path = _make_ds()
        try:
            event_id = NotificationTaskBridge(ds).publish_task_event(
                'abc123', 'state_changed',
                payload={'title': '任务 SLA 越线', 'rung': 2},
            )

            assert event_id
            row = ds.find_by_id('change_events', event_id)
            assert row['object_type'] == 'task'
            assert row['event_type'] == 'state_changed'
            payload = json.loads(row['payload'])
            assert payload['task_id'] == 'abc123'
            assert payload['link'] == '/system/task-management?task_id=abc123'
        finally:
            _cleanup(ds, path)

    def test_publish_is_idempotent(self):
        ds, path = _make_ds()
        try:
            bridge = NotificationTaskBridge(ds)
            first = bridge.publish_task_event('abc123', 'state_changed')
            second = bridge.publish_task_event('abc123', 'state_changed')

            assert first == second
            count = ds.execute(
                "SELECT COUNT(*) FROM change_events WHERE object_type = 'task'"
            ).fetchone()[0]
            assert count == 1
        finally:
            _cleanup(ds, path)

    def test_sla_escalation_publishes_task_event(self):
        """A16：SLA 越线回流 change_events(object_type='task')。"""
        ds, path = _make_ds()
        try:
            _publish_task_events(ds, [{
                'task_id': 'task-1',
                'sla_id': 9,
                'rung': 2,
                'rung_name': '越线',
                'action': 'notify',
                'detail': 'SLA 到达越线梯级',
                'due_at': '2026-11-16T12:00:00',
            }], [])

            rows = ds.execute(
                "SELECT payload FROM change_events WHERE object_type = 'task'"
            ).fetchall()
            assert len(rows) == 1
            payload = json.loads(rows[0][0])
            assert payload['task_id'] == 'task-1'
            assert payload['rung'] == 2
        finally:
            _cleanup(ds, path)
