# -*- coding: utf-8 -*-
"""[2026-12-04] CRM 线索转化 API 冒烟：统一响应 + 权限 + 幂等 + 错误映射。

运行: python d:\\filework\\test.py --file meta/tests/api/test_crm_lead_convert_api.py
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest  # noqa: E402

from meta.api import crm_lead_api  # noqa: E402
from meta.services import auth_middleware as auth_mw  # noqa: E402
from meta.tests.shared.crm_p0_support import (  # noqa: E402
    SqliteDS,
    insert_lead,
    new_connection,
    seed_customer,
)

AUTH = {'Authorization': 'Bearer test-token', 'Content-Type': 'application/json'}


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


class _FakeTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': '1', 'username': 'admin', 'token_version': 0,
                'permissions': ['*']}


@pytest.fixture()
def api(monkeypatch):
    from flask import Flask
    conn = new_connection()
    seed_customer(conn, name='API 客户')
    ds = SqliteDS(conn)
    crm_lead_api.init_service(ds)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(crm_lead_api.crm_lead_bp)
    yield app.test_client(), conn
    crm_lead_api._service = None
    conn.close()


def test_convert_ok_and_idempotent(api):
    client, conn = api
    lead_id = insert_lead(conn)

    resp = client.post('/api/v1/crm/leads/%d/convert' % lead_id,
                       json={}, headers=AUTH)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body['success'] is True
    assert body['data']['already_converted'] is False
    assert body['data']['account_id']

    again = client.post('/api/v1/crm/leads/%d/convert' % lead_id,
                        json={}, headers=AUTH)
    assert again.status_code == 200
    assert again.get_json()['data']['already_converted'] is True


def test_convert_not_qualified_conflict(api):
    client, conn = api
    lead_id = insert_lead(conn, status='following')

    resp = client.post('/api/v1/crm/leads/%d/convert' % lead_id,
                       json={}, headers=AUTH)
    assert resp.status_code == 409
    body = resp.get_json()
    assert body['success'] is False
    assert body['code'] == 'CRM_LEAD_STATE_INVALID'


def test_convert_missing_lead_404(api):
    client, _ = api
    resp = client.post('/api/v1/crm/leads/99999/convert', json={}, headers=AUTH)
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'CRM_LEAD_NOT_FOUND'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield