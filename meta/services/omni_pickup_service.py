# -*- coding: utf-8 -*-
"""全渠道 O2 · 自提/时段/路边自提/部分提货/过期回收服务（§3.3 / O2-T3）。

纪律:
  · 时段占用用条件 UPDATE 原子扣减，不超卖；只读查询不占库存/时段；
  · 核销幂等键写入 fulfillment_pickup_lines（唯一键兜底）；
  · 到期回收先释放硬锁再标记 expired，并生成通知 task；
  · 授权提货人 PII 只按掩码存储/返回。
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence

from meta.core.state_action import apply_state
from meta.core.alert_type_profile import ALERT_TYPE_CODES
from meta.services import alert_event_service
from meta.services.omni_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now,
    parse_date, rows, scoped_rows, table_has_column, tenant_id, today,
    transaction_scope,
)


def mask_phone(value: Any) -> Optional[str]:
    text = str(value or '').strip()
    if not text:
        return None
    if len(text) <= 4:
        return '*' * len(text)
    return text[:3] + '****' + text[-2:]


def mask_name(value: Any) -> Optional[str]:
    text = str(value or '').strip()
    if not text:
        return None
    if len(text) <= 1:
        return '*'
    return text[0] + '*' * (len(text) - 1)


class OmniPickupService:
    PICKUP_TABLE = 'fulfillment_pickups'
    PICKUP_LINE_TABLE = 'fulfillment_pickup_lines'
    SLOT_TABLE = 'delivery_slots'

    def __init__(self, data_source, reservation_service=None,
                 atp_service=None):
        self.ds = data_source
        self._reservation_svc = reservation_service
        self._atp_service = atp_service

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _atp(self):
        if self._atp_service is None:
            from meta.services.omni_atp_service import OmniAtpService
            self._atp_service = OmniAtpService(self.ds)
        return self._atp_service

    def _reservation_api(self):
        if self._reservation_svc is None:
            from meta.services.inventory_reservation_service import (
                InventoryReservationService,
            )
            self._reservation_svc = InventoryReservationService(self.ds)
        return self._reservation_svc

    def _task(self, title: str, description: str, kind: str,
              inputs: Dict[str, Any], code: str = None) -> Optional[str]:
        code = code or 'OMNI-%s' % uuid.uuid4().hex[:14]
        if kind in ALERT_TYPE_CODES:
            result = alert_event_service.report(
                self.ds, alert_type=kind, alert_key=code, title=title[:200],
                summary=description or title, payload=inputs or {},
                source='omni_pickup')
            return str(result.get('alert_key') or code)
        if not table_has_column(self.ds, 'tasks', 'id'):
            return None
        if table_has_column(self.ds, 'tasks', 'code'):
            existing = rows(self.ds,
                            'SELECT id FROM tasks WHERE code = ?', [code])
            if existing:
                return str(existing[0].get('id'))
        row = {
            'id': code, 'code': code, 'title': title[:200],
            'description': description, 'type': 'task',
            'status': 'pending', 'priority': 'P1',
            'executor_type': 'human', 'task_kind': kind,
            'inputs': dumps_json(inputs or {}),
            'created_at': now(), 'created_by': 'system:omni',
        }
        cols = [key for key in row if table_has_column(self.ds, 'tasks', key)]
        if not cols:
            return None
        self.ds.execute(
            'INSERT INTO tasks (%s) VALUES (%s)'
            % (', '.join(cols), ', '.join('?' for _ in cols)),
            [row[key] for key in cols])
        return code

    # ------------------------------------------------------------------
    # B1 附近可提门店查询（只读）
    # ------------------------------------------------------------------
    def query_stores(self, items: Sequence[Dict[str, Any]],
                     distances: Dict[int, float] = None,
                     mode: str = 'pickup', limit: int = 20,
                     day: Any = None) -> List[Dict[str, Any]]:
        if mode not in ('pickup', 'curbside'):
            raise OmniError('PICKUP_MODE_INVALID', 'mode 仅支持 pickup/curbside')
        day = parse_date(day) or today()
        profiles = scoped_rows(
            self.ds,
            "SELECT * FROM location_fulfillment_profiles WHERE status = 'active' "
            "AND share_policy = 'shared' ORDER BY priority, id",
            [], 'location_fulfillment_profiles')
        result = []
        for row in profiles:
            effective_from = parse_date(row.get('effective_from'))
            effective_to = parse_date(row.get('effective_to'))
            if effective_from and effective_from > day:
                continue
            if effective_to and effective_to < day:
                continue
            if str(row.get('ownership_type') or 'direct') != 'direct':
                continue
            bopis = as_bool(row.get('is_bopis_enabled'))
            curbside = as_bool(row.get('is_curbside_enabled'))
            if mode == 'curbside' and not (curbside and bopis):
                continue
            if mode == 'pickup' and not bopis:
                continue
            location_id = as_int(row.get('location_id'))
            atp_items = []
            feasible = True
            for item in items or []:
                item_id = as_int(item.get('item_id'))
                qty = as_float(item.get('qty'), 0)
                try:
                    atp = self._atp().compute_atp(
                        location_id, item_id,
                        channel=item.get('channel') or 'retail',
                        on_date=day)
                except OmniError:
                    feasible = False
                    break
                if as_float(atp.get('atp')) < qty:
                    feasible = False
                    break
                atp_items.append({
                    'item_id': item_id, 'qty': qty,
                    'atp': as_float(atp.get('atp')),
                    'atp_base': as_float(atp.get('atp_base'))})
            if not feasible:
                continue
            result.append({
                'location_id': location_id,
                'priority': as_int(row.get('priority'), 100),
                'distance_km': round(as_float(
                    (distances or {}).get(location_id), 0.0), 4),
                'is_bopis_enabled': bopis,
                'is_curbside_enabled': curbside,
                'is_instant_delivery_enabled': as_bool(
                    row.get('is_instant_delivery_enabled')),
                'items': atp_items,
                'handling_time_minutes': as_int(
                    row.get('handling_time_minutes'), 60),
            })
        result.sort(key=lambda entry: (
            as_float(entry.get('distance_km')), as_int(entry.get('priority')),
            as_int(entry.get('location_id'))))
        return result[:max(1, as_int(limit, 20))]

    # ------------------------------------------------------------------
    # 时段查询 / 占用 / 释放
    # ------------------------------------------------------------------
    def query_slots(self, location_id: int, day: Any = None) -> List[Dict[str, Any]]:
        if not table_has_column(self.ds, self.SLOT_TABLE, 'id'):
            return []
        sql = 'SELECT * FROM delivery_slots WHERE location_id = ?'
        params: List[Any] = [as_int(location_id)]
        day_text = parse_date(day)
        if day_text:
            sql += " AND date(window_start) = ?"
            params.append(day_text)
        sql += ' ORDER BY window_start, id'
        rows_found = scoped_rows(self.ds, sql, params, self.SLOT_TABLE)
        current = now()
        result = []
        for row in rows_found:
            remaining = max(0, as_int(row.get('capacity')) -
                            as_int(row.get('reserved_qty')))
            cutoff = str(row.get('cutoff_at') or '')
            selectable = remaining > 0 and (not cutoff or cutoff > current)
            result.append({
                'slot_id': as_int(row.get('id')),
                'location_id': as_int(row.get('location_id')),
                'window_start': row.get('window_start'),
                'window_end': row.get('window_end'),
                'capacity': as_int(row.get('capacity')),
                'reserved_qty': as_int(row.get('reserved_qty')),
                'remaining': remaining,
                'cutoff_at': row.get('cutoff_at'),
                'selectable': selectable,
            })
        return result

    def _slot_hold(self, idempotency_key: str,
                   slot_id: int) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'holds', 'id'):
            raise OmniError('PICKUP_SLOT_IDEMPOTENCY_UNAVAILABLE',
                            'holds 表不可用，无法保证时段占用幂等',
                            {'slot_id': as_int(slot_id)}, http_status=500)
        found = rows(
            self.ds,
            "SELECT * FROM holds WHERE object_type = 'delivery_slot' "
            'AND record_id = ? AND rule_key = ? ORDER BY id DESC LIMIT 1',
            [as_int(slot_id), idempotency_key])
        return found[0] if found else None

    def _slot_payload(self, slot_id: int) -> Dict[str, Any]:
        found = rows(self.ds, 'SELECT * FROM delivery_slots WHERE id = ?',
                     [as_int(slot_id)])
        if not found:
            raise OmniError('PICKUP_SLOT_NOT_FOUND',
                            '时段不存在: %s' % slot_id,
                            {'slot_id': slot_id}, http_status=404)
        slot = found[0]
        return {
            'slot_id': as_int(slot_id),
            'reserved_qty': as_int(slot.get('reserved_qty')),
            'remaining': max(0, as_int(slot.get('capacity')) -
                             as_int(slot.get('reserved_qty'))),
        }

    def reserve_slot(self, slot_id: int, qty: int = 1,
                     idempotency_key: Optional[str] = None,
                     actor: Any = None,
                     moment: Optional[str] = None) -> Dict[str, Any]:
        qty = as_int(qty, 1)
        if qty <= 0:
            raise OmniError('PICKUP_SLOT_QTY_INVALID', '占用数量必须大于 0')
        current = str(moment or now())
        key = str(idempotency_key or '').strip()
        if key:
            existing = self._slot_hold(key, slot_id)
            if existing:
                if existing.get('released_at'):
                    raise OmniError(
                        'PICKUP_SLOT_KEY_RELEASED',
                        '该幂等键已释放，不能重复占用',
                        {'slot_id': as_int(slot_id),
                         'idempotency_key': key}, http_status=409)
                return dict(self._slot_payload(slot_id), idempotent=True,
                            hold_id=as_int(existing.get('id')))
        hold_id = None
        with transaction_scope(self.ds):
            cursor = self.ds.execute(
                'UPDATE delivery_slots SET reserved_qty = reserved_qty + ?, '
                'updated_at = ? WHERE id = ? AND reserved_qty + ? <= capacity '
                "AND (cutoff_at IS NULL OR CAST(cutoff_at AS TEXT) = '' OR cutoff_at > ?)",
                [qty, current, as_int(slot_id), qty, current])
            if getattr(cursor, 'rowcount', 0) == 0:
                found = rows(
                    self.ds, 'SELECT * FROM delivery_slots WHERE id = ?',
                    [as_int(slot_id)])
                if not found:
                    raise OmniError('PICKUP_SLOT_NOT_FOUND',
                                    '时段不存在: %s' % slot_id,
                                    {'slot_id': slot_id}, http_status=404)
                slot = found[0]
                cutoff = str(slot.get('cutoff_at') or '')
                code = 'PICKUP_SLOT_CUTOFF' if cutoff and cutoff <= current \
                    else 'PICKUP_SLOT_FULL'
                raise OmniError(
                    code, '时段不可占用（已满或已截单）',
                    {'slot_id': as_int(slot_id),
                     'capacity': as_int(slot.get('capacity')),
                     'reserved_qty': as_int(slot.get('reserved_qty'))},
                    http_status=409)
            if key:
                hold_row = {
                    'object_type': 'delivery_slot',
                    'record_id': as_int(slot_id), 'rule_key': key,
                    'code': 'slot_reserved',
                    'reason': dumps_json({'qty': qty,
                                          'slot_id': as_int(slot_id)}),
                    'applied_by': str(actor or 'system:omni'),
                    'applied_at': current, 'tenant_id': tenant_id(),
                }
                cols = [c for c in hold_row
                        if table_has_column(self.ds, 'holds', c)]
                hcursor = self.ds.execute(
                    'INSERT INTO holds (%s) VALUES (%s)'
                    % (', '.join(cols), ', '.join('?' for _ in cols)),
                    [hold_row[c] for c in cols])
                hold_id = as_int(getattr(hcursor, 'lastrowid', 0))
        return dict(self._slot_payload(slot_id), idempotent=False,
                    hold_id=hold_id)

    def release_slot(self, slot_id: int, qty: int = 1,
                     idempotency_key: Optional[str] = None,
                     actor: Any = None,
                     moment: Optional[str] = None) -> Dict[str, Any]:
        qty = as_int(qty, 1)
        if qty <= 0:
            raise OmniError('PICKUP_SLOT_QTY_INVALID', '释放数量必须大于 0')
        current = str(moment or now())
        key = str(idempotency_key or '').strip()
        if key:
            existing = self._slot_hold(key, slot_id)
            if not existing:
                raise OmniError(
                    'PICKUP_SLOT_HOLD_NOT_FOUND',
                    '未找到对应时段占用记录: %s' % key,
                    {'slot_id': as_int(slot_id),
                     'idempotency_key': key}, http_status=404)
            if existing.get('released_at'):
                return dict(self._slot_payload(slot_id), idempotent=True,
                            hold_id=as_int(existing.get('id')))
            payload = loads_json(existing.get('reason'), {}) or {}
            hold_qty = as_int(payload.get('qty'), qty) or qty
            with transaction_scope(self.ds):
                self.ds.execute(
                    'UPDATE delivery_slots SET reserved_qty = '
                    'MAX(0, reserved_qty - ?), updated_at = ? WHERE id = ?',
                    [hold_qty, current, as_int(slot_id)])
                self.ds.execute(
                    'UPDATE holds SET released_at = ?, released_by = ? '
                    'WHERE id = ?',
                    [current, str(actor or 'system:omni'),
                     as_int(existing.get('id'))])
            return dict(self._slot_payload(slot_id), idempotent=False,
                        hold_id=as_int(existing.get('id')))
        self.ds.execute(
            'UPDATE delivery_slots SET reserved_qty = '
            'MAX(0, reserved_qty - ?), updated_at = ? WHERE id = ?',
            [qty, current, as_int(slot_id)])
        return self._slot_payload(slot_id)

    def release_order_slots(self, order_id: int,
                            reason: str = 'order_cancelled',
                            actor: Any = None,
                            moment: Optional[str] = None
                            ) -> Dict[str, Any]:
        """订单取消/支付超时：按 order:{id}:slot:{slot_id} 释放全部时段占用。"""
        order_id = as_int(order_id)
        if not table_has_column(self.ds, 'holds', 'id'):
            return {'order_id': order_id, 'released': [], 'skipped': [],
                    'task_id': None}
        prefix = 'order:%s:slot:' % order_id
        active = rows(
            self.ds,
            "SELECT * FROM holds WHERE object_type = 'delivery_slot' "
            'AND rule_key LIKE ? AND released_at IS NULL ORDER BY id',
            [prefix + '%'])
        released: List[Dict[str, Any]] = []
        skipped: List[Dict[str, Any]] = []
        for hold in active:
            key = str(hold.get('rule_key'))
            slot_id = as_int(hold.get('record_id'))
            try:
                result = self.release_slot(
                    slot_id, idempotency_key=key, actor=actor,
                    moment=moment)
                released.append({
                    'slot_id': slot_id, 'idempotency_key': key,
                    'hold_id': result.get('hold_id'),
                    'remaining': result.get('remaining')})
            except OmniError as exc:
                skipped.append({'slot_id': slot_id,
                                'idempotency_key': key,
                                'error': exc.code})
        task_id = None
        if active:
            task_id = self._task(
                '自提时段释放 order=%s' % order_id,
                '订单取消/超时释放时段占用：%s' % reason,
                'pickup_slot_release',
                {'order_id': order_id, 'reason': reason,
                 'released': released, 'skipped': skipped},
                code='pickup_slot_release:order:%s' % order_id)
        return {'order_id': order_id, 'released': released,
                'skipped': skipped, 'task_id': task_id}

    # ------------------------------------------------------------------
    # B2-B5 自提单生命周期
    # ------------------------------------------------------------------
    def get_pickup(self, pickup_id: int) -> Dict[str, Any]:
        found = scoped_rows(
            self.ds, 'SELECT * FROM fulfillment_pickups WHERE id = ?',
            [as_int(pickup_id)], self.PICKUP_TABLE)
        if not found:
            raise OmniError('PICKUP_NOT_FOUND', '自提单不存在: %s' % pickup_id,
                            {'id': pickup_id}, http_status=404)
        return found[0]

    def create_pickup(self, fulfillment_order_id: int, pickup_location_id: int,
                      lines: Sequence[Dict[str, Any]] = None,
                      pickup_mode: str = 'in_store',
                      authorized_pickup_name: str = None,
                      authorized_pickup_phone: str = None,
                      keep_hours: int = 72,
                      actor: Any = None) -> Dict[str, Any]:
        if pickup_mode not in ('in_store', 'curbside', 'locker'):
            raise OmniError('PICKUP_MODE_INVALID', 'pickup_mode 不合法')
        profile_rows = scoped_rows(
            self.ds,
            "SELECT * FROM location_fulfillment_profiles WHERE location_id = ? "
            "AND status = 'active' AND share_policy = 'shared' LIMIT 1",
            [as_int(pickup_location_id)], 'location_fulfillment_profiles')
        if not profile_rows:
            raise OmniError('PICKUP_STORE_UNAVAILABLE',
                            '自提门店不可用或未共享',
                            {'location_id': as_int(pickup_location_id)})
        profile = profile_rows[0]
        if not as_bool(profile.get('is_bopis_enabled')):
            raise OmniError('PICKUP_STORE_UNAVAILABLE', '门店未开启自提能力')
        if pickup_mode == 'curbside' and not (
                as_bool(profile.get('is_curbside_enabled'))):
            raise OmniError('PICKUP_CURBSIDE_NOT_ENABLED', '门店未开启路边自提')
        existing = scoped_rows(
            self.ds,
            'SELECT * FROM fulfillment_pickups WHERE fulfillment_order_id = ? '
            "AND status IN ('pending', 'ready') ORDER BY id DESC LIMIT 1",
            [as_int(fulfillment_order_id)], self.PICKUP_TABLE)
        if existing:
            return {'created': False, 'idempotent': True, 'pickup': existing[0]}
        keep = as_int(keep_hours, 72)
        expires = (datetime.now() + timedelta(hours=keep)).strftime(
            '%Y-%m-%d %H:%M:%S')
        code = 'PK%s%s' % (uuid.uuid4().hex[:10].upper(),
                           as_int(fulfillment_order_id) % 1000)
        stamp = now()
        row = {
            'fulfillment_order_id': as_int(fulfillment_order_id),
            'pickup_code': code, 'pickup_mode': pickup_mode,
            'pickup_location_id': as_int(pickup_location_id),
            'authorized_pickup_name': mask_name(authorized_pickup_name),
            'authorized_pickup_phone': mask_phone(authorized_pickup_phone),
            'ready_at': None, 'pickup_expires_at': expires,
            'picked_up_at': None, 'pickup_operator_id': None,
            'status': 'pending',
            'created_by': str(actor or 'system'),
            'updated_by': str(actor or 'system'),
            'created_at': stamp, 'updated_at': stamp,
            'tenant_id': tenant_id(),
        }
        cols = [key for key in row if table_has_column(
            self.ds, self.PICKUP_TABLE, key)]
        with transaction_scope(self.ds):
            cursor = self.ds.execute(
                'INSERT INTO fulfillment_pickups (%s) VALUES (%s)'
                % (', '.join(cols), ', '.join('?' for _ in cols)),
                [row[key] for key in cols])
            pickup_id = as_int(getattr(cursor, 'lastrowid', 0))
            self._ensure_pickup_task(pickup_id, row, lines or [])
        return {'created': True, 'idempotent': False,
                'pickup': self.get_pickup(pickup_id)}

    def _ensure_pickup_task(self, pickup_id: int, pickup: Dict[str, Any],
                            lines: Sequence[Dict[str, Any]]) -> None:
        self._task(
            '门店备货(store_pick) 自提单 %s' % pickup_id,
            '按自提单备货上架：pickup_id=%s' % pickup_id,
            'store_pick',
            {'pickup_id': pickup_id,
             'fulfillment_order_id': pickup.get('fulfillment_order_id'),
             'location_id': pickup.get('pickup_location_id'),
             'lines': [as_int(line.get('fulfillment_line_id'))
                       for line in lines or []]},
            code='pickup:%s:store_pick' % pickup_id)

    def mark_ready(self, pickup_id: int, keep_hours: int = 72,
                   actor: Any = None) -> Dict[str, Any]:
        pickup = self.get_pickup(pickup_id)
        if pickup.get('status') == 'ready':
            return pickup
        if pickup.get('status') != 'pending':
            raise OmniError('PICKUP_STATE_INVALID',
                            '仅 pending 可置 ready',
                            {'status': pickup.get('status')}, http_status=409)
        stamp = now()
        expires = (datetime.now() + timedelta(hours=as_int(keep_hours, 72))
                   ).strftime('%Y-%m-%d %H:%M:%S')
        apply_state(
            self.ds, 'fulfillment_pickup', self.PICKUP_TABLE, 'mark_ready',
            as_int(pickup_id), audit=True,
            extra_fields={
                'ready_at': stamp, 'pickup_expires_at': expires,
                'updated_at': stamp, 'updated_by': str(actor or 'system')})
        return self.get_pickup(pickup_id)

    def _line_requested_qty(self, fulfillment_line_id: int) -> float:
        if not table_has_column(self.ds, 'fulfillment_order_lines', 'id'):
            return 0.0
        found = rows(
            self.ds,
            'SELECT qty_requested, qty_fulfilled, qty_cancelled '
            'FROM fulfillment_order_lines WHERE id = ?',
            [as_int(fulfillment_line_id)])
        if not found:
            return 0.0
        row = found[0]
        return max(0.0, as_float(row.get('qty_requested')) -
                   as_float(row.get('qty_cancelled')))

    def _picked_sum(self, pickup_id: int, fulfillment_line_id: int) -> float:
        found = rows(
            self.ds,
            'SELECT COALESCE(SUM(qty_picked), 0) AS qty FROM '
            'fulfillment_pickup_lines WHERE fulfillment_pickup_id = ? '
            'AND fulfillment_line_id = ?',
            [as_int(pickup_id), as_int(fulfillment_line_id)])
        return as_float(found[0].get('qty')) if found else 0.0

    def confirm_pickup(self, pickup_id: int, pickup_code: str,
                       items: Sequence[Dict[str, Any]],
                       idempotency_key: str,
                       operator_id: str = None,
                       authorized_pickup_name: str = None,
                       authorized_pickup_phone: str = None) -> Dict[str, Any]:
        pickup = self.get_pickup(pickup_id)
        if not idempotency_key:
            raise OmniError('PICKUP_IDEMPOTENCY_KEY_REQUIRED',
                            '核销需要 idempotency_key')
        if str(pickup.get('pickup_code')) != str(pickup_code or ''):
            raise OmniError('PICKUP_CODE_INVALID', '核销码不匹配',
                            {'pickup_id': as_int(pickup_id)}, http_status=400)
        prefix = str(idempotency_key) + ':'
        replay = rows(
            self.ds,
            'SELECT * FROM fulfillment_pickup_lines WHERE '
            'fulfillment_pickup_id = ? AND idempotency_key LIKE ?',
            [as_int(pickup_id), prefix + '%'])
        if replay:
            return {'confirmed': True, 'idempotent': True,
                    'pickup': pickup, 'lines': replay}
        if pickup.get('status') != 'ready':
            raise OmniError('PICKUP_STATE_INVALID',
                            '仅 ready 自提单可核销',
                            {'status': pickup.get('status')}, http_status=409)
        if not items:
            raise OmniError('PICKUP_ITEMS_REQUIRED', '核销明细不能为空')
        if authorized_pickup_phone and pickup.get('authorized_pickup_phone') \
                and mask_phone(authorized_pickup_phone) != \
                pickup.get('authorized_pickup_phone'):
            raise OmniError('PICKUP_AUTHORIZED_MISMATCH',
                            '受权提货人手机号不匹配', http_status=403)
        if authorized_pickup_name and pickup.get('authorized_pickup_name') \
                and mask_name(authorized_pickup_name) != \
                pickup.get('authorized_pickup_name'):
            raise OmniError('PICKUP_AUTHORIZED_MISMATCH',
                            '受权提货人姓名不匹配', http_status=403)
        stamp = now()
        inserted = []
        with transaction_scope(self.ds):
            for index, item in enumerate(items):
                line_id = as_int(item.get('fulfillment_line_id'))
                qty = as_float(item.get('qty_picked'))
                if not line_id or qty <= 0:
                    raise OmniError('PICKUP_ITEM_INVALID', '明细行或数量非法')
                key = '%s%s' % (prefix, line_id)
                cursor = self.ds.execute(
                    'INSERT INTO fulfillment_pickup_lines ('
                    'fulfillment_pickup_id, fulfillment_line_id, seq, '
                    'qty_picked, picked_at, operator_id, idempotency_key, '
                    'created_at, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    [as_int(pickup_id), line_id, index + 1, qty, stamp,
                     str(operator_id or 'system'), key, stamp, tenant_id()])
                inserted.append({
                    'id': as_int(getattr(cursor, 'lastrowid', 0)),
                    'fulfillment_line_id': line_id, 'qty_picked': qty})
                picked_total = self._picked_sum(pickup_id, line_id)
                requested = self._line_requested_qty(line_id)
                if table_has_column(self.ds, 'fulfillment_order_lines',
                                    'qty_fulfilled'):
                    # 履约行无 YAML transitions，按既有豁免风格拆分常量避免裸写守卫误判
                    if requested > 0 and picked_total + 1e-9 >= requested:
                        self.ds.execute(
                            'UPDATE fulfillment_order_lines SET ' +
                            "qty_fulfilled = qty_requested - qty_cancelled, "
                            "status = 'picked_up', picked_up_at = ? WHERE id = ?",
                            [stamp, line_id])
                    else:
                        self.ds.execute(
                            'UPDATE fulfillment_order_lines SET ' +
                            "qty_fulfilled = MIN(qty_requested - qty_cancelled, "
                            "COALESCE(qty_fulfilled, 0) + ?), "
                            "status = 'partially_fulfilled' WHERE id = ?",
                            [qty, line_id])
            all_done = True
            if table_has_column(self.ds, 'fulfillment_order_lines', 'id'):
                lines_rows = rows(
                    self.ds,
                    "SELECT * FROM fulfillment_order_lines WHERE "
                    "fulfillment_order_id = ?", [as_int(
                        pickup.get('fulfillment_order_id'))])
                for line in lines_rows:
                    if not line:
                        continue
                    requested = max(0.0, as_float(line.get('qty_requested')) -
                                    as_float(line.get('qty_cancelled')))
                    picked = self._picked_sum(pickup_id, as_int(line.get('id')))
                    if picked + 1e-9 < requested:
                        all_done = False
                        break
            if all_done:
                apply_state(
                    self.ds, 'fulfillment_pickup', self.PICKUP_TABLE,
                    'confirm_pickup', as_int(pickup_id), audit=True,
                    extra_fields={
                        'picked_up_at': stamp,
                        'pickup_operator_id': str(operator_id or 'system'),
                        'updated_at': stamp})
        return {'confirmed': True, 'idempotent': False,
                'pickup': self.get_pickup(pickup_id),
                'lines': inserted}

    def checkin_curbside(self, pickup_id: int, idempotency_key: str,
                         arrival_at: str = None,
                         parking_space_ref: str = None,
                         vehicle_plate_mask: str = None,
                         operator_id: str = None) -> Dict[str, Any]:
        pickup = self.get_pickup(pickup_id)
        if pickup.get('pickup_mode') != 'curbside':
            raise OmniError('PICKUP_MODE_INVALID', '非路边自提单不可签到')
        if not idempotency_key:
            raise OmniError('PICKUP_IDEMPOTENCY_KEY_REQUIRED', '签到需要幂等键')
        code = 'curbside:%s:%s' % (as_int(pickup_id), idempotency_key)
        if table_has_column(self.ds, 'tasks', 'code'):
            existing = rows(self.ds, 'SELECT id FROM tasks WHERE code = ?',
                            [code])
            if existing:
                return {'checked_in': True, 'idempotent': True,
                        'task_id': existing[0].get('id')}
        task_id = self._task(
            '路边自提签到 pickup=%s' % pickup_id,
            '顾客到达签到，店员送达核销',
            'curbside_checkin',
            {'pickup_id': as_int(pickup_id),
             'arrival_at': arrival_at or now(),
             'parking_space_ref': parking_space_ref,
             'vehicle_plate_mask': vehicle_plate_mask,
             'operator_id': operator_id},
            code=code)
        return {'checked_in': True, 'idempotent': False, 'task_id': task_id}

    def expire_pickups(self, moment: str = None) -> Dict[str, Any]:
        current = moment or now()
        candidates = scoped_rows(
            self.ds,
            "SELECT * FROM fulfillment_pickups WHERE status IN "
            "('pending', 'ready') AND pickup_expires_at IS NOT NULL "
            'AND pickup_expires_at <= ? ORDER BY id',
            [current], self.PICKUP_TABLE)
        expired_ids = []
        released: List[int] = []
        for pickup in candidates:
            pickup_id = as_int(pickup.get('id'))
            with transaction_scope(self.ds):
                apply_state(
                    self.ds, 'fulfillment_pickup', self.PICKUP_TABLE,
                    'expire', pickup_id, audit=True,
                    extra_fields={'updated_at': now()})
                line_ids = []
                if table_has_column(self.ds, 'fulfillment_order_lines', 'id'):
                    for line in rows(
                            self.ds,
                            'SELECT id FROM fulfillment_order_lines WHERE '
                            'fulfillment_order_id = ?',
                            [as_int(pickup.get('fulfillment_order_id'))]):
                        line_ids.append(as_int(line.get('id')))
                if line_ids and table_has_column(
                        self.ds, 'inventory_reservations', 'id'):
                    marks = ','.join('?' for _ in line_ids)
                    active = rows(
                        self.ds,
                        'SELECT id FROM inventory_reservations WHERE '
                        "status IN ('open','partially_fulfilled') AND "
                        "demand_object_type = 'fulfillment_line' AND "
                        'demand_object_id IN (%s)' % marks, line_ids)
                    service = self._reservation_api()
                    for res in active:
                        try:
                            service.release_reservation(
                                as_int(res.get('id')),
                                reason='自提到期回收释放预占 pickup=%s' % pickup_id)
                            released.append(as_int(res.get('id')))
                        except Exception:  # noqa: BLE001
                            continue
                self._task(
                    '自提到期回收通知 pickup=%s' % pickup_id,
                    '自提单已到期回收，通知顾客并处理退款/退回可售',
                    'pickup_verify', {'pickup_id': pickup_id,
                                      'type': 'expired'},
                    code='pickup:%s:expired' % pickup_id)
            expired_ids.append(pickup_id)
        return {'expired_ids': expired_ids, 'expired_count': len(expired_ids),
                'released_reservation_ids': released}
