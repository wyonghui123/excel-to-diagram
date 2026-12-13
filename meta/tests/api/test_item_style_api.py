# -*- coding: utf-8 -*-
"""T15：款式聚合只读 API

GET /api/v1/items/style-variants?style_code=... 只做契约转换；
分组 / 投影 / 空码拒绝全部复用 ItemStyleService。
"""

import pytest

pytestmark = pytest.mark.unit

import meta.api.item_style_api as style_api  # noqa: E402
import meta.services.auth_middleware as auth_mw  # noqa: E402
from meta.services.item_style_service import ItemStyleError  # noqa: E402

AUTH = {'Authorization': 'Bearer test-token',
        'Content-Type': 'application/json'}


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


class _FakeTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': '1', 'username': 'admin', 'token_version': 0,
                'permissions': ['*']}


class _FakeStyleService:
    calls = []

    def list_variants(self, style_code):
        _FakeStyleService.calls.append(style_code)
        if not style_code:
            raise ItemStyleError('款式编码不能为空', 'STYLE_CODE_REQUIRED')
        return {
            'style_code': style_code,
            'variants': [
                {'id': 1, 'code': 'TS-B-RED-M', 'style_code': style_code},
            ],
            'variant_count': 1,
        }


@pytest.fixture()
def client(monkeypatch):
    from flask import Flask

    _FakeStyleService.calls = []
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService())
    monkeypatch.setattr(style_api, '_service', _FakeStyleService())
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(style_api.item_style_bp)
    return app.test_client()


def test_list_variants_returns_group(client):
    resp = client.get('/api/v1/items/style-variants?style_code=TS-B',
                      headers=AUTH)
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['style_code'] == 'TS-B'
    assert data['variant_count'] == 1
    assert data['variants'][0]['code'] == 'TS-B-RED-M'
    assert _FakeStyleService.calls == ['TS-B']


def test_blank_style_code_returns_400(client):
    resp = client.get('/api/v1/items/style-variants?style_code=  ',
                      headers=AUTH)
    assert resp.status_code == 400
    assert resp.get_json()['code'] == 'STYLE_CODE_REQUIRED'