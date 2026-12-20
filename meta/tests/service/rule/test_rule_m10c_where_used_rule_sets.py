# -*- coding: utf-8 -*-
"""M10c where-used：custom_field 的 BO YAML 规则集引用索引（TODO 21.4）。"""
from __future__ import annotations

from types import SimpleNamespace

from meta.services.rule_ops_service import RuleOpsService


def _rule(rule_id, *, target_fields=None, condition='', action='',
          enabled=True, rule_type='validation', version=''):
    return SimpleNamespace(
        id=rule_id,
        name=rule_id.upper(),
        rule_type=rule_type,
        target_fields=list(target_fields or []),
        condition=condition,
        action=action,
        enabled=enabled,
        version=version,
    )


def test_custom_field_where_used_includes_bo_yaml_rule_sets(monkeypatch):
    meta_obj = SimpleNamespace(rules=[
        _rule('r_target', target_fields=['cf_cost'], version='v2'),
        _rule('r_condition', condition='cf_cost >= 100'),
        _rule('r_action', action='set total = cf_cost * 2', enabled=False),
        _rule('r_other', condition='cf_cost_extra >= 100'),
        _rule('r_other_target', target_fields=['cf_cost_extra']),
    ])
    monkeypatch.setattr('meta.core.models.registry.get',
                        lambda object_id: meta_obj if object_id == 'sales_order'
                        else None)
    monkeypatch.setattr(
        'meta.services.rule_custom_field_service.RuleCustomFieldService.scan_references',
        lambda self, object_id, field_id: [])

    svc = RuleOpsService(object(), tenant_id=1, roles={'rule_admin'})
    impact = svc.where_used('custom_field', 'sales_order.cf_cost')

    assert impact['ok'] is True
    rule_refs = impact['groups']['rule_sets']
    assert [item['rule_id'] for item in rule_refs] == [
        'r_target', 'r_condition', 'r_action']
    assert impact['total'] == 3
    assert impact['blocked'] is True

    by_id = {item['rule_id']: item for item in rule_refs}
    assert by_id['r_target']['code'] == 'bo_yaml:sales_order.r_target'
    assert by_id['r_target']['status'] == 'active'
    assert by_id['r_target']['version'] == 'v2'
    assert by_id['r_target']['relation'] == 'bo_rule_field_reference'
    assert by_id['r_condition']['status'] == 'active'
    assert by_id['r_action']['status'] == 'inactive'
    assert by_id['r_action']['rule_type'] == 'validation'
    assert all(item['target'] == 'rule_set' for item in rule_refs)


def test_rule_sets_missing_object_and_non_target_object(monkeypatch):
    monkeypatch.setattr('meta.core.models.registry.get', lambda object_id: None)
    svc = RuleOpsService(object(), tenant_id=1, roles={'rule_admin'})
    assert svc._where_used_rule_sets('unknown_bo', 'cf_cost') == []


# --- P2 PG 兼容（批 57）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
