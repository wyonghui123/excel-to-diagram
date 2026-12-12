# ALLOW_RAW_SQL: maintenance 直接构造 staging 行并回填 created_at，验证 TTL 清理入口
# -*- coding: utf-8 -*-
"""迁移内核 / CLI / 权限审计 / 平台租户范围 / 维护入口 合并测试。

覆盖:
  · 内核 plan/apply/verify/compare：plan_hash、partial、取消、结果裁剪；
  · CLI plan/apply/verify 退出码与输出；
  · FR-008 mode→权限码映射、最小权限边界、started/终态审计时间线；
  · 平台租户（0）跨租户只读、apply 显式 target tenant 与审计字段；
  · maintenance 入口：过期普通批次清理、错误批次永久保留。
"""
# ALLOW_DATA_VOLUME: 验证结果裁剪（RESULT_MAX_BYTES），需构造超过字节上限的 500 条载荷
import contextlib
import io
import json
import sqlite3
import threading
import time

import pytest
from flask import Flask, g

from meta.api import job_admin_api as api
from meta.core.job_executor_registry import JobContext
from meta.core.job_run_store import JobRunStore
from meta.core.migration import errors
from meta.core.migration.errors import MigrationError
from meta.core.migration.kernel import (
    RESULT_MAX_BYTES,
    MigrationKernel,
    compute_plan_hash,
)
from meta.core.migration.protocol import (
    MigrationPlan,
    MigrationStep,
    StepResult,
    VerificationReport,
)
from meta.core.migration.registry import AdapterRegistry
from meta.core.tenant_context import current_tenant_id
from meta.migrations import v246__background_job_infrastructure as v246
from meta.migrations import v293__migration_profiles as v293
from meta.tests import inventory_test_doubles as inv
from meta.tools import migration as cli

pytestmark = pytest.mark.unit


# ── 内核 ────────────────────────────────────────────────────────────────

class _StoreStub:
    def __init__(self, tenant_id=1):
        self.tenant_id = tenant_id

    def get_run(self, run_id):
        return {'id': int(run_id), 'tenant_id': self.tenant_id}


class _FakeAdapter:
    kind = 'fake'

    def __init__(self, objects=('a', 'b'), results=None, report=None,
                 raise_on=None, cancel_in_plan=False):
        self.objects = list(objects)
        self.results = results
        self.report = report
        self.raise_on = raise_on or {}
        self.cancel_in_plan = cancel_in_plan
        self.seen_tenant = None
        self.calls = []

    def plan(self, ctx, params):
        self.calls.append('plan')
        self.seen_tenant = current_tenant_id()
        if self.cancel_in_plan:
            ctx.cancel_event.set()
        return MigrationPlan(kind=self.kind, target=params.get('target', 'x'),
                             steps=[MigrationStep(object=o, action='upsert')
                                    for o in self.objects])

    def simulate(self, ctx, plan):
        self.calls.append('simulate')
        return self.report or VerificationReport(ok=True, checked=1)

    def apply(self, ctx, plan):
        self.calls.append('apply')
        if 'apply' in self.raise_on:
            raise self.raise_on['apply']
        return self.results or [StepResult(step=o, ok=True, affected=1)
                                for o in self.objects]

    def verify(self, ctx, plan):
        self.calls.append('verify')
        return self.report or VerificationReport(ok=True, checked=1)

    def rollback(self, ctx, plan):
        self.calls.append('rollback')
        return [StepResult(step=o, ok=True, affected=1) for o in self.objects]


def _ctx(params, run_id=1, cancel=False):
    event = threading.Event()
    if cancel:
        event.set()
    return JobContext(run_id=run_id, job_code='migration.run', params=params,
                      attempt=1, deadline_monotonic=time.monotonic() + 60,
                      cancel_event=event, store=None)


def _kernel(adapter, tenant_id=1):
    registry = AdapterRegistry()
    registry.register(adapter)
    kernel = MigrationKernel(data_source=object(),
                             store=_StoreStub(tenant_id), registry=registry)
    kernel._audit = lambda *a, **k: None  # 审计在集成测试单独覆盖
    return kernel


def _params(mode, **options):
    return {'kind': 'fake', 'mode': mode, 'target': 'x',
            'options': dict(options)}


def test_plan_returns_hash_and_steps():
    kernel = _kernel(_FakeAdapter())
    result = kernel.run(_ctx(_params('plan')))

    assert result.success is True
    assert result.data['ok'] is True
    assert len(result.data['plan_hash']) == 64
    assert [s['object'] for s in result.data['steps']] == ['a', 'b']
    assert result.data['by_object'] == []
    assert result.data['partial'] is False


def test_plan_hash_is_stable_and_sensitive_to_steps():
    adapter = _FakeAdapter(objects=('a', 'b'))
    first = compute_plan_hash(MigrationPlan(
        kind='fake', target='x',
        steps=[MigrationStep(object=o, action='upsert') for o in ('a', 'b')]))
    second = compute_plan_hash(MigrationPlan(
        kind='fake', target='x',
        steps=[MigrationStep(object=o, action='upsert') for o in ('a', 'b')]))
    changed = compute_plan_hash(MigrationPlan(
        kind='fake', target='x',
        steps=[MigrationStep(object=o, action='upsert') for o in ('b', 'a')]))

    assert first == second
    assert first != changed
    assert adapter.kind == 'fake'


def test_apply_with_current_hash_succeeds():
    kernel = _kernel(_FakeAdapter())
    plan_payload = kernel.run(_ctx(_params('plan'))).data
    applied = kernel.run(_ctx(
        _params('apply', plan_hash=plan_payload['plan_hash'])))

    assert applied.success is True
    assert applied.data['by_object'] == [
        {'object': 'a', 'total': 1, 'ok': 1, 'failed': 0, 'skipped': 0},
        {'object': 'b', 'total': 1, 'ok': 1, 'failed': 0, 'skipped': 0},
    ]
    assert applied.data['partial'] is False


def test_apply_requires_plan_hash():
    kernel = _kernel(_FakeAdapter())
    result = kernel.run(_ctx(_params('apply')))

    assert result.success is False
    assert result.data['error_code'] == errors.PLAN_STALE
    assert result.data['remediation'] == errors.RETRY


def test_apply_rejects_stale_hash():
    kernel = _kernel(_FakeAdapter())
    result = kernel.run(_ctx(_params('apply', plan_hash='0' * 64)))

    assert result.success is False
    assert result.data['error_code'] == errors.PLAN_STALE


def test_partial_success_is_explicit():
    adapter = _FakeAdapter(results=[
        StepResult(step='a', ok=True, affected=1),
        StepResult(step='b', ok=False, error_code=errors.APPLY_FAILED,
                   message='boom'),
    ])
    kernel = _kernel(adapter)
    plan_hash = kernel.run(_ctx(_params('plan'))).data['plan_hash']
    result = kernel.run(_ctx(_params('apply', plan_hash=plan_hash)))

    assert result.success is False
    assert result.data['partial'] is True
    rows = {row['object']: row for row in result.data['by_object']}
    assert rows['a']['ok'] == 1
    assert rows['b']['failed'] == 1


def test_unregistered_kind_and_bad_mode():
    kernel = _kernel(_FakeAdapter())

    unknown = kernel.run(_ctx({'kind': 'nope', 'mode': 'plan',
                               'target': 'x', 'options': {}}))
    assert unknown.data['error_code'] == errors.MODE_NOT_ALLOWED

    bad_mode = kernel.run(_ctx({'kind': 'fake', 'mode': 'explode',
                                'target': 'x', 'options': {}}))
    assert bad_mode.data['error_code'] == errors.MODE_NOT_ALLOWED


def test_error_code_is_propagated():
    adapter = _FakeAdapter(raise_on={
        'apply': MigrationError(errors.DEPENDENCY_MISSING, '缺上游对象')})
    kernel = _kernel(adapter)
    plan_hash = kernel.run(_ctx(_params('plan'))).data['plan_hash']
    result = kernel.run(_ctx(_params('apply', plan_hash=plan_hash)))

    assert result.success is False
    assert result.data['error_code'] == errors.DEPENDENCY_MISSING
    assert result.data['remediation'] == errors.MANUAL
    assert 'DEPENDENCY_MISSING' in result.error


def test_tenant_scope_uses_run_tenant():
    adapter = _FakeAdapter()
    kernel = _kernel(adapter, tenant_id=7)
    kernel.run(_ctx(_params('plan')))

    assert adapter.seen_tenant == 7


def test_cancel_returns_without_calling_adapter_apply():
    adapter = _FakeAdapter(cancel_in_plan=True)
    kernel = _kernel(adapter)
    result = kernel.run(_ctx(_params('plan')))

    assert result.success is False
    assert result.error == 'cancelled'
    assert adapter.calls == ['plan']


def test_large_verify_payload_is_trimmed():
    report = VerificationReport(
        ok=False, checked=500,
        by_object=[{'object': 't%d' % i, 'total': 1, 'ok': 0, 'failed': 1,
                    'skipped': 0} for i in range(500)],
        mismatches=[{'type': 'missing_columns',
                     'detail': 't%d.col%s: 期望 / 实际' % (i, 'x' * 40)}
                    for i in range(500)])
    kernel = _kernel(_FakeAdapter(report=report))
    plan_hash = kernel.run(_ctx(_params('plan'))).data['plan_hash']
    result = kernel.run(_ctx(_params('verify', plan_hash=plan_hash)))

    blob = json.dumps(result.data, ensure_ascii=False)
    assert len(blob.encode('utf-8')) <= RESULT_MAX_BYTES
    assert result.data['truncated'] is True
    assert result.data['mismatches_total'] == 500


def test_compare_mode_uses_adapter_compare():
    class _CompareAdapter(_FakeAdapter):
        def compare(self, ctx, plan):
            self.calls.append('compare')
            return VerificationReport(
                ok=True, checked=3, by_object=[{'object': 'a'}])

    adapter = _CompareAdapter()
    result = _kernel(adapter).run(_ctx(_params('compare')))

    assert result.success is True
    assert result.data['mode'] == 'compare'
    assert result.data['checked'] == 3
    assert 'compare' in adapter.calls


def test_compare_unsupported_is_mode_not_allowed():
    result = _kernel(_FakeAdapter()).run(_ctx(_params('compare')))

    assert result.success is False
    assert result.data['error_code'] == errors.MODE_NOT_ALLOWED
    assert result.data['remediation'] == errors.MANUAL


# ── CLI ─────────────────────────────────────────────────────────────────

class _SchemaFake(_FakeAdapter):
    """CLI 只接受 schema/config/data，故把内核测试用的假适配器映射为 schema。"""

    kind = 'schema'


@pytest.fixture()
def env():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    v246._do_tables(conn)
    v246._do_indexes(conn)
    v246._do_job_definitions(conn)
    v246._do_triggers(conn)
    conn.execute('ALTER TABLE task_runs ADD COLUMN tenant_id INTEGER '
                 'NOT NULL DEFAULT 1')
    v293._do_job_definition(conn)

    ds = inv.MemDS(conn)
    store = JobRunStore(ds)
    adapter = _SchemaFake()
    registry = AdapterRegistry()
    registry.register(adapter)
    try:
        yield ds, store, registry, adapter
    finally:
        conn.close()


def _invoke(env, argv):
    """执行 CLI，返回 (退出码, stdout, stderr)；显式重定向以避免捕获差异。"""
    ds, store, registry, _adapter = env
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv, data_source=ds, store=store, registry=registry)
    return code, out.getvalue(), err.getvalue()


def _json_tail(text):
    """忽略审计噪声（MemDS 不支持 insert 时会打印提示），从首个 `{` 解析摘要。"""
    index = text.find('{')
    assert index >= 0, 'no JSON summary in stdout: %r' % text[:500]
    return json.loads(text[index:])


def test_plan_exits_zero_and_prints_plan_hash(env):
    code, out, _err = _invoke(env, ['schema', 'plan', '--target', 'schema'])

    assert code == 0
    payload = _json_tail(out)
    assert len(payload['plan_hash']) == 64
    assert [step['object'] for step in payload['steps']] == ['a', 'b']
    assert payload['status'] == 'succeeded'


def test_invalid_kind_and_mode_exit_two(env):
    assert _invoke(env, ['nope', 'plan', '--target', 'x'])[0] == 2
    assert _invoke(env, ['schema', 'explode', '--target', 'x'])[0] == 2
    assert _invoke(env, ['schema', 'plan', '--target', 'x',
                         '--options', '[]'])[0] == 2
    _code, _out, err = _invoke(env, ['nope', 'plan', '--target', 'x'])
    assert '用法错误' in err


def test_apply_without_plan_hash_exits_one_with_plan_stale(env):
    code, _out, err = _invoke(env, ['schema', 'apply', '--target', 'schema'])

    assert code == 1
    assert errors.PLAN_STALE in err
    assert errors.REMEDIATION[errors.PLAN_STALE] in err


def test_verify_warn_policy_exits_zero_with_warning(env):
    plan_code, plan_out, _err = _invoke(
        env, ['schema', 'plan', '--target', 'schema'])
    assert plan_code == 0
    plan_hash = _json_tail(plan_out)['plan_hash']

    env[3].report = VerificationReport(
        ok=False, checked=1,
        by_object=[{'object': 'a', 'total': 1, 'ok': 0, 'failed': 1,
                    'skipped': 0}],
        mismatches=[{'object': 'a', 'code': errors.TARGET_DRIFT}])

    code, out, _err = _invoke(
        env, ['schema', 'verify', '--target', 'schema',
              '--plan-hash', plan_hash,
              '--options', json.dumps({'mismatch_policy': 'warn'})])

    assert code == 0
    payload = _json_tail(out)
    assert payload['ok'] is False
    assert payload['warning'] == 'MISMATCHES_FOUND'
    assert payload['mismatches_count'] == 1


# ── 权限与审计（FR-008）─────────────────────────────────────────────────

@pytest.fixture()
def app():
    return Flask(__name__)


def _fake_evaluate(user, code):
    perms = set((user or {}).get('permissions') or [])
    return '*' in perms or code in perms


@pytest.fixture()
def denied(app, monkeypatch):
    monkeypatch.setattr(api, 'evaluate_code', _fake_evaluate)

    def _call(codes, perms):
        with app.app_context():
            g.current_user = {'permissions': list(perms)}
            return api._denied_permission(codes)

    return _call


def test_required_permissions_by_mode():
    assert api.migration_required_permissions({'mode': 'plan'}) == ['migration:plan']
    assert api.migration_required_permissions({'mode': 'compare'}) == ['migration:plan']
    assert api.migration_required_permissions({'mode': 'simulate'}) == ['migration:plan']
    assert api.migration_required_permissions({'mode': 'verify'}) == ['migration:plan']
    assert api.migration_required_permissions({'mode': 'apply'}) == ['migration:apply']
    assert api.migration_required_permissions({'mode': 'rollback'}) == ['migration:rollback']
    assert api.migration_required_permissions({'mode': 'unknown'}) == []
    assert api.migration_required_permissions(None) == []


def test_delete_mode_appends_delete_permission():
    params = {'mode': 'apply', 'options': {'import_mode': 'delete'}}
    assert api.migration_required_permissions(params) == [
        'migration:apply', 'migration:delete']
    params = {'mode': 'plan', 'options': {'import_mode': 'insert'}}
    assert api.migration_required_permissions(params) == ['migration:plan']


def test_plan_only_user_cannot_apply_or_rollback(denied):
    assert denied(['migration:plan'], {'migration:plan'}) is None
    assert denied(['migration:apply'], {'migration:plan'}) == 'migration:apply'
    assert denied(['migration:rollback'], {'migration:plan'}) == 'migration:rollback'
    assert denied(['migration:delete'], {'migration:plan'}) == 'migration:delete'


def test_job_admin_compat_covers_plan_and_apply_only(denied):
    assert denied(['migration:plan'], {'job_admin'}) is None
    assert denied(['migration:apply'], {'job_admin'}) is None
    assert denied(['migration:rollback'], {'job_admin'}) == 'migration:rollback'
    assert denied(['migration:delete'], {'job_admin'}) == 'migration:delete'


def test_wildcard_admin_passes_all(denied):
    assert denied(['migration:delete'], {'*'}) is None
    assert denied(['migration:rollback'], {'*'}) is None


def test_audit_started_event_precedes_terminal_event():
    registry = AdapterRegistry()
    registry.register(_FakeAdapter())
    kernel = MigrationKernel(data_source=object(), store=_StoreStub(1),
                             registry=registry)
    events = []
    kernel._audit = lambda _ctx, payload, _target, **kw: events.append(dict(payload))

    kernel.run(_ctx({'kind': 'fake', 'mode': 'plan', 'target': 'x',
                     'options': {}}))

    assert events, 'no audit event emitted'
    assert events[0].get('event') == 'started'
    assert events[0]['mode'] == 'plan'
    assert len(events) >= 2


# ── 平台租户跨租户只读（M4-04 / TBD-7）──────────────────────────────────

class _ScopeFake(_FakeAdapter):
    """记录每次执行时适配器观察到的租户。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenants = []

    def plan(self, ctx, params):
        self.tenants.append(current_tenant_id())
        return super().plan(ctx, params)

    def verify(self, ctx, plan):
        self.tenants.append(current_tenant_id())
        return super().verify(ctx, plan)

    def apply(self, ctx, plan):
        self.tenants.append(current_tenant_id())
        return super().apply(ctx, plan)


def _scoped_kernel(adapter, tenant_id):
    registry = AdapterRegistry()
    registry.register(adapter)
    audits = []

    kernel = MigrationKernel(data_source=object(),
                             store=_StoreStub(tenant_id), registry=registry)
    kernel._audit = lambda ctx, payload, tenant_id, **extra: audits.append(
        (tenant_id, extra))
    return kernel, audits


def test_platform_plan_and_verify_run_in_target_tenant_scope():
    adapter = _ScopeFake()
    kernel, audits = _scoped_kernel(adapter, tenant_id=0)

    planned = kernel.run(_ctx(_params('plan', tenant_id=5)))
    assert planned.success is True
    plan_hash = planned.data['plan_hash']

    verified = kernel.run(_ctx(
        _params('verify', plan_hash=plan_hash, tenant_id=5)))
    assert verified.success is True
    # verify 每次都会先 plan：plan run 1 次 + verify run 的 plan/verify 各 1 次。
    assert adapter.tenants == [5, 5, 5]
    assert all(extra['actor_tenant_id'] == 0 for _tid, extra in audits)
    assert all(extra['target_tenant_id'] == 5 for _tid, extra in audits)


def test_non_platform_tenant_cannot_cross_tenant():
    adapter = _ScopeFake()
    kernel, _audits = _scoped_kernel(adapter, tenant_id=5)

    result = kernel.run(_ctx(_params('plan', tenant_id=6)))

    assert result.success is False
    assert result.data['error_code'] == errors.MODE_NOT_ALLOWED
    assert adapter.tenants == []


def test_platform_apply_requires_explicit_target_tenant():
    adapter = _ScopeFake()
    kernel, _audits = _scoped_kernel(adapter, tenant_id=0)
    plan_hash = kernel.run(_ctx(_params('plan', tenant_id=5))).data['plan_hash']

    rejected = kernel.run(_ctx(_params('apply', plan_hash=plan_hash)))
    assert rejected.success is False
    assert rejected.data['error_code'] == errors.MODE_NOT_ALLOWED

    applied = kernel.run(_ctx(
        _params('apply', plan_hash=plan_hash, tenant_id=5)))
    assert applied.success is True
    assert adapter.tenants[-1] == 5


def test_platform_apply_audit_records_actor_and_target_tenant():
    adapter = _ScopeFake()
    kernel, audits = _scoped_kernel(adapter, tenant_id=0)
    plan_hash = kernel.run(_ctx(_params('plan', tenant_id=5))).data['plan_hash']
    audits.clear()

    applied = kernel.run(_ctx(
        _params('apply', plan_hash=plan_hash, tenant_id=5)))

    assert applied.success is True
    # FR-008：started + 终态各一条审计，两条都须记录操作者与目标租户。
    assert len(audits) == 2
    assert all(tid == 5 for tid, _extra in audits)
    assert all(extra['actor_tenant_id'] == 0
               and extra['target_tenant_id'] == 5
               for _tid, extra in audits)


# ── 维护入口（M2-06 / M4-02）────────────────────────────────────────────

_CREATE = (
    "CREATE TABLE IF NOT EXISTS import_staging_rows ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, batch_no TEXT, row_no INTEGER, "
    "object_type TEXT, status TEXT, error_code TEXT, created_at TEXT)")
_OLD = '2020-01-01T00:00:00'


@pytest.fixture()
def staged_db(tmp_path):
    ds = cli._build_data_source(str(tmp_path / 'maintenance.db'))
    ds.execute(_CREATE)
    ds.execute(
        'INSERT INTO import_staging_rows '
        '(batch_no, row_no, object_type, status, error_code, created_at) '
        "VALUES ('OK-1', 2, 'thing', 'imported', NULL, ?)", (_OLD,))
    ds.execute(
        'INSERT INTO import_staging_rows '
        '(batch_no, row_no, object_type, status, error_code, created_at) '
        "VALUES ('BAD-1', 2, 'thing', 'invalid', 'REQUIRED_MISSING', ?)",
        (_OLD,))
    ds.commit()
    return ds


def test_maintenance_purges_expired_and_keeps_error_batches(staged_db, tmp_path):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(
            ['maintenance', '--staging-ttl', '7', '--artifact-days', '30',
             '--artifacts-root', str(tmp_path / 'artifacts')],
            data_source=staged_db)

    assert code == 0, err.getvalue()
    payload = json.loads(out.getvalue())
    assert payload['staging_rows_purged'] == 1
    assert payload['artifact_runs_cleaned'] == 0
    remaining = staged_db.execute(
        'SELECT batch_no FROM import_staging_rows').fetchall()
    assert [row[0] for row in remaining] == ['BAD-1']