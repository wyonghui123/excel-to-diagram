# -*- coding: utf-8 -*-
"""task_runs 执行账本 + 进度投影 单元测试（由 2 个来源文件合并）。

来源与覆盖:
  · test_job_run_store.py —— 后台作业执行账本（`task_runs`）
      spec §5 / §6 / §11: v246 建表/播种、run_key 幂等、claim/lease、
      finish、retry/dead、租约回收、触发器乐观推进与扫描。
  · test_job_progress_ledger.py —— `task_runs.progress`、进度上报与导入状态投影
      FR-004: update_progress / update_result / JobContext.report_progress；
      FR-006: _run_to_task_status 投影；异步导出接入账本。

时间全部显式传入（UTC epoch 秒），不依赖真实时钟。
"""

import os
import threading

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.api.export_import_api import (
    _export_run_to_task_status, _run_to_task_status,
)
from meta.core.job_executor_registry import JobContext
from meta.core.job_run_store import (
    RUN_STATUSES, JobRunStore,
)
from meta.handlers.job_handlers import make_export_cascade_executor
from meta.migrations import v246__background_job_infrastructure as v246
from meta.migrations.v270__task_runs_progress import (
    _add_progress_column, _seed_import_job,
)
from meta.migrations.v271__export_cascade_job import _seed_export_job
from meta.services.import_export_types import ExportResult
from meta.tests import inventory_test_doubles as inv
from meta.tests.shared.db_introspection import (
    table_indexes as inv_table_indexes,
    table_names as inv_table_names,
)

T0 = 1_800_000_000.0


@pytest.fixture(autouse=True)
def _legacy_toy_schema_without_tenant_columns(monkeypatch):
    """v246 玩具 DDL 不带 tenant_id（真实 PG 由生成器注入该列）。

    沿用批 82/114 先例：仅在本文件清 TENANT_GUARD_STRICT 回到兼容口径，
    不放宽生产守卫。
    """
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)


# ── 来源：test_job_run_store.py ───────────────────────────────────────

@pytest.fixture()
def conn():
    from meta.tests.test_db_support import new_compat_conn
    c = new_compat_conn('job.db')
    v246._do_tables(c)
    v246._do_indexes(c)
    v246._do_job_definitions(c)
    v246._do_triggers(c)
    try:
        yield c
    finally:
        c.close()


def _store(conn):
    return JobRunStore(inv.MemDS(conn))


def _run(store, now=T0, job_code='audit_failure_retry', **kwargs):
    kwargs.setdefault('run_key', 't:%s' % now)
    kwargs.setdefault('scheduled_for', now)
    return store.create_run(job_code, now=now, **kwargs)


# ── 迁移 ──────────────────────────────────────────────────────────────

def test_v246_installs_tables_indexes_and_seeds(conn):
    ds = inv.MemDS(conn)
    tables = inv_table_names(ds)
    assert {'job_definitions', 'job_triggers', 'task_runs'} <= tables

    indexes = (inv_table_indexes(ds, 'job_triggers')
               | inv_table_indexes(ds, 'task_runs'))
    assert {'ix_job_triggers_due', 'ix_task_runs_status_lease',
            'ix_task_runs_job_time'} <= indexes

    assert ds.query('SELECT COUNT(*) c FROM job_definitions')[0]['c'] == \
        len(v246.JOB_SEEDS)
    assert ds.query(
        'SELECT COUNT(*) c FROM job_triggers '
        'WHERE enabled=0 AND next_run_at IS NULL')[0]['c'] == len(v246.JOB_SEEDS)


def test_v246_is_idempotent(conn):
    # 再跑一遍 DDL + 播种不应报错，也不应产生重复行
    v246._do_tables(conn)
    v246._do_indexes(conn)
    v246._do_job_definitions(conn)
    v246._do_triggers(conn)
    ds = inv.MemDS(conn)
    assert ds.query('SELECT COUNT(*) c FROM job_definitions')[0]['c'] == \
        len(v246.JOB_SEEDS)


# ── 创建 ──────────────────────────────────────────────────────────────

def test_create_run_is_idempotent_by_run_key(conn):
    store = _store(conn)
    first = _run(store, run_key='9:%s' % T0)
    second = _run(store, run_key='9:%s' % T0)
    assert first == second
    assert inv.MemDS(conn).query(
        'SELECT COUNT(*) c FROM task_runs')[0]['c'] == 1

    run = store.get_run(first)
    assert run['status'] == 'pending'
    assert run['attempt'] == 1
    assert run['params'] == {}


def test_create_run_unknown_job_returns_none(conn):
    assert _store(conn).create_run('no_such_job', now=T0) is None


def test_create_run_snapshots_params(conn):
    store = _store(conn)
    rid = _run(store, params={'batch': 3, 'note': '测试'})
    assert store.get_run(rid)['params'] == {'batch': 3, 'note': '测试'}
    assert store.list_runs()[0]['params']['batch'] == 3


# ── claim / lease ────────────────────────────────────────────────────

def test_claim_only_once(conn):
    store = _store(conn)
    rid = _run(store)
    assert store.claim(rid, 'w1', now=T0) is True
    assert store.claim(rid, 'w2', now=T0) is False

    run = store.get_run(rid)
    assert run['status'] == 'claimed'
    assert run['worker_id'] == 'w1'
    assert run['lease_until'] == pytest.approx(T0 + 60)


def test_start_requires_claim_owner(conn):
    store = _store(conn)
    rid = _run(store)
    assert store.start(rid, 'w1', now=T0) is False
    store.claim(rid, 'w1', now=T0)
    assert store.start(rid, 'w2', now=T0) is False
    assert store.start(rid, 'w1', now=T0) is True
    assert store.get_run(rid)['status'] == 'running'


def test_renew_lease_only_owner(conn):
    store = _store(conn)
    rid = _run(store)
    store.claim(rid, 'w1', lease_seconds=60, now=T0)
    store.start(rid, 'w1', now=T0)

    assert store.renew_lease(rid, 'w2', lease_seconds=60, now=T0 + 30) is False
    assert store.renew_lease(rid, 'w1', lease_seconds=60, now=T0 + 30) is True
    assert store.get_run(rid)['lease_until'] == pytest.approx(T0 + 90)


# ── finish ────────────────────────────────────────────────────────────

def test_finish_success(conn):
    store = _store(conn)
    rid = _run(store)
    store.claim(rid, 'w1', now=T0)
    store.start(rid, 'w1', now=T0)

    assert store.finish(rid, 'w2', True, now=T0 + 5) is None   # 非持有人
    assert store.finish(rid, 'w1', True, result={'rows': 2},
                        now=T0 + 5) == 'succeeded'

    run = store.get_run(rid)
    assert run['status'] == 'succeeded'
    assert run['duration_ms'] == 5000
    assert run['worker_id'] is None
    assert run['lease_until'] is None


def test_finish_failure_schedules_retry_then_dead(conn):
    store = _store(conn)
    rid = _run(store, job_code='db_analyze')          # max_attempts=2, backoff=300
    store.claim(rid, 'w1', now=T0)
    store.start(rid, 'w1', now=T0)

    assert store.finish(rid, 'w1', False, error='boom',
                        now=T0 + 1) == 'retrying'
    run = store.get_run(rid)
    assert run['attempt'] == 1
    assert run['next_retry_at'] == pytest.approx(T0 + 1 + 300)

    # 未到期不放行，到期后转 pending
    assert store.promote_retries(now=T0 + 300) == []
    assert store.promote_retries(now=T0 + 301) == [rid]
    run = store.get_run(rid)
    assert run['status'] == 'pending'
    assert run['attempt'] == 2                       # promote 时递增 attempt

    # 第二次尝试失败 → dead
    store.claim(rid, 'w2', now=T0 + 302)
    store.start(rid, 'w2', now=T0 + 302)
    assert store.finish(rid, 'w2', False, error='boom again',
                        now=T0 + 303) == 'dead'
    run = store.get_run(rid)
    assert run['next_retry_at'] is None
    assert run['attempt'] == 2


def test_manual_retry_reopens_dead_run(conn):
    store = _store(conn)
    rid = _run(store, job_code='db_vacuum')           # max_attempts=1
    store.claim(rid, 'w1', now=T0)
    store.start(rid, 'w1', now=T0)
    assert store.finish(rid, 'w1', False, now=T0 + 1) == 'dead'

    assert store.retry(rid, now=T0 + 2) is True
    run = store.get_run(rid)
    assert run['status'] == 'pending'
    assert run['attempt'] == 2
    assert run['max_attempts'] == 2
    assert run['error'] is None
    assert store.retry(rid, now=T0 + 3) is False       # pending 不可再 retry


def test_cancel_blocks_claim_and_finish(conn):
    store = _store(conn)
    rid = _run(store)
    assert store.cancel(rid, now=T0) is True
    assert store.get_run(rid)['status'] == 'cancelled'
    assert store.claim(rid, 'w1', now=T0) is False

    rid2 = _run(store, run_key='t2', scheduled_for=T0)
    store.claim(rid2, 'w1', now=T0)
    store.start(rid2, 'w1', now=T0)
    assert store.cancel(rid2, now=T0 + 1) is True
    assert store.get_run(rid2)['status'] == 'cancelled'
    assert store.finish(rid2, 'w1', True, now=T0 + 2) is None


# ── 租约回收 ──────────────────────────────────────────────────────────

def test_reclaim_expired_moves_to_retrying_once(conn):
    store = _store(conn)
    rid = _run(store, job_code='db_analyze')
    store.claim(rid, 'w1', lease_seconds=60, now=T0)
    store.start(rid, 'w1', now=T0)

    assert store.reclaim_expired(now=T0 + 59) == []
    assert store.reclaim_expired(now=T0 + 61) == [rid]
    run = store.get_run(rid)
    assert run['status'] == 'retrying'
    assert run['attempt'] == 1                       # 下一 attempt 号在 promote 时递增
    assert run['error'] == 'lease expired'

    # 放行下一个 attempt
    assert store.promote_retries(now=T0 + 61) == [rid]
    assert store.get_run(rid)['attempt'] == 2

    # 幂等：再次回收不会重复自增
    assert store.reclaim_expired(now=T0 + 120) == []
    assert store.get_run(rid)['attempt'] == 2


def test_reclaim_expired_dead_when_attempts_exhausted(conn):
    store = _store(conn)
    rid = _run(store, job_code='db_vacuum')           # max_attempts=1
    store.claim(rid, 'w1', lease_seconds=60, now=T0)
    store.start(rid, 'w1', now=T0)

    assert store.reclaim_expired(now=T0 + 61) == [rid]
    run = store.get_run(rid)
    assert run['status'] == 'dead'
    assert run['attempt'] == 1


# ── 触发器 / 扫描 ────────────────────────────────────────────────────

def test_advance_trigger_is_optimistic(conn):
    store = _store(conn)
    ds = inv.MemDS(conn)
    tid = ds.query('SELECT id FROM job_triggers ORDER BY id')[0]['id']
    ds.execute(
        'UPDATE job_triggers SET enabled=1, next_run_at=? WHERE id=?',
        [T0, tid])
    ds.commit()

    assert [t['id'] for t in store.due_triggers(now=T0)] == [tid]
    assert store.advance_trigger(tid, T0, T0 + 60, now=T0) is True

    # 旧值已过期：不推进、不覆盖
    assert store.advance_trigger(tid, T0, T0 + 120, now=T0 + 1) is False
    row = ds.query('SELECT next_run_at, last_run_at FROM job_triggers '
                   'WHERE id=?', [tid])[0]
    assert row['next_run_at'] == pytest.approx(T0 + 60)
    assert row['last_run_at'] == pytest.approx(T0)


def test_pending_runs_filters_by_schedule(conn):
    store = _store(conn)
    rid = _run(store, scheduled_for=T0 + 100)
    assert store.pending_runs(now=T0) == []
    assert [r['id'] for r in store.pending_runs(now=T0 + 100)] == [rid]


def test_list_runs_filters_and_validates(conn):
    store = _store(conn)
    _run(store, run_key='a', job_code='db_analyze')
    _run(store, run_key='b', job_code='db_vacuum')

    assert len(store.list_runs(job_code='db_analyze')) == 1
    assert len(store.list_runs(status='pending')) == 2
    with pytest.raises(ValueError):
        store.list_runs(status='bogus')
    assert 'skipped' in RUN_STATUSES


def test_v246_migrate_and_verify_on_file_db(tmp_path):
    """migration_runner 的真实入口：文件库上 migrate + verify，且可重复执行。"""
    from meta.tests.test_db_support import new_compat_conn

    conn = new_compat_conn('job.db', tmp_path=tmp_path)
    try:
        assert v246.migrate_conn(conn) is True
        assert v246.verify_conn(conn) is True
        assert v246.migrate_conn(conn) is True      # 幂等
        assert v246.verify_conn(conn) is True
    finally:
        conn.close()


def test_v246_migrate_skips_missing_db(tmp_path):
    assert v246.migrate(str(tmp_path / 'missing.db')) is False


# ── 作业定义 / 触发器管理（M5.1）──────────────────────────────────────

def test_update_job_applies_whitelist_with_readback(conn):
    store = _store(conn)
    assert store.update_job('db_analyze', {
        'name': '数据库分析（改）', 'max_attempts': 5,
    }) is True
    job = store.job_by_code('db_analyze')
    assert job['name'] == '数据库分析（改）'
    assert int(job['max_attempts']) == 5
    # 非白名单字段（handler）拒绝写入
    assert store.update_job('db_analyze', {'handler': 'evil'}) is False
    assert store.job_by_code('db_analyze')['handler'] == 'db_analyze'
    assert store.update_job('no_such_job', {'name': 'x'}) is False


def test_trigger_crud_roundtrip(conn):
    store = _store(conn)
    job = store.job_by_code('db_analyze')
    trigger_id = store.create_trigger(
        job['id'], 'interval', interval_seconds=600,
        next_run_at=T0, now=T0)
    assert trigger_id

    trigger = store.trigger_by_id(trigger_id)
    assert trigger['trigger_type'] == 'interval'
    assert int(trigger['interval_seconds']) == 600
    assert int(trigger['enabled']) == 1

    assert store.update_trigger(trigger_id, {
        'enabled': 0, 'interval_seconds': 900,
    }) is True
    trigger = store.trigger_by_id(trigger_id)
    assert int(trigger['enabled']) == 0
    assert int(trigger['interval_seconds']) == 900

    assert store.delete_trigger(trigger_id) is True
    assert store.trigger_by_id(trigger_id) is None


def test_complete_once_trigger_matches_next_run_at(conn):
    store = _store(conn)
    job = store.job_by_code('db_analyze')
    trigger_id = store.create_trigger(
        job['id'], 'once', next_run_at=T0, now=T0)

    # 乐观匹配失败：不推进
    assert store.complete_once_trigger(trigger_id, T0 + 1, now=T0) is False
    assert int(store.trigger_by_id(trigger_id)['enabled']) == 1

    # 匹配成功：软删除（enabled=0 + next_run_at=NULL，行保留）
    assert store.complete_once_trigger(trigger_id, T0, now=T0) is True
    trigger = store.trigger_by_id(trigger_id)
    assert int(trigger['enabled']) == 0
    assert trigger['next_run_at'] is None
    assert trigger['last_run_at'] == T0


def test_list_runs_filters_by_source_and_trigger_type(conn):
    store = _store(conn)
    job = store.job_by_code('db_analyze')
    trigger_id = store.create_trigger(
        job['id'], 'cron', cron_expr='0 3 * * *', next_run_at=T0, now=T0)

    store.create_run('db_analyze', run_key='manual:abc', now=T0)
    store.create_run('db_analyze', run_key='import:abc', now=T0)
    store.create_run('db_analyze', run_key='%s:%s' % (trigger_id, int(T0)),
                     trigger_id=trigger_id, now=T0)

    assert len(store.list_runs(source='manual')) == 1
    assert len(store.list_runs(source='import')) == 1
    assert len(store.list_runs(source='cron')) == 1
    assert len(store.list_runs(trigger_type='cron')) == 1
    assert store.count_runs_filtered(source='manual') == 1
    assert store.count_runs_filtered() == 3

    # 触发器被删后，历史 run 派生为 scheduled，不再命中 cron 过滤
    store.delete_trigger(trigger_id)
    assert len(store.list_runs(source='cron')) == 0
    assert len(store.list_runs(source='scheduled')) == 1

    with pytest.raises(ValueError):
        store.list_runs(source='bogus')


def test_overview_by_job_aggregates_trigger_and_run(conn):
    store = _store(conn)
    job = store.job_by_code('db_analyze')
    store.create_trigger(job['id'], 'interval', interval_seconds=60,
                         next_run_at=T0 + 60, now=T0)
    store.create_run('db_analyze', run_key='manual:overview', now=T0)

    entry = store.overview_by_job()[int(job['id'])]
    # 播种 1 条 + 新增 1 条
    assert entry['trigger_count'] == 2
    assert entry['next_run']['next_run_at'] == T0 + 60
    assert entry['last_run']['status'] == 'pending'


# ── 来源：test_job_progress_ledger.py ────────────────────────────────

@pytest.fixture()
def pl_conn():
    from meta.tests.test_db_support import new_compat_conn
    c = new_compat_conn('job_progress.db')
    v246._do_tables(c)
    v246._do_indexes(c)
    v246._do_job_definitions(c)
    v246._do_triggers(c)
    _add_progress_column(c)
    _seed_import_job(c)
    _seed_export_job(c)
    try:
        yield c
    finally:
        c.close()


def _pl_store(conn):
    return JobRunStore(inv.MemDS(conn))


def _running(store, now=T0):
    rid = store.create_run(
        'import_cascade', now=now, run_key='t:%s' % now,
        params={'file_path': 'demo.xlsx'})
    assert store.claim(rid, 'w1', now=now) is True
    assert store.start(rid, 'w1', now=now) is True
    return rid


def test_update_progress_requires_active_run_and_throttles(pl_conn):
    store = _pl_store(pl_conn)
    rid = _running(store)

    assert store.update_progress(rid, {'percent': 10}, now=T0) is True
    assert store.get_run(rid)['progress']['percent'] == 10

    # 1s 内被节流，不落库
    assert store.update_progress(rid, {'percent': 20}, now=T0 + 0.5) is False
    assert store.get_run(rid)['progress']['percent'] == 10

    assert store.update_progress(
        rid, {'percent': 30, 'stage': 'domain'}, now=T0 + 1) is True
    progress = store.get_run(rid)['progress']
    assert progress['percent'] == 30
    assert progress['stage'] == 'domain'
    assert progress['ts'] == pytest.approx(T0 + 1)

    # 终态后不再接受进度
    store.finish(rid, 'w1', True, now=T0 + 2)
    assert store.update_progress(rid, {'percent': 99}, now=T0 + 3) is False


def test_update_result_only_while_active(pl_conn):
    store = _pl_store(pl_conn)
    rid = _running(store)

    assert store.update_result(rid, {'success': True}) is True
    assert store.get_run(rid)['result'] == '{"success": true}'

    store.finish(rid, 'w1', True, result={'success': True}, now=T0 + 2)
    assert store.update_result(rid, {'success': False}) is False


def test_job_context_report_progress_and_cancel(pl_conn):
    store = _pl_store(pl_conn)
    rid = _running(store)
    ctx = JobContext(
        run_id=rid, job_code='import_cascade', params={}, attempt=1,
        deadline_monotonic=0.0, cancel_event=threading.Event(),
        store=store, worker_id='w1')

    assert ctx.should_cancel is False
    ctx.cancel_event.set()
    assert ctx.should_cancel is True

    assert ctx.report_progress({'percent': 5}) is True
    assert store.get_run(rid)['progress']['percent'] == 5

    bare = JobContext(
        run_id=rid, job_code='import_cascade', params={}, attempt=1,
        deadline_monotonic=0.0, cancel_event=threading.Event())
    assert bare.report_progress({'percent': 6}) is False


def test_run_to_task_status_projection(pl_conn):
    base = {
        'progress': {
            'percent': 42, 'stage': 'domain', 'stage_name': '领域',
            'total': 3, 'current': 2, 'message': '正在导入领域',
        },
        'result': None, 'error': None,
    }

    running = _run_to_task_status(dict(base, status='running'))
    assert running['status'] == 'processing'
    assert running['progress'] == 42
    assert running['current_type'] == 'domain'
    assert running['current_type_name'] == '领域'
    assert running['total_types'] == 3
    assert running['current_index'] == 2
    assert running['message'] == '正在导入领域'

    succeeded = _run_to_task_status(dict(
        base, status='succeeded', result='{"success": true}'))
    assert succeeded['status'] == 'completed'
    assert succeeded['progress'] == 100
    assert succeeded['result'] == {'success': True}

    failed = _run_to_task_status(dict(base, status='failed', error='boom'))
    assert failed['status'] == 'failed'
    assert failed['error'] == 'boom'
    assert failed['message'] == '导入失败: boom'

    cancelled = _run_to_task_status(dict(base, status='cancelled'))
    assert cancelled['status'] == 'failed'
    assert cancelled['error'] == '已取消'
    assert cancelled['message'] == '导入已取消'

    pending = _run_to_task_status({'status': 'pending'})
    assert pending['status'] == 'processing'
    assert pending['message'] == '准备中...'
    assert pending['total_types'] == 0


# ── 异步导出接入账本（FR-001 / FR-007） ────────────────────────────────


class _FakeExportService:
    """替身：记录分派参数并按需触发进度回调。"""

    def __init__(self, result, progress=None):
        self.result = result
        self.progress = progress or []
        self.calls = []

    def export_selected_types(self, types, filters, options, **kwargs):
        self.calls.append({'types': list(types), 'filters': filters,
                           'options': options, 'kwargs': kwargs})
        callback = kwargs.get('progress_callback')
        if callback:
            for item in self.progress:
                callback(item)
        return self.result


def _export_ctx(store, rid, params):
    return JobContext(
        run_id=rid, job_code='export_cascade', params=params, attempt=1,
        deadline_monotonic=0.0, cancel_event=threading.Event(),
        store=store, worker_id='w1')


def test_export_run_to_task_status_projection():
    params = {'selected_types': ['domain', 'service']}
    base = {
        'params': params, 'result': None, 'error': None,
        'progress': {
            'percent': 40, 'stage': 'domain', 'stage_name': '领域',
            'total': 2, 'current': 1, 'message': '正在导出领域',
        },
    }

    running = _export_run_to_task_status(dict(base, status='running'))
    assert running['status'] == 'processing'
    assert running['progress'] == 40
    assert running['current_type'] == 'domain'
    assert running['current_type_name'] == '领域'
    assert running['total_types'] == 2
    assert running['current_index'] == 1
    assert running['message'] == '正在导出领域'

    payload = ('{"download_url": "/api/v1/export/download/x.xlsx",'
               ' "total_rows": 3}')
    succeeded = _export_run_to_task_status(dict(
        base, status='succeeded', result=payload))
    assert succeeded['status'] == 'completed'
    assert succeeded['progress'] == 100
    assert succeeded['message'] == '导出完成'
    assert succeeded['result']['download_url'] == (
        '/api/v1/export/download/x.xlsx')

    failed = _export_run_to_task_status(dict(base, status='failed', error='boom'))
    assert failed['status'] == 'failed'
    assert failed['error'] == 'boom'
    assert failed['message'] == '导出失败: boom'

    cancelled = _export_run_to_task_status(dict(base, status='cancelled'))
    assert cancelled['status'] == 'failed'
    assert cancelled['error'] == '已取消'
    assert cancelled['message'] == '导出已取消'

    pending = _export_run_to_task_status({'status': 'pending', 'params': params})
    assert pending['status'] == 'processing'
    assert pending['message'] == '准备导出...'
    assert pending['total_types'] == 2


def test_export_executor_writes_result_and_progress(pl_conn, monkeypatch):
    import meta.api.export_import_api as api_mod

    store = _pl_store(pl_conn)
    params = {'object_type': 'domain', 'scope': 'single'}
    rid = store.create_run('export_cascade', now=T0, run_key='e:1',
                           params=params)
    assert store.claim(rid, 'w1', now=T0) is True
    assert store.start(rid, 'w1', now=T0) is True

    fake = _FakeExportService(
        ExportResult(True, file_path='/tmp/exports/domain_2026.xlsx',
                     sheets=[{'name': 'domain'}], total_rows=7),
        progress=[{'current_index': 1, 'total_types': 2, 'progress': 55,
                   'current_type': 'domain', 'current_type_name': '领域',
                   'message': '正在导出领域'}])
    monkeypatch.setattr(api_mod, 'get_import_export_service', lambda: fake)

    out = make_export_cascade_executor()(_export_ctx(store, rid, params))

    assert out.success is True
    assert out.data['file_path'] == '/tmp/exports/domain_2026.xlsx'
    assert out.data['download_url'] == (
        '/api/v1/export/download/domain_2026.xlsx')
    assert out.data['total_rows'] == 7
    run = store.get_run(rid)
    assert run['progress']['percent'] == 55
    assert run['progress']['stage'] == 'domain'
    assert fake.calls[0]['types'] == ['domain']


def test_export_executor_failure_returns_error(pl_conn, monkeypatch):
    import meta.api.export_import_api as api_mod

    store = _pl_store(pl_conn)
    params = {'object_type': 'domain', 'scope': 'single'}
    rid = store.create_run('export_cascade', now=T0, run_key='e:2',
                           params=params)
    assert store.claim(rid, 'w1', now=T0) is True
    assert store.start(rid, 'w1', now=T0) is True

    fake = _FakeExportService(ExportResult(False, errors=['写文件失败']))
    monkeypatch.setattr(api_mod, 'get_import_export_service', lambda: fake)

    out = make_export_cascade_executor()(_export_ctx(store, rid, params))
    assert out.success is False
    assert '写文件失败' in out.error


def test_export_executor_requires_object_type(pl_conn):
    store = _pl_store(pl_conn)
    out = make_export_cascade_executor()(_export_ctx(store, 1, {}))
    assert out.success is False
    assert out.error == '缺少 object_type'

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
