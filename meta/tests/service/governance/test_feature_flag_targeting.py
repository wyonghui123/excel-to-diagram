# -*- coding: utf-8 -*-
"""PR-1.3 feature flag 定向规则测试（D-05 / spec §7.4）：优先级/分桶稳定性/fail-closed。"""
from __future__ import annotations

import pytest

from meta.core import feature_flags
from meta.services.release_flag_service import (
    ReleaseFlagError,
    ReleaseFlagService,
)

pytestmark = pytest.mark.unit

FLAG = 'ENABLE_CHANGE_CONTROL_PLANE'


def test_unknown_flag_and_invalid_env_fail_closed():
    assert feature_flags.resolve_release_flag_for('NOT_A_FLAG') is False
    assert feature_flags.resolve_release_flag_for(
        FLAG, env={FLAG: 'maybe'}) is False
    assert feature_flags.resolve_release_flag_for(
        FLAG, env={FLAG: 'on'}, overrides={FLAG: 'off'}) is True
    assert feature_flags.resolve_release_flag_for(
        FLAG, overrides={FLAG: 'on'},
        rules=[{'priority': 1, 'clauses': '[]',
                'rollout_percentage': 0}]) is True
    assert feature_flags.resolve_release_flag_for(
        FLAG, overrides={FLAG: 'off'},
        rules=[{'priority': 1, 'clauses': '[]',
                'rollout_percentage': 10000}]) is False


def test_rule_match_clause_priority_and_percentage_stability():
    rule_hit = {
        'priority': 10, 'clauses': [
            {'field': 'tenant_id', 'op': 'in', 'values': [101, 102]},
        ], 'rollout_percentage': 10000, 'enabled': 1,
    }
    assert feature_flags.resolve_release_flag_for(
        FLAG, tenant_id=101, rules=[rule_hit]) is True
    assert feature_flags.resolve_release_flag_for(
        FLAG, tenant_id=999, rules=[rule_hit]) is False

    bucket = feature_flags.targeting_bucket(FLAG, 101)
    assert 0 <= bucket <= 9999
    assert bucket == feature_flags.targeting_bucket(FLAG, 101)
    percent_rule = {
        'priority': 10, 'clauses': [], 'rollout_percentage': bucket + 1,
        'enabled': 1,
    }
    assert feature_flags.resolve_release_flag_for(
        FLAG, tenant_id=101, rules=[percent_rule]) is True
    percent_rule['rollout_percentage'] = bucket
    assert feature_flags.resolve_release_flag_for(
        FLAG, tenant_id=101, rules=[percent_rule]) is False
    # 无 targeting_key 的百分比规则 fail-closed
    percent_rule['rollout_percentage'] = 5000
    assert feature_flags.resolve_release_flag_for(
        FLAG, rules=[percent_rule]) is False

    # 低 priority 未命中时继续匹配高 priority
    rules = [
        {'priority': 1, 'clauses': [{'field': 'tenant_id', 'op': 'eq',
                                     'value': 999}],
         'rollout_percentage': 10000, 'enabled': 1},
        {'priority': 2, 'clauses': [{'field': 'tenant_id', 'op': 'eq',
                                     'value': 101}],
         'rollout_percentage': 10000, 'enabled': 1},
    ]
    assert feature_flags.resolve_release_flag_for(
        FLAG, tenant_id=101, rules=rules) is True


def test_invalid_rule_json_fail_closed():
    assert feature_flags.resolve_release_flag_for(
        FLAG, rules=[{'priority': 1, 'clauses': '{bad-json',
                      'rollout_percentage': 10000, 'enabled': 1}]) is False
    assert feature_flags.resolve_release_flag_for(
        FLAG, rules=[{'priority': 1, 'clauses': [{'field': 'tenant_id',
                                                  'op': 'script',
                                                  'value': 1}],
                      'rollout_percentage': 10000, 'enabled': 1}]) is False
    assert feature_flags.resolve_release_flag_for(
        FLAG, tenant_id=101,
        rules=[{'priority': 1, 'clauses': '[]',
                'rollout_percentage': 20000, 'enabled': 1}]) is False


def test_release_flag_service_targeting_rule_crud_and_resolve(db):
    svc = ReleaseFlagService(db.ds)
    created = svc.set_targeting_rule(
        FLAG, 10, clauses=[{'field': 'tenant_id', 'op': 'eq', 'value': 101}],
        rollout_percentage=10000, created_by='alice', reason='灰度 101')
    assert created['flag_name'] == FLAG and created['priority'] == 10
    rules = svc.list_targeting_rules(FLAG)
    assert len(rules) == 1 and rules[0]['rollout_percentage'] == 10000
    assert svc.resolve_for(FLAG, tenant_id=101) is True
    assert svc.resolve_for(FLAG, tenant_id=202) is False
    # 同 flag+priority upsert 而非重复行
    svc.set_targeting_rule(FLAG, 10, clauses=[], rollout_percentage=0)
    assert len(svc.list_targeting_rules(FLAG)) == 1
    assert svc.resolve_for(FLAG, tenant_id=101) is False
    cleared = svc.clear_targeting_rule(FLAG, 10)
    assert cleared['cleared'] is True
    assert svc.list_targeting_rules(FLAG) == []

    with pytest.raises(ReleaseFlagError):
        svc.set_targeting_rule(FLAG, 1, rollout_percentage=10001)
    with pytest.raises(ReleaseFlagError):
        svc.set_targeting_rule(FLAG, 1, clauses=[{'field': 'x', 'op': 'bad'}])


def test_table_unreadable_fail_closed():
    class _BrokenDS:
        def query(self, *args, **kwargs):
            raise RuntimeError('db down')

    svc = ReleaseFlagService(_BrokenDS())
    assert svc.resolve_for(FLAG, tenant_id=101) is False

# --- P2 PG 兼容（批 61）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
