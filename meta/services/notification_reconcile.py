# -*- coding: utf-8 -*-
"""通知投递影子对账（U-I1 / CAP-38）。

职责：
    - 以只读方式核对 ``change_events`` 投影状态与 ``notification_deliveries``
      投递集合是否一致，暴露漂移、卡单、重试超限、超龄等问题。
    - 并行迁移期（通知路径尚未切换到 outbound_pipeline）用于「双写对账」的
      差异取证；本模块**只读不写**，不改变任何对外行为。

聚合规则复用 ``change_event_dispatcher.aggregate_event_status``，与派发器
刷新状态保持同一真源，避免规则漂移。

问题类型（``issues[].type``）：
    event_status_mismatch    事件状态/原因与投递聚合结果不一致
    delivery_sending_stale   投递长时间停留在 sending（疑似卡单）
    delivery_failed_exhausted 投递 attempts 达上限仍为 failed（应为 dead）
    delivery_failed_over_age 投递超龄仍为 failed（应终态 dead）
    delivery_pending_over_age 投递超龄仍为 pending（worker 停滞）
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from meta.services.change_event_dispatcher import (
    DELIVERIES_TABLE,
    EVENTS_TABLE,
    MAX_DELIVERY_ATTEMPTS,
    RETRY_MAX_AGE_HOURS,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_SENDING,
    aggregate_event_status,
)

logger = logging.getLogger(__name__)

#: sending 状态超过该分钟数视为卡单
DEFAULT_STALE_SENDING_MINUTES = 30


def _parse_dt(value: Any) -> Optional[datetime]:
    """把库中的时间值解析为 naive datetime；无法解析返回 None。"""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    for fmt in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S.%f',
                '%Y-%m-%dT%H:%M:%S'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _age_minutes(started: Optional[datetime], now: datetime) -> Optional[float]:
    if started is None:
        return None
    return (now - started).total_seconds() / 60.0


def _delivery_started(row: Dict[str, Any]) -> Optional[datetime]:
    """投递起点：优先 created_at，其次 delivered_at，最后 next_retry_at。"""
    for key in ('created_at', 'delivered_at', 'next_retry_at'):
        parsed = _parse_dt(row.get(key))
        if parsed is not None:
            return parsed
    return None


def _scan_deliveries(
    ds,
    event_id: int,
) -> List[Dict[str, Any]]:
    return ds.find(DELIVERIES_TABLE, filters={'event_id': event_id}) or []


def reconcile(
    data_source,
    now: Optional[datetime] = None,
    stale_sending_minutes: float = DEFAULT_STALE_SENDING_MINUTES,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """只读对账：返回差异报告（不写库）。

    Args:
        data_source: 数据源（需提供 ``find``）。
        now: 参考时间，默认 ``datetime.now()``（便于测试注入）。
        stale_sending_minutes: sending 卡单阈值（分钟）。
        limit: 最多扫描的事件条数（按 id 升序）。

    Returns:
        报告字典：
            generated_at / scanned_events / scanned_deliveries /
            issue_counts / issues / ok
    """
    now = now or datetime.now()
    issues: List[Dict[str, Any]] = []
    scanned_events = 0
    scanned_deliveries = 0

    event_rows = data_source.find(
        EVENTS_TABLE, order_by='id ASC', limit=limit
    ) or []

    for event in event_rows:
        event_id = event.get('id')
        if not event_id:
            continue
        scanned_events += 1

        deliveries = _scan_deliveries(data_source, int(event_id))
        scanned_deliveries += len(deliveries)

        # —— 事件投影一致性（仅对有投递的事件判定）——
        if deliveries:
            statuses = [row.get('status') for row in deliveries]
            expected_status, expected_reason = aggregate_event_status(statuses)
            actual_status = event.get('status')
            actual_reason = event.get('status_reason')
            if (actual_status != expected_status
                    or (actual_reason or None) != (expected_reason or None)):
                issues.append({
                    'type': 'event_status_mismatch',
                    'event_id': int(event_id),
                    'expected_status': expected_status,
                    'expected_reason': expected_reason,
                    'actual_status': actual_status,
                    'actual_reason': actual_reason,
                })

        # —— 投递级问题 ——
        for row in deliveries:
            _check_delivery(row, now, stale_sending_minutes, issues)

    counts: Dict[str, int] = {}
    for issue in issues:
        counts[issue['type']] = counts.get(issue['type'], 0) + 1

    return {
        'generated_at': now.isoformat(),
        'scanned_events': scanned_events,
        'scanned_deliveries': scanned_deliveries,
        'issue_counts': counts,
        'issues': issues,
        'ok': not issues,
    }


def _check_delivery(
    row: Dict[str, Any],
    now: datetime,
    stale_sending_minutes: float,
    issues: List[Dict[str, Any]],
) -> None:
    status = row.get('status')
    delivery_id = row.get('id')
    event_id = row.get('event_id')
    attempts = int(row.get('attempts') or 0)
    age_min = _age_minutes(_delivery_started(row), now)

    if status == STATUS_SENDING:
        if age_min is not None and age_min >= stale_sending_minutes:
            issues.append({
                'type': 'delivery_sending_stale',
                'delivery_id': delivery_id,
                'event_id': event_id,
                'age_minutes': round(age_min, 1),
            })
        return

    if status == STATUS_FAILED:
        if attempts >= MAX_DELIVERY_ATTEMPTS:
            issues.append({
                'type': 'delivery_failed_exhausted',
                'delivery_id': delivery_id,
                'event_id': event_id,
                'attempts': attempts,
            })
        if age_min is not None and age_min >= RETRY_MAX_AGE_HOURS * 60:
            issues.append({
                'type': 'delivery_failed_over_age',
                'delivery_id': delivery_id,
                'event_id': event_id,
                'age_hours': round(age_min / 60.0, 1),
            })
        return

    if status == STATUS_PENDING:
        if age_min is not None and age_min >= RETRY_MAX_AGE_HOURS * 60:
            issues.append({
                'type': 'delivery_pending_over_age',
                'delivery_id': delivery_id,
                'event_id': event_id,
                'age_hours': round(age_min / 60.0, 1),
            })


def summarize(report: Dict[str, Any]) -> str:
    """把对账报告压缩成一行摘要（用于日志/CLI 输出）。"""
    if report.get('ok'):
        return (
            "通知对账无差异：events=%s deliveries=%s"
            % (report.get('scanned_events'), report.get('scanned_deliveries'))
        )
    return (
        "通知对账发现差异：events=%s deliveries=%s issues=%s 明细=%s"
        % (
            report.get('scanned_events'),
            report.get('scanned_deliveries'),
            report.get('issue_counts'),
            report.get('issues'),
        )
    )