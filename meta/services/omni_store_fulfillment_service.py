# -*- coding: utf-8 -*-
"""全渠道 O2 · 门店工作台只读视图与门店作业任务（§3.2 / O2-T3）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.alert_event_read_model import worklist as alert_event_worklist
from meta.services.omni_common import as_float, as_int, dumps_json, \
    loads_json, now, rows, scoped_rows, table_has_column
from meta.services.omni_pickup_service import mask_name, mask_phone

STORE_TASK_KINDS = (
    'store_pick', 'store_pack', 'store_handover', 'pickup_verify',
    'return_inspect', 'replenish', 'curbside_checkin',
)
#: 门店可见告警类型（S4 起读 alert_events，不再混入 STORE_TASK_KINDS）
STORE_ALERT_TYPES = (
    'atp_calibrate', 'offline_conflict', 'channel_off_shelf',
    'store_short_pick', 'promise_recalc', 'pickup_slot_release',
)


class OmniStoreFulfillmentService:
    def __init__(self, data_source):
        self.ds = data_source

    def workspace(self, location_id: int) -> Dict[str, Any]:
        """只读门店工作台：待办行/自提单/任务汇总（PII 掩码，不写事实）。"""
        location_id = as_int(location_id)
        lines: List[Dict[str, Any]] = []
        if table_has_column(self.ds, 'fulfillment_order_lines', 'location_id'):
            line_cols = {
                (row.get('name') if isinstance(row, dict) else row[1])
                for row in self.ds.query(
                    'PRAGMA table_info("fulfillment_order_lines")')}
            wanted = (
                'id', 'fulfillment_order_id', 'item_id', 'uom_id',
                'qty_requested', 'qty_fulfilled', 'status',
                'promised_ship_date', 'promised_delivery_date',
                'decision_key')
            select_sql = ', '.join(
                col if col in line_cols else 'NULL AS %s' % col
                for col in wanted)
            line_rows = rows(
                self.ds,
                'SELECT %s FROM fulfillment_order_lines WHERE location_id = ? '
                "AND COALESCE(status, 'pending') NOT IN "
                "('shipped', 'delivered', 'picked_up', 'fulfilled', "
                "'cancelled', 'rejected') ORDER BY id" % select_sql,
                [location_id])
            for row in line_rows:
                lines.append(dict(row))
        pickups: List[Dict[str, Any]] = []
        if table_has_column(self.ds, 'fulfillment_pickups', 'pickup_location_id'):
            pickup_rows = rows(
                self.ds,
                'SELECT id, fulfillment_order_id, pickup_code, pickup_mode, '
                'authorized_pickup_name, authorized_pickup_phone, ready_at, '
                'pickup_expires_at, status FROM fulfillment_pickups WHERE '
                "pickup_location_id = ? AND status IN ('pending', 'ready') "
                'ORDER BY id', [location_id])
            for row in pickup_rows:
                item = dict(row)
                item['authorized_pickup_name'] = mask_name(
                    item.get('authorized_pickup_name'))
                item['authorized_pickup_phone'] = mask_phone(
                    item.get('authorized_pickup_phone'))
                item['pickup_code'] = self._mask_code(item.get('pickup_code'))
                pickups.append(item)
        local_line_ids = {as_int(row.get('id')) for row in lines}
        task_count = 0
        if table_has_column(self.ds, 'tasks', 'id'):
            task_cols = [
                col for col in ('id', 'inputs', 'doc_ref_type', 'doc_ref_id')
                if table_has_column(self.ds, 'tasks', col)]
            placeholders = ', '.join('?' for _ in STORE_TASK_KINDS)
            kind_filter = (
                ' AND task_kind IN (%s)' % placeholders
                if table_has_column(self.ds, 'tasks', 'task_kind') else '')
            task_params: List[Any] = (
                list(STORE_TASK_KINDS) if kind_filter else [])
            found = rows(
                self.ds,
                "SELECT %s FROM tasks WHERE status IN "
                "('pending', 'in_progress')%s" % (
                    ', '.join(task_cols or ['id']), kind_filter),
                task_params)
            for task in found:
                payload = loads_json(task.get('inputs'), {}) or {}
                if not isinstance(payload, dict):
                    payload = {}
                if as_int(payload.get('location_id')) == location_id:
                    task_count += 1
                    continue
                if as_int(payload.get('fulfillment_line_id')) in local_line_ids:
                    task_count += 1
                    continue
                if str(task.get('doc_ref_type') or '') == \
                        'fulfillment_order_line' and \
                        as_int(task.get('doc_ref_id')) in local_line_ids:
                    task_count += 1
        alert_count = 0
        if table_has_column(self.ds, 'alert_events', 'id'):
            try:
                found_alerts = alert_event_worklist(
                    self.ds,
                    {'alert_type': list(STORE_ALERT_TYPES),
                     'status': ['open', 'acknowledged']},
                    order_by='last_seen_at', desc=True, limit=500,
                    include_payload=True)
            except Exception:  # noqa: BLE001 - 缺表/精简夹具降级为 0
                found_alerts = {'items': []}
            for event in found_alerts.get('items') or []:
                payload = event.get('payload') or {}
                if not isinstance(payload, dict):
                    payload = {}
                if as_int(payload.get('location_id')) == location_id:
                    alert_count += 1
                    continue
                if as_int(payload.get('fulfillment_line_id')) in local_line_ids:
                    alert_count += 1
        capacity = self._capacity_view(location_id, lines)
        return {
            'location_id': location_id,
            'generated_at': now(),
            'readonly': True,
            'counts': {
                'fulfillment_lines': len(lines),
                'pickups_pending': len([p for p in pickups
                                        if p.get('status') == 'pending']),
                'pickups_ready': len([p for p in pickups
                                      if p.get('status') == 'ready']),
                'open_tasks': task_count + alert_count,
                'open_alerts': alert_count,
            },
            'store_capacity_view': capacity,
            'fulfillment_lines': lines,
            'pickups': pickups,
            'task_kinds': list(STORE_TASK_KINDS),
            'alert_types': list(STORE_ALERT_TYPES),
        }

    def _capacity_view(self, location_id: int,
                       lines: List[Dict[str, Any]]) -> Dict[str, Any]:
        daily_capacity = None
        max_open_orders = None
        if table_has_column(self.ds, 'location_fulfillment_profiles',
                            'location_id'):
            profiles = scoped_rows(
                self.ds,
                'SELECT * FROM location_fulfillment_profiles '
                'WHERE location_id = ? ORDER BY id LIMIT 1',
                [location_id], 'location_fulfillment_profiles')
            if profiles:
                daily_capacity = as_int(
                    profiles[0].get('daily_capacity_qty')) or None
                max_open_orders = as_int(
                    profiles[0].get('max_open_orders')) or None
        today_assigned = round(sum(
            as_float(line.get('qty_requested')) for line in lines), 4)
        open_orders = len({as_int(line.get('fulfillment_order_id'))
                           for line in lines
                           if as_int(line.get('fulfillment_order_id'))})
        remaining = None
        load_ratio = None
        if daily_capacity:
            remaining = max(0.0, round(daily_capacity - today_assigned, 4))
            load_ratio = round(today_assigned / daily_capacity, 4)
        return {
            'location_id': location_id,
            'daily_capacity_qty': daily_capacity,
            'today_assigned_qty': today_assigned,
            'open_order_qty': open_orders,
            'max_open_orders': max_open_orders,
            'remaining_capacity': remaining,
            'load_ratio': load_ratio,
        }

    @staticmethod
    def _mask_code(code: Any) -> Optional[str]:
        text = str(code or '')
        if len(text) <= 4:
            return '****'
        return text[:2] + '****' + text[-2:]

    def ensure_store_tasks(self, fulfillment_line_id: int,
                           location_id: int = None,
                           kinds: Optional[List[str]] = None) -> List[str]:
        """按 fol:{id}:{kind} 幂等生成门店作业任务（tasks 表受限时安全跳过）。"""
        if not table_has_column(self.ds, 'tasks', 'id'):
            return []
        kinds = kinds or ['store_pick', 'store_pack', 'store_handover']
        created = []
        for kind in kinds:
            code = 'fol:%s:%s' % (as_int(fulfillment_line_id),
                                  kind.replace('store_', ''))
            if table_has_column(self.ds, 'tasks', 'code'):
                existing = rows(self.ds,
                                'SELECT id FROM tasks WHERE code = ?', [code])
                if existing:
                    continue
            row = {
                'id': code, 'code': code,
                'title': '门店作业 %s fol=%s' % (kind, as_int(fulfillment_line_id)),
                'description': '门店履约作业任务',
                'type': 'task', 'status': 'pending', 'priority': 'P1',
                'executor_type': 'human', 'task_kind': kind,
                'inputs': dumps_json({'fulfillment_line_id': as_int(fulfillment_line_id),
                                      'location_id': location_id}),
                'created_at': now(), 'created_by': 'system:omni',
            }
            cols = [key for key in row
                    if table_has_column(self.ds, 'tasks', key)]
            self.ds.execute(
                'INSERT INTO tasks (%s) VALUES (%s)'
                % (', '.join(cols), ', '.join('?' for _ in cols)),
                [row[key] for key in cols])
            created.append(code)
        return created
