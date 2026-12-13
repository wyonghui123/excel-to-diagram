# -*- coding: utf-8 -*-
"""P2-B ATP 只读端点（B-3~B-6）：本层只透传，不计算、不新增字段、不占用。"""

import pytest

pytestmark = pytest.mark.unit

import meta.api.inventory_atp_api as atp_api  # noqa: E402
import meta.services.auth_middleware as auth_mw  # noqa: E402
from meta.core.inventory_errors import InventoryError  # noqa: E402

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


class _FakeReservationService:
    """替身：记录入参，按服务层契约返回 / 抛错（模拟真实端口）。"""

    calls = []

    def __init__(self, data_source):
        self.data_source = data_source

    def atp(self, query, include_inbound=False):
        _FakeReservationService.calls.append((dict(query), include_inbound))
        if query.get('org_id') is None or query.get('item_id') is None:
            raise InventoryError('INV_ENTRY_INVALID', 'org_id 与 item_id 必填',
                                 {'org_id': query.get('org_id')})
        if include_inbound:
            raise InventoryError('ATP_INBOUND_UNSUPPORTED', '不支持在途口径')
        return {'available_on_hand': 12.0, 'atp': 10.0,
                'include_inbound': False, 'snapshot_stale': False}


@pytest.fixture()
def client(monkeypatch):
    from flask import Flask

    _FakeReservationService.calls = []
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService())
    monkeypatch.setattr(atp_api, 'get_hook',
                        lambda name: _FakeReservationService)
    monkeypatch.setattr(atp_api, '_platform_ds', lambda: object())
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(atp_api.inventory_atp_bp)
    return app.test_client()


def test_B3_成功_原样透传并补as_of(client):
    resp = client.get(
        '/api/v1/inventory/atp?org_id=1&item_id=7&location_id=3&batch_id=9'
        '&stock_segment_type=owned&project_id=5&sales_order_line_id=11',
        headers=AUTH)

    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True
    data = body['data']
    assert data['available_on_hand'] == 12.0      # 零计算：数值不变
    assert data['atp'] == 10.0
    assert data['snapshot_stale'] is False         # 服务层字段直通
    assert data['as_of']                          # 仅新增时间戳
    assert set(data) == {'available_on_hand', 'atp', 'include_inbound',
                         'snapshot_stale', 'as_of'}

    query, include_inbound = _FakeReservationService.calls[0]
    assert query['org_id'] == 1 and query['item_id'] == 7
    assert query['location_id'] == 3 and query['batch_id'] == 9
    assert query['project_id'] == 5 and query['sales_order_line_id'] == 11
    assert query['stock_status'] == 'unrestricted'  # 缺省值在端点上补齐
    assert include_inbound is False


def test_B4_缺org_id报400(client):
    resp = client.get('/api/v1/inventory/atp?item_id=7', headers=AUTH)

    assert resp.status_code == 400
    body = resp.get_json()
    assert body['success'] is False
    assert body['code'] == 'INV_ENTRY_INVALID'


def test_B5_在途口径400(client):
    resp = client.get('/api/v1/inventory/atp?org_id=1&item_id=7'
                      '&include_inbound=true', headers=AUTH)

    assert resp.status_code == 400
    assert resp.get_json()['code'] == 'ATP_INBOUND_UNSUPPORTED'
    assert _FakeReservationService.calls[0][1] is True


def test_B6_未登录401(client):
    resp = client.get('/api/v1/inventory/atp?org_id=1&item_id=7')

    assert resp.status_code == 401


def test_B6_只读_无写路由(client):
    for method in ('post', 'put', 'delete'):
        resp = getattr(client, method)(
            '/api/v1/inventory/atp?org_id=1&item_id=7', headers=AUTH)
        assert resp.status_code == 405