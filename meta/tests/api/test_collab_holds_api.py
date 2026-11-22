# -*- coding: utf-8 -*-
"""入站暂存 API（S8-P0）

覆盖：路由登记、未登录 401、列表过滤参数透传、重放/丢弃响应与接收端未初始化。
依据: docs/specs/spec-tenant-model-2026-11-17/spec-w1-inbound-hold-2026-11-22.md §3.5
"""

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api import integration_module_api as api

HOLDS = '/api/v2/integrations/collab/holds'


def _status(response):
    """视图直调时 error_response 返回 (body, status) 元组。"""
    if isinstance(response, tuple):
        return response[1]
    return response.status_code


@pytest.fixture
def app():
    app = Flask(__name__)
    app.register_blueprint(api.integration_module_bp)
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def test_hold_routes_registered(app):
    rules = {rule.rule for rule in app.url_map.iter_rules()}
    assert HOLDS in rules
    assert HOLDS + '/<int:hold_id>/replay' in rules
    assert HOLDS + '/<int:hold_id>/discard' in rules


def test_unauthenticated_is_rejected(client):
    assert client.get(HOLDS).status_code == 401
    assert client.post(HOLDS + '/1/replay').status_code == 401
    assert client.post(HOLDS + '/1/discard').status_code == 401


def test_list_passes_filters_and_shapes_pagination(app, monkeypatch):
    captured = {}

    def fake_list(ds, **kwargs):
        captured.update(kwargs)
        captured['ds'] = ds
        return ([{'id': 9, 'status': 'holding'}], 1)

    from meta.core import collab_hold
    monkeypatch.setattr(collab_hold, 'list_holds', fake_list)
    monkeypatch.setattr(api, '_require_service', lambda: None)
    monkeypatch.setattr(api, '_require_admin', lambda: None)
    monkeypatch.setattr(api, 'ds', object())

    with app.test_request_context(
            HOLDS + '?status=holding&connection_id=3&uid=U-1'
                   '&page=2&page_size=5'):
        response = api.list_collab_holds.__wrapped__()

    body = response.get_json()
    assert body['success'] is True
    assert body['data']['items'] == [{'id': 9, 'status': 'holding'}]
    assert body['data']['total'] == 1
    assert captured['status'] == 'holding'
    assert captured['connection_id'] == 3
    assert captured['uid'] == 'U-1'
    assert captured['page'] == 2
    assert captured['page_size'] == 5


def test_list_requires_admin(app, monkeypatch):
    """列表与重放/丢弃同门槛：暂存行含完整报文，非管理员不得读取。"""
    monkeypatch.setattr(api, '_require_service', lambda: None)
    with app.test_request_context(HOLDS):
        response = api.list_collab_holds.__wrapped__()
    assert _status(response) == 403


def test_replay_requires_receiver(app, monkeypatch):
    monkeypatch.setattr(api, '_require_service', lambda: None)
    monkeypatch.setattr(api, '_require_admin', lambda: None)
    monkeypatch.setattr(api, 'ds', object())
    monkeypatch.setattr(api, '_collab_receiver', None)

    with app.test_request_context(HOLDS + '/7/replay', method='POST'):
        response = api.replay_collab_hold.__wrapped__(7)
    assert _status(response) == 500


def test_replay_and_discard_delegate(app, monkeypatch):
    from meta.core import collab_hold

    monkeypatch.setattr(api, '_require_service', lambda: None)
    monkeypatch.setattr(api, '_require_admin', lambda: None)
    monkeypatch.setattr(api, 'ds', object())
    monkeypatch.setattr(api, '_collab_receiver', object())

    monkeypatch.setattr(
        collab_hold, 'replay',
        lambda ds, hold_id, receiver: {
            'ok': True, 'idempotent': False, 'id': hold_id,
            'status': 'replayed'})
    monkeypatch.setattr(
        collab_hold, 'discard',
        lambda ds, hold_id: {
            'ok': True, 'idempotent': False, 'id': hold_id,
            'status': 'discarded'})

    with app.test_request_context(HOLDS + '/7/replay', method='POST'):
        replayed = api.replay_collab_hold.__wrapped__(7)
    assert replayed.status_code == 200
    assert replayed.get_json()['data']['status'] == 'replayed'

    with app.test_request_context(HOLDS + '/7/discard', method='POST'):
        discarded = api.discard_collab_hold.__wrapped__(7)
    assert discarded.status_code == 200
    assert discarded.get_json()['data']['status'] == 'discarded'


def test_missing_hold_returns_404(app, monkeypatch):
    from meta.core import collab_hold

    monkeypatch.setattr(api, '_require_service', lambda: None)
    monkeypatch.setattr(api, '_require_admin', lambda: None)
    monkeypatch.setattr(api, 'ds', object())
    monkeypatch.setattr(collab_hold, 'discard',
                        lambda ds, hold_id: {'ok': False, 'not_found': True})

    with app.test_request_context(HOLDS + '/404/discard', method='POST'):
        response = api.discard_collab_hold.__wrapped__(404)
    assert _status(response) == 404
