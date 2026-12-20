# -*- coding: utf-8 -*-
"""CD-4 包交付 API 测试：账本查询 + 导入 plan/apply 契约与权限映射。"""
from __future__ import annotations

import pytest
from flask import Flask

from meta.api import rule_center_api as api
from meta.services import auth_middleware as auth_mw
from meta.services import rule_package_delivery_service as delivery
from meta.services.rule_package_delivery_service import PackageDeliveryError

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


class _FakeService:
    def __init__(self):
        self.plan_calls = []
        self.apply_calls = []
        self.export_calls = []
        self.list_calls = []
        self.error = None
        self.records = {
            1: {
                'id': 1,
                'package_code': 'acme.cd4',
                'version': '1.0.0',
                'plan_hash': 'a' * 64,
                'components': [],
            },
        }

    def plan_import(self, manifest, **kwargs):
        self.plan_calls.append((manifest, kwargs))
        if self.error is not None:
            raise self.error
        return {
            'plan_hash': 'a' * 64,
            'dry_run': True,
            'applied': False,
            'write_count': 0,
            'manifest': {'internal': True},
            'baseline_manifest': {'internal': True},
            'config_plan': {'preview': {'items': []}},
        }

    def apply_import(self, manifest, **kwargs):
        self.apply_calls.append((manifest, kwargs))
        if self.error is not None:
            raise self.error
        return {
            'plan': {
                'plan_hash': 'a' * 64,
                'manifest': {'internal': True},
                'baseline_manifest': {'internal': True},
            },
            'ledger': self.records[1],
            'applied': True,
            'write_count': 1,
        }

    def export_package(self, **kwargs):
        self.export_calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return {
            'package_code': kwargs['package_code'],
            'version': kwargs['version'],
            'zip_base64': 'eA==',
            'manifest_sha256': 'a' * 64,
            'components': [],
        }

    def list_deployments(self, **kwargs):
        self.list_calls.append(kwargs)
        return list(self.records.values())

    def get_deployment(self, deployment_id):
        return self.records.get(deployment_id)


@pytest.fixture()
def fake_service():
    return _FakeService()


@pytest.fixture()
def delivery_client(monkeypatch, fake_service):
    _FakeTokenService.permissions = ['*']
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService())
    monkeypatch.setattr(
        delivery, 'get_rule_package_delivery_service',
        lambda: fake_service)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(api.rule_center_bp)
    return app.test_client()


def test_plan_endpoint_returns_plan_without_internal_manifest(
        delivery_client, fake_service):
    resp = delivery_client.post(
        '/api/v2/rules/packages/plan',
        headers=AUTH,
        json={
            'manifest': {'package_code': 'acme.cd4'},
            'tenant_id': 101,
            'env': 'staging',
            'previous_version': '1.0.0',
        },
    )
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['plan_hash'] == 'a' * 64
    assert 'manifest' not in data
    assert 'baseline_manifest' not in data
    manifest, kwargs = fake_service.plan_calls[0]
    assert manifest == {'package_code': 'acme.cd4'}
    assert kwargs['tenant_id'] == 101
    assert kwargs['env'] == 'staging'
    assert kwargs['previous_version'] == '1.0.0'


def test_plan_endpoint_validates_required_fields_and_error_mapping(
        delivery_client, fake_service):
    missing = delivery_client.post(
        '/api/v2/rules/packages/plan', headers=AUTH,
        json={'manifest': {'package_code': 'acme.cd4'}})
    assert missing.status_code == 400

    fake_service.error = PackageDeliveryError(
        'CUSTOMIZING_PACKAGE_SCOPE_DENIED', '租户未命中 scope')
    resp = delivery_client.post(
        '/api/v2/rules/packages/plan', headers=AUTH,
        json={'manifest': {'package_code': 'acme.cd4'}, 'tenant_id': 102})
    assert resp.status_code == 403
    assert resp.get_json()['success'] is False


def test_apply_endpoint_uses_current_user_and_maps_conflicts(
        delivery_client, fake_service):
    resp = delivery_client.post(
        '/api/v2/rules/packages/apply', headers=AUTH,
        json={
            'manifest': {'package_code': 'acme.cd4'},
            'tenant_id': 101,
        },
    )
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['applied'] is True
    assert 'manifest' not in data['plan']
    _, kwargs = fake_service.apply_calls[0]
    assert kwargs['operator'] == 'admin'
    assert kwargs['user_id'] == '1'
    assert kwargs['user_name'] == 'admin'

    fake_service.error = PackageDeliveryError(
        'PACKAGE_APPROVAL_REQUIRED', '缺少审批')
    denied = delivery_client.post(
        '/api/v2/rules/packages/apply', headers=AUTH,
        json={'manifest': {'package_code': 'acme.cd4'}, 'tenant_id': 101})
    assert denied.status_code == 403

    fake_service.error = PackageDeliveryError(
        'PACKAGE_LEDGER_REPLAY_CONFLICT', 'plan_hash 不一致')
    conflict = delivery_client.post(
        '/api/v2/rules/packages/apply', headers=AUTH,
        json={'manifest': {'package_code': 'acme.cd4'}, 'tenant_id': 101})
    assert conflict.status_code == 409


def test_export_endpoint_maps_required_fields_and_errors(
        delivery_client, fake_service):
    missing = delivery_client.post(
        '/api/v2/rules/packages/export', headers=AUTH,
        json={'package_code': 'acme.cd4.export', 'publisher': 'acme'})
    assert missing.status_code == 400

    resp = delivery_client.post(
        '/api/v2/rules/packages/export', headers=AUTH,
        json={
            'package_code': 'acme.cd4.export',
            'publisher': 'acme',
            'version': '1.0.0',
            'tenant_id': 101,
            'scope': ['101'],
            'component_kinds': ['type_dictionary'],
        },
    )
    assert resp.status_code == 200
    assert resp.get_json()['data']['zip_base64'] == 'eA=='
    assert fake_service.export_calls[0] == {
        'package_code': 'acme.cd4.export',
        'publisher': 'acme',
        'version': '1.0.0',
        'scope': ['101'],
        'tenant_id': 101,
        'component_kinds': ['type_dictionary'],
        'name': None,
    }

    fake_service.error = PackageDeliveryError(
        'PACKAGE_EXPORT_KIND_UNSUPPORTED', '组件暂不支持导出')
    failed = delivery_client.post(
        '/api/v2/rules/packages/export', headers=AUTH,
        json={
            'package_code': 'acme.cd4.export',
            'publisher': 'acme',
            'version': '1.0.0',
            'tenant_id': 101,
            'component_kinds': ['numbering'],
        })
    assert failed.status_code == 400


def test_deployments_list_and_detail(delivery_client, fake_service):
    listed = delivery_client.get(
        '/api/v2/rules/packages/deployments?tenant_id=101&env=staging'
        '&package_code=acme.cd4&limit=20', headers=AUTH)
    assert listed.status_code == 200
    body = listed.get_json()['data']
    assert body['total'] == 1
    assert body['items'][0]['id'] == 1
    assert fake_service.list_calls[0] == {
        'tenant_id': 101,
        'env': 'staging',
        'package_code': 'acme.cd4',
        'limit': 20,
    }

    detail = delivery_client.get(
        '/api/v2/rules/packages/deployments/1', headers=AUTH)
    assert detail.status_code == 200
    assert detail.get_json()['data']['plan_hash'] == 'a' * 64

    missing = delivery_client.get(
        '/api/v2/rules/packages/deployments/999', headers=AUTH)
    assert missing.status_code == 404
    assert missing.get_json()['code'] == 'NOT_FOUND'


def test_endpoints_require_auth_and_permission(delivery_client):
    anon = delivery_client.post(
        '/api/v2/rules/packages/plan',
        json={'manifest': {'package_code': 'acme.cd4'}, 'tenant_id': 101})
    assert anon.status_code == 401

    _FakeTokenService.permissions = []
    forbidden = delivery_client.post(
        '/api/v2/rules/packages/apply', headers=AUTH,
        json={'manifest': {'package_code': 'acme.cd4'}, 'tenant_id': 101})
    assert forbidden.status_code == 403


# --- P2 PG 兼容（批 52）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
