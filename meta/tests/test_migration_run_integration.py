# -*- coding: utf-8 -*-
"""迁移作业集成测试（M1-12）: seed → 创建 run → 执行 → 账本落库。

验证:
  · v293 seed 出 `migration.run`（inactive / concurrency_group=migration）；
  · `create_run(..., tenant_id=N)` 把租户写入 `task_runs`；
  · 内核产出 plan_hash，经 `JobRunStore.finish` 落 `task_runs.result`；
  · plan / verify 全链路 `ok=True`，且不触碰 `schema_migrations`。
"""

import json
import sqlite3
import threading
import time

import pytest

pytestmark = pytest.mark.unit

from meta.core.job_executor_registry import JobContext
from meta.core.job_run_store import JobRunStore
from meta.core.migration.kernel import MigrationKernel
from meta.core.migration.registry import AdapterRegistry
from meta.core.migration.schema_adapter import SchemaAdapter
from meta.migrations import v246__background_job_infrastructure as v246
from meta.migrations import v293__migration_profiles as v293
from meta.tests import inventory_test_doubles as inv

EXPECTED = {
    'items': {'columns': {'id': {'type': 'INTEGER', 'check': None},
                          'name': {'type': 'TEXT', 'check': None}}},
}


@pytest.fixture()
def env():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    v246._do_tables(conn)
    v246._do_indexes(conn)
    v246._do_job_definitions(conn)
    v246._do_triggers(conn)
    # v286 给 task_runs 加过 tenant_id；此处按生产列形状补齐。
    conn.execute('ALTER TABLE task_runs ADD COLUMN tenant_id INTEGER '
                 'NOT NULL DEFAULT 1')
    v293._do_job_definition(conn)
    conn.execute('CREATE TABLE items (id INTEGER, name TEXT)')

    ds = inv.MemDS(conn)
    store = JobRunStore(ds)
    registry = AdapterRegistry()
    registry.register(SchemaAdapter(ds, schema_provider=lambda: EXPECTED))
    kernel = MigrationKernel(ds, store=store, registry=registry)
    kernel._audit = lambda *a, **k: None
    try:
        yield conn, ds, store, kernel
    finally:
        conn.close()


def _ctx(run_id, params, store):
    return JobContext(run_id=run_id, job_code='migration.run', params=params,
                      attempt=1, deadline_monotonic=time.monotonic() + 60,
                      cancel_event=threading.Event(), store=store)


def _create(store, mode, options=None, tenant_id=5):
    params = {'kind': 'schema', 'mode': mode, 'target': 'schema',
              'options': options or {}}
    run_id = store.create_run('migration.run', params=params,
                              tenant_id=tenant_id)
    return run_id, params


def _execute(store, kernel, run_id, params):
    assert store.claim(run_id, 'w-%s' % run_id) is True
    assert store.start(run_id, 'w-%s' % run_id) is True
    result = kernel.run(_ctx(run_id, params, store))
    store.finish(run_id, 'w-%s' % run_id, result.success,
                 result=result.data, error=result.error)
    return result


def test_seeded_job_definition(env):
    conn, _ds, _store, _kernel = env
    row = conn.execute(
        'SELECT status, concurrency_group, handler FROM job_definitions '
        'WHERE code=?', ['migration.run']).fetchone()

    assert row == ('inactive', 'migration', 'migration.run')


def test_plan_then_verify_persisted_to_task_runs(env):
    conn, _ds, store, kernel = env

    run_id, params = _create(store, 'plan')
    planned = _execute(store, kernel, run_id, params)
    assert planned.success is True

    run = store.get_run(run_id)
    assert run['status'] == 'succeeded'
    assert run['tenant_id'] == 5
    stored = json.loads(run['result'])
    assert stored['plan_hash'] == planned.data['plan_hash']
    assert stored['partial'] is False

    run2, params2 = _create(store, 'verify',
                            {'plan_hash': planned.data['plan_hash']})
    verified = _execute(store, kernel, run2, params2)
    assert verified.success is True
    assert verified.data['ok'] is True

    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'schema_migrations' not in tables  # plan/verify 不触碰结构账本
