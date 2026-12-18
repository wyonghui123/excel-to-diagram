# -*- coding: utf-8 -*-
"""U-I1 / CAP-38：通知投递影子对账（只读）。

覆盖 ``meta/services/notification_reconcile.py`` 的差异判定：
- 投影一致 → 无差异
- 事件状态/原因与投递聚合不一致 → event_status_mismatch
- sending 卡单 → delivery_sending_stale
- failed 达上限 / 超龄 → delivery_failed_exhausted / delivery_failed_over_age
- pending 超龄 → delivery_pending_over_age
"""

import json
import os
import sys
import tempfile
from datetime import datetime

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core.sql_adapters import SQLiteAdapter
from meta.services.change_event_dispatcher import ChangeEventDispatcher
from meta.services.notification_reconcile import (
    NotificationShadowReconcileHandler,
    gate_status,
    reconcile,
    record_shadow_run,
    shadow_diff,
    summarize,
    summarize_shadow,
)
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.integration

_NOW = datetime(2026, 12, 1, 12, 0, 0)

_EVENTS_DDL = """
    CREATE TABLE IF NOT EXISTS change_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        object_type TEXT,
        object_id TEXT,
        event_type TEXT,
        payload TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        status_reason TEXT,
        retry_count INTEGER DEFAULT 0,
        created_at TEXT,
        delivered_at TEXT
    )
"""

_DELIVERIES_DDL = """
    CREATE TABLE IF NOT EXISTS notification_deliveries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER,
        source_type TEXT,
        source_id INTEGER,
        recipient_key TEXT,
        channel TEXT,
        subscription_id INTEGER,
        rule_id TEXT,
        target_type TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        created_at TEXT,
        delivered_at TEXT,
        next_retry_at TEXT
    )
"""

_SUBSCRIPTIONS_DDL = """
    CREATE TABLE IF NOT EXISTS change_subscriptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        object_type TEXT,
        event_types TEXT,
        enabled INTEGER DEFAULT 1,
        filter_condition TEXT,
        channel TEXT,
        recipient_key TEXT,
        user_id INTEGER,
        rule_id TEXT
    )
"""


def _make_ds():
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_file.close()
    adapter = _tds.new_compat_conn()
    adapter.connect(path=db_file.name)
    adapter.execute(_EVENTS_DDL)
    adapter.execute(_DELIVERIES_DDL)
    adapter.execute(_SUBSCRIPTIONS_DDL)
    return adapter, db_file.name


def _cleanup(ds, db_path):
    try:
        ds.disconnect()
    except Exception:
        pass
    try:
        os.unlink(db_path)
    except OSError:
        pass


def _event(ds, event_id=1, status='delivered', reason=None):
    ds.insert('change_events', {
        'id': event_id,
        'status': status,
        'status_reason': reason,
        'retry_count': 0,
        'created_at': '2026-12-01T10:00:00',
    })


def _delivery(ds, delivery_id=1, event_id=1, status='delivered', attempts=1,
              created_at='2026-12-01T10:00:00', delivered_at=None):
    ds.insert('notification_deliveries', {
        'id': delivery_id,
        'event_id': event_id,
        'status': status,
        'attempts': attempts,
        'created_at': created_at,
        'delivered_at': delivered_at,
    })


def test_projection_match_has_no_issues():
    ds, path = _make_ds()
    try:
        _event(ds, status='delivered')
        _delivery(ds, status='delivered')
        report = reconcile(ds, now=_NOW)
        assert report['ok'] is True
        assert report['scanned_events'] == 1
        assert report['scanned_deliveries'] == 1
        assert report['issues'] == []
        assert report['issue_counts'] == {}
    finally:
        _cleanup(ds, path)


def test_all_skipped_reason_matches():
    ds, path = _make_ds()
    try:
        _event(ds, status='delivered', reason='all_skipped')
        _delivery(ds, status='skipped', attempts=0)
        report = reconcile(ds, now=_NOW)
        assert report['ok'] is True
    finally:
        _cleanup(ds, path)


def test_event_status_mismatch_detected():
    ds, path = _make_ds()
    try:
        _event(ds, status='pending')
        _delivery(ds, status='delivered')
        report = reconcile(ds, now=_NOW)
        assert report['ok'] is False
        assert report['issue_counts'] == {'event_status_mismatch': 1}
        issue = report['issues'][0]
        assert issue['type'] == 'event_status_mismatch'
        assert issue['event_id'] == 1
        assert issue['expected_status'] == 'delivered'
        assert issue['actual_status'] == 'pending'
    finally:
        _cleanup(ds, path)


def test_sending_stale_detected():
    ds, path = _make_ds()
    try:
        _event(ds, status='pending')
        _delivery(ds, status='sending', attempts=1,
                  created_at='2026-12-01T11:00:00')  # 60 分钟前
        report = reconcile(ds, now=_NOW, stale_sending_minutes=30)
        types = [i['type'] for i in report['issues']]
        assert 'delivery_sending_stale' in types
        stale = next(i for i in report['issues']
                     if i['type'] == 'delivery_sending_stale')
        assert stale['delivery_id'] == 1
        assert stale['age_minutes'] == pytest.approx(60.0, abs=0.1)
    finally:
        _cleanup(ds, path)


def test_failed_exhausted_and_over_age_detected():
    ds, path = _make_ds()
    try:
        _event(ds, status='failed', reason='all_failed')
        # 30 小时前创建、attempts 达上限、仍为 failed
        _delivery(ds, status='failed', attempts=5,
                  created_at='2026-11-30T06:00:00')
        report = reconcile(ds, now=_NOW)
        types = sorted(i['type'] for i in report['issues'])
        assert 'delivery_failed_exhausted' in types
        assert 'delivery_failed_over_age' in types
    finally:
        _cleanup(ds, path)


def test_pending_over_age_detected():
    ds, path = _make_ds()
    try:
        _event(ds, status='pending')
        _delivery(ds, status='pending', attempts=1,
                  created_at='2026-11-30T06:00:00')  # 30 小时前
        report = reconcile(ds, now=_NOW)
        types = [i['type'] for i in report['issues']]
        assert 'delivery_pending_over_age' in types
    finally:
        _cleanup(ds, path)


def test_event_without_deliveries_skips_mismatch():
    ds, path = _make_ds()
    try:
        # 尚未派发的 pending 事件：无投递属正常，不应误报
        _event(ds, status='pending')
        report = reconcile(ds, now=_NOW)
        assert report['ok'] is True
        assert report['scanned_deliveries'] == 0
    finally:
        _cleanup(ds, path)


def test_summarize():
    ok_report = {'ok': True, 'scanned_events': 2, 'scanned_deliveries': 3}
    assert '无差异' in summarize(ok_report)
    bad_report = {
        'ok': False,
        'scanned_events': 1,
        'scanned_deliveries': 1,
        'issue_counts': {'event_status_mismatch': 1},
        'issues': [{'type': 'event_status_mismatch'}],
    }
    assert '差异' in summarize(bad_report)


# ---------------------------------------------------------------- 影子对账
def _shadow_event(ds, event_id=1, event_type='sales_order.updated'):
    ds.insert('change_events', {
        'id': event_id,
        'object_type': 'sales_order',
        'object_id': 'SO-1',
        'event_type': event_type,
        'status': 'delivered',
        'retry_count': 0,
        'created_at': '2026-12-01T10:00:00',
    })


def _subscription(ds, sub_id=11, channel='in_app',
                  event_type='sales_order.updated', enabled=1):
    ds.insert('change_subscriptions', {
        'id': sub_id,
        'object_type': 'sales_order',
        'event_types': json.dumps([event_type]),
        'enabled': enabled,
        'channel': channel,
    })


def _shadow_delivery(ds, delivery_id=500, event_id=1, sub_id=11,
                     recipient_key='sub:11', channel='in_app',
                     target_type='human'):
    ds.insert('notification_deliveries', {
        'id': delivery_id,
        'event_id': event_id,
        'source_type': 'event',
        'source_id': event_id,
        'recipient_key': recipient_key,
        'channel': channel,
        'subscription_id': sub_id,
        'target_type': target_type,
        'status': 'delivered',
        'attempts': 1,
        'created_at': '2026-12-01T10:00:00',
        'delivered_at': '2026-12-01T10:00:01',
    })


def test_shadow_plan_matches_actual(monkeypatch):
    monkeypatch.setattr(ChangeEventDispatcher, 'outbound_validation_ok',
                        lambda self, event: True)
    ds, path = _make_ds()
    try:
        _shadow_event(ds)
        _subscription(ds)
        _shadow_delivery(ds)
        report = shadow_diff(ds, now=_NOW)
        assert report['ok'] is True
        assert report['issue_counts'] == {}
        assert report['scanned_events'] == 1
        assert report['scanned_deliveries'] == 1
    finally:
        _cleanup(ds, path)


def test_shadow_missing_delivery(monkeypatch):
    monkeypatch.setattr(ChangeEventDispatcher, 'outbound_validation_ok',
                        lambda self, event: True)
    ds, path = _make_ds()
    try:
        _shadow_event(ds)
        _subscription(ds)
        report = shadow_diff(ds, now=_NOW)
        assert report['issue_counts'] == {'plan_missing_delivery': 1}
        issue = report['issues'][0]
        assert issue['event_id'] == 1
        assert issue['key'] == 'event:1|recipient:sub:11|channel:in_app'
    finally:
        _cleanup(ds, path)


def test_shadow_unexpected_delivery(monkeypatch):
    monkeypatch.setattr(ChangeEventDispatcher, 'outbound_validation_ok',
                        lambda self, event: True)
    ds, path = _make_ds()
    try:
        _shadow_event(ds)  # 无匹配订阅 → 期望为空
        _shadow_delivery(ds, sub_id=99, recipient_key='sub:99')
        report = shadow_diff(ds, now=_NOW)
        assert report['issue_counts'] == {'unexpected_delivery': 1}
        assert report['issues'][0]['key'] == (
            'event:1|recipient:sub:99|channel:in_app')
    finally:
        _cleanup(ds, path)


def test_shadow_field_mismatch(monkeypatch):
    monkeypatch.setattr(ChangeEventDispatcher, 'outbound_validation_ok',
                        lambda self, event: True)
    ds, path = _make_ds()
    try:
        _shadow_event(ds)
        _subscription(ds)
        _shadow_delivery(ds, target_type='system')
        report = shadow_diff(ds, now=_NOW)
        assert report['issue_counts'] == {'delivery_field_mismatch': 1}
        assert report['issues'][0]['fields'] == {
            'target_type': {'expected': 'human', 'actual': 'system'}}
    finally:
        _cleanup(ds, path)


def test_shadow_uncomparable_row_counted_not_misjudged(monkeypatch):
    monkeypatch.setattr(ChangeEventDispatcher, 'outbound_validation_ok',
                        lambda self, event: True)
    ds, path = _make_ds()
    try:
        _shadow_event(ds)  # 无订阅 → 期望为空
        ds.insert('notification_deliveries', {
            'id': 501, 'event_id': 1, 'status': 'delivered', 'attempts': 1,
            'created_at': '2026-12-01T10:00:00',
        })
        report = shadow_diff(ds, now=_NOW)
        assert report['ok'] is True
        assert report['skipped_deliveries'] == 1
    finally:
        _cleanup(ds, path)


def test_shadow_outbound_gate_blocks_plan(monkeypatch):
    monkeypatch.setattr(ChangeEventDispatcher, 'outbound_validation_ok',
                        lambda self, event: False)
    ds, path = _make_ds()
    try:
        _shadow_event(ds)
        _subscription(ds)  # 有订阅，但校验不通过 → 旧路径零投递
        report = shadow_diff(ds, now=_NOW)
        assert report['ok'] is True
    finally:
        _cleanup(ds, path)


def test_shadow_plan_error_isolated(monkeypatch):
    monkeypatch.setattr(ChangeEventDispatcher, 'outbound_validation_ok',
                        lambda self, event: True)

    def _boom(self, event):
        raise RuntimeError('plan failed')

    monkeypatch.setattr(ChangeEventDispatcher, 'plan_targets', _boom)
    ds, path = _make_ds()
    try:
        _shadow_event(ds)
        report = shadow_diff(ds, now=_NOW)
        assert report['issue_counts'] == {'plan_error': 1}
        assert report['issues'][0]['event_id'] == 1
    finally:
        _cleanup(ds, path)


def test_shadow_latest_scans_newest_events(monkeypatch):
    monkeypatch.setattr(ChangeEventDispatcher, 'outbound_validation_ok',
                        lambda self, event: True)
    ds, path = _make_ds()
    try:
        for event_id in range(1, 6):
            _shadow_event(ds, event_id=event_id)
        # 事件 1 / 5 各有一条无匹配订阅的投递行（多投）
        _shadow_delivery(ds, delivery_id=501, event_id=1, sub_id=99,
                         recipient_key='sub:99')
        _shadow_delivery(ds, delivery_id=502, event_id=5, sub_id=99,
                         recipient_key='sub:99')
        report = shadow_diff(ds, now=_NOW, limit=2, latest=True)
        assert report['scanned_events'] == 2
        assert [i['event_id'] for i in report['issues']] == [5]
    finally:
        _cleanup(ds, path)


# ---------------------------------------------------------------- 跑批取证 / 门禁
def _shadow_report(ok=True, at='2026-12-01T12:00:00'):
    return {
        'generated_at': at,
        'ok': ok,
        'scanned_events': 1,
        'scanned_deliveries': 1,
        'skipped_deliveries': 0,
        'issue_counts': {} if ok else {'plan_missing_delivery': 1},
    }


def test_record_shadow_run_and_gate(tmp_path):
    ledger = tmp_path / 'runs.jsonl'
    for _ in range(10):
        record_shadow_run(_shadow_report(True), path=ledger)

    gate = gate_status(path=ledger)
    assert gate['passed'] is True
    assert gate['consecutive_ok'] == 10
    assert gate['remaining'] == 0

    # 任一次非空 → 计数清零
    record_shadow_run(_shadow_report(False), path=ledger)
    gate = gate_status(path=ledger)
    assert gate['passed'] is False
    assert gate['consecutive_ok'] == 0
    assert gate['remaining'] == 10


def test_record_shadow_run_keeps_tail(tmp_path):
    ledger = tmp_path / 'runs.jsonl'
    for index in range(5):
        record_shadow_run(
            _shadow_report(True, at='2026-12-01T12:00:0%d' % index),
            path=ledger, keep=3)
    assert len(ledger.read_text(encoding='utf-8').splitlines()) == 3


def test_shadow_handler_records_and_reports_gate(monkeypatch, tmp_path):
    ledger = tmp_path / 'runs.jsonl'
    monkeypatch.setattr(
        'meta.services.notification_reconcile.shadow_diff',
        lambda *args, **kwargs: _shadow_report(True))

    handler = NotificationShadowReconcileHandler(ledger_path=ledger)
    result = handler.execute({}, {'data_source': object()})

    assert result['success'] is True
    assert result['gate']['consecutive_ok'] == 1
    assert '门禁进度 1/10' in result['message']
    assert ledger.exists()


def test_shadow_handler_failure_resets_gate(monkeypatch, tmp_path):
    ledger = tmp_path / 'runs.jsonl'
    for _ in range(3):
        record_shadow_run(_shadow_report(True), path=ledger)
    monkeypatch.setattr(
        'meta.services.notification_reconcile.shadow_diff',
        lambda *args, **kwargs: _shadow_report(False))

    handler = NotificationShadowReconcileHandler(ledger_path=ledger)
    result = handler.execute({}, {'data_source': object()})

    assert result['success'] is False
    assert result['gate']['consecutive_ok'] == 0


def test_summarize_shadow():
    ok_report = {
        'ok': True, 'scanned_events': 2,
        'scanned_deliveries': 3, 'skipped_deliveries': 0,
    }
    assert '无差异' in summarize_shadow(ok_report)
    bad_report = {
        'ok': False, 'scanned_events': 1, 'scanned_deliveries': 1,
        'skipped_deliveries': 0,
        'issue_counts': {'plan_missing_delivery': 1},
        'issues': [{'type': 'plan_missing_delivery'}],
    }
    assert '差异' in summarize_shadow(bad_report)