# ALLOW_RAW_SQL: M1 识别 API 测试需在内存库自建会员最小扩展表并迁移 v593/v595
# -*- coding: utf-8 -*-
"""M1 会员识别 API 测试（MP-T14）：POST /api/member/resolve 权限 / 错误码 / 脱敏。"""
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

AUTH = {'HTTP_AUTHORIZATION': 'Bearer member-resolve-token'}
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
            'user_id': 1, 'id': 1, 'username': 'member_resolver',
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


def _register(http, phone='13800138301', name='识别接口会员', **extra):
    body = {'phone': phone, 'name': name}
    body.update(extra)
    return http.post('%s/accounts' % BASE, json=body)


def test_resolve_api_permission_errors_and_masking(api):
    http, _conn, _ds, state = api
    account = _register(http, phone='13800138301', name='接口会员').get_json()['data']
    mid = account['id']

    state['user']['permissions'] = ['member_account:read']
    forbidden = http.post('%s/resolve' % BASE, json={
        'identifier_type': 'member_no', 'identifier': account['member_no']})
    assert forbidden.status_code == 403
    assert forbidden.get_json()['code'] == 'forbidden'

    state['user']['permissions'] = ['member_account:resolve']
    ok = http.post('%s/resolve' % BASE, json={
        'identifier_type': 'member_no', 'identifier': account['member_no']})
    assert ok.status_code == 200
    data = ok.get_json()['data']
    assert data['found'] is True and data['usable'] is True
    assert data['member']['id'] == mid
    assert data['member']['primary_phone_mask'] == '138****8301'
    assert '13800138301' not in str(data)

    missing = http.post('%s/resolve' % BASE, json={
        'identifier_type': 'member_no', 'identifier': 'M-NOT-EXIST'})
    assert missing.status_code == 404
    assert missing.get_json()['code'] == 'MEMBER_RESOLVE_NOT_FOUND'

    bad_type = http.post('%s/resolve' % BASE, json={
        'identifier_type': 'email', 'identifier': 'a@b.c'})
    assert bad_type.status_code == 400
    assert bad_type.get_json()['code'] == 'MEMBER_RESOLVE_IDENTIFIER_TYPE_INVALID'

    state['user']['permissions'] = ['*']
    closed = http.post('%s/accounts/%s/status' % (BASE, mid), json={
        'status': 'closed', 'reason': '注销'})
    assert closed.status_code == 200
    not_active = http.post('%s/resolve' % BASE, json={
        'identifier_type': 'member_no', 'identifier': account['member_no']})
    assert not_active.status_code == 409
    assert not_active.get_json()['code'] == 'MEMBER_ACCOUNT_NOT_ACTIVE'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
