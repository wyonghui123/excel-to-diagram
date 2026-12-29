# -*- coding: utf-8 -*-
"""物料结构 effectivity 解析 API 契约测试。

依据: docs/specs/spec-plm-config-effectivity-mbom-recon-2026-12-06.md
      FR-D5-01 / FR-D5-02 / IF-001 / §9.3.3
      meta/api/item_structure_effectivity_api.py

只测契约：鉴权、参数透传、HTTP 状态映射与统一响应形状；判定逻辑由
`meta/tests/unit/test_item_structure_effectivity_resolver.py` 覆盖。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

import meta.api.item_structure_effectivity_api as eff_api
import meta.services.auth_middleware as auth_mw
from meta.services.item_structure_effectivity_resolver import (
    CODE_AMBIGUOUS,
    CODE_CONTEXT_INVALID,
    CODE_RANGE_OVERLAP,
    EffectivityError,
)

AUTH = {"Authorization": "Bearer test-token", "Content-Type": "application/json"}


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


class _FakeTokenService:
    @staticmethod
    def verify_token(token):
        return {"user_id": "1", "username": "admin", "token_version": 0,
                "permissions": ["*"]}


class _FakeResolver:
    def __init__(self):
        self.calls = []
        self.error = None

    def resolve_structure(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return {
            'structure_id': 10,
            'item_id': 1,
            'usage': 'production',
            'alternative_no': 1,
            'revision': 'A',
            'status': 'active',
            'valid_from': '2026-01-01',
            'valid_to': None,
            'as_of': kwargs.get('as_of') or '2026-12-29',
            'effectivity_context': {'as_of': kwargs.get('as_of') or '2026-12-29'},
            'line_count': 1,
            'included_count': 1,
            'excluded_count': 0,
            'lines': [{'line_id': 1, 'line_no': 1, 'included': True,
                       'reason_code': None, 'matched_window': None,
                       'warnings': []}],
        }


@pytest.fixture()
def resolver():
    return _FakeResolver()


@pytest.fixture()
def client(resolver, monkeypatch):
    from flask import Flask
    monkeypatch.setattr(auth_mw, "token_blacklist_service", _FakeBlacklist())
    monkeypatch.setattr(auth_mw, "TokenService", _FakeTokenService)
    monkeypatch.setattr(eff_api, "_get_resolver", lambda: resolver)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(eff_api.item_structure_effectivity_bp)
    return app.test_client()


PATH = '/api/v1/item-structures/effectivity/resolve'


class TestAuth:

    def test_requires_login(self, client):
        resp = client.post(PATH, json={'structure_id': 10})
        assert resp.status_code == 401


class TestResolveContract:

    def test_success_shape_and_param_passthrough(self, client, resolver):
        payload = {
            'structure_id': 10,
            'as_of': '2026-06-01',
            'effectivity_context': {'serial_no': '5'},
        }
        resp = client.post(PATH, json=payload, headers=AUTH)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body['success'] is True
        data = body['data']
        for key in ('structure_id', 'item_id', 'usage', 'alternative_no',
                    'revision', 'status', 'valid_from', 'valid_to', 'as_of',
                    'effectivity_context', 'line_count', 'included_count',
                    'excluded_count', 'lines'):
            assert key in data, f'响应缺字段 {key}'
        call = resolver.calls[0]
        assert call['structure_id'] == 10
        assert call['as_of'] == '2026-06-01'
        assert call['effectivity_context'] == {'serial_no': '5'}

    @pytest.mark.parametrize('code,field,status', [
        (CODE_CONTEXT_INVALID, 'usage', 400),
        ('item_structure_not_found', 'structure_id', 404),
        ('item_structure_no_active_version', 'item_id', 404),
        (CODE_AMBIGUOUS, 'structure_id', 409),
        (CODE_RANGE_OVERLAP, 'range_from', 409),
        ('item_structure_version_ambiguous', 'structure_id', 409),
        ('EFF_OTHER', 'x', 400),
    ])
    def test_error_maps_to_http_status(self, client, resolver,
                                       code, field, status):
        resolver.error = EffectivityError(
            '解析失败', code=code, details={'k': 'v'}, field_name=field)
        resp = client.post(PATH, json={'structure_id': 10}, headers=AUTH)
        assert resp.status_code == status
        body = resp.get_json()
        assert body['success'] is False
        assert body['code'] == code
        assert body['details']['field'] == field
        assert body['details']['k'] == 'v'

    def test_non_object_body_is_treated_as_empty(self, client, resolver):
        resp = client.post(PATH, data='not-json',
                           headers={'Authorization': 'Bearer test-token',
                                    'Content-Type': 'application/json'})
        assert resp.status_code == 200
        assert resolver.calls[0]['structure_id'] is None


class _RealDS:
    def query(self, sql, params=None):
        params = list(params or [])
        if 'item_structure_line_effectivities' in sql:
            return []
        if 'FROM item_structures' in sql and 'WHERE id' in sql:
            if params and params[0] == 10:
                return [{
                    'id': 10, 'item_id': 1, 'usage': 'production',
                    'alternative_no': 1, 'revision': 'A', 'status': 'active',
                    'valid_from': '2026-01-01', 'valid_to': None}]
            return []
        if 'FROM item_structure_lines' in sql:
            return [{
                'id': 1, 'structure_id': 10, 'line_no': 1,
                'component_item_id': 5, 'qty_per': 1,
                'valid_from': '2020-01-01', 'valid_to': None}]
        return []


class TestWiring:

    def test_init_service_with_data_source(self, monkeypatch):
        monkeypatch.setattr(eff_api, '_resolver', None)
        resolver = eff_api.init_service(_RealDS())
        assert isinstance(resolver, eff_api.EffectivityResolver)
        result = resolver.resolve_structure(structure_id=10,
                                            as_of='2026-06-01')
        assert result['structure_id'] == 10
        assert result['included_count'] == 1
