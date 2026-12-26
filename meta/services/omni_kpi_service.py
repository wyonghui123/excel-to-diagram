# -*- coding: utf-8 -*-
"""全渠道 KPI 计算服务（§6.6 统一视图与 KPI 读模型，O4-T5）。

口径：
  · 全部指标由事实表只读派生（可重建），不落 KPI 事实表；
  · ``decision_cost_gap`` 复用 :meth:`OmniReadModelService.routing_decision_kpi`，
    缺失记 0 并计算覆盖率；
  · 异常指标自动生成 ``tasks`` 记录（幂等 code = ``OMNI-KPI-{metric}-{date}``），
    阈值优先读取现有配置表 ``configuration_values``（``omni_kpi_<metric>``），
    缺失回退模块默认阈值；不新建告警配置表。
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.services.omni_common import (
    as_float, as_int, dumps_json, loads_json, now, rows, table_has_column,
    tenant_clause,
)
from meta.services.omni_read_model_service import OmniReadModelService

DEFAULT_THRESHOLDS: Dict[str, Dict[str, Any]] = {
    'inventory_accuracy': {'direction': 'below', 'limit': 0.95},
    'atp_commit_achievement_rate': {'direction': 'below', 'limit': 0.95},
    'oversell_negative_atp_alerts': {'direction': 'above', 'limit': 0},
    'online_ship_on_time_rate': {'direction': 'below', 'limit': 0.95},
    'pickup_no_show_rate': {'direction': 'above', 'limit': 0.10},
    'after_sale_timeliness_rate': {'direction': 'below', 'limit': 0.95},
    'platform_arbitration_overdue_count': {'direction': 'above', 'limit': 0},
    'return_rate': {'direction': 'above', 'limit': 0.10},
    'boris_ratio': {'direction': 'above', 'limit': 0.60},
    'cross_channel_return_rate': {'direction': 'above', 'limit': 0.20},
    'split_redispatch_rate': {'direction': 'above', 'limit': 0.20},
    'decision_cost_gap': {'direction': 'above', 'limit': 50.0},
}

RESOLVED_CASE_STATUSES = ('resolved', 'closed', 'completed', 'refunded', 'done')
REJECTED_CASE_STATUSES = ('rejected', 'cancelled', 'canceled')
FULFILLED_LINE_STATUSES = ('delivered', 'picked_up', 'fulfilled', 'shipped')


def _rate(numerator: float, denominator: float) -> Optional[float]:
    if not denominator:
        return None
    return round(float(numerator) / float(denominator), 4)


def _pct(values: List[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    rank = int(math.ceil(pct / 100.0 * len(ordered))) - 1
    rank = max(0, min(rank, len(ordered) - 1))
    return round(ordered[rank], 4)


def _hours_between(start: Any, end: Any) -> Optional[float]:
    left = _parse_time(start)
    right = _parse_time(end)
    if left is None or right is None:
        return None
    return round((right - left).total_seconds() / 3600.0, 4)


def _minutes_between(start: Any, end: Any) -> Optional[float]:
    hours = _hours_between(start, end)
    return None if hours is None else round(hours * 60.0, 4)


def _parse_time(value: Any) -> Optional[datetime]:
    if value is None or value == '':
        return None
    text = str(value).strip().replace('T', ' ')
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    if len(text) >= 10:
        try:
            return datetime.strptime(text[:10], '%Y-%m-%d')
        except ValueError:
            pass
    return None


def _date_text(value: Any) -> Optional[str]:
    if value is None or value == '':
        return None
    text = str(value).strip().replace('T', ' ')
    return text[:10]


class OmniKpiService:
    """KPI 快照服务（只读指标 + 异常自动 task）。"""

    def __init__(self, data_source):
        self.ds = data_source
        self.read_model = OmniReadModelService(data_source)

    # ------------------------------------------------------------------ 入口
    def snapshot(self, limit: int = 500, generate_tasks: bool = True,
                 thresholds: Optional[Dict[str, Dict[str, Any]]] = None,
                 metric_date: Optional[str] = None,
                 actor: str = 'system:omni') -> Dict[str, Any]:
        day = metric_date or _date_text(now()) or ''
        metrics = self._collect_metrics(limit=limit, day=day)
        merged = self._merge_thresholds(thresholds)
        alerts = self._evaluate_alerts(metrics, merged)
        created: List[Dict[str, Any]] = []
        if generate_tasks:
            for alert in alerts:
                task_code, existed, task_id = self._ensure_alert_task(
                    alert, day, actor)
                alert['task_code'] = task_code
                alert['task_id'] = task_id
                alert['task_existed'] = existed
                created.append({
                    'metric': alert['metric'], 'task_code': task_code,
                    'created': not existed,
                })
        return {
            'metric_date': day,
            'generated_at': now(),
            'metrics': metrics,
            'alerts': alerts,
            'alerts_total': len(alerts),
            'tasks': created,
            'thresholds': merged,
            'read_only_metrics': True,
        }

    def metrics(self, limit: int = 500,
                metric_date: Optional[str] = None) -> Dict[str, Any]:
        day = metric_date or _date_text(now()) or ''
        return self._collect_metrics(limit=limit, day=day)

    # ------------------------------------------------------------------ 指标
    def _collect_metrics(self, limit: int, day: str) -> Dict[str, Any]:
        metrics: Dict[str, Any] = {}
        metrics['inventory_accuracy'] = self._inventory_accuracy()
        metrics['atp_commit_achievement_rate'] = (
            self._atp_commit_achievement_rate())
        metrics['oversell_negative_atp_alerts'] = (
            self._oversell_negative_atp_alerts())
        metrics['online_ship_on_time_rate'] = self._online_ship_on_time_rate()
        metrics['store_pick_duration_minutes'] = self._task_duration(
            'store_pick')
        metrics['store_pack_duration_minutes'] = self._task_duration(
            'store_pack')
        metrics['store_handover_duration_minutes'] = self._task_duration(
            'store_handover')
        metrics['pickup_no_show_rate'] = self._pickup_no_show_rate()
        metrics['pickup_verify_duration_minutes'] = (
            self._pickup_verify_duration())
        metrics['return_rate'] = self._return_rate()
        metrics['boris_ratio'] = self._boris_ratio()
        metrics['cross_channel_return_rate'] = self._cross_channel_return_rate()
        metrics['exchange_conversion_rate'] = self._exchange_conversion_rate()
        metrics['after_sale_timeliness_rate'] = (
            self._after_sale_timeliness_rate())
        metrics['platform_arbitration_overdue_count'] = (
            self._platform_arbitration_overdue_count())
        metrics['split_redispatch_rate'] = self._split_redispatch_rate()
        metrics['store_fulfillment_cost_per_order'] = {
            'value': None, 'unit': 'CNY/order', 'status': 'pending_finance',
            'definition': '门店履约成本/单（O5 财务口径后补，不在本读模型估算）',
            'sources': ['O5 settlement ledger'],
        }
        penetration = self._member_metrics()
        metrics['member_penetration_rate'] = penetration['penetration']
        metrics['repeat_purchase_rate'] = penetration['repeat']
        metrics['decision_cost_gap'] = self._decision_cost_gap(limit)
        metrics['metric_date'] = {'value': day, 'unit': 'date',
                                  'definition': '统计日期'}
        return metrics

    def _metric(self, value, unit: str, definition: str,
                sources: List[str], **extra) -> Dict[str, Any]:
        payload = {
            'value': value, 'unit': unit, 'definition': definition,
            'sources': sources,
        }
        payload.update(extra)
        return payload

    def _safe_query(self, sql: str, params: Optional[List[Any]] = None
                    ) -> List[Dict[str, Any]]:
        try:
            return rows(self.ds, sql, params or [])
        except Exception:  # noqa: BLE001 - 缺表/缺列降级为空集
            return []

    def _alert_summary_by_type(self) -> List[Dict[str, Any]]:
        try:
            from meta.services.alert_event_read_model import summary_by_type
            return summary_by_type(self.ds) or []
        except Exception:  # noqa: BLE001 - 精简夹具缺告警表时降级为空集
            return []

    def _alert_open_count(self, alert_type: str) -> int:
        for entry in self._alert_summary_by_type():
            if str(entry.get('alert_type')) == alert_type:
                return as_int(entry.get('open_count'))
        return 0

    def _inventory_accuracy(self) -> Dict[str, Any]:
        kind_list = ('stocktake_calibrate', 'inventory_calibration')
        result = self._safe_query(
            'SELECT status FROM tasks WHERE task_kind IN (?, ?)',
            list(kind_list))
        total = len(result)
        done = sum(1 for row in result
                   if str(row.get('status') or '').lower()
                   in ('done', 'completed', 'finished', 'closed'))
        for entry in self._alert_summary_by_type():
            if str(entry.get('alert_type')) != 'atp_calibrate':
                continue
            entry_total = as_int(entry.get('total'))
            entry_open = as_int(entry.get('open_count'))
            total += entry_total
            done += max(entry_total - entry_open, 0)
        return self._metric(
            _rate(done, total), 'ratio',
            '盘点/校准任务闭环率（已完成任务数 / 校准任务总数）',
            ['tasks.task_kind', 'tasks.status',
             'alert_events.alert_type=atp_calibrate', 'alert_events.status'],
            numerator=done, denominator=total)

    def _atp_commit_achievement_rate(self) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'fulfillment_order_lines', 'id'):
            return self._metric(None, 'ratio',
                                '履约行按承诺日期达成率', [])
        has_delivery = table_has_column(
            self.ds, 'fulfillment_order_lines', 'promised_delivery_date')
        has_ship = table_has_column(
            self.ds, 'fulfillment_order_lines', 'promised_ship_date')
        if not has_delivery and not has_ship:
            return self._metric(None, 'ratio',
                                '履约行按承诺日期达成率（无承诺日期列）', [])
        promise_col = ('promised_delivery_date' if has_delivery
                       else 'promised_ship_date')
        parts = ['%s AS promise_at' % promise_col]
        for col in ('status', 'delivered_at', 'picked_up_at', 'shipped_at'):
            if table_has_column(self.ds, 'fulfillment_order_lines', col):
                parts.append('%s AS %s' % (col, col))
            else:
                parts.append('NULL AS %s' % col)
        sql = ('SELECT %s FROM fulfillment_order_lines WHERE %s IS NOT NULL'
               % (', '.join(parts), promise_col))
        params: List[Any] = []
        clause, clause_params = tenant_clause(
            self.ds, 'fulfillment_order_lines')
        sql += clause
        params.extend(clause_params)
        line_rows = self._safe_query(sql, params)
        total = len(line_rows)
        achieved = 0
        for row in line_rows:
            if str(row.get('status') or '').lower() in (
                    'cancelled', 'rejected'):
                continue
            completed_at = (row.get('delivered_at') or row.get('picked_up_at')
                            or row.get('shipped_at'))
            promise_date = _date_text(row.get('promise_at'))
            done_date = _date_text(completed_at)
            if done_date and promise_date and done_date <= promise_date:
                achieved += 1
        return self._metric(
            _rate(achieved, total), 'ratio',
            '按承诺日期：承诺日期内完成（签收/自提/发货）的行占比',
            ['fulfillment_order_lines.promised_delivery_date',
             'fulfillment_order_lines.promised_ship_date',
             'fulfillment_order_lines.shipped_at/delivered_at/picked_up_at'],
            numerator=achieved, denominator=total)

    def _oversell_negative_atp_alerts(self) -> Dict[str, Any]:
        count = 0
        if table_has_column(self.ds, 'audit_logs', 'action'):
            found = self._safe_query(
                "SELECT COUNT(*) AS c FROM audit_logs "
                "WHERE action LIKE '%NEGATIVE_ATP%'")
            if found:
                count += as_int(found[0].get('c'))
        count += self._alert_open_count('offline_conflict')
        return self._metric(
            count, 'count',
            '超卖/负 ATP 告警数（audit_logs NEGATIVE_ATP* + 未闭环离线冲突）',
            ['audit_logs.action',
             'alert_events.alert_type=offline_conflict',
             'alert_events.status'])

    def _online_ship_on_time_rate(self) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'channel_order_exts', 'shop_id') \
                or not table_has_column(self.ds, 'channel_order_exts',
                                        'ship_deadline_at'):
            return self._metric(None, 'ratio', '线上单门店发货及时率', [])
        sql = ('SELECT e.sales_order_id AS sales_order_id, '
               'e.ship_deadline_at AS ship_deadline_at FROM '
               'channel_order_exts e WHERE e.shop_id IS NOT NULL '
               'AND e.ship_deadline_at IS NOT NULL')
        params: List[Any] = []
        clause, clause_params = tenant_clause(
            self.ds, 'channel_order_exts', alias='e')
        sql += clause
        params.extend(clause_params)
        ext_rows = self._safe_query(sql, params)
        total = len(ext_rows)
        if not total:
            return self._metric(None, 'ratio', '线上单门店发货及时率',
                                ['channel_order_exts.ship_deadline_at'],
                                numerator=0, denominator=0)
        order_ids = [as_int(row.get('sales_order_id')) for row in ext_rows
                     if as_int(row.get('sales_order_id'))]
        shipped_map: Dict[int, str] = {}
        if order_ids and table_has_column(self.ds, 'fulfillment_orders',
                                          'order_id'):
            fo_sql = ('SELECT id, order_id FROM fulfillment_orders WHERE '
                      'order_id IS NOT NULL')
            fo_rows = self._safe_query(fo_sql)
            fo_to_order = {
                as_int(row.get('id')): as_int(row.get('order_id'))
                for row in fo_rows if as_int(row.get('id'))}
            if fo_to_order and table_has_column(
                    self.ds, 'fulfillment_order_lines', 'shipped_at'):
                fo_ids = list(fo_to_order.keys())
                sql_line = ('SELECT fulfillment_order_id, shipped_at FROM '
                            'fulfillment_order_lines WHERE shipped_at IS NOT '
                            'NULL AND fulfillment_order_id IN (%s)'
                            % ', '.join('?' for _ in fo_ids))
                for line in self._safe_query(sql_line, fo_ids):
                    order_id = fo_to_order.get(
                        as_int(line.get('fulfillment_order_id')))
                    shipped_at = line.get('shipped_at')
                    if not order_id or not shipped_at:
                        continue
                    prev = shipped_map.get(order_id)
                    if not prev or str(shipped_at) < str(prev):
                        shipped_map[order_id] = str(shipped_at)
        on_time = 0
        for row in ext_rows:
            order_id = as_int(row.get('sales_order_id'))
            deadline = str(row.get('ship_deadline_at') or '')
            shipped_at = shipped_map.get(order_id)
            if shipped_at and deadline and shipped_at <= deadline:
                on_time += 1
        return self._metric(
            _rate(on_time, total), 'ratio',
            '线上平台单在 ship_deadline_at 前发货的占比',
            ['channel_order_exts.ship_deadline_at',
             'fulfillment_order_lines.shipped_at'],
            numerator=on_time, denominator=total)

    def _task_duration(self, task_kind: str) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'tasks', 'created_at'):
            return self._metric(None, 'minutes', '门店作业时长 P50/P90', [])
        parts = ['created_at AS created_at']
        for col in ('finished_at', 'updated_at', 'status'):
            if table_has_column(self.ds, 'tasks', col):
                parts.append('%s AS %s' % (col, col))
            else:
                parts.append('NULL AS %s' % col)
        sql = ('SELECT %s FROM tasks WHERE task_kind = ?' %
               ', '.join(parts))
        task_rows = self._safe_query(sql, [task_kind])
        durations: List[float] = []
        for row in task_rows:
            status = str(row.get('status') or '').lower()
            end = row.get('finished_at') or (
                row.get('updated_at') if status in (
                    'done', 'completed', 'finished', 'closed') else None)
            minutes = _minutes_between(row.get('created_at'), end)
            if minutes is not None and minutes >= 0:
                durations.append(minutes)
        p50 = _pct(durations, 50)
        p90 = _pct(durations, 90)
        return self._metric(
            p90, 'minutes',
            '门店 %s 作业时长（created_at → finished_at）P50/P90' % task_kind,
            ['tasks.task_kind', 'tasks.created_at', 'tasks.finished_at'],
            p50=p50, p90=p90, samples=len(durations))

    def _pickup_no_show_rate(self) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'fulfillment_pickups', 'status'):
            return self._metric(None, 'ratio', '自提爽约率', [])
        sql = ('SELECT status FROM fulfillment_pickups WHERE status IN '
               "('completed', 'expired')")
        params: List[Any] = []
        clause, clause_params = tenant_clause(self.ds, 'fulfillment_pickups')
        sql += clause
        params.extend(clause_params)
        pk_rows = self._safe_query(sql, params)
        completed = sum(1 for row in pk_rows
                        if str(row.get('status')) == 'completed')
        expired = sum(1 for row in pk_rows
                      if str(row.get('status')) == 'expired')
        denom = completed + expired
        return self._metric(
            _rate(expired, denom), 'ratio',
            '自提爽约率 = expired / (completed + expired)',
            ['fulfillment_pickups.status'],
            numerator=expired, denominator=denom)

    def _pickup_verify_duration(self) -> Dict[str, Any]:
        if table_has_column(self.ds, 'fulfillment_pickups', 'picked_up_at') \
                and table_has_column(self.ds, 'fulfillment_pickups',
                                     'ready_at'):
            sql = ('SELECT ready_at, picked_up_at FROM fulfillment_pickups '
                   'WHERE ready_at IS NOT NULL AND picked_up_at IS NOT NULL')
            params: List[Any] = []
            clause, clause_params = tenant_clause(self.ds,
                                                  'fulfillment_pickups')
            sql += clause
            params.extend(clause_params)
            durations: List[float] = []
            for row in self._safe_query(sql, params):
                minutes = _minutes_between(row.get('ready_at'),
                                           row.get('picked_up_at'))
                if minutes is not None and minutes >= 0:
                    durations.append(minutes)
            p50 = _pct(durations, 50)
            p90 = _pct(durations, 90)
            return self._metric(
                p90, 'minutes',
                '核销时长（ready_at → picked_up_at）P50/P90',
                ['fulfillment_pickups.ready_at',
                 'fulfillment_pickups.picked_up_at'],
                p50=p50, p90=p90, samples=len(durations))
        return self._metric(None, 'minutes', '核销时长', [])

    def _return_rate(self) -> Dict[str, Any]:
        orders_total = 0
        if table_has_column(self.ds, 'sales_orders', 'id'):
            found = self._safe_query('SELECT COUNT(*) AS c FROM sales_orders')
            if found:
                orders_total = as_int(found[0].get('c'))
        after_sale = 0
        if table_has_column(self.ds, 'cases', 'source_object_type'):
            case_rows = self._safe_query(
                "SELECT status FROM cases WHERE "
                "source_object_type = 'sales_order'")
            after_sale = sum(
                1 for row in case_rows
                if str(row.get('status') or '').lower()
                not in REJECTED_CASE_STATUSES)
        denom = orders_total
        if not denom:
            denom = after_sale
        value = _rate(after_sale, denom) if orders_total else None
        return self._metric(
            value, 'ratio',
            '退货率 = 有效销售单售后工单数 / 销售单总数',
            ['cases.source_object_type', 'sales_orders.id'],
            numerator=after_sale, denominator=denom)

    def _boris_ratio(self) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'audit_logs', 'action'):
            return self._metric(None, 'ratio', 'BORIS 占比', [])
        log_rows = self._safe_query(
            "SELECT new_value, extra_data FROM audit_logs WHERE "
            "action = 'after_sale_created'")
        total = 0
        boris = 0
        for row in log_rows:
            payload = loads_json(row.get('new_value'), None) \
                or loads_json(row.get('extra_data'), None) or {}
            text = str(payload).lower()
            if 'source_type' in payload:
                src_type = str(payload.get('source_type') or '')
                if src_type and src_type not in ('sales_order', 'ecommerce'):
                    continue
            total += 1
            if 'boris' in text:
                boris += 1
        return self._metric(
            _rate(boris, total), 'ratio',
            'BORIS 占比 = 线上售后中路由到门店/通店退货（含 boris 原因）的占比',
            ['audit_logs.action=after_sale_created'],
            numerator=boris, denominator=total)

    def _cross_channel_return_rate(self) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'retail_returns', 'id'):
            return self._metric(None, 'ratio', '跨渠道退换率', [])
        if table_has_column(self.ds, 'retail_returns', 'original_store_id'):
            sql = ('SELECT store_id, original_store_id FROM retail_returns '
                   'WHERE store_id IS NOT NULL')
            params: List[Any] = []
            clause, clause_params = tenant_clause(self.ds, 'retail_returns')
            sql += clause
            params.extend(clause_params)
            ret_rows = self._safe_query(sql, params)
        else:
            return self._metric(None, 'ratio', '跨渠道退换率（缺列）', [])
        total = len(ret_rows)
        cross = sum(1 for row in ret_rows
                    if row.get('original_store_id') is not None
                    and as_int(row.get('original_store_id'))
                    != as_int(row.get('store_id')))
        return self._metric(
            _rate(cross, total), 'ratio',
            '跨渠道退换率 = 原门店 != 退货门店 的退货单 / 退货单总数',
            ['retail_returns.store_id', 'retail_returns.original_store_id'],
            numerator=cross, denominator=total)

    def _exchange_conversion_rate(self) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'retail_returns', 'id'):
            return self._metric(None, 'ratio', '换货转化率', [])
        select_cols = ['status']
        if table_has_column(self.ds, 'retail_returns',
                            'exchange_transaction_id'):
            select_cols.append('exchange_transaction_id')
        sql = 'SELECT %s FROM retail_returns' % ', '.join(select_cols)
        params: List[Any] = []
        clause, clause_params = tenant_clause(self.ds, 'retail_returns')
        sql += ' WHERE 1 = 1' + clause
        params.extend(clause_params)
        ret_rows = self._safe_query(sql, params)
        effective = [row for row in ret_rows
                     if str(row.get('status') or '').lower()
                     not in ('rejected', 'reversed', 'cancelled', 'canceled')]
        total = len(effective)
        exchanged = sum(1 for row in effective
                        if as_int(row.get('exchange_transaction_id')))
        return self._metric(
            _rate(exchanged, total), 'ratio',
            '换货转化率 = 关联换货交易的退货单 / 有效退货单',
            ['retail_returns.exchange_transaction_id'],
            numerator=exchanged, denominator=total)

    def _after_sale_timeliness_rate(self) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'cases', 'id') \
                or not table_has_column(self.ds, 'cases', 'due_at'):
            return self._metric(None, 'ratio', '售后时效达成率', [])
        parts = ['status AS status']
        for col in ('created_at', 'resolved_at', 'due_at'):
            if table_has_column(self.ds, 'cases', col):
                parts.append('%s AS %s' % (col, col))
            else:
                parts.append('NULL AS %s' % col)
        sql = 'SELECT %s FROM cases WHERE due_at IS NOT NULL' % ', '.join(parts)
        params: List[Any] = []
        clause, clause_params = tenant_clause(self.ds, 'cases')
        sql += clause
        params.extend(clause_params)
        case_rows = self._safe_query(sql, params)
        total = len(case_rows)
        if not total:
            return self._metric(None, 'ratio', '售后时效达成率', [],
                                numerator=0, denominator=0)
        current = now()
        on_time = 0
        for row in case_rows:
            status = str(row.get('status') or '').lower()
            resolved_at = row.get('resolved_at')
            due_at = str(row.get('due_at') or '')
            if resolved_at and due_at and str(resolved_at) <= due_at:
                on_time += 1
            elif (not resolved_at and status not in RESOLVED_CASE_STATUSES
                  and status not in REJECTED_CASE_STATUSES
                  and due_at and current <= due_at):
                on_time += 1
        return self._metric(
            _rate(on_time, total), 'ratio',
            '售后时效达成率 = due_at 前解决（或未超时进行中）/ 有 SLA 工单数',
            ['cases.due_at', 'cases.resolved_at', 'cases.status'],
            numerator=on_time, denominator=total)

    def _platform_arbitration_overdue_count(self) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'cases', 'due_at'):
            return self._metric(0, 'count', '平台仲裁超时数', [])
        sql = ('SELECT id, status, due_at FROM cases WHERE due_at IS NOT '
               'NULL AND due_at < ?')
        current = now()
        rows_found = self._safe_query(sql, [current])
        overdue = sum(
            1 for row in rows_found
            if str(row.get('status') or '').lower()
            not in RESOLVED_CASE_STATUSES
            and str(row.get('status') or '').lower()
            not in REJECTED_CASE_STATUSES)
        return self._metric(
            overdue, 'count',
            '超时未闭环售后/平台仲裁工单数（due_at < now）',
            ['cases.due_at', 'cases.status'])

    def _split_redispatch_rate(self) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'rule_hit_logs', 'rule_type'):
            return self._metric(None, 'ratio', '拆单/重派率', [])
        log_rows = self._safe_query(
            'SELECT rule_type, outcome FROM rule_hit_logs')
        total = len(log_rows)
        split_or_redispatch = sum(
            1 for row in log_rows
            if str(row.get('rule_type') or '').lower()
            in ('split_merge', 'redispatch'))
        return self._metric(
            _rate(split_or_redispatch, total), 'ratio',
            '拆单/重派率 = rule_hit_logs(split_merge|redispatch) / 规则命中总数',
            ['rule_hit_logs.rule_type'],
            numerator=split_or_redispatch, denominator=total)

    def _member_metrics(self) -> Dict[str, Dict[str, Any]]:
        orders: List[Dict[str, Any]] = []
        if table_has_column(self.ds, 'retail_transactions', 'member_ref'):
            parts = ['member_ref AS member_ref']
            if table_has_column(self.ds, 'retail_transactions', 'status'):
                parts.append('status AS status')
            else:
                parts.append("'posted' AS status")
            sql = 'SELECT %s FROM retail_transactions' % ', '.join(parts)
            params: List[Any] = []
            clause, clause_params = tenant_clause(self.ds, 'retail_transactions')
            sql += ' WHERE 1 = 1' + clause
            params.extend(clause_params)
            for row in self._safe_query(sql, params):
                if str(row.get('status') or '').lower() == 'voided':
                    continue
                orders.append({'member_ref': row.get('member_ref')})
        if table_has_column(self.ds, 'sales_orders', 'member_ref'):
            sql = 'SELECT member_ref FROM sales_orders'
            params = []
            clause, clause_params = tenant_clause(self.ds, 'sales_orders')
            sql += ' WHERE 1 = 1' + clause
            params.extend(clause_params)
            for row in self._safe_query(sql, params):
                orders.append({'member_ref': row.get('member_ref')})
        total = len(orders)
        with_member = sum(1 for row in orders if row.get('member_ref'))
        penetration = self._metric(
            _rate(with_member, total), 'ratio',
            '会员渗透率 = 关联 member_ref 的订单（POS + 销售单）/ 全部订单',
            ['retail_transactions.member_ref', 'sales_orders.member_ref'],
            numerator=with_member, denominator=total)
        counts: Dict[str, int] = {}
        for row in orders:
            ref = row.get('member_ref')
            if ref:
                counts[str(ref)] = counts.get(str(ref), 0) + 1
        repeat_members = sum(1 for c in counts.values() if c >= 2)
        repeat = self._metric(
            _rate(repeat_members, len(counts)), 'ratio',
            '全渠道复购率 = 下单 >= 2 次的会员 / 有下单会员数',
            ['retail_transactions.member_ref', 'sales_orders.member_ref'],
            numerator=repeat_members, denominator=len(counts))
        return {'penetration': penetration, 'repeat': repeat}

    def _decision_cost_gap(self, limit: int) -> Dict[str, Any]:
        raw = self.read_model.routing_decision_kpi(limit=limit)
        total = as_int(raw.get('total'))
        with_gap = as_int(raw.get('with_gap'))
        missing = as_int(raw.get('missing_gap'))
        value = raw.get('avg_decision_cost_gap')
        if value is None:
            value = 0.0
        return self._metric(
            round(as_float(value), 4), 'CNY',
            '路由决策成本差：所选方案相对未选中最高分候选的估算成本差'
            '（缺失记 0，仅计覆盖率）',
            ['rule_hit_logs.rule_type=route', 'rule_hit_logs.action_result'],
            coverage_rate=_rate(with_gap, total) or 0.0,
            total=total, with_gap=with_gap, missing_gap=missing,
            avg_decision_cost_gap=raw.get('avg_decision_cost_gap'),
            total_decision_cost_gap=raw.get('total_decision_cost_gap', 0.0),
            currency=raw.get('currency', 'CNY'),
            items=raw.get('items') or [])

    # ------------------------------------------------------------------ 阈值
    def _merge_thresholds(self, overrides: Optional[Dict[str, Dict[str, Any]]]
                          ) -> Dict[str, Dict[str, Any]]:
        merged = {key: dict(value) for key, value in DEFAULT_THRESHOLDS.items()}
        if table_has_column(self.ds, 'configuration_values',
                            'attribute_code') \
                and table_has_column(self.ds, 'configuration_values',
                                     'value_number'):
            for row in self._safe_query(
                    "SELECT attribute_code, value_number FROM "
                    "configuration_values WHERE attribute_code LIKE "
                    "'omni_kpi_%' OR attribute_code LIKE 'omni.kpi.%'"):
                code = str(row.get('attribute_code') or '')
                metric_key = (code.replace('omni_kpi_', '')
                              .replace('omni.kpi.', '').replace('.', '_'))
                if row.get('value_number') is None:
                    continue
                entry = merged.setdefault(metric_key, {
                    'direction': 'above', 'limit': None})
                entry['limit'] = as_float(row.get('value_number'))
        for key, value in (overrides or {}).items():
            if isinstance(value, dict):
                entry = merged.setdefault(key, {})
                entry.update(value)
            else:
                entry = merged.setdefault(key, {'direction': 'above'})
                entry['limit'] = as_float(value)
        return merged

    def _evaluate_alerts(self, metrics: Dict[str, Any],
                         thresholds: Dict[str, Dict[str, Any]]
                         ) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        for metric_key, threshold in thresholds.items():
            metric = metrics.get(metric_key) or {}
            value = metric.get('value')
            if value is None or isinstance(value, (dict, str)):
                continue
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            limit = threshold.get('limit')
            if limit is None:
                continue
            direction = str(threshold.get('direction') or 'above')
            triggered = numeric < float(limit) if direction == 'below' \
                else numeric > float(limit)
            if not triggered:
                continue
            alerts.append({
                'metric': metric_key,
                'value': numeric,
                'unit': metric.get('unit'),
                'threshold': {'direction': direction,
                              'limit': float(limit)},
                'definition': metric.get('definition'),
            })
        return alerts

    def _table_columns(self, table: str) -> List[str]:
        try:
            info = rows(self.ds, 'PRAGMA table_info("%s")' % table)
            return [str(row.get('name')) for row in info]
        except Exception:  # noqa: BLE001
            return []

    def _ensure_alert_task(self, alert: Dict[str, Any], day: str,
                           actor: str) -> tuple:
        metric_key = str(alert.get('metric') or 'metric')
        code = 'OMNI-KPI-%s-%s' % (metric_key.upper(), day.replace('-', ''))
        cols = self._table_columns('tasks')
        if not cols:
            return code, False, None
        if 'code' in cols:
            existing = self._safe_query(
                'SELECT id FROM tasks WHERE code = ?', [code])
            if existing:
                return code, True, existing[0].get('id')
        moment = now()
        row = {
            'id': code, 'code': code,
            'title': 'KPI 异常：%s' % metric_key,
            'description': '指标值 %s 触发阈值 %s' % (
                alert.get('value'), alert.get('threshold')),
            'type': 'task', 'status': 'pending', 'priority': 'P1',
            'executor_type': 'human',
            'inputs': dumps_json({
                'metric': metric_key,
                'value': alert.get('value'),
                'threshold': alert.get('threshold'),
                'metric_date': day,
                'definition': alert.get('definition'),
            }),
            'created_at': moment,
            'created_by': actor or 'system:omni',
        }
        keys = [key for key in row if key in cols]
        try:
            self.ds.execute(
                'INSERT INTO tasks (%s) VALUES (%s)'
                % (', '.join(keys), ', '.join('?' for _ in keys)),
                [row[key] for key in keys])
        except Exception:  # noqa: BLE001 - task 写入失败不阻断 KPI 查询
            return code, False, None
        return code, False, code
