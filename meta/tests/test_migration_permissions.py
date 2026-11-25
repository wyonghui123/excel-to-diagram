# -*- coding: utf-8 -*-
"""FR-008 权限与审计测试。

覆盖:
  · mode → 权限码映射（plan 族统一、apply、rollback、delete 模式叠加）；
  · `_denied_permission` 的最小权限与 `job_admin` 兼容边界；
  · kernel 在 execute 前写 `event=started` 审计，与终态事件构成时间线。
"""

import pytest
from flask import Flask, g

from meta.api import job_admin_api as api

pytestmark = pytest.mark.unit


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
    from meta.core.migration.kernel import MigrationKernel
    from meta.core.migration.registry import AdapterRegistry
    from meta.tests.service.test_migration_kernel import _FakeAdapter, _StoreStub, _ctx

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
