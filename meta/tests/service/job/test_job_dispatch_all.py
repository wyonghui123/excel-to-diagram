# -*- coding: utf-8 -*-
"""作业调度/执行契约 单元测试（由 3 个来源文件合并）。

来源与覆盖:
  · test_job_dispatcher.py —— 后台作业 dispatcher（P1 影子模式）
      spec §6 / §10 P1: 开关、DRY_RUN、run_key 幂等、非 DRY_RUN、
      interval、非法 cron、params_override、乐观推进失败、生命周期。
  · test_job_handlers.py —— 默认作业执行器注册
      spec §7.1 / §7.3 / §10.1: 白名单注册、bo_action 桥接、
      运维 handler 的 TaskResult → JobResult 映射。
  · test_job_params.py —— 作业参数清洗
      spec §7.2: 默认合并、未声明键丢弃、必填/const/类型拒绝、
      禁止键、16KB 上限、无 schema。

时间显式传入（UTC epoch 秒），不依赖真实时钟。
"""

import json
import os
import threading
from types import SimpleNamespace
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.job_dispatcher import JobDispatcher
from meta.core.job_executor_registry import JobResult
from meta.core.job_params import (
    MAX_PARAMS_BYTES, is_secret_field, merge_job_params, redact_secrets,
    sanitize_params, sanitize_params_detailed,
)
from meta.core.job_run_store import JobRunStore
from meta.handlers.job_handlers import (
    DEFAULT_OPS_HANDLERS, _make_ops_executor, build_default_job_registry,
    make_bo_action_executor, make_print_document_executor,
)
from meta.migrations import v246__background_job_infrastructure as v246
from meta.tests import inventory_test_doubles as inv

T0 = 1_800_000_000.0


@pytest.fixture()
def conn():
    c = _p2_mem_conn()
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


# ── 来源：test_job_dispatcher.py ──────────────────────────────────────

def _enable(conn, job_code, *, next_run_at=T0, trigger_type=None,
            cron_expr=None, interval_seconds=None, params_override=None,
            enabled=1):
    """把播种的禁用触发器改成可触发（或按需换 trigger_type / cron）。"""
    conn.execute(
        'UPDATE job_triggers SET enabled=?, next_run_at=?, '
        'trigger_type=COALESCE(?, trigger_type), '
        'cron_expr=COALESCE(?, cron_expr), '
        'interval_seconds=COALESCE(?, interval_seconds), '
        'params_override=COALESCE(?, params_override) '
        'WHERE job_id=(SELECT id FROM job_definitions WHERE code=?)',
        [enabled, next_run_at, trigger_type, cron_expr, interval_seconds,
         params_override, job_code])
    conn.commit()


def _trigger(conn, job_code):
    return inv.MemDS(conn).query(
        'SELECT * FROM job_triggers WHERE job_id='
        '(SELECT id FROM job_definitions WHERE code=?)', [job_code])[0]


def _runs(conn):
    return inv.MemDS(conn).query('SELECT * FROM task_runs ORDER BY id')


def _dispatcher(store, *, enabled=True, dry_run=True, now=T0):
    return JobDispatcher(store, enabled=enabled, dry_run=dry_run,
                         clock=lambda: now)


# ── 开关 ──────────────────────────────────────────────────────────────

def test_disabled_tick_is_noop(conn):
    _enable(conn, 'db_checkpoint')
    summary = _dispatcher(_store(conn), enabled=False).tick(T0)
    assert summary['due'] == 0
    assert _runs(conn) == []
    assert _trigger(conn, 'db_checkpoint')['next_run_at'] == T0


def test_seeded_triggers_are_disabled_so_nothing_is_due(conn):
    summary = _dispatcher(_store(conn)).tick(T0)
    assert summary['due'] == 0
    assert _runs(conn) == []


# ── DRY_RUN 主路径 ────────────────────────────────────────────────────

def test_dry_run_records_then_skips_and_advances(conn):
    _enable(conn, 'db_checkpoint')
    store = _store(conn)

    summary = _dispatcher(store).tick(T0)

    assert summary == {'enabled': True, 'dry_run': True, 'due': 1,
                       'recorded': 1, 'skipped': 1, 'advanced': 1,
                       'duplicates': 0, 'errors': 0,
                       'promoted': 0, 'reclaimed': 0, 'claimed': 0,
                       'claim_conflicts': 0}
    run = _runs(conn)[0]
    assert run['status'] == 'skipped'
    assert run['run_key'] == '%d:%d' % (
        _trigger(conn, 'db_checkpoint')['id'], int(T0))
    assert run['scheduled_for'] == T0
    assert _trigger(conn, 'db_checkpoint')['next_run_at'] == T0 + 300


def test_replay_with_rewound_trigger_hits_run_key_unique(conn):
    _enable(conn, 'db_checkpoint')
    store = _store(conn)
    dispatcher = _dispatcher(store)
    dispatcher.tick(T0)
    first_id = _runs(conn)[0]['id']

    # 模拟「建 run 成功但推进丢失」：把 next_run_at 拨回，重新 tick
    conn.execute('UPDATE job_triggers SET next_run_at=?', [T0])
    conn.commit()
    summary = dispatcher.tick(T0)

    assert summary['due'] == 1
    assert summary['duplicates'] == 1
    assert summary['recorded'] == 0
    assert summary['skipped'] == 0
    assert summary['advanced'] == 1
    runs = _runs(conn)
    assert len(runs) == 1 and runs[0]['id'] == first_id


def test_non_dry_run_claims_and_executes_pending_run(conn):
    _enable(conn, 'db_checkpoint')
    dispatcher = _dispatcher(_store(conn), dry_run=False)
    dispatcher.registry.register('db_checkpoint', lambda ctx: {'ok': True})

    summary = dispatcher.tick(T0)

    assert summary['recorded'] == 1
    assert summary['skipped'] == 0
    assert summary['claimed'] == 1
    assert summary['claim_conflicts'] == 0
    run = _runs(conn)[0]
    assert run['status'] == 'succeeded'
    assert json.loads(run['result']) == {'ok': True}
    assert run['worker_id'] is None and run['lease_until'] is None


# ── 触发器类型 ────────────────────────────────────────────────────────

def test_interval_trigger_advances_by_interval(conn):
    _enable(conn, 'platform_tick', trigger_type='interval',
            interval_seconds=60)

    summary = _dispatcher(_store(conn)).tick(T0)

    assert summary['advanced'] == 1
    assert _trigger(conn, 'platform_tick')['next_run_at'] == T0 + 60


def test_invalid_cron_records_error_and_keeps_trigger(conn):
    _enable(conn, 'db_checkpoint', cron_expr='not-a-cron')
    summary = _dispatcher(_store(conn)).tick(T0)
    assert summary['recorded'] == 1
    assert summary['errors'] == 1
    assert summary['advanced'] == 0
    assert _trigger(conn, 'db_checkpoint')['next_run_at'] == T0


def test_params_override_is_snapshotted_into_run(conn):
    _enable(conn, 'import_queue_processor',
            params_override=json.dumps({'batch_size': 10}))
    _dispatcher(_store(conn)).tick(T0)
    run = _runs(conn)[0]
    assert json.loads(run['params']) == {'batch_size': 10}


def test_invalid_params_mark_run_dead(conn):
    """下发前参数校验失败 → run 直接 dead，且不调用 executor（spec §7.2）。"""
    _enable(conn, 'db_checkpoint', params_override=json.dumps({'handler': 'x'}))
    dispatcher = _dispatcher(_store(conn), dry_run=False)
    called = []
    dispatcher.registry.register(
        'db_checkpoint', lambda ctx: called.append(ctx) or {'ok': True})

    summary = dispatcher.tick(T0)

    assert summary['recorded'] == 1
    assert summary['errors'] == 1
    assert summary['claimed'] == 0
    run = _runs(conn)[0]
    assert run['status'] == 'dead'
    assert '校验失败' in (run['error'] or '')
    assert called == []


def test_stale_trigger_row_cannot_advance(conn):
    _enable(conn, 'db_checkpoint')
    store = _store(conn)
    stale = _trigger(conn, 'db_checkpoint')
    # 另一 tick 先推进了触发器
    assert store.advance_trigger(stale['id'], T0, T0 + 300, now=T0) is True

    summary = {'enabled': True, 'dry_run': True, 'due': 0, 'recorded': 0,
               'skipped': 0, 'advanced': 0, 'duplicates': 0, 'errors': 0}
    _dispatcher(store)._process_trigger(stale, T0, summary)
    assert summary['advanced'] == 0
    assert summary['duplicates'] == 0
    assert summary['recorded'] == 1
    assert _trigger(conn, 'db_checkpoint')['next_run_at'] == T0 + 300


# ── 生命周期 ──────────────────────────────────────────────────────────

def test_start_stop_lifecycle(conn):
    store = _store(conn)
    disabled = _dispatcher(store, enabled=False)
    assert disabled.start() is False

    dispatcher = JobDispatcher(store, enabled=True, dry_run=True,
                              tick_interval=3600)
    assert dispatcher.start() is True
    dispatcher.stop(timeout=1.0)
    assert dispatcher._thread is None


# ── once 触发器（M5.1-b）─────────────────────────────────────────────

def test_once_trigger_dispatches_then_soft_completes(conn):
    _enable(conn, 'db_checkpoint', trigger_type='once', next_run_at=T0)
    store = _store(conn)
    dispatcher = _dispatcher(store, dry_run=True)

    summary = dispatcher.tick(T0)
    assert summary['recorded'] == 1
    assert summary['advanced'] == 1
    assert [r['status'] for r in _runs(conn)] == ['skipped']

    trigger = _trigger(conn, 'db_checkpoint')
    assert int(trigger['enabled']) == 0
    assert trigger['next_run_at'] is None

    # 完成后再 tick 不会重复投递
    summary = dispatcher.tick(T0 + 60)
    assert summary['due'] == 0
    assert summary['recorded'] == 0
    assert len(_runs(conn)) == 1


def test_status_snapshot_reports_backlog(conn):
    _enable(conn, 'db_checkpoint', trigger_type='interval',
            interval_seconds=600, next_run_at=T0)
    store = _store(conn)
    store.create_run('db_checkpoint', run_key='manual:snapshot', now=T0)

    dispatcher = _dispatcher(store, enabled=False)
    snapshot = dispatcher.status_snapshot(now=T0)
    assert snapshot['enabled'] is False
    assert snapshot['dry_run'] is True
    assert snapshot['running'] is False
    assert snapshot['backlog']['pending'] == 1
    assert snapshot['backlog']['due_triggers'] == 1


# ── 来源：test_job_handlers.py ────────────────────────────────────────

class _Ctx:
    def __init__(self, params, cancel_event=None):
        self.run_id = 7
        self.job_code = 'inspection_daily'
        self.params = params
        self.attempt = 1
        self.cancel_event = cancel_event or threading.Event()


class _FakeActionRegistry:
    def __init__(self, result=None, known=('inspection.run',)):
        self._result = result if result is not None else {
            'success': True, 'data': {'checked': 3}}
        self._known = set(known)
        self.calls = []

    def has(self, action_id):
        return action_id in self._known

    def call(self, action_id, payload, context):
        self.calls.append((action_id, payload, context))
        return self._result


def test_default_registry_names_are_whitelisted():
    registry = build_default_job_registry(data_source=object())
    expected = ([code for code, _target in DEFAULT_OPS_HANDLERS]
                + ['bo_action', 'migration.run'])
    assert registry.names() == sorted(expected)


def test_bo_action_bridge_success():
    fake = _FakeActionRegistry()
    result = make_bo_action_executor(fake)(_Ctx({
        'action_id': 'inspection.run', 'payload': {'scope': 'all'},
        'permissions': ['*'],
    }))
    assert isinstance(result, JobResult) and result.success is True
    assert result.data['action_id'] == 'inspection.run'
    assert fake.calls[0][1] == {'scope': 'all'}
    assert fake.calls[0][2]['source'] == 'job_dispatcher'


def test_bo_action_bridge_unknown_action():
    result = make_bo_action_executor(_FakeActionRegistry(known=()))(
        _Ctx({'action_id': 'nope'}))
    assert result.success is False
    assert '未知 action_id' in result.error


def test_bo_action_bridge_requires_action_id():
    result = make_bo_action_executor(_FakeActionRegistry())(_Ctx({}))
    assert result.success is False
    assert 'action_id' in result.error


def test_bo_action_bridge_propagates_action_failure():
    fake = _FakeActionRegistry(result={'success': False, 'message': '库存锁定'})
    result = make_bo_action_executor(fake)(_Ctx({'action_id': 'inspection.run'}))
    assert result.success is False
    assert result.error == '库存锁定'


def test_ops_executor_maps_task_result_success():
    handler = SimpleNamespace(execute=lambda params, context: SimpleNamespace(
        success=True, data={'analyzed': 1}, error=None))
    result = _make_ops_executor('db_analyze', handler, object())(
        _Ctx({'batch_size': 5}))
    assert result.success is True
    assert result.data == {'analyzed': 1}


def test_ops_executor_maps_task_result_failure():
    handler = SimpleNamespace(execute=lambda params, context: SimpleNamespace(
        success=False, data=None, error='db locked'))
    result = _make_ops_executor('db_analyze', handler, object())(_Ctx({}))
    assert result.success is False
    assert result.error == 'db locked'


def test_ops_executor_short_circuits_on_cancel():
    event = threading.Event()
    event.set()
    handler = SimpleNamespace(execute=lambda params, context: SimpleNamespace(
        success=True, data={}, error=None))
    result = _make_ops_executor('db_analyze', handler, object())(
        _Ctx({}, cancel_event=event))
    assert result.success is False and result.error == 'cancelled'


# ---------------------------------------------------------- 批量打印执行器 (M5)

class _PrintCtx:
    def __init__(self, params, cancel=False):
        self.run_id = 88
        self.job_code = 'print_document'
        self.params = params
        self.attempt = 1
        self.cancel_event = threading.Event()
        if cancel:
            self.cancel_event.set()
        self.progress = []

    @property
    def should_cancel(self):
        return self.cancel_event.is_set()

    def report_progress(self, payload):
        self.progress.append(payload)
        return True


def test_print_document_executor_delegates_batch(monkeypatch):
    from meta.services import print_service
    captured = {}

    def fake_batch(bo_code, type_code, doc_ids, **kwargs):
        captured.update({'bo_code': bo_code, 'type_code': type_code,
                         'doc_ids': doc_ids, **kwargs})
        kwargs['progress_callback']({'total': 2, 'completed': 1, 'failed': 0})
        return {'total': 2, 'completed': 2, 'failed': 0, 'cancelled': False,
                'failures': [], 'runs': []}

    monkeypatch.setattr(print_service, 'batch_print_documents', fake_batch)
    ctx = _PrintCtx({'bo_code': 'demo', 'type_code': 'header',
                     'doc_ids': ['D1', 'D2'], 'template_id': 3,
                     'operator': {'id': 'u1'}})
    result = make_print_document_executor()(ctx)
    assert result.success is True
    assert result.data['completed'] == 2
    assert captured['job_run_id'] == '88'
    assert captured['operator'] == {'id': 'u1'}
    assert captured['template_id'] == 3
    assert ctx.progress == [{'total': 2, 'completed': 1, 'failed': 0}]


def test_print_document_executor_requires_doc_ids():
    result = make_print_document_executor()(_PrintCtx({'bo_code': 'demo'}))
    assert result.success is False
    assert 'doc_ids' in result.error


def test_print_document_executor_reports_cancelled(monkeypatch):
    from meta.services import print_service
    monkeypatch.setattr(print_service, 'batch_print_documents',
                        lambda *a, **kw: {'total': 2, 'completed': 1,
                                          'failed': 0, 'cancelled': True,
                                          'failures': [], 'runs': []})
    result = make_print_document_executor()(
        _PrintCtx({'bo_code': 'demo', 'doc_ids': ['D1', 'D2']}))
    assert result.success is False
    assert result.error == 'cancelled'


# ── 来源：test_job_params.py ─────────────────────────────────────────

SCHEMA = {
    'type': 'object',
    'required': ['action_id'],
    'properties': {
        'action_id': {'type': 'string', 'const': 'inspection.run'},
        'payload': {'type': 'object'},
        'limit': {'type': 'integer', 'enum': [10, 20]},
    },
}


def test_merge_default_params_with_override():
    job = {'default_params': json.dumps({'a': 1, 'b': 2})}
    assert merge_job_params(job, {'b': 3}) == {'a': 1, 'b': 3}
    assert merge_job_params(job) == {'a': 1, 'b': 2}
    assert merge_job_params({}, {'x': 1}) == {'x': 1}


def test_sanitize_keeps_declared_keys_and_drops_others():
    clean, error = sanitize_params(
        {'action_id': 'inspection.run', 'unknown': 1}, SCHEMA)
    assert error is None
    assert clean == {'action_id': 'inspection.run'}


def test_sanitize_without_schema_drops_everything():
    clean, error = sanitize_params({'anything': 1}, None)
    assert error is None
    assert clean == {}


def test_missing_required_key_is_rejected():
    clean, error = sanitize_params({'payload': {}}, SCHEMA)
    assert clean == {}
    assert 'action_id' in error


def test_const_mismatch_is_rejected():
    _, error = sanitize_params({'action_id': 'other.run'}, SCHEMA)
    assert error and 'action_id' in error


def test_type_mismatch_is_rejected():
    _, error = sanitize_params(
        {'action_id': 'inspection.run', 'payload': 'not-object'}, SCHEMA)
    assert error and 'payload' in error


def test_enum_mismatch_is_rejected():
    _, error = sanitize_params(
        {'action_id': 'inspection.run', 'limit': 15}, SCHEMA)
    assert error and 'limit' in error


@pytest.mark.parametrize('key', ['handler', 'module_name', 'exec_class', '__import__'])
def test_forbidden_keys_are_rejected(key):
    _, error = sanitize_params({key: 'x'}, None)
    assert error and '禁止' in error


def test_forbidden_key_is_detected_nested():
    _, error = sanitize_params({'payload': {'inner': {'handler': 'x'}}}, SCHEMA)
    assert error and '禁止' in error


def test_oversize_params_are_rejected():
    payload = {'action_id': 'inspection.run', 'payload': {'blob': 'x' * MAX_PARAMS_BYTES}}
    _, error = sanitize_params(payload, SCHEMA)
    assert error and '超过' in error


def test_non_object_params_are_rejected():
    clean, error = sanitize_params(['a'], SCHEMA)
    assert clean == {}
    assert error and 'object' in error


# ── 告警明细与脱敏（spec IF-002 / NFR-006）─────────────────────────────

def test_sanitize_detailed_reports_dropped_keys():
    clean, error, details = sanitize_params_detailed(
        {'action_id': 'inspection.run', 'unknown': 1}, SCHEMA)
    assert error is None
    assert clean == {'action_id': 'inspection.run'}
    assert details == [
        {'field': 'unknown', 'message': '未在 params_schema 声明，已忽略'},
    ]


def test_sanitize_detailed_has_no_details_for_fatal_error():
    clean, error, details = sanitize_params_detailed({}, SCHEMA)
    assert clean == {} and error and '必填' in error
    assert details == []


def test_is_secret_field_by_key_name_and_x_ui():
    assert is_secret_field('password') is True
    assert is_secret_field('api_token') is True
    assert is_secret_field('client_secret') is True
    assert is_secret_field('access_key') is True
    assert is_secret_field('note') is False
    assert is_secret_field('note', {'x-ui': {'secret': True}}) is True


def test_redact_secrets_masks_known_and_nested_keys():
    schema = {'properties': {
        'password': {'type': 'string'},
        'account': {'type': 'string'},
        'nested': {'type': 'object'},
    }}
    redacted = redact_secrets({
        'password': 'p@ss',
        'account': 'alice',
        'nested': {'db_password': 'x', 'keep': 1},
    }, schema)
    assert redacted == {
        'password': '***',
        'account': 'alice',
        'nested': {'db_password': '***', 'keep': 1},
    }


def test_redact_secrets_tolerates_non_dict():
    assert redact_secrets(None) == {}
    assert redact_secrets(['x']) == {}

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
