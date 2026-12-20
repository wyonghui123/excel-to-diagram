# -*- coding: utf-8 -*-
"""AI-L6r 扩展包安装态 API 测试：查询/回滚/卸载 + 错误映射 + 参数透传。"""
from __future__ import annotations

import pytest
from flask import Flask

from meta.api import rule_center_api as api
from meta.services import auth_middleware as auth_mw
from meta.services import rule_package_delivery_service as package_delivery
from meta.services.rule_package_delivery_service import (
    PACKAGE_INSTALLATION_NOT_FOUND,
    PACKAGE_PUSH_NOT_ALLOWED,
    PackageDeliveryError,
)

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
            'permissions': ['*'],
        }


class _FakePackageService:
    def __init__(self):
        self.plan_calls = []
        self.apply_calls = []
        self.rollback_calls = []
        self.uninstall_calls = []
        self.error = None
        self.forwarded = False
        self.installations = {
            5: {
                'id': 5,
                'tenant_id': 101,
                'package_code': 'acme.industry.erp',
                'installed_version': '1.0.0',
                'status': 'installed',
                'managed_json': '{}',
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
        }

    def apply_import(self, manifest, **kwargs):
        self.apply_calls.append((manifest, kwargs))
        if self.error is not None:
            raise self.error
        return {
            'ledger': {'id': 9},
            'applied': True,
            'write_count': 1,
            'manifest': {'internal': True},
            'baseline_manifest': {'internal': True},
        }

    def list_installations(self, **kwargs):
        if self.error is not None:
            raise self.error
        return list(self.installations.values())

    def get_installation(self, installation_id):
        if self.error is not None:
            raise self.error
        return self.installations.get(installation_id)

    def rollback_installation(self, deployment_id, **kwargs):
        self.rollback_calls.append((deployment_id, kwargs))
        if self.error is not None:
            raise self.error
        return {'rolled_back': True, 'ledger': {'id': deployment_id},
                'installation': self.installations[5]}

    def uninstall_installation(self, installation_id, **kwargs):
        self.uninstall_calls.append((installation_id, kwargs))
        if self.error is not None:
            raise self.error
        return {'uninstalled': True, 'installation': self.installations[5]}


@pytest.fixture()
def fake_package_service():
    return _FakePackageService()


@pytest.fixture()
def package_client(monkeypatch, fake_package_service):
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService())
    monkeypatch.setattr(
        package_delivery, 'get_rule_package_delivery_service',
        lambda: fake_package_service)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(api.rule_center_bp)
    return app.test_client()


def test_plan_apply_forward_extension_params(package_client, fake_package_service):
    resp = package_client.post(
        '/api/v2/rules/packages/plan', headers=AUTH,
        json={
            'manifest': {'package_code': 'acme.industry.erp'},
            'tenant_id': 101,
            'code_release_id': 'rel-1',
            'lifecycle_state': 'deprecated',
            'platform_version': '1.2.0',
        })
    assert resp.status_code in (200, 201)
    data = resp.get_json()['data']
    assert 'manifest' not in data
    _, kwargs = fake_package_service.plan_calls[0]
    assert kwargs['code_release_id'] == 'rel-1'
    assert kwargs['lifecycle_state'] == 'deprecated'
    assert kwargs['platform_version'] == '1.2.0'

    apply_resp = package_client.post(
        '/api/v2/rules/packages/apply', headers=AUTH,
        json={
            'manifest': {'package_code': 'acme.industry.erp'},
            'tenant_id': 101,
            'code_release_id': 'rel-1',
        })
    assert apply_resp.status_code in (200, 201)
    _, apply_kwargs = fake_package_service.apply_calls[0]
    assert apply_kwargs['code_release_id'] == 'rel-1'
    assert apply_kwargs['operator'] == 'admin'


def test_installation_list_detail_and_not_found(
        package_client, fake_package_service):
    resp = package_client.get(
        '/api/v2/rules/packages/installations?tenant_id=101', headers=AUTH)
    assert resp.status_code == 200
    assert resp.get_json()['data']['total'] == 1

    detail = package_client.get(
        '/api/v2/rules/packages/installations/5', headers=AUTH)
    assert detail.status_code == 200
    assert detail.get_json()['data']['status'] == 'installed'
    missing = package_client.get(
        '/api/v2/rules/packages/installations/999', headers=AUTH)
    assert missing.status_code == 404


def test_rollback_and_uninstall_endpoints(
        package_client, fake_package_service):
    resp = package_client.post(
        '/api/v2/rules/packages/installations/9/rollback', headers=AUTH,
        json={
            'tenant_id': 101,
            'revert_requests': [['type_dictionary', 'type_definition', ['X']]],
            'approved_reverts': [
                ['type_dictionary', 'type_definition', ['X']]],
        })
    assert resp.status_code in (200, 201)
    assert resp.get_json()['data']['rolled_back'] is True
    deployment_id, kwargs = fake_package_service.rollback_calls[0]
    assert deployment_id == 9
    assert kwargs['tenant_id'] == 101
    assert kwargs['operator'] == 'admin'
    assert len(kwargs['revert_requests']) == 1

    un_resp = package_client.post(
        '/api/v2/rules/packages/installations/5/uninstall', headers=AUTH,
        json={'tenant_id': 101})
    assert un_resp.status_code in (200, 201)
    assert un_resp.get_json()['data']['uninstalled'] is True
    installation_id, _ = fake_package_service.uninstall_calls[0]
    assert installation_id == 5


def test_error_status_mapping(package_client, fake_package_service):
    fake_package_service.error = PackageDeliveryError(
        PACKAGE_INSTALLATION_NOT_FOUND, '安装态不存在')
    resp = package_client.get(
        '/api/v2/rules/packages/installations/5', headers=AUTH)
    assert resp.status_code == 404
    fake_package_service.error = PackageDeliveryError(
        PACKAGE_PUSH_NOT_ALLOWED, 'push 白名单外组件')
    resp2 = package_client.post(
        '/api/v2/rules/packages/plan', headers=AUTH,
        json={'manifest': {}, 'tenant_id': 101})
    assert resp2.status_code == 403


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
