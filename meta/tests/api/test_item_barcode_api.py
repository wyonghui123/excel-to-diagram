# -*- coding: utf-8 -*-
"""T12：条码解析统一入口 API

POST/GET /api/v1/items/resolve-barcode 只做契约转换；
解析顺序 / 冲突判定 / 单位回退全部复用 ItemBarcodeService。
"""

import pytest

pytestmark = pytest.mark.unit

import meta.api.item_barcode_api as barcode_api  # noqa: E402
import meta.services.auth_middleware as auth_mw  # noqa: E402
from meta.services.item_barcode_service import ItemBarcodeError  # noqa: E402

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


class _FakeBarcodeService:
    calls = []

    def resolve_by_barcode(self, code, location_id=None):
        _FakeBarcodeService.calls.append((code, location_id))
        if code == 'CONFLICT':
            raise ItemBarcodeError('条码冲突', 'BARCODE_CONFLICT', 'barcode')
        if code == 'UNKNOWN':
            return None
        return {
            'item_id': 1, 'item_code': 'SKU-1', 'item_name': '测试商品',
            'uom_id': 2, 'quantity': None, 'amount': None,
            'source': 'global', 'barcode_type': 'gtin', 'is_weighted': False,
        }


@pytest.fixture()
def client(monkeypatch):
    from flask import Flask

    _FakeBarcodeService.calls = []
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService())
    monkeypatch.setattr(barcode_api, '_service', _FakeBarcodeService())
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(barcode_api.item_barcode_bp)
    return app.test_client()


def test_resolve_returns_item_and_uom(client):
    resp = client.get('/api/v1/items/resolve-barcode?code=690123456789&location_id=10',
                      headers=AUTH)
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert (data['item_id'], data['item_code'], data['uom_id']) == (1, 'SKU-1', 2)
    assert _FakeBarcodeService.calls == [('690123456789', 10)]


def test_missing_code_returns_400(client):
    resp = client.get('/api/v1/items/resolve-barcode?code=  ', headers=AUTH)
    assert resp.status_code == 400
    assert resp.get_json()['code'] == 'barcode_required'


def test_unknown_code_returns_404(client):
    resp = client.get('/api/v1/items/resolve-barcode?code=UNKNOWN', headers=AUTH)
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'barcode_not_found'


def test_conflict_returns_409(client):
    resp = client.get('/api/v1/items/resolve-barcode?code=CONFLICT', headers=AUTH)
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'BARCODE_CONFLICT'