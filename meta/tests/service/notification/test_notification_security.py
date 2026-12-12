# -*- coding: utf-8 -*-
"""消息中心安全项测试（spec P1-e / FR-7 / FR-8）。

覆盖：URL SSRF 校验、密钥脱敏、渠道词表收敛、WebSocket CORS 白名单。
"""
import pytest
from flask import Flask

from meta.core.notification_contract import DELIVERY_CHANNELS, normalize_channel
from meta.core.notification_security import (
    redact_subscription,
    validate_outbound_url,
)
from meta.services.webhook_service import WebhookConfig, WebhookPayload, WebhookService


def _payload():
    return WebhookPayload(
        event_id=1, object_type='user', object_id=1, event_type='created'
    )


class TestValidateOutboundUrl:
    """SSRF 防护：仅 http/https + 禁内部地址。"""

    @pytest.mark.parametrize('url', [
        'file:///etc/passwd',
        'ftp://example.com/hook',
        'gopher://example.com/',
        'not-a-valid-url',
        '',
    ])
    def test_rejects_non_http_scheme(self, url):
        ok, error = validate_outbound_url(url)
        assert ok is False
        assert error

    @pytest.mark.parametrize('url', [
        'http://localhost/hook',
        'http://127.0.0.1/hook',
        'http://[::1]/hook',
        'http://10.1.2.3/hook',
        'http://192.168.1.10/hook',
        'http://169.254.169.254/latest/meta-data',
        'http://user:pass@example.com/hook',
    ])
    def test_rejects_internal_or_userinfo(self, url):
        ok, _ = validate_outbound_url(url)
        assert ok is False

    def test_allows_public_address(self):
        ok, error = validate_outbound_url('https://8.8.8.8/hook')
        assert ok is True, error

    def test_feishu_scheme_only_when_allowed(self):
        assert validate_outbound_url('feishu://chat/oc_abc')[0] is False
        assert validate_outbound_url('feishu://chat/oc_abc', allow_feishu=True)[0] is True

    def test_private_targets_escape_hatch(self, monkeypatch):
        monkeypatch.setenv('META_WEBHOOK_ALLOW_PRIVATE', '1')
        assert validate_outbound_url('http://localhost:9999/test')[0] is True


class TestWebhookDeliveryBlocked:
    """发送前二次校验：脏地址直接失败，不发起请求。"""

    def test_private_url_fails_without_request(self, monkeypatch):
        monkeypatch.delenv('META_WEBHOOK_ALLOW_PRIVATE', raising=False)
        service = WebhookService()
        result = service.deliver(
            WebhookConfig(url='http://127.0.0.1:9999/hook'), _payload()
        )
        assert result.success is False
        assert '内部地址' in result.error

    def test_file_scheme_fails(self):
        service = WebhookService()
        result = service.deliver(WebhookConfig(url='file:///etc/passwd'), _payload())
        assert result.success is False


class TestRedactSubscription:
    """订阅密钥只回 has_secret。"""

    def test_secret_replaced_by_flag(self):
        row = redact_subscription({'id': 1, 'webhook_secret': 'top-secret'})
        assert 'webhook_secret' not in row
        assert row['has_secret'] is True

    def test_empty_secret(self):
        row = redact_subscription({'id': 1, 'webhook_secret': ''})
        assert row['has_secret'] is False


class TestChannelVocabulary:
    """FR-7 渠道词表唯一事实源。"""

    def test_canonical_set(self):
        assert DELIVERY_CHANNELS == ('in_app', 'webhook', 'im', 'email', 'sms')

    @pytest.mark.parametrize('raw,expected', [
        ('websocket', 'in_app'),
        ('mail', 'email'),
        ('webhook', 'webhook'),
        ('im', 'im'),
        ('sse', 'in_app'),
        ('', 'in_app'),
    ])
    def test_normalize_channel(self, raw, expected):
        assert normalize_channel(raw) == expected


class _FakeDS:
    def __init__(self, tables=None):
        self.tables = tables or {}
        self.inserted = None
        self.updated = None

    def find_by_id(self, table, row_id):
        return (self.tables.get(table) or {}).get(int(row_id))

    def insert(self, table, row):
        self.inserted = dict(row)
        return 1

    def update(self, table, row_id, data):
        self.updated = dict(data)


class TestSubscriptionApiSecurity:
    """订阅 API：拒绝内部地址；读接口脱敏；飞书目标归一到 im。"""

    def _ctx(self, payload):
        return Flask(__name__).test_request_context(json=payload)

    def _patch(self, monkeypatch, fake):
        import meta.api.notification_api as api
        monkeypatch.setattr(api, 'ds', fake)
        monkeypatch.setattr(api, '_current_user_id', lambda: 1)
        return api

    def test_create_rejects_private_webhook(self, monkeypatch):
        monkeypatch.delenv('META_WEBHOOK_ALLOW_PRIVATE', raising=False)
        fake = _FakeDS()
        api = self._patch(monkeypatch, fake)
        with self._ctx({'object_type': 'user', 'channel': 'webhook',
                        'webhook_url': 'http://127.0.0.1:9999/hook'}):
            resp, status = api.create_subscription.__wrapped__()
        assert status == 400
        assert fake.inserted is None
        assert '内部地址' in resp.get_json()['message']

    def test_create_feishu_url_normalizes_to_im(self, monkeypatch):
        fake = _FakeDS()
        api = self._patch(monkeypatch, fake)
        with self._ctx({'object_type': 'user', 'channel': 'webhook',
                        'webhook_url': 'feishu://chat/oc_abc'}):
            _, status = api.create_subscription.__wrapped__()
        assert status == 201
        assert fake.inserted['channel'] == 'im'

    def test_create_rejects_legacy_websocket_channel(self, monkeypatch):
        fake = _FakeDS()
        api = self._patch(monkeypatch, fake)
        with self._ctx({'object_type': 'user', 'channel': 'websocket'}):
            _, status = api.create_subscription.__wrapped__()
        assert status == 400

    def test_get_subscription_masks_secret(self, monkeypatch):
        fake = _FakeDS({'change_subscriptions': {5: {
            'id': 5, 'user_id': 1, 'channel': 'webhook',
            'webhook_url': 'https://8.8.8.8/hook', 'webhook_secret': 'top-secret',
        }}})
        api = self._patch(monkeypatch, fake)
        with Flask(__name__).test_request_context():
            resp = api.get_subscription.__wrapped__(5)
        data = resp.get_json()['data']
        assert 'webhook_secret' not in data
        assert data['has_secret'] is True

    def test_update_rejects_unknown_channel(self, monkeypatch):
        fake = _FakeDS({'change_subscriptions': {5: {
            'id': 5, 'user_id': 1, 'channel': 'in_app'}}})
        api = self._patch(monkeypatch, fake)
        with self._ctx({'channel': 'pigeon'}):
            result = api.update_subscription.__wrapped__(5)
        status = result[1] if isinstance(result, tuple) else result.status_code
        assert status == 400
        assert fake.updated is None


class TestWebSocketCors:
    """WebSocket CORS 白名单来自 env，默认仅本机前端端口。"""

    def test_default_origins_local_only(self, monkeypatch):
        monkeypatch.delenv('META_WS_ALLOWED_ORIGINS', raising=False)
        import meta.api.notification_api as api
        origins = api._ws_allowed_origins()
        assert origins
        assert all('localhost' in o or '127.0.0.1' in o for o in origins)
        assert '*' not in origins

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv('META_WS_ALLOWED_ORIGINS', 'https://app.example.com')
        import meta.api.notification_api as api
        assert api._ws_allowed_origins() == ['https://app.example.com']
