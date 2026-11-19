# -*- coding: utf-8 -*-
"""alert_service → change_events 桥接（spec §16.2）。"""

import pytest

from meta.core.alert_service import AlertService
from meta.services.change_notification_service import ChangeNotificationService


class _StubDS:
    def execute(self, *args, **kwargs):
        return None

    def insert(self, *args, **kwargs):
        return 1

    def find(self, *args, **kwargs):
        return []

    def update(self, *args, **kwargs):
        return 1


class _Result:
    success = True
    message = ''
    event_id = 1


@pytest.fixture
def published(monkeypatch):
    calls = []

    def _publish(self, request):
        calls.append(request)
        return _Result()

    monkeypatch.setenv('ALERT_ENABLED', '1')
    monkeypatch.setenv('ALERT_FLUSHER_AUTOSTART', '0')
    monkeypatch.setenv('ALERT_MESSAGE_BRIDGE', '1')
    monkeypatch.setattr(AlertService, '_ds', lambda self: _StubDS())
    monkeypatch.setattr(ChangeNotificationService, 'publish_event', _publish)
    return calls


def _statuses(calls):
    return [
        next(s for s in ('open', 'resolved') if ':%s:' % s in call.idempotency_key)
        for call in calls
    ]


def test_new_group_bridges_open(published):
    service = AlertService()
    fingerprint = service.report('db_error', endpoint='/api/v1/x', message='boom')

    assert fingerprint == 'db_error::/api/v1/x'
    assert len(published) == 1
    request = published[0]
    assert request.object_type == 'system_alert'
    assert request.object_id == 0
    assert request.force is True
    assert ':open:' in request.idempotency_key
    assert request.payload['title'] == '[系统告警] db_error open'
    assert request.new_data['fingerprint'] == fingerprint


def test_repeat_report_does_not_rebridge(published):
    service = AlertService()
    service.report('db_error', endpoint='/x')
    service.report('db_error', endpoint='/x')

    assert len(published) == 1


def test_resolve_bridges_once(published):
    service = AlertService()
    service.report('db_error', endpoint='/x')

    assert service.resolve(error_code='db_error', endpoint='/x') is True
    assert service.resolve(error_code='db_error', endpoint='/x') is True

    assert _statuses(published) == ['open', 'resolved']


def test_reopen_after_resolve_bridges_again(published):
    service = AlertService()
    service.report('db_error', endpoint='/x')
    service.resolve(error_code='db_error', endpoint='/x')

    service.report('db_error', endpoint='/x')

    assert _statuses(published) == ['open', 'resolved', 'open']


def test_bridge_failure_is_fail_open(monkeypatch):
    def _boom(self, request):
        raise RuntimeError('event bus down')

    monkeypatch.setenv('ALERT_ENABLED', '1')
    monkeypatch.setenv('ALERT_FLUSHER_AUTOSTART', '0')
    monkeypatch.setenv('ALERT_MESSAGE_BRIDGE', '1')
    monkeypatch.setattr(AlertService, '_ds', lambda self: _StubDS())
    monkeypatch.setattr(ChangeNotificationService, 'publish_event', _boom)

    service = AlertService()
    assert service.report('db_error', endpoint='/x') == 'db_error::/x'
    assert service.resolve(error_code='db_error', endpoint='/x') is True


def test_bridge_can_be_disabled(published, monkeypatch):
    monkeypatch.setenv('ALERT_MESSAGE_BRIDGE', '0')
    service = AlertService()
    service.report('db_error', endpoint='/x')

    assert published == []
