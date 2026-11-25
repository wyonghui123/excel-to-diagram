# -*- coding: utf-8 -*-
"""Schema 轨适配器单元测试（spec FR-003）。

用 `tmp_path` / 内存 sqlite + 注入的小型期望结构，验证:
  · plan 只读，输出 add_column 步骤；
  · verify 漂移非 0 失败，补列后成功；
  · simulate 不支持；
  · apply 幂等（无待执行迁移时 affected=0）；
  · rollback 只回滚最近一版，无版本 → ROLLBACK_UNAVAILABLE。
"""

import sqlite3
import threading
import time

import pytest

pytestmark = pytest.mark.unit

from meta.core.job_executor_registry import JobContext
from meta.core.migration import errors
from meta.core.migration.protocol import MigrationPlan
from meta.core.migration.schema_adapter import SchemaAdapter
from meta.tests import inventory_test_doubles as inv

EXPECTED = {
    'items': {
        'columns': {
            'id': {'type': 'INTEGER', 'check': None},
            'name': {'type': 'TEXT', 'check': None},
            'qty': {'type': 'INTEGER', 'check': None},
        }
    }
}


def _ds(with_qty=False):
    conn = sqlite3.connect(':memory:', isolation_level=None)
    qty = ', qty INTEGER' if with_qty else ''
    conn.execute('CREATE TABLE items (id INTEGER, name TEXT%s)' % qty)
    return conn, inv.MemDS(conn)


def _ctx(cancel=False):
    event = threading.Event()
    if cancel:
        event.set()
    return JobContext(run_id=1, job_code='migration.run', params={},
                      attempt=1, deadline_monotonic=time.monotonic() + 60,
                      cancel_event=event, store=None)


def _plan():
    return MigrationPlan(kind='schema', target='schema')


def test_plan_is_read_only_and_lists_missing_column():
    conn, ds = _ds()
    adapter = SchemaAdapter(ds, schema_provider=lambda: EXPECTED)
    before = conn.total_changes

    plan = adapter.plan(_ctx(), {'target': 'schema'})

    assert [s.action for s in plan.steps] == ['add_column']
    assert plan.steps[0].object == 'items'
    assert 'items.qty' in plan.steps[0].reason
    assert conn.total_changes == before


def test_verify_fails_on_drift_then_passes():
    conn, ds = _ds()
    adapter = SchemaAdapter(ds, schema_provider=lambda: EXPECTED)

    first = adapter.verify(_ctx(), _plan())
    assert first.ok is False
    assert any('items.qty' in str(item['detail'])
               for item in first.mismatches)

    conn.execute('ALTER TABLE items ADD COLUMN qty INTEGER')
    second = adapter.verify(_ctx(), _plan())
    assert second.ok is True
    assert second.mismatches == []


def test_simulate_not_allowed():
    _conn, ds = _ds()
    adapter = SchemaAdapter(ds, schema_provider=lambda: EXPECTED)
    with pytest.raises(Exception) as exc:
        adapter.simulate(_ctx(), _plan())
    assert getattr(exc.value, 'code', '') == errors.MODE_NOT_ALLOWED


def _adapter_with_runner(executed, pending=0, rollback_ok=True):
    conn, ds = _ds()
    adapter = SchemaAdapter(ds, schema_provider=lambda: EXPECTED)

    class _Runner:
        def __init__(self):
            self.executed = list(executed)
            self.rolled = []

        def get_executed_migrations(self):
            return list(self.executed)

        def run_pending_migrations(self):
            self.executed.append('v999__new.py')
            return pending

        def rollback_migration(self, name):
            self.rolled.append(name)
            return rollback_ok

    runner = _Runner()
    adapter._runner = lambda: runner
    return adapter, runner


def test_apply_reports_executed_migrations():
    adapter, runner = _adapter_with_runner([], pending=0)
    steps = adapter.apply(_ctx(), _plan())

    # run_pending_migrations 追加了 v999，故应报告一条执行结果
    assert len(steps) == 1 and steps[0].step == 'v999__new.py'


def test_apply_cancel_short_circuits():
    adapter, runner = _adapter_with_runner([], pending=0)
    with pytest.raises(Exception) as exc:
        adapter.apply(_ctx(cancel=True), _plan())
    assert getattr(exc.value, 'code', '') == errors.APPLY_FAILED
    assert runner.rolled == []


def test_rollback_only_latest():
    adapter, runner = _adapter_with_runner(['v001__a.py', 'v002__b.py'])
    steps = adapter.rollback(_ctx(), _plan())

    assert [s.step for s in steps] == ['v002__b.py']
    assert runner.rolled == ['v002__b.py']


def test_rollback_without_history():
    adapter, _runner = _adapter_with_runner([])
    with pytest.raises(Exception) as exc:
        adapter.rollback(_ctx(), _plan())
    assert getattr(exc.value, 'code', '') == errors.ROLLBACK_UNAVAILABLE
