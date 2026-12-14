# -*- coding: utf-8 -*-
"""慢查询日志场景：阈值判定、缓冲、统计、告警与落盘。

业务场景：

  S1 未超阈值不进缓冲（不能把普通查询也算成慢查询）
  S2 超阈值记录结构化字段（SQL 截断 500、params 截断 200、耗时保留 3 位）
  S3 环形缓冲只留最近 N 条，但 total_count 是累计值
  S4 同一分钟达到告警阈值触发回调，回调异常不影响其他回调
  S5 统计口径：avg / p95 / 空态归零
  S6 log_file 落盘为 JSON Lines；落盘失败不能拖垮主流程

该模块此前覆盖率为 0%：只在数据源构造函数内延迟导入触达。
"""
import json

import pytest

from meta.core.sql_slow_query_logger import SlowQueryLogger

pytestmark = pytest.mark.unit


# ──────────────────── S1 阈值 ────────────────────

def test_below_threshold_is_not_recorded():
    slow = SlowQueryLogger(threshold_ms=100)

    slow.check('SELECT 1', None, 99.9)

    assert slow.get_recent() == []
    assert slow.get_stats()['total_count'] == 0


def test_set_threshold_takes_effect_immediately():
    slow = SlowQueryLogger(threshold_ms=100)
    slow.set_threshold(50)

    assert slow.threshold_ms == 50
    slow.check('SELECT 1', None, 60)
    assert slow.get_stats()['total_count'] == 1


# ──────────────────── S2 记录结构 ────────────────────

def test_slow_query_record_fields_are_normalised():
    slow = SlowQueryLogger(threshold_ms=100)

    slow.check('SELECT * FROM t WHERE id = ?', (1, 2), 250.123456, 'read')

    record = slow.get_recent()[0]
    assert record['sql'] == 'SELECT * FROM t WHERE id = ?'
    assert record['params'] == '(1, 2)'
    assert record['elapsed_ms'] == 250.123
    assert record['operation_type'] == 'read'
    assert 'T' in record['timestamp']  # isoformat
    assert isinstance(record['thread_id'], int)


def test_long_sql_and_params_are_truncated():
    slow = SlowQueryLogger(threshold_ms=1)

    slow.check('X' * 600, tuple(range(200)), 5)

    record = slow.get_recent()[0]
    assert len(record['sql']) == 500
    assert len(record['params']) == 200


def test_record_without_params_keeps_none():
    slow = SlowQueryLogger(threshold_ms=1)

    slow.check('SELECT 1', None, 5)

    assert slow.get_recent()[0]['params'] is None


# ──────────────────── S3 环形缓冲 ────────────────────

def test_buffer_keeps_latest_but_total_is_cumulative():
    slow = SlowQueryLogger(threshold_ms=1, buffer_size=3)

    for i in range(5):
        slow.check(f'SELECT {i}', None, 10)

    recent = slow.get_recent(limit=10)
    assert [r['sql'] for r in recent] == ['SELECT 2', 'SELECT 3', 'SELECT 4']

    stats = slow.get_stats()
    assert stats['total_count'] == 5
    assert stats['buffer_size'] == 3


def test_get_recent_honours_limit():
    slow = SlowQueryLogger(threshold_ms=1)
    for i in range(4):
        slow.check(f'SELECT {i}', None, 10)

    assert len(slow.get_recent(limit=2)) == 2


# ──────────────────── S4 告警 ────────────────────

def test_alert_fires_when_minute_count_reaches_threshold():
    alerts = []
    slow = SlowQueryLogger(threshold_ms=10, alert_threshold=2)
    slow.add_alert_callback(alerts.append)

    slow.check('SELECT a', None, 20)
    assert alerts == []  # 1 次还不够

    slow.check('SELECT b', None, 40)
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert['type'] == 'slow_query_alert'
    assert alert['count'] == 2
    assert alert['avg_ms'] == 30.0
    assert alert['max_ms'] == 40.0
    assert alert['threshold'] == 2


def test_alert_callback_error_does_not_block_others():
    seen = []

    def _broken(_data):
        raise RuntimeError('notifier down')

    slow = SlowQueryLogger(threshold_ms=1, alert_threshold=1)
    slow.add_alert_callback(_broken)
    slow.add_alert_callback(seen.append)

    slow.check('SELECT 1', None, 5)

    assert len(seen) == 1


# ──────────────────── S5 统计 ────────────────────

def test_stats_avg_and_p95():
    slow = SlowQueryLogger(threshold_ms=1)
    for elapsed in (10, 20, 30, 40):
        slow.check('SELECT x', None, elapsed)

    stats = slow.get_stats()
    assert stats['avg_elapsed_ms'] == 25.0
    assert stats['p95_elapsed_ms'] == 40


def test_stats_empty_is_zeroed():
    stats = SlowQueryLogger().get_stats()

    assert stats['avg_elapsed_ms'] == 0
    assert stats['p95_elapsed_ms'] == 0
    assert stats['buffer_size'] == 0


# ──────────────────── S6 落盘 ────────────────────

def test_log_file_appends_json_lines(tmp_path):
    log_path = tmp_path / 'slow.log'
    slow = SlowQueryLogger(threshold_ms=1, log_file=str(log_path))
    slow.start()

    slow.check('SELECT 1', (1,), 12, 'read')
    slow.stop()

    lines = log_path.read_text(encoding='utf-8').splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload['sql'] == 'SELECT 1'
    assert payload['elapsed_ms'] == 12.0


def test_log_file_write_failure_is_swallowed(tmp_path):
    slow = SlowQueryLogger(threshold_ms=1, log_file=str(tmp_path))  # 目录当文件必然写失败

    slow.check('SELECT 1', None, 12)  # 不抛异常即通过
    assert slow.get_stats()['total_count'] == 1
