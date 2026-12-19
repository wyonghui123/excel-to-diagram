# ALLOW_RAW_SQL: API 测试夹具直建内存库并校验审计/状态副作用
# -*- coding: utf-8 -*-
"""全渠道 O1 · 门店履约档案 API / 守卫 / 状态机 / 权限 / 数据范围测试（O1-T4）。"""
from __future__ import annotations

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.omni_api import init_services, omni_bp, omni_compat_bp  # noqa: E402
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.omni.omni_fixtures import (  # noqa: E402
    ITEM_ID, LOCATION_ID, ORG_ID, add_balance, build_omni_conn,
)

AUTH = {'HTTP_AUTHORIZATION': 'Bearer omni-test-token'}
BASE = '/api/v1/omni/location-fulfillment-profiles'


@pytest.fixture
def api(monkeypatch):
    _conn, ds = build_omni_conn(shared_profile=False)
    state = {
        'user': {
            'user_id': 1, 'id': 1, 'username': 'omni_admin',
            'permissions': ['*'], 'token_version': 0,
        }
    }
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
    http = app.test_client()
    http.environ_base.update(AUTH)
    yield http, ds, state


def _create_body(**overrides):
    body = {
        'org_id': ORG_ID, 'location_id': LOCATION_ID,
        'ownership_type': 'direct', 'share_policy': 'shared',
        'ship_from_store_enabled': True, 'bopis_enabled': True,
        'instant_delivery_enabled': True, 'curbside_enabled': False,
        'cutoff_time': '18:00', 'daily_capacity_qty': 100,
        'max_open_orders': 10, 'effective_from': '2026-01-01',
    }
    body.update(overrides)
    return body


def test_profile_crud_and_alias_normalization(api):
    http, ds, _state = api
    created = http.post(BASE, json=_create_body())
    assert created.status_code == 201
    record = created.get_json()['data']
    profile_id = record['id']
    assert record['location_id'] == LOCATION_ID
    assert record['is_ship_from_store_enabled'] == 1
    assert record['is_bopis_enabled'] == 1
    assert record['status'] == 'active'
    assert record['share_policy'] == 'shared'

    listed = http.get(BASE, query_string={'org_id': ORG_ID})
    assert listed.status_code == 200
    assert listed.get_json()['data']['total'] == 1

    fetched = http.get('%s/%s' % (BASE, profile_id))
    assert fetched.status_code == 200
    assert fetched.get_json()['data']['cutoff_time'] == '18:00'

    updated = http.put('%s/%s' % (BASE, profile_id),
                       json={'priority': 5, 'handling_time_minutes': 30})
    assert updated.status_code == 200
    data = updated.get_json()['data']
    assert data['priority'] == 5
    assert data['handling_time_minutes'] == 30

    audits = ds.query(
        'SELECT action FROM audit_logs WHERE object_type = ? '
        'ORDER BY id', ['location_fulfillment_profile'])
    actions = [row['action'] for row in audits]
    assert 'create' in actions and 'update' in actions


def test_profile_guards_reject_invalid_configuration(api):
    http, _ds, _state = api
    mismatch = http.post(BASE, json=_create_body(org_id=2))
    assert mismatch.status_code == 403
    assert mismatch.get_json()['code'] == 'OMNI_ORG_SCOPE_MISMATCH'

    franchise_shared = http.post(BASE, json=_create_body(
        ownership_type='franchise', share_policy='shared'))
    assert franchise_shared.status_code == 403
    assert franchise_shared.get_json()['code'] == \
        'OMNI_SHARE_OWNERSHIP_FORBIDDEN'

    dependency = http.post(BASE, json=_create_body(
        curbside_enabled=True, bopis_enabled=False))
    assert dependency.status_code == 400
    assert dependency.get_json()['code'] == 'OMNI_CAPABILITY_DEPENDENCY'

    instant = http.post(BASE, json=_create_body(
        instant_delivery_enabled=True, ship_from_store_enabled=False))
    assert instant.status_code == 400
    assert instant.get_json()['code'] == 'OMNI_CAPABILITY_DEPENDENCY'

    capacity = http.post(BASE, json=_create_body(
        daily_capacity_qty=0, max_open_orders=0))
    assert capacity.status_code == 400
    assert capacity.get_json()['code'] == 'OMNI_CAPACITY_NEGATIVE'

    invalid_cutoff = http.post(BASE, json=_create_body(cutoff_time='25:99'))
    assert invalid_cutoff.status_code == 400
    assert invalid_cutoff.get_json()['code'] == 'OMNI_CUTOFF_TIME_INVALID'

    created = http.post(BASE, json=_create_body())
    assert created.status_code == 201
    duplicate = http.post(BASE, json=_create_body())
    assert duplicate.status_code == 409
    assert duplicate.get_json()['code'] == 'OMNI_PROFILE_LOCATION_EXISTS'


def test_profile_transitions_and_readonly_policy(api):
    http, _ds, _state = api
    profile_id = http.post(BASE, json=_create_body()).get_json()['data']['id']

    no_reason = http.post('%s/%s/actions/pause' % (BASE, profile_id), json={})
    assert no_reason.status_code == 400
    assert no_reason.get_json()['code'] == 'OMNI_PAUSE_REASON_REQUIRED'

    paused = http.post('%s/%s/actions/pause' % (BASE, profile_id),
                       json={'pause_reason': '盘点暂停'})
    assert paused.status_code == 200
    assert paused.get_json()['data']['status'] == 'paused'
    assert paused.get_json()['data']['pause_reason'] == '盘点暂停'

    repeated = http.post('%s/%s/actions/pause' % (BASE, profile_id),
                         json={'pause_reason': '再次暂停'})
    assert repeated.status_code == 409
    assert repeated.get_json()['code'] == 'OMNI_TRANSITION_INVALID'

    readonly = http.put('%s/%s' % (BASE, profile_id),
                        json={'priority': 1})
    assert readonly.status_code == 409
    assert readonly.get_json()['code'] == 'OMNI_PROFILE_READONLY'

    resumed = http.post('%s/%s/actions/resume' % (BASE, profile_id), json={})
    assert resumed.status_code == 200
    assert resumed.get_json()['data']['status'] == 'active'
    assert resumed.get_json()['data']['pause_reason'] is None

    disabled = http.post('%s/%s/actions/disable' % (BASE, profile_id), json={})
    assert disabled.status_code == 200
    assert disabled.get_json()['data']['status'] == 'disabled'
    enabled = http.post('%s/%s/actions/enable' % (BASE, profile_id), json={})
    assert enabled.status_code == 200
    assert enabled.get_json()['data']['status'] == 'active'

    status_via_put = http.put('%s/%s' % (BASE, profile_id),
                              json={'status': 'paused'})
    assert status_via_put.status_code == 400
    assert status_via_put.get_json()['code'] == \
        'OMNI_PROFILE_STATUS_USE_ACTION'

    immutable = http.put('%s/%s' % (BASE, profile_id),
                         json={'location_id': 8})
    assert immutable.status_code == 400
    assert immutable.get_json()['code'] == 'OMNI_PROFILE_LOCATION_IMMUTABLE'

    missing = http.get('%s/99999' % BASE)
    assert missing.status_code == 404
    assert missing.get_json()['code'] == 'OMNI_PROFILE_NOT_FOUND'


def test_profile_permission_denied_and_action_permission(api):
    http, _ds, state = api
    state['user'] = {'user_id': 2, 'username': 'viewer',
                     'permissions': ['location_fulfillment_profile:read']}
    denied = http.post(BASE, json=_create_body())
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'forbidden'

    state['user'] = {'user_id': 1, 'username': 'omni_admin',
                     'permissions': ['*']}
    profile_id = http.post(BASE, json=_create_body()).get_json()['data']['id']
    state['user'] = {'user_id': 2, 'username': 'viewer',
                     'permissions': ['location_fulfillment_profile:read']}
    action_denied = http.post('%s/%s/actions/pause' % (BASE, profile_id),
                              json={'pause_reason': 'x'})
    assert action_denied.status_code == 403
    assert action_denied.get_json()['code'] == 'forbidden'
    assert action_denied.get_json()['details']['required_permission'] == \
        'location_fulfillment_profile:pause'
    # 只读用户可 GET 列表/详情
    assert http.get(BASE).status_code == 200
    assert http.get('%s/%s' % (BASE, profile_id)).status_code == 200


def test_profile_data_scope_denied(api):
    http, _ds, state = api
    profile_id = http.post(BASE, json=_create_body()).get_json()['data']['id']
    state['user'] = {'user_id': 3, 'username': 'store_manager',
                     'permissions': ['*'], 'data_scope_org_ids': [2]}
    denied_get = http.get('%s/%s' % (BASE, profile_id))
    assert denied_get.status_code == 403
    assert denied_get.get_json()['code'] == 'OMNI_DATA_SCOPE_DENIED'
    listed = http.get(BASE)
    assert listed.status_code == 200
    assert listed.get_json()['data']['total'] == 0
    allowed_create = http.post(BASE, json=_create_body(
        location_id=8, org_id=2))
    # 组织 2 在数据范围内，location 8 属于组织 2（fixture seed）→ 允许
    assert allowed_create.status_code == 201
    denied_scope = http.post(BASE, json=_create_body())
    assert denied_scope.status_code == 403
    assert denied_scope.get_json()['code'] == 'OMNI_DATA_SCOPE_DENIED'


def test_atp_and_lock_endpoints(api):
    http, ds, _state = api
    add_balance(ds, 5)
    http.post(BASE, json=_create_body())
    response = http.get('/api/v1/omni/atp',
                        query_string={'location_id': LOCATION_ID,
                                      'item_id': ITEM_ID,
                                      'channel': 'retail'})
    assert response.status_code == 200
    assert response.get_json()['data']['atp'] == 5

    compat = http.post('/api/omni/atp/query', json={
        'items': [{'location_id': LOCATION_ID, 'item_id': ITEM_ID}],
        'channel': 'retail'})
    assert compat.status_code == 200
    assert compat.get_json()['data']['total'] == 1

    locked = http.post('/api/v1/omni/locks/soft', json={
        'location_id': LOCATION_ID, 'item_id': ITEM_ID, 'qty': 2,
        'order_id': 900, 'line_id': 1})
    assert locked.status_code == 201
    reservation_id = locked.get_json()['data']['reservation']['id']
    assert http.get('/api/v1/omni/atp', query_string={
        'location_id': LOCATION_ID, 'item_id': ITEM_ID}).get_json()[
        'data']['atp'] == 3
    converted = http.post(
        '/api/v1/omni/locks/%s/convert-to-hard' % reservation_id,
        json={'fulfillment_line_id': 70})
    assert converted.status_code == 200
    assert converted.get_json()['data']['hard']['peg_type'] == 'hard'
    expired = http.post('/api/v1/omni/locks/expire', json={
        'now': '2099-01-01 00:00:00'})
    assert expired.status_code == 200

    insufficient = http.post('/api/v1/omni/locks/soft', json={
        'location_id': LOCATION_ID, 'item_id': ITEM_ID, 'qty': 99,
        'order_id': 901, 'line_id': 1})
    assert insufficient.status_code == 409
    assert insufficient.get_json()['code'] == 'ATP_INSUFFICIENT'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
