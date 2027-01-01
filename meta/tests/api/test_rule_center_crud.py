# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具 DDL 保留 SQLite 建表语法，兼容连接在 PG 模式自动翻译
# ALLOW_RAW_SQL: 本文件仅在用例级临时库上构造表与种子，兼容连接自动翻译
"""规则中心单条 CRUD 与 health 契约（M7-4 / R-A10）。

覆盖：
  1. GET /api/v2/rules/health 契约（items / total / finding_total / severity）；
  2. POST /api/v2/rules 按 rule_key 写草稿（configurable 来源才开放）；
  3. PUT /api/v2/rules/<rule_key> 改草稿（命中同一行，不新增）；
  4. DELETE /api/v2/rules/<rule_key> 删草稿，再次删除返回 404；
  5. 非 configurable 来源（doc_flow）返回 400；
  6. POST 缺 rule_key 返回 400。

同库隔离：写路径用用例级兼容连接临时库（DDL 由共享子集构建），不碰主库。

ALLOW_RAW_SQL: 本文件仅在 tmp_path 临时库上执行 DDL 复制与种子插入，
不读写主库，故对 raw-SQL 守卫做文件级声明放行。
"""

import os
import sys

import pytest
from flask import Flask

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, _PROJECT_ROOT)

import meta.api.rule_center_api as rule_center_api
import meta.services.auth_middleware as auth_mw
from meta.api.rule_center_api import rule_center_bp
from meta.services.rule_config_publish_service import RuleConfigPublishService
from meta.tests import test_db_support as _tds
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.integration

RULE_KEY = 'control_parameter:payment_term'

_TABLES = (
    'control_parameter_defs', 'control_parameter_values', 'line_type_assignments',
    'type_definitions', 'item_groups', 'audit_logs',
    'orgs', 'enum_types', 'number_sequences',
)


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _build_publish_service(tmp_path):
    """用例级隔离库：建最小表结构 + 一条生效的控制参数取值。"""
    conn = _tds.new_compat_conn('rule_console.db', tmp_path=tmp_path)
    create_tables(conn, list(_TABLES))
    conn.executescript(
        "INSERT INTO control_parameter_defs "
        "(id, code, name, value_type, default_value, status) "
        "VALUES (1, 'payment_term', '付款条件', 'string', 'net30', 'active');"
        "INSERT INTO control_parameter_values "
        "(id, control_parameter_id, org_id, document_type_id, line_type_id, "
        " item_group_id, specificity_rank, value, status, created_at) "
        "VALUES (10, 1, NULL, NULL, NULL, NULL, 100, 'net30', "
        "'active', '2026-01-01T00:00:00');"
    )
    conn.commit()
    ds = _tds.CompatSchemaDS(conn)
    return RuleConfigPublishService(data_source=ds)


def _install_service(monkeypatch, tmp_path):
    service = _build_publish_service(tmp_path)
    monkeypatch.setattr(
        rule_center_api, 'get_rule_config_publish_service', lambda: service)
    return service


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


class _FakeTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': 1, 'username': 'admin', 'permissions': ['*']}


class _AuthClient:
    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        method = getattr(self._inner, name)

        def wrapped(*args, **kwargs):
            headers = dict(kwargs.get('headers') or {})
            headers.setdefault('Authorization', 'Bearer test-token')
            kwargs['headers'] = headers
            return method(*args, **kwargs)

        return wrapped


class _NoDeliveryProbe:
    @staticmethod
    def get_rule_package_delivery_service():
        raise RuntimeError('package delivery sqlite probe disabled under pg')


class TestRuleCenterCrudEndpoints:
    @pytest.fixture(autouse=True)
    def _setup_client(self, request, monkeypatch):
        monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
        monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist)
        from meta.core import db_backends as _p2_db
        if _p2_db.resolve_test_backend() == _p2_db.BACKEND_PG:
            monkeypatch.setattr(
                rule_center_api, 'package_delivery', _NoDeliveryProbe)
        app = Flask(__name__)
        app.config['TESTING'] = True
        app.register_blueprint(rule_center_bp)
        request.cls.client = _AuthClient(app.test_client())

    def test_health_contract(self):
        resp = self.client.get('/api/v2/rules/health')

        assert resp.status_code == 200
        body = resp.get_json()
        assert body['success'] is True
        data = body['data']
        for key in ('items', 'total', 'finding_total', 'severity'):
            assert key in data
        assert isinstance(data['items'], list)
        assert data['total'] == len(data['items'])
        assert data['severity'] in ('error', 'warning')
        for item in data['items']:
            assert {'check_key', 'label', 'severity', 'finding_count', 'sample'} \
                <= set(item)

    def test_create_draft_from_rule_key(self, tmp_path, monkeypatch):
        _install_service(monkeypatch, tmp_path)

        resp = self.client.post('/api/v2/rules', json={
            'rule_key': RULE_KEY,
            'value': 'net60',
        })

        assert resp.status_code == 200
        data = resp.get_json()['data']
        assert data['rule_key'] == RULE_KEY
        assert data['target'] == 'control_parameter_value'
        assert data['status'] == 'draft'
        assert isinstance(data['id'], int)
        assert data['row']['value'] == 'net60'

    def test_update_draft_keeps_same_row(self, tmp_path, monkeypatch):
        _install_service(monkeypatch, tmp_path)

        created = self.client.post('/api/v2/rules', json={
            'rule_key': RULE_KEY,
            'value': 'net60',
        }).get_json()['data']

        resp = self.client.put(f'/api/v2/rules/{RULE_KEY}', json={
            'value': 'net90',
        })

        assert resp.status_code == 200
        data = resp.get_json()['data']
        assert data['id'] == created['id']
        assert data['status'] == 'draft'
        assert data['row']['value'] == 'net90'

    def test_discard_draft_then_not_found(self, tmp_path, monkeypatch):
        _install_service(monkeypatch, tmp_path)

        self.client.post('/api/v2/rules', json={
            'rule_key': RULE_KEY,
            'value': 'net60',
        })

        resp = self.client.delete(f'/api/v2/rules/{RULE_KEY}')
        assert resp.status_code == 200
        data = resp.get_json()['data']
        assert data['rule_key'] == RULE_KEY
        assert data['status'] == 'discarded'

        resp = self.client.delete(f'/api/v2/rules/{RULE_KEY}')
        assert resp.status_code == 404
        assert resp.get_json()['code'] == 'NOT_FOUND'

    def test_non_configurable_source_rejected(self, tmp_path, monkeypatch):
        _install_service(monkeypatch, tmp_path)

        resp = self.client.post('/api/v2/rules', json={
            'rule_key': 'doc_flow:SO',
            'value': 'x',
        })

        assert resp.status_code == 400
        body = resp.get_json()
        assert body['success'] is False
        assert body['code'] == 'RULE_CONFIG_INVALID'

    def test_create_without_rule_key_400(self):
        resp = self.client.post('/api/v2/rules', json={'value': 'x'})

        assert resp.status_code == 400
        body = resp.get_json()
        assert body['success'] is False
        assert 'rule_key' in body['message']