# ALLOW_RAW_SQL: 规则管理测试直查审计与规则表副作用
# -*- coding: utf-8 -*-
"""全渠道 O2-T1 · 规则 CRUD / 禁用启用 / 解释查询 / 变更审计。"""
from __future__ import annotations

import pytest
from flask import Flask

from meta.api.omni_api import init_services, omni_bp, omni_compat_bp
from meta.services.auth_middleware import token_blacklist_service
from meta.services.omni_common import OmniError
from meta.services.omni_policy_service import OmniPolicyService
from meta.services.token_service import TokenService
from meta.tests.omni.omni_fixtures import build_omni_conn

pytestmark = pytest.mark.unit

MOMENT = '2026-12-15 10:00:00'


def _rule_payload(rule_key='TEST_RULE', priority=50, enabled=True):
    return {
        'rule_key': rule_key, 'name': '测试路由规则',
        'rule_type': 'route', 'channel': 'ecommerce',
        'priority': priority,
        'condition': {'all': [{'field': 'channel', 'op': 'eq',
                               'value': 'ecommerce'}]},
        'action': {'type': 'select_store', 'params': {}},
        'is_stop_on_match': True, 'is_enabled': enabled,
        'valid_from': '2026-12-01 00:00:00',
        'valid_to': '2026-12-31 23:59:59',
    }


def test_rule_crud_explain_and_audit():
    _conn, ds = build_omni_conn()
    service = OmniPolicyService(ds)
    created = service.create_rule(_rule_payload(), actor='tester')
    assert created['rule_key'] == 'TEST_RULE'
    assert created['version'] == 1
    assert created['is_enabled'] == 1
    with pytest.raises(OmniError) as exc:
        service.create_rule(_rule_payload(), actor='tester')
    assert exc.value.code == 'ORDER_PROCESSING_RULE_KEY_DUPLICATE'
    bad = _rule_payload('BAD_RULE')
    bad['condition'] = {'all': [{'field': 'not_a_field', 'op': 'eq',
                                 'value': 1}]}
    with pytest.raises(OmniError) as exc:
        service.create_rule(bad, actor='tester')
    assert 'RULE' in exc.value.code
    listed = service.list_rules(rule_type='route', channel='ecommerce')
    assert len(listed) == 1 and listed[0]['rule_key'] == 'TEST_RULE'

    # 解释查询：不写 rule_hit_log，逐条返回匹配原因
    explained = service.explain_rules(
        'route', {'channel': 'ecommerce'}, channel='ecommerce',
        at=MOMENT)
    assert explained['matched'] is True
    assert explained['rule_details'][0]['rule_key'] == 'TEST_RULE'
    assert explained['rule_details'][0]['matched'] is True
    logs = ds.query(
        "SELECT COUNT(*) AS c FROM rule_hit_logs WHERE rule_type='route'")
    assert logs[0]['c'] == 0

    # 修改语义字段 -> version +1 且留审计
    updated = service.update_rule(
        created['id'], {'priority': 10, 'description': '调整为高优先级'},
        actor='tester')
    assert updated['priority'] == 10
    assert updated['version'] == 2
    audited = ds.query(
        "SELECT action FROM audit_logs WHERE object_type="
        "'order_processing_rule' ORDER BY id")
    actions = [row['action'] for row in audited]
    assert actions == ['rule_create', 'rule_update']

    # 仅启停不改版本
    disabled = service.toggle_rule(created['id'], False, actor='tester')
    assert disabled['is_enabled'] == 0
    assert disabled['version'] == 2
    assert service.explain_rules(
        'route', {'channel': 'ecommerce'}, channel='ecommerce',
        at=MOMENT)['evaluated_rules'] == 0
    enabled = service.toggle_rule(created['id'], True, actor='tester')
    assert enabled['is_enabled'] == 1

    deleted = service.delete_rule(created['id'], actor='tester')
    assert deleted['deleted'] is True
    with pytest.raises(OmniError) as exc:
        service.get_rule(created['id'])
    assert exc.value.code == 'ORDER_PROCESSING_RULE_NOT_FOUND'
    delete_logs = ds.query(
        "SELECT COUNT(*) AS c FROM audit_logs WHERE object_type="
        "'order_processing_rule' AND action='rule_delete'")
    assert delete_logs[0]['c'] == 1


def test_rule_management_api(monkeypatch):
    _conn, ds = build_omni_conn()
    state = {'user': {'user_id': 1, 'username': 'omni_admin',
                      'permissions': ['*'], 'token_version': 0}}
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(omni_bp)
    app.register_blueprint(omni_compat_bp)
    client = app.test_client()
    client.environ_base.update(
        {'HTTP_AUTHORIZATION': 'Bearer omni-test-token'})
    created = client.post('/api/omni/rules', json=_rule_payload('API_RULE'))
    assert created.status_code == 201
    rule_id = created.get_json()['data']['id']
    listed = client.get('/api/omni/rules?rule_type=route')
    assert listed.status_code == 200
    assert listed.get_json()['data']['total'] == 1
    got = client.get('/api/omni/rules/%s' % rule_id)
    assert got.status_code == 200
    updated = client.put('/api/omni/rules/%s' % rule_id,
                         json={'priority': 20})
    assert updated.status_code == 200
    assert updated.get_json()['data']['version'] == 2
    explained = client.post('/api/omni/rules/explain', json={
        'rule_type': 'route', 'channel': 'ecommerce',
        'context': {'channel': 'ecommerce'}, 'now': MOMENT})
    assert explained.status_code == 200
    assert explained.get_json()['data']['matched'] is True
    toggled = client.post('/api/omni/rules/%s/toggle' % rule_id,
                          json={'is_enabled': False})
    assert toggled.status_code == 200
    assert toggled.get_json()['data']['is_enabled'] == 0
    deleted = client.delete('/api/omni/rules/%s' % rule_id)
    assert deleted.status_code == 200
    assert deleted.get_json()['data']['deleted'] is True


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
