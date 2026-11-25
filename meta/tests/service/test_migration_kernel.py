# -*- coding: utf-8 -*-
"""迁移内核单元测试（spec FR-001 / FR-006 / FR-007 / FR-016）。

覆盖:
  · plan 输出 plan_hash + steps；
  · apply/verify 的 plan_hash 校验（缺失 / 过期 → PLAN_STALE）；
  · 未注册 kind / 非法 mode → MODE_NOT_ALLOWED；
  · partial 与 by_object 归一化；
  · tenant_scope 注入（后台线程不得落默认租户）；
  · 取消、错误码透传、result < 8KB 裁剪。
"""

import json
import threading
import time

import pytest

pytestmark = pytest.mark.unit

from meta.core.job_executor_registry import JobContext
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
