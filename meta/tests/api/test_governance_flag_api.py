# -*- coding: utf-8 -*-
"""L23 D 23.12/23.13/23.14：Feature Flag 管理 API 正负向测试。"""
from __future__ import annotations

import pytest
from flask import Flask

from meta.api import governance_api as api
from meta.core import agent_governance_contract as agent_contract
from meta.services import auth_middleware as auth_mw

pytestmark = pytest.mark.unit

AUTH = {'Authorization': 'Bearer test-token',
        'Content-Type': 'application/json'}


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


def _fake_token_service(permissions):
    class _FakeTokenService:
        @staticmethod
        def verify_token(token):
            return {
                'user_id': '1',
                'username': 'admin',
                'token_version': 0,
                'permissions': list(permissions),
            }
    return _FakeTokenService()


class _FakeFlagService:
    def __init__(self):
        self.overrides = {}
        self.rules = {}
        self.calls = []

    def unified_view(self, env=None):
        return {'schema_version': '1.0', 'items': [
            {'flag_name': 'ENABLE_CHANGE_CONTROL_PLANE',
             'effective': True, 'source': 'override'}],
            'total': 1}

    def get_override(self, flag_name):
        return self.overrides.get(flag_name)

    def set_override(self, flag_name, state, *, updated_by='system',
                     reason='', idempotency_key=None):
        self.calls.append(('set_override', flag_name, state, updated_by,
                           reason, idempotency_key))
        record = {'flag_name': flag_name, 'state': state,
                  'updated_at': '2026-12-21T00:00:00'}
        self.overrides[flag_name] = record
        return {'flag_name': flag_name, 'state': state, 'record': record,
                'created': True}

    def clear_override(self, flag_name, *, updated_by='system', reason='',
                       idempotency_key=None):
        self.overrides.pop(flag_name, None)
        return {'flag_name': flag_name, 'cleared': True, 'effective': False}

    def resolve_for_decision(self, flag_name, *, tenant_id=None, ring_code=None,
                             context=None, subject_key=None, env=None,
                             config_version=None, now=None):
        return {
            'flag_name': flag_name, 'value': tenant_id == 101,
            'source': 'targeting', 'reason_code': 'FLAG_TARGETING_MATCH',
            'config_version': 'fv1:test', 'bucket': 1,
            'evaluated_at': '2026-12-21T00:00:00',
            'targeting_rule_priority': 10, 'tenant_id': tenant_id,
            'ring_code': ring_code,
        }

    def list_targeting_rules(self, flag_name=None):
        return list(self.rules.get(flag_name, []))

    def set_targeting_rule(self, flag_name, priority, **kwargs):
        rule = {'flag_name': flag_name, 'priority': priority,
                'rollout_percentage': kwargs.get('rollout_percentage')}
        self.rules.setdefault(flag_name, []).append(rule)
        return rule

    def clear_targeting_rule(self, flag_name, priority, **kwargs):
        return {'flag_name': flag_name, 'priority': priority,
                'cleared': True}


@pytest.fixture()
def flag_service(monkeypatch):
    service = _FakeFlagService()
    monkeypatch.setattr(api, 'ReleaseFlagService', lambda: service)
    monkeypatch.setattr(api, '_control_plane_enabled', lambda: True)
    return service


def _client(monkeypatch, permissions=('*',), actor=None):
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(
        auth_mw, 'TokenService', _fake_token_service(permissions))
    if actor is not None:
        monkeypatch.setattr(api, '_actor', lambda: actor)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(api.governance_bp)
    return app.test_client()


def test_flag_routes_disabled_when_control_plane_off(monkeypatch, flag_service):
    monkeypatch.setattr(api, '_control_plane_enabled', lambda: False)
    client = _client(monkeypatch)
    for method, path in (
            ('get', '/api/v2/governance/flags'),
            ('put', '/api/v2/governance/flags/ENABLE_CHANGE_CONTROL_PLANE/override'),
            ('get', '/api/v2/governance/flags/ENABLE_CHANGE_CONTROL_PLANE/targeting-rules'),
            ('post', '/api/v2/governance/flags/ENABLE_CHANGE_CONTROL_PLANE/evaluate')):
        resp = getattr(client, method)(path, headers=AUTH, json={})
        assert resp.status_code == 404


def test_list_flags_and_put_delete_override_idempotent(monkeypatch, flag_service):
    client = _client(monkeypatch)
    resp = client.get('/api/v2/governance/flags', headers=AUTH)
    assert resp.status_code == 200
    assert resp.get_json()['data']['total'] == 1

    path = '/api/v2/governance/flags/ENABLE_CHANGE_CONTROL_PLANE/override'
    headers = dict(AUTH, **{'Idempotency-Key': 'k-1'})
    resp = client.put(path, headers=headers,
                      json={'state': 'on', 'reason': 'canary',
                            'expected_state': None})
    assert resp.status_code == 200
    assert flag_service.calls[-1] == (
        'set_override', 'ENABLE_CHANGE_CONTROL_PLANE', 'on', '1', 'canary',
        'k-1')
    # 重复 PUT 状态一致 -> 幂等返回，不再写
    resp = client.put(path, headers=headers, json={'state': 'on'})
    assert resp.status_code == 200
    assert resp.get_json()['data']['idempotent'] is True
    assert len(flag_service.calls) == 1
    # 并发期望不匹配 -> 409
    resp = client.put(path, headers=headers,
                      json={'state': 'off', 'expected_state': 'off'})
    assert resp.status_code == 409
    assert resp.get_json()['error_code'] == 'FLAG_CONCURRENCY_CONFLICT'
    # 删除后重复删除幂等
    resp = client.delete(path, headers=AUTH, json={})
    assert resp.status_code == 200
    assert resp.get_json()['data']['cleared'] is True
    resp = client.delete(path, headers=AUTH, json={})
    assert resp.status_code == 200
    assert resp.get_json()['data']['idempotent'] is True


def test_agent_cannot_write_flag_override_or_rules(monkeypatch, flag_service):
    client = _client(monkeypatch, actor={'id': 'agent:a1', 'type': 'agent'})
    resp = client.put(
        '/api/v2/governance/flags/ENABLE_CHANGE_CONTROL_PLANE/override',
        headers=AUTH, json={'state': 'on'})
    assert resp.status_code == 403
    assert resp.get_json()['error_code'] == agent_contract.AGENT_AUTONOMY_EXCEEDED
    resp = client.put(
        '/api/v2/governance/flags/ENABLE_CHANGE_CONTROL_PLANE/targeting-rules/1',
        headers=AUTH, json={'rollout_percentage': 100})
    assert resp.status_code == 403
    # 读取/评估仍允许
    resp = client.post(
        '/api/v2/governance/flags/ENABLE_CHANGE_CONTROL_PLANE/evaluate',
        headers=AUTH, json={'tenant_id': 101, 'ring_code': 'ring-a'})
    assert resp.status_code == 200
    decision = resp.get_json()['data']
    assert decision['value'] is True
    assert decision['source'] == 'targeting'
    assert decision['tenant_id'] == 101


def test_targeting_rule_crud_routes(monkeypatch, flag_service):
    client = _client(monkeypatch)
    base = ('/api/v2/governance/flags/'
            'ENABLE_CHANGE_CONTROL_PLANE/targeting-rules')
    resp = client.get(base, headers=AUTH)
    assert resp.status_code == 200 and resp.get_json()['data']['total'] == 0
    resp = client.put(base + '/10', headers=AUTH, json={
        'clauses': [{'field': 'tenant_id', 'op': 'eq', 'value': 101}],
        'rollout_percentage': 10000,
    })
    assert resp.status_code == 200
    assert resp.get_json()['data']['priority'] == 10
    resp = client.get(base, headers=AUTH)
    assert resp.get_json()['data']['total'] == 1
    resp = client.delete(base + '/10', headers=AUTH, json={})
    assert resp.status_code == 200


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
