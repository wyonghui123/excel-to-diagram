# -*- coding: utf-8 -*-
"""U-I1 / CAP-38：通知投递影子对账（只读）。

覆盖 ``meta/services/notification_reconcile.py`` 的差异判定：
- 投影一致 → 无差异
- 事件状态/原因与投递聚合不一致 → event_status_mismatch
- sending 卡单 → delivery_sending_stale
- failed 达上限 / 超龄 → delivery_failed_exhausted / delivery_failed_over_age
- pending 超龄 → delivery_pending_over_age
"""

import os
import sys
import tempfile
from datetime import datetime

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core.sql_adapters import SQLiteAdapter
from meta.services.notification_reconcile import reconcile, summarize

pytestmark = pytest.mark.integration

_NOW = datetime(2026, 12, 1, 12, 0, 0)

_EVENTS_DDL = """
    CREATE TABLE IF NOT EXISTS change_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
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
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        created_at TEXT,
        delivered_at TEXT,
        next_retry_at TEXT
    )
"""


def _make_ds():
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_file.close()
    adapter = SQLiteAdapter()
    adapter.connect(path=db_file.name)
    adapter.execute(_EVENTS_DDL)
    adapter.execute(_DELIVERIES_DDL)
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