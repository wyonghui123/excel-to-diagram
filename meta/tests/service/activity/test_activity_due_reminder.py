# -*- coding: utf-8 -*-
"""CAP-27 activity_log 到期提醒（§4.6）：只提醒一次 / 改期再提醒 / 开关关闭。

测试入口（唯一）::

    python d:\\filework\\test.py --file "meta/tests/service/test_activity_due_reminder.py"
"""
from __future__ import annotations

from datetime import datetime

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

import meta.core.task_tick as task_tick
from meta.core import activity_log as core

from meta.migrations.v410__activity_log import ACTIVITY_LOG_DDL
from meta.tests.factories._raw_sql_bridge import update

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 1, 9, 0, 0)


def _create_activity_log(ds):
    """测试库不跑迁移，按迁移同一份 DDL 建表（与迁移保持单一来源）。"""
    for statement in ACTIVITY_LOG_DDL:
        ds.execute(statement)
    ds.commit()


@pytest.fixture()
def ds(tmp_path):
    from meta.tests import test_db_support as _tds
    data_source = _tds.new_compat_conn()
    _create_activity_log(data_source)
    yield data_source
    data_source.disconnect()


class _FakeEmitter:
    """替换 ChangeEventEmitter，只记录事件不触达通知链路。"""

    events = []

    def __init__(self, data_source, object_type):
        self.object_type = object_type

    def emit(self, object_id, event_type, changes):
        _FakeEmitter.events.append(
            (self.object_type, object_id, event_type, dict(changes)))
        return True


@pytest.fixture()
def env(ds, monkeypatch):
    _FakeEmitter.events = []
    monkeypatch.setattr(task_tick, 'ChangeEventEmitter', _FakeEmitter)
    return {'ds': ds, 'events': _FakeEmitter.events}


def _switch(monkeypatch, enabled):
    monkeypatch.setattr(
        task_tick, 'read_parameter',
        lambda data_source, code, default, **kwargs: enabled)


def _activity(ds, *, due_at='2026-12-01 08:00:00', status='open'):
    return core.add_activity(
        ds, object_type='sales_order', object_id=7, subject='补材料',
        assignee_id='u2', author_id='u1', due_at=due_at)


def _reminded_at(ds, entry_id):
    rows = ds.query(
        'SELECT due_reminded_at FROM activity_log WHERE id = ?', (entry_id,))
    return rows[0]['due_reminded_at'] if rows else None


def test_due_reminded_only_once(env, monkeypatch):
    _switch(monkeypatch, True)
    ds = env['ds']
    entry = _activity(ds)

    first = task_tick.scan_activity_due(ds, now=NOW)
    assert [item['id'] for item in first] == [entry['id']]
    assert len(env['events']) == 1
    assert env['events'][0][2] == 'activity_due'
    assert _reminded_at(ds, entry['id'])

    second = task_tick.scan_activity_due(ds, now=NOW)
    assert second == []
    assert len(env['events']) == 1


def test_activity_without_due_at_not_scanned(env, monkeypatch):
    _switch(monkeypatch, True)
    entry = _activity(env['ds'], due_at=None)
    assert entry['due_at'] is None
    assert task_tick.scan_activity_due(env['ds'], now=NOW) == []
    assert env['events'] == []


def test_switch_off_emits_nothing(env, monkeypatch):
    _switch(monkeypatch, False)
    ds = env['ds']
    entry = _activity(ds)

    assert task_tick.scan_activity_due(ds, now=NOW) == []
    assert env['events'] == []
    assert _reminded_at(ds, entry['id']) is None


def test_reschedule_due_at_can_remind_again(env, monkeypatch):
    _switch(monkeypatch, True)
    ds = env['ds']
    entry = _activity(ds)

    assert len(task_tick.scan_activity_due(ds, now=NOW)) == 1
    assert len(env['events']) == 1

    # §4.3：due_at 变更时清空 due_reminded_at（当前无改期 API，直接仿真该水位）
    update(ds, 'activity_log', {'id': entry['id']},
           due_at='2026-12-02 08:00:00', due_reminded_at=None)
    ds.commit()

    assert task_tick.scan_activity_due(ds, now=NOW) == []
    later = task_tick.scan_activity_due(
        ds, now=datetime(2026, 12, 2, 9, 0, 0))
    assert [item['id'] for item in later] == [entry['id']]
    assert len(env['events']) == 2