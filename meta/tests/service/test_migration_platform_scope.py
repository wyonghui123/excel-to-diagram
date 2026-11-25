# -*- coding: utf-8 -*-
"""平台租户跨租户只读测试（M4-04 / TBD-7）。

覆盖:
  · 平台租户（0）对目标租户 5 的 plan/verify 成功，且 `tenant_scope` 生效；
  · 非平台租户请求他租户 → MODE_NOT_ALLOWED；
  · 平台 apply 必须显式 `options['tenant_id']`，审计记录两个租户字段。
"""

import pytest

from meta.core.migration import errors
from meta.core.migration.kernel import MigrationKernel
from meta.core.migration.registry import AdapterRegistry
from meta.core.tenant_context import current_tenant_id
from meta.tests.service.test_migration_kernel import _FakeAdapter, _StoreStub, _ctx, _params

pytestmark = pytest.mark.unit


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


def _kernel(adapter, tenant_id):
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
    kernel, audits = _kernel(adapter, tenant_id=0)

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
    kernel, _audits = _kernel(adapter, tenant_id=5)

    result = kernel.run(_ctx(_params('plan', tenant_id=6)))

    assert result.success is False
    assert result.data['error_code'] == errors.MODE_NOT_ALLOWED
    assert adapter.tenants == []


def test_platform_apply_requires_explicit_target_tenant():
    adapter = _ScopeFake()
    kernel, _audits = _kernel(adapter, tenant_id=0)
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
    kernel, audits = _kernel(adapter, tenant_id=0)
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
