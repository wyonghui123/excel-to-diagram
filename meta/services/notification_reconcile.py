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

from meta.core.outbound_pipeline import (
    actual_delivery_key,
    build_plan,
    diff_plan,
)
from meta.services.change_event_dispatcher import (
    DELIVERIES_TABLE,
    EVENTS_TABLE,
    MAX_DELIVERY_ATTEMPTS,
    RETRY_MAX_AGE_HOURS,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_SENDING,
    ChangeEventDispatcher,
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


def shadow_diff(
    data_source,
    now: Optional[datetime] = None,
    limit: Optional[int] = None,
    max_issues: int = 200,
) -> Dict[str, Any]:
    """影子对账：旁路重算「应有投递记录」并与实际投递行逐条 diff（只读）。

    与 ``reconcile`` 的分工：
        reconcile    校验已有数据的内部一致性（事件投影 vs 投递集合）
        shadow_diff  重算派发计划（订阅 + 通知规则 + 集成路由），验证新旧管道等价

    口径见 spec §18.12「影子产物可比记录」：只比较幂等键及
    channel / subscription_id / rule_id / target_type；状态类字段由旧路径独占。
    """
    now = now or datetime.now()
    dispatcher = ChangeEventDispatcher(data_source)
    issues: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    scanned_events = 0
    scanned_deliveries = 0
    skipped_deliveries = 0

    def _record(issue: Dict[str, Any]) -> None:
        kind = issue['type']
        counts[kind] = counts.get(kind, 0) + 1
        if len(issues) < max_issues:
            issues.append(issue)

    event_rows = data_source.find(
        EVENTS_TABLE, order_by='id ASC', limit=limit
    ) or []

    for event in event_rows:
        event_id = event.get('id')
        if not event_id:
            continue
        event_id = int(event_id)
        scanned_events += 1

        deliveries = _scan_deliveries(data_source, event_id)
        scanned_deliveries += len(deliveries)
        comparable: List[Dict[str, Any]] = []
        for row in deliveries:
            if actual_delivery_key(row) is None:
                # 旧库缺 recipient_key/source_id 的行无法映射，单列计数不误判
                skipped_deliveries += 1
            else:
                comparable.append(row)

        try:
            if dispatcher.outbound_validation_ok(event):
                plan = build_plan(event, dispatcher.plan_targets(event))
            else:
                # 出站校验不通过 → 旧路径零投递行，期望计划同样为空
                plan = []
        except Exception as exc:  # noqa: BLE001 - 单事件失败不阻断整体对账
            _record({
                'type': 'plan_error',
                'event_id': event_id,
                'error': str(exc)[:200],
            })
            continue

        for diff in diff_plan(plan, comparable):
            item = dict(diff)
            item['event_id'] = event_id
            _record(item)

    total = sum(counts.values())
    return {
        'generated_at': now.isoformat(),
        'scanned_events': scanned_events,
        'scanned_deliveries': scanned_deliveries,
        'skipped_deliveries': skipped_deliveries,
        'issue_counts': counts,
        'issues': issues,
        'issues_truncated': total > len(issues),
        'ok': not counts,
    }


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


def summarize_shadow(report: Dict[str, Any]) -> str:
    """影子对账一行摘要（用于日志/CLI 输出）。"""
    if report.get('ok'):
        return (
            "影子对账无差异：events=%s deliveries=%s skipped=%s"
            % (
                report.get('scanned_events'),
                report.get('scanned_deliveries'),
                report.get('skipped_deliveries'),
            )
        )
    return (
        "影子对账发现差异：events=%s deliveries=%s skipped=%s issues=%s 明细=%s"
        % (
            report.get('scanned_events'),
            report.get('scanned_deliveries'),
            report.get('skipped_deliveries'),
            report.get('issue_counts'),
            report.get('issues'),
        )
    )


def main(argv: Optional[List[str]] = None) -> int:
    """只读对账 CLI：

        python -m meta.services.notification_reconcile --shadow [--limit N]

    退出码：0 = 无差异；1 = 有差异（便于接入定时任务告警）。
    """
    import argparse
    import json

    from meta.core.datasource import get_platform_data_source

    parser = argparse.ArgumentParser(description='通知投递对账（只读）')
    parser.add_argument('--shadow', action='store_true',
                        help='旁路重算派发计划并与实际投递逐条 diff')
    parser.add_argument('--limit', type=int, default=None,
                        help='最多扫描的事件条数（按 id 升序）')
    parser.add_argument('--max-issues', type=int, default=200,
                        help='明细最多输出条数（计数不受限）')
    args = parser.parse_args(argv)

    data_source = get_platform_data_source()
    if args.shadow:
        report = shadow_diff(data_source, limit=args.limit,
                             max_issues=args.max_issues)
        print(summarize_shadow(report))
    else:
        report = reconcile(data_source, limit=args.limit)
        print(summarize(report))
    if not report.get('ok'):
        print(json.dumps(report.get('issues'), ensure_ascii=False, indent=2))
        return 1
    return 0


if __name__ == '__main__':  # pragma: no cover - CLI 入口
    raise SystemExit(main())