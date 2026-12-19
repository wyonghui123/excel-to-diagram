# ALLOW_RAW_SQL: O4-T2 会员 API 测试需直建扩展表并校验明文/脱敏与副作用
# -*- coding: utf-8 -*-
"""O4-T2 会员 OneID API 测试：路由 / 权限 / 错误码 / 脱敏。"""
from __future__ import annotations

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.member_api import init_services, member_bp  # noqa: E402
from meta.migrations import v593__omni_member_metadata as v593  # noqa: E402
from meta.migrations import v595__omni_member_attribution as v595  # noqa: E402
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.omni.omni_fixtures import build_omni_conn  # noqa: E402

AUTH = {'HTTP_AUTHORIZATION': 'Bearer member-test-token'}
BASE = '/api/member'

MEMBER_EXT_DDL = """
CREATE TABLE IF NOT EXISTS parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(200) NOT NULL,
    party_type VARCHAR(30) NOT NULL DEFAULT 'person',
    source VARCHAR(50),
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS person_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER NOT NULL,
    mobile VARCHAR(50),
    email VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    created_at VARCHAR(30),
    created_by VARCHAR(50),
    updated_by VARCHAR(50)
);
"""


@pytest.fixture
def api(monkeypatch):
    conn, ds = build_omni_conn(shared_profile=False)
    conn.executescript(MEMBER_EXT_DDL)
    v593.migrate_conn(conn)
    v595.migrate_conn(conn)
    state = {
        'user': {
            'user_id': 1, 'id': 1, 'username': 'member_admin',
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
    app.register_blueprint(member_bp)
    http = app.test_client()
    http.environ_base.update(AUTH)
    return http, conn, ds, state


def _register(http, phone='13800138070', name='API会员', **extra):
    body = {'phone': phone, 'name': name}
    body.update(extra)
    return http.post('%s/accounts' % BASE, json=body)


def test_register_get_and_conflict(api):
    http, conn, _ds, _state = api
    created = _register(http, phone='138-0013-8070', register_channel='web')
    assert created.status_code == 201
    payload = created.get_json()
    assert payload['success'] is True
    account = payload['data']
    assert account['primary_phone'] == '138****8070'
    assert account['identity_count'] == 1
    assert '13800138070' not in str(account)

    raw = conn.execute(
        'SELECT primary_phone FROM member_accounts WHERE id=?',
        (account['id'],)).fetchone()
    assert raw[0] == '+8613800138070'

    fetched = http.get('%s/accounts/%s' % (BASE, account['id']))
    assert fetched.status_code == 200
    assert fetched.get_json()['data']['member_no'] == account['member_no']

    missing = http.get('%s/accounts/999999' % BASE)
    assert missing.status_code == 404
    assert missing.get_json()['code'] == 'MEMBER_ACCOUNT_NOT_FOUND'

    dup = _register(http, phone='13800138070', name='重复')
    assert dup.status_code == 409
    err = dup.get_json()
    assert err['code'] == 'MEMBER_IDENTITY_CONFLICT'
    assert err['details']['existing_member_id'] == account['id']
    assert err['details']['suggested_merge']['requires_merge'] is True

    bad = _register(http, phone='12345', name='坏号码')
    assert bad.status_code == 400
    assert bad.get_json()['code'] == 'MEMBER_PHONE_INVALID'


def test_bind_rebind_and_unbind_endpoints(api):
    http, _conn, _ds, _state = api
    m1 = _register(http, phone='13800138071', name='甲').get_json()['data']
    m2 = _register(http, phone='13800138072', name='乙').get_json()['data']

    bound = http.post('%s/identities/bind' % BASE, json={
        'member_id': m1['id'], 'identity_type': 'phone',
        'identity_value': '13900139071', 'channel': 'global',
    })
    assert bound.status_code == 201
    assert bound.get_json()['data']['idempotent'] is False
    identity_id = bound.get_json()['data']['identity']['id']
    again = http.post('%s/identities/bind' % BASE, json={
        'member_id': m1['id'], 'identity_type': 'phone',
        'identity_value': '13900139071', 'channel': 'global',
    })
    assert again.status_code == 201
    assert again.get_json()['data']['idempotent'] is True

    conflict = http.post('%s/identities/bind' % BASE, json={
        'member_id': m2['id'], 'identity_type': 'phone',
        'identity_value': '13900139071', 'channel': 'global',
    })
    assert conflict.status_code == 409
    assert conflict.get_json()['code'] == 'MEMBER_IDENTITY_CONFLICT'
    assert conflict.get_json()['details']['suggested_merge'][
        'source_member_id'] == m1['id']

    unsupported = http.post('%s/identities/bind' % BASE, json={
        'member_id': m1['id'], 'identity_type': 'openid',
        'identity_value': 'openid-api-1', 'channel': 'taobao',
        'shop_id': 1,
    })
    assert unsupported.status_code == 400
    assert unsupported.get_json()['code'] == \
        'MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED'

    # 解绑：缺 identity_id / 错会员 / 缺理由 / 成功
    missing_id = http.post(
        '%s/accounts/%s/unbind-identity' % (BASE, m1['id']), json={})
    assert missing_id.status_code == 400
    assert missing_id.get_json()['code'] == 'MEMBER_IDENTITY_REQUIRED'
    wrong_owner = http.post(
        '%s/accounts/%s/unbind-identity' % (BASE, m2['id']),
        json={'identity_id': identity_id, 'reason': 'x'})
    assert wrong_owner.status_code == 404
    assert wrong_owner.get_json()['code'] == 'MEMBER_IDENTITY_NOT_FOUND'
    no_reason = http.post(
        '%s/accounts/%s/unbind-identity' % (BASE, m1['id']),
        json={'identity_id': identity_id})
    assert no_reason.status_code == 400
    assert no_reason.get_json()['code'] == 'MEMBER_UNBIND_REASON_REQUIRED'
    unbound = http.post(
        '%s/accounts/%s/unbind-identity' % (BASE, m1['id']),
        json={'identity_id': identity_id, 'reason': '接口解绑'})
    assert unbound.status_code == 200
    assert unbound.get_json()['data']['identity']['status'] == 'unbound'

    # 换绑主手机号
    m2_primary = m2['identities'][0]['id']
    rebound = http.post(
        '%s/identities/%s/rebind' % (BASE, m2_primary),
        json={'identity_value': '13700137072', 'reason': '换号'})
    assert rebound.status_code == 200
    data = rebound.get_json()['data']
    assert data['old_identity_id'] == m2_primary
    assert data['identity']['identity_value_mask'] == '137****7072'

    # 权限不足
    _state['user']['permissions'] = ['member_account:read']
    forbidden = http.post('%s/accounts' % BASE, json={
        'phone': '13800138073', 'name': '无权'})
    assert forbidden.status_code == 403
    assert forbidden.get_json()['code'] == 'forbidden'


def test_merge_unmerge_and_status_endpoints(api):
    http, _conn, _ds, _state = api
    source = _register(http, phone='13800138081', name='来源').get_json()['data']
    target = _register(http, phone='13800138082', name='保留').get_json()['data']
    s_id, t_id = source['id'], target['id']

    merged = http.post('%s/accounts/%s/merge' % (BASE, s_id), json={
        'target_member_id': t_id, 'reason': '重复注册'})
    assert merged.status_code == 200
    data = merged.get_json()['data']
    assert data['id'] == t_id
    assert data['identity_count'] == 2
    assert data['idempotent'] is False

    repeat = http.post('%s/accounts/%s/merge' % (BASE, s_id), json={
        'target_member_id': t_id, 'reason': '重复提交'})
    assert repeat.status_code == 200
    assert repeat.get_json()['data']['idempotent'] is True

    no_reason = http.post('%s/accounts/%s/merge' % (BASE, s_id), json={
        'target_member_id': t_id})
    assert no_reason.status_code == 400
    assert no_reason.get_json()['code'] == 'MEMBER_MERGE_REASON_REQUIRED'

    unmerged = http.post(
        '%s/accounts/%s/unmerge' % (BASE, s_id), json={'reason': '还原'})
    assert unmerged.status_code == 200
    restored = unmerged.get_json()['data']
    assert restored['status'] == 'active'
    assert restored['merged_into_member_id'] is None

    not_merged = http.post('%s/accounts/%s/unmerge' % (BASE, s_id), json={})
    assert not_merged.status_code == 409
    assert not_merged.get_json()['code'] == 'MEMBER_NOT_MERGED'

    frozen = http.post('%s/accounts/%s/status' % (BASE, t_id), json={
        'status': 'frozen', 'reason': '风控'})
    assert frozen.status_code == 200
    assert frozen.get_json()['data']['status'] == 'frozen'
    bad_transition = http.post('%s/accounts/%s/status' % (BASE, t_id), json={
        'status': 'frozen'})
    assert bad_transition.status_code == 409
    assert bad_transition.get_json()['code'] == \
        'MEMBER_STATUS_TRANSITION_INVALID'


def test_ledger_and_recompute_endpoints(api):
    http, _conn, _ds, state = api
    member = _register(http, phone='13800138091', name='账本会员').get_json()['data']
    mid = member['id']

    posted = http.post('%s/ledger/entries' % BASE, json={
        'member_id': mid, 'change_type': 'earn', 'points_delta': 120,
        'growth_delta': 80, 'biz_key': 'api:earn:1',
    })
    assert posted.status_code == 201
    data = posted.get_json()['data']
    assert data['balance']['points_balance'] == 120.0

    repeat = http.post('%s/ledger/entries' % BASE, json={
        'member_id': mid, 'change_type': 'earn', 'points_delta': 120,
        'growth_delta': 80, 'biz_key': 'api:earn:1',
    })
    assert repeat.status_code == 200
    assert repeat.get_json()['data']['idempotent'] is True

    insufficient = http.post('%s/ledger/entries' % BASE, json={
        'member_id': mid, 'change_type': 'redeem', 'points_delta': -999,
        'biz_key': 'api:redeem:bad',
    })
    assert insufficient.status_code == 409
    assert insufficient.get_json()['code'] == 'MEMBER_POINTS_INSUFFICIENT'

    listed = http.get('%s/accounts/%s/ledger' % (BASE, mid))
    assert listed.status_code == 200
    entries = listed.get_json()['data']['entries']
    assert len(entries) == 1
    assert entries[0]['biz_key'] == 'api:earn:1'

    recomputed = http.post('%s/accounts/%s/recompute' % (BASE, mid), json={})
    assert recomputed.status_code == 200
    assert recomputed.get_json()['data']['changed'] is False

    state['user']['permissions'] = ['member_account:read']
    forbidden = http.post('%s/ledger/entries' % BASE, json={
        'member_id': mid, 'change_type': 'earn', 'points_delta': 10,
        'biz_key': 'api:earn:2'})
    assert forbidden.status_code == 403


def test_consent_endpoints(api):
    http, conn, _ds, state = api
    member = _register(http, phone='13800138095', name='授权会员').get_json()['data']
    mid = member['id']

    granted = http.post('%s/consents' % BASE, json={
        'member_id': mid, 'consent_type': 'marketing_sms',
        'channel': 'global', 'policy_version': 'v1.0'})
    assert granted.status_code == 200
    data = granted.get_json()['data']
    assert data['status'] == 'granted'
    assert data['consent_type'] == 'marketing_sms'

    repeat = http.post('%s/consents' % BASE, json={
        'member_id': mid, 'consent_type': 'marketing_sms',
        'channel': 'global', 'policy_version': 'v1.0'})
    assert repeat.status_code == 200
    assert repeat.get_json()['data']['idempotent'] is True

    listed = http.get('%s/accounts/%s/consents' % (BASE, mid))
    assert listed.status_code == 200
    assert len(listed.get_json()['data']['consents']) == 1

    revoked = http.post('%s/consents' % BASE, json={
        'member_id': mid, 'consent_type': 'marketing_sms',
        'channel': 'global', 'policy_version': 'v1.0', 'status': 'revoked'})
    assert revoked.status_code == 200
    assert revoked.get_json()['data']['status'] == 'revoked'
    row = conn.execute(
        'SELECT status FROM member_consents WHERE member_id = ?', (mid,)
    ).fetchone()
    assert row[0] == 'revoked'

    invalid = http.post('%s/consents' % BASE, json={
        'member_id': mid, 'consent_type': 'bad_type',
        'policy_version': 'v1.0'})
    assert invalid.status_code == 400
    assert invalid.get_json()['code'] == 'MEMBER_CONSENT_TYPE_INVALID'

    state['user']['permissions'] = ['member_account:read']
    forbidden = http.post('%s/consents' % BASE, json={
        'member_id': mid, 'consent_type': 'privacy_policy',
        'policy_version': 'v1.0'})
    assert forbidden.status_code == 403


def test_attribution_endpoints(api):
    http, _conn, _ds, state = api
    member = _register(http, phone='13800138120', name='归属API').get_json()['data']
    base = '%s/accounts/%s/attribution' % (BASE, member['id'])

    created = http.post(base, json={
        'action': 'bind', 'shop_id': 7, 'channel': 'pos',
        'staff_ref': 'S001', 'biz_key': 'attr:api:bind:1'})
    assert created.status_code == 201
    bound = created.get_json()['data']
    assert bound['action'] == 'bind'
    assert bound['idempotent'] is False
    assert bound['shop_id'] == 7

    repeat = http.post(base, json={
        'action': 'bind', 'shop_id': 7, 'channel': 'pos',
        'biz_key': 'attr:api:bind:1'})
    assert repeat.status_code == 200
    assert repeat.get_json()['data']['idempotent'] is True

    conflict = http.post(base, json={
        'action': 'bind', 'shop_id': 8, 'channel': 'pos',
        'biz_key': 'attr:api:bind:2'})
    assert conflict.status_code == 409
    assert conflict.get_json()['code'] == 'MEMBER_ATTRIBUTION_ALREADY_BOUND'
    assert conflict.get_json()['details']['current_attribution']['shop_id'] == 7

    missing_reason = http.post(base, json={
        'action': 'rebind', 'shop_id': 8, 'biz_key': 'attr:api:rebind:1'})
    assert missing_reason.status_code == 400
    assert missing_reason.get_json()['code'] == \
        'MEMBER_ATTRIBUTION_REASON_REQUIRED'

    rebound = http.post(base, json={
        'action': 'rebind', 'shop_id': 8, 'channel': 'pos',
        'reason': '调店', 'biz_key': 'attr:api:rebind:1'})
    assert rebound.status_code == 201
    assert rebound.get_json()['data']['shop_id'] == 8

    listed = http.get(base)
    assert listed.status_code == 200
    data = listed.get_json()['data']
    assert data['total'] == 2
    assert data['items'][0]['action'] == 'rebind'
    assert data['current_attribution']['shop_id'] == 8

    state['user']['permissions'] = ['member_attribution:read']
    denied_post = http.post(base, json={
        'action': 'release', 'reason': '无权', 'biz_key': 'attr:api:release:1'})
    assert denied_post.status_code == 403
    assert denied_post.get_json()['code'] == 'forbidden'
    allowed_get = http.get(base)
    assert allowed_get.status_code == 200
    assert allowed_get.get_json()['data']['total'] == 2


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
