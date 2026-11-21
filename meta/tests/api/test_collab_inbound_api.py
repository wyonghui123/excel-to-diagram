# -*- coding: utf-8 -*-
"""跨实例入站路由（S4.6）

覆盖：成功受理、门禁拒绝、签名失败、报文非法、未配置接收端、未初始化。
"""
import types

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api import integration_module_api as api
from meta.core.collaboration_port import (
    ConnectionDenied,
    InvalidPayload,
    SignatureInvalid,
)


class _FakeTransport:
    def __init__(self, outcome=None, error=None):
        self.outcome = outcome
        self.error = error
        self.calls = []

    def receive_http(self, raw_body, headers):
        self.calls.append((raw_body, dict(headers)))
        if self.error:
            raise self.error
        return self.outcome


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(api.integration_module_bp)
    return app.test_client()


def _post(client):
    return client.post(
        '/api/v2/collab/inbound',
        data=b'{"object_type":"purchase_order"}',
        headers={'X-Instance-Code': 'HQ01', 'Content-Type': 'application/json'},
    )


def test_inbound_accepted(client, monkeypatch):
    api.init_integration_module_api(object())
    result = types.SimpleNamespace(business_state='accepted', receipt_id='r-1')
    transport = _FakeTransport(outcome=result)
    monkeypatch.setattr(api, '_collab_transport', lambda: transport)

    response = _post(client)

    assert response.status_code == 200
    body = response.get_json()
    assert body['data'] == {'business_state': 'accepted', 'receipt_id': 'r-1'}
    assert transport.calls[0][1]['X-Instance-Code'] == 'HQ01'


def test_inbound_denied_returns_403(client, monkeypatch):
    api.init_integration_module_api(object())
    monkeypatch.setattr(
        api, '_collab_transport',
        lambda: _FakeTransport(error=ConnectionDenied('unknown_peer', 'XX99')),
    )
    assert _post(client).status_code == 403


def test_inbound_bad_signature_returns_401(client, monkeypatch):
    api.init_integration_module_api(object())
    monkeypatch.setattr(
        api, '_collab_transport',
        lambda: _FakeTransport(error=SignatureInvalid('签名不匹配')),
    )
    assert _post(client).status_code == 401


def test_inbound_invalid_payload_returns_400(client, monkeypatch):
    api.init_integration_module_api(object())
    monkeypatch.setattr(
        api, '_collab_transport',
        lambda: _FakeTransport(error=InvalidPayload('报文缺字段: uid')),
    )
    assert _post(client).status_code == 400


def test_inbound_without_receiver_returns_501(client, monkeypatch):
    api.init_integration_module_api(object())
    monkeypatch.setattr(
        api, '_collab_transport',
        lambda: _FakeTransport(error=NotImplementedError('未配置 receiver')),
    )
    assert _post(client).status_code == 501


def test_inbound_before_init_returns_500(client, monkeypatch):
    api.init_integration_module_api(None)
    assert _post(client).status_code == 500
