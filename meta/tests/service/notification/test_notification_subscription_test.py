# -*- coding: utf-8 -*-
"""订阅测试发送：dispatcher.deliver_test 与 POST /subscriptions/<id>/test。"""

import pytest

from meta.services.change_event_dispatcher import ChangeEventDispatcher

pytestmark = pytest.mark.integration

NOTIF_URL = '/api/v1/notifications'


class _CaptureDispatcher(ChangeEventDispatcher):
    """不真正投递，只捕获合成事件与投递参数。"""

    def __init__(self, outcome='delivered'):
        super().__init__(None)
        self.outcome = outcome
        self.captured = None

    def _deliver(self, sub, event, delivery_id=None):
        self.captured = {
            'sub': sub,
            'event': event,
            'delivery_id': delivery_id,
        }
        return self.outcome


class TestDeliverTest:
    def test_builds_synthetic_event_without_delivery_record(self):
        dispatcher = _CaptureDispatcher('delivered')
        result = dispatcher.deliver_test({
            'id': 11,
            'object_type': 'work_order',
            'channel': 'im',
        })

        assert result == {'status': 'delivered', 'channel': 'im', 'error': ''}
        assert dispatcher.captured['delivery_id'] is None
        event = dispatcher.captured['event']
        assert event['id'] == 0
        assert event['object_type'] == 'work_order'
        assert event['event_type'] == 'created'
        assert event['payload']['title'] == '订阅测试'

    def test_non_delivered_status_keeps_error(self):
        dispatcher = _CaptureDispatcher('skipped')
        dispatcher._last_error = '缺少投递目标'

        result = dispatcher.deliver_test({
            'id': 12,
            'object_type': 'work_order',
            'channel': 'im',
        })

        assert result['status'] == 'skipped'
        assert result['error'] == '缺少投递目标'


class TestSubscriptionTestEndpoint:
    def test_requires_auth(self):
        from meta.tests.conftest import get_shared_app

        _, fresh_client = get_shared_app()
        if hasattr(fresh_client, '_cookies'):
            fresh_client._cookies.clear()
        resp = fresh_client.post(f'{NOTIF_URL}/subscriptions/1/test')
        assert resp.status_code in (401, 302, 403)

    def test_missing_subscription_404(self, api_client, admin_headers):
        resp = api_client.post(
            f'{NOTIF_URL}/subscriptions/9999999/test',
            headers=admin_headers,
        )
        assert resp.status_code in (401, 404)

    def test_other_user_forbidden(self, api_client, admin_headers, monkeypatch):
        import meta.api.notification_api as notification_api

        class _FakeDataSource:
            def find_by_id(self, table, row_id):
                return {
                    'id': row_id,
                    'user_id': 987654321,
                    'object_type': 'user',
                    'channel': 'in_app',
                }

        monkeypatch.setattr(notification_api, 'ds', _FakeDataSource(), raising=False)
        resp = api_client.post(
            f'{NOTIF_URL}/subscriptions/7/test',
            headers=admin_headers,
        )
        assert resp.status_code == 403

    def test_in_app_emits_to_online_clients(
        self, api_client, admin_headers, monkeypatch
    ):
        import meta.api.notification_api as notification_api
        from meta.services import websocket_manager as ws_module

        class _FakeDataSource:
            def find_by_id(self, table, row_id):
                return {
                    'id': row_id,
                    'user_id': 1,
                    'object_type': 'user',
                    'channel': 'in_app',
                }

        monkeypatch.setattr(notification_api, 'ds', _FakeDataSource(), raising=False)
        monkeypatch.setattr(
            notification_api, '_inbox_service',
            lambda: type('_Inbox', (), {'unread_count': lambda self, uid: 3})(),
        )
        monkeypatch.setattr(
            ws_module.websocket_manager, 'emit_to_user',
            lambda user_id, event, payload: 2,
        )

        resp = api_client.post(
            f'{NOTIF_URL}/subscriptions/7/test',
            headers=admin_headers,
        )

        assert resp.status_code == 200
        body = resp.get_json()
        assert body['data']['status'] == 'delivered'
        assert body['data']['sent'] == 2

    def test_in_app_test_send_does_not_persist_message(
        self, api_client, admin_headers, monkeypatch
    ):
        """spec §14.4/§16.3：测试发送是连通性探针，不写 occurrence/delivery/inbox。"""
        import meta.api.notification_api as notification_api
        from meta.services import websocket_manager as ws_module
        from meta.services.change_event_dispatcher import ChangeEventDispatcher
        from meta.services.message_recorder import MessageRecorder

        class _FakeDataSource:
            def find_by_id(self, table, row_id):
                return {
                    'id': row_id,
                    'user_id': 1,
                    'object_type': 'user',
                    'channel': 'in_app',
                }

        def _fail(*args, **kwargs):
            raise AssertionError('测试发送不应写入消息/投递数据')

        monkeypatch.setattr(notification_api, 'ds', _FakeDataSource(), raising=False)
        monkeypatch.setattr(
            notification_api, '_inbox_service',
            lambda: type('_Inbox', (), {'unread_count': lambda self, uid: 3})(),
        )
        monkeypatch.setattr(
            ws_module.websocket_manager, 'emit_to_user',
            lambda user_id, event, payload: 1,
        )
        monkeypatch.setattr(MessageRecorder, 'record', _fail)
        monkeypatch.setattr(ChangeEventDispatcher, 'dispatch_message', _fail)

        resp = api_client.post(
            f'{NOTIF_URL}/subscriptions/7/test',
            headers=admin_headers,
        )

        assert resp.status_code == 200
        assert resp.get_json()['data']['status'] == 'delivered'


# --- P2 PG 兼容（批 51）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(platform_migrated_seed, tmp_path_factory):
    from meta.tests import test_db_support as _p2_tds
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    _p2_tds.bind_session_env(platform_migrated_seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
