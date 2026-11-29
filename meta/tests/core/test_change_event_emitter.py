# -*- coding: utf-8 -*-
"""CAP-22 变更事件发射器测试。

覆盖：请求字段装配（old/new/changed_fields/force）/ 返回成功标记 /
事件底座异常 fail-open（返回 False，不抛出）。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.change_event_emitter import ChangeEventEmitter
from meta.services.change_notification_service import ChangeNotificationService


def test_emit_builds_request_and_returns_true(monkeypatch):
    captured = {}

    def _publish(self, request):
        captured['request'] = request
        return object()

    monkeypatch.setattr(ChangeNotificationService, 'publish_event', _publish)

    emitter = ChangeEventEmitter(object(), 'work_order')
    assert emitter.emit(7, 'state_changed',
                        {'status': ('New', 'Released')}) is True

    request = captured['request']
    assert request.object_type == 'work_order'
    assert request.object_id == 7
    assert request.event_type == 'state_changed'
    assert request.old_data == {'status': 'New'}
    assert request.new_data == {'status': 'Released'}
    assert request.changed_fields == ['status']
    assert request.force is True


def test_emit_is_fail_open(monkeypatch, caplog):
    def _boom(self, request):
        raise RuntimeError('事件底座不可用')

    monkeypatch.setattr(ChangeNotificationService, 'publish_event', _boom)

    emitter = ChangeEventEmitter(object(), 'fulfillment_order')
    assert emitter.emit('9', 'state_changed', {'status': (None, 'Open')}) is False
    assert '写入 change_event 失败' in caplog.text