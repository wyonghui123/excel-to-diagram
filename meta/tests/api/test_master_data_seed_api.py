# -*- coding: utf-8 -*-
"""AI-L4r 种子导入 API 测试：plan/apply/账本 + master_data:* 权限 + 错误映射。"""
from __future__ import annotations

import pytest
from flask import Flask

from meta.api import rule_center_api as api
from meta.services import auth_middleware as auth_mw
from meta.services import master_data_seed_service as seed_service
from meta.services.master_data_seed_service import MasterDataSeedError

pytestmark = pytest.mark.unit

AUTH = {'Authorization': 'Bearer test-token',
        'Content-Type': 'application/json'}


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


class _FakeTokenService:
    permissions = ['*']

    @staticmethod
    def verify_token(token):
        return {
            'user_id': '1',
            'username': 'admin',
            'token_version': 0,
            'permissions': list(_FakeTokenService.permissions),
        }


class _FakeSeedService:
    def __init__(self):
        self.plan_calls = []
        self.apply_calls = []
        self.list_calls = []
        self.error = None
        self.records = {
            7: {
                'id': 7,
                'tenant_id': 101,
                'env': 'staging',
                'seed_code': 'acme.rating_levels',
                'version': '1.0.0',
                'status': 'applied',
                'result': {'items': []},
            },
        }

    def plan_import(self, manifest, rows, **kwargs):
        self.plan_calls.append((manifest, rows, kwargs))
        if self.error is not None:
            raise self.error
        return {
            'seed_code': 'acme.rating_levels',
            'version': '1.0.0',
            'plan_hash': 'a' * 64,
            'dry_run': True,
            'applied': False,
            'write_count': 0,
            'approval_env': 'APPROVED_SEED_APPLY',
            'items': [],
            'errors': [],
            'digest': {'internal': True},
        }

    def apply_import(self, manifest, rows, **kwargs):
        self.apply_calls.append((manifest, rows, kwargs))
        if self.error is not None:
            raise self.error
        return {
            'plan': {'plan_hash': 'a' * 64, 'digest': {'internal': True}},
            'ledger': self.records[7],
            'applied': True,
            'write_count': 1,
            'idempotent': False,
            'digest': {'internal': True},
        }

    def list_deployments(self, **kwargs):
        self.list_calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return list(self.records.values())

    def get_deployment(self, deployment_id):
        if self.error is not None:
            raise self.error
        return self.records.get(deployment_id)


@pytest.fixture()
def fake_seed_service():
    return _FakeSeedService()


@pytest.fixture()
def seed_client(monkeypatch, fake_seed_service):
    _FakeTokenService.permissions = ['*']
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService())
    monkeypatch.setattr(
        seed_service, 'get_master_data_seed_service',
        lambda: fake_seed_service)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(api.rule_center_bp)
    return app.test_client()


def _payload():
    return {
        'manifest': {
            'seed_code': 'acme.rating_levels',
            'version': '1.0.0',
            'business_object': 'rating_scale_level',
            'scope': '*',
            'business_key_fields': ['scale_id', 'score'],
        },
        'rows': [{'scale_id': 1, 'score': 1.0, 'label': 'A'}],
        'tenant_id': 101,
        'env': 'staging',
    }


def test_seed_plan_and_apply_strip_internal_digest(
        seed_client, fake_seed_service):
    plan_resp = seed_client.post(
        '/api/v2/rules/seeds/plan', headers=AUTH, json=_payload())
    assert plan_resp.status_code == 201 or plan_resp.status_code == 200
    plan_data = plan_resp.get_json()['data']
    assert plan_data['plan_hash'] == 'a' * 64
    assert plan_data['approval_env'] == 'APPROVED_SEED_APPLY'
    assert 'digest' not in plan_data
    manifest, rows, kwargs = fake_seed_service.plan_calls[0]
    assert manifest['seed_code'] == 'acme.rating_levels'
    assert len(rows) == 1
    assert kwargs['tenant_id'] == 101
    assert kwargs['env'] == 'staging'

    apply_resp = seed_client.post(
        '/api/v2/rules/seeds/apply', headers=AUTH, json=_payload())
    assert apply_resp.status_code == 201 or apply_resp.status_code == 200
    apply_data = apply_resp.get_json()['data']
    assert apply_data['applied'] is True
    assert apply_data['ledger']['id'] == 7
    assert 'digest' not in apply_data
    assert 'digest' not in apply_data['plan']
    _, _, apply_kwargs = fake_seed_service.apply_calls[0]
    assert apply_kwargs['operator'] == 'admin'
    assert apply_kwargs['user_id'] == '1'


def test_seed_ledger_list_and_detail(seed_client, fake_seed_service):
    resp = seed_client.get(
        '/api/v2/rules/seeds/deployments?tenant_id=101&env=staging',
        headers=AUTH)
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['total'] == 1
    assert fake_seed_service.list_calls[0]['tenant_id'] == 101
    assert fake_seed_service.list_calls[0]['env'] == 'staging'

    detail = seed_client.get(
        '/api/v2/rules/seeds/deployments/7', headers=AUTH)
    assert detail.status_code == 200
    assert detail.get_json()['data']['seed_code'] == 'acme.rating_levels'

    missing = seed_client.get(
        '/api/v2/rules/seeds/deployments/999', headers=AUTH)
    assert missing.status_code == 404


def test_seed_payload_validation(seed_client):
    resp = seed_client.post(
        '/api/v2/rules/seeds/plan', headers=AUTH,
        json={'manifest': {}, 'tenant_id': 101})
    assert resp.status_code == 400
    resp2 = seed_client.post(
        '/api/v2/rules/seeds/plan', headers=AUTH,
        json={**_payload(), 'rows': {'bad': True}})
    assert resp2.status_code == 400


def test_seed_error_mapping(seed_client, fake_seed_service):
    for code, status in (
        ('SEED_APPROVAL_REQUIRED', 403),
        ('SEED_REVERT_APPROVAL_REQUIRED', 403),
        ('SEED_SCOPE_DENIED', 403),
        ('SEED_LEDGER_NOT_FOUND', 404),
        ('SEED_LEDGER_REPLAY_CONFLICT', 409),
        ('SEED_HASH_MISMATCH', 409),
        ('SEED_LEDGER_INVALID', 400),
    ):
        fake_seed_service.error = MasterDataSeedError(code, 'boom')
        resp = seed_client.post(
            '/api/v2/rules/seeds/plan', headers=AUTH, json=_payload())
        assert resp.status_code == status, code


def test_seed_permissions_required(seed_client, fake_seed_service):
    _FakeTokenService.permissions = []
    denied_plan = seed_client.post(
        '/api/v2/rules/seeds/plan', headers=AUTH, json=_payload())
    assert denied_plan.status_code == 403
    denied_list = seed_client.get(
        '/api/v2/rules/seeds/deployments', headers=AUTH)
    assert denied_list.status_code == 403

    _FakeTokenService.permissions = ['master_data:read']
    assert seed_client.post(
        '/api/v2/rules/seeds/plan', headers=AUTH,
        json=_payload()).status_code in (200, 201)
    denied_apply = seed_client.post(
        '/api/v2/rules/seeds/apply', headers=AUTH, json=_payload())
    assert denied_apply.status_code == 403

    _FakeTokenService.permissions = ['master_data:write']
    allowed_apply = seed_client.post(
        '/api/v2/rules/seeds/apply', headers=AUTH, json=_payload())
    assert allowed_apply.status_code in (200, 201)


def test_seed_apply_rejects_client_forged_approval_fields(
        seed_client, fake_seed_service):
    for field in ('approval_env', 'approval', 'approved_env'):
        resp = seed_client.post(
            '/api/v2/rules/seeds/apply', headers=AUTH,
            json={**_payload(), field: {'APPROVED_SEED_APPLY': '1'}})
        assert resp.status_code == 400
        assert resp.get_json()['code'] == 'data_invalid'
    assert fake_seed_service.apply_calls == []

# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
