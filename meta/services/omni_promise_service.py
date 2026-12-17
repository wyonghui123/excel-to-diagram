# -*- coding: utf-8 -*-
"""全渠道 O2 · 承诺重算 / 门店短拣替代 / 超时重派服务（§4.10 / O2-T4）。

纪律:
  · 重算不修改已发货行；新承诺仍经 ATP/产能/截单硬过滤，不满足转重派；
  · 短拣必须留存 task_kind='store_short_pick'（不静默关闭/不伪造拣完）；
  · 同/跨店替代与重派一律经 ATP 硬过滤，动作落 rule_hit_log 可解释；
  · 取消退款请求按 order:{id}:line:{lid}:cancel 幂等，财务执行归 L1/O5。
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from meta.services.omni_atp_service import OmniAtpService
from meta.services.omni_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now,
    parse_date, rows, scoped_rows, table_has_column, tenant_id, today,
)
from meta.services.omni_policy_service import OmniPolicyService
from meta.services.omni_routing_service import OmniRoutingService

TERMINAL_STATUSES = (
    'shipped', 'delivered', 'picked_up', 'fulfilled', 'cancelled', 'rejected',
)


class OmniPromiseService:
    LINE_TABLE = 'fulfillment_order_lines'

    def __init__(self, data_source, policy_service=None, atp_service=None,
                 routing_service=None, reservation_service=None):
        self.ds = data_source
        self.policy = policy_service or OmniPolicyService(data_source)
        self.atp = atp_service or OmniAtpService(
            data_source, policy_service=self.policy)
        self.routing = routing_service or OmniRoutingService(
            data_source, policy_service=self.policy, atp_service=self.atp)
        self._reservation_svc = reservation_service

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _columns(self, table: str) -> set:
        try:
            return {
                (row.get('name') if isinstance(row, dict) else row[1])
                for row in self.ds.query('PRAGMA table_info("%s")' % table)}
        except Exception:  # noqa: BLE001
            return set()

    @staticmethod
    def _open_qty(line: Dict[str, Any]) -> float:
        return max(0.0, as_float(line.get('qty_requested')) -
                   as_float(line.get('qty_fulfilled')) -
                   as_float(line.get('qty_cancelled')))

    @staticmethod
    def _reserved_target(line: Dict[str, Any]) -> float:
        """履约行仍需占用的库存量（需求剩余口径，不低于已核销量）。"""
        requested = as_float(line.get('qty_requested'))
        fulfilled = as_float(line.get('qty_fulfilled'))
        cancelled = as_float(line.get('qty_cancelled'))
        return max(fulfilled, requested - cancelled)

    def _reservation_api(self):
        if self._reservation_svc is None:
            from meta.services.inventory_reservation_service import (
                InventoryReservationService,
            )
            self._reservation_svc = InventoryReservationService(self.ds)
        return self._reservation_svc

    def _active_line_reservations(self, line_id: int) -> List[Dict[str, Any]]:
        if not table_has_column(self.ds, 'inventory_reservations', 'id'):
            return []
        try:
            return rows(
                self.ds,
                "SELECT * FROM inventory_reservations WHERE "
                "demand_object_type = 'fulfillment_line' AND "
                "demand_object_id = ? AND status IN "
                "('open', 'partially_fulfilled') ORDER BY id",
                [as_int(line_id)])
        except Exception:  # noqa: BLE001 - 测试最小库无预留表时跳过
            return []

    def _org_for_location(self, location_id: int,
                          fallback: Any = None) -> int:
        if table_has_column(self.ds, 'location_fulfillment_profiles',
                            'org_id'):
            found = rows(
                self.ds,
                'SELECT org_id FROM location_fulfillment_profiles '
                'WHERE location_id = ? ORDER BY id LIMIT 1',
                [as_int(location_id)])
            if found and as_int(found[0].get('org_id')):
                return as_int(found[0].get('org_id'))
        return as_int(fallback) or tenant_id()

    def _reservation_payload(self, line_id: int, line: Dict[str, Any],
                             qty: float, location_id: int,
                             item_id: Optional[int], key: str,
                             base: Dict[str, Any] = None) -> Dict[str, Any]:
        base = base or {}
        org_id = as_int(base.get('org_id')) or self._org_for_location(
            location_id, line.get('org_id'))
        return {
            'reservation_key': key,
            'org_id': org_id,
            'item_id': as_int(item_id or line.get('item_id')),
            'uom_id': as_int(base.get('uom_id')) or
            as_int(line.get('uom_id')) or 3,
            'location_id': as_int(location_id),
            'batch_id': as_int(base.get('batch_id')) or None,
            'demand_object_type': 'fulfillment_line',
            'demand_object_id': as_int(line_id),
            'demand_line_id': as_int(base.get('demand_line_id')) or
            as_int(line.get('order_line_id')) or None,
            'qty_reserved': as_float(qty),
            'peg_type': 'hard',
            'valid_to': None,
            'source_doc_type': 'fulfillment_order',
            'source_doc_id': as_int(line.get('fulfillment_order_id')) or
            as_int(base.get('source_doc_id')) or None,
            'source_line_id': as_int(line_id),
            'created_by': 'system:omni',
            'remark': 'O2-T4 履约行库存联动',
        }

    def _release_line_reservations(self, line_id: int,
                                   reason: str) -> List[int]:
        released: List[int] = []
        for row in self._active_line_reservations(line_id):
            reservation_id = as_int(row.get('id'))
            try:
                self._reservation_api().release_reservation(
                    reservation_id, reason)
                released.append(reservation_id)
            except Exception as exc:  # noqa: BLE001
                code = str(getattr(exc, 'code', '') or '')
                if 'STATE_INVALID' in code.upper() or \
                        'NOT_FOUND' in code.upper():
                    continue
                raise OmniError(
                    'OMNI_RESERVATION_SYNC_FAILED',
                    '释放履约行预留失败: %s' % (str(exc)[:160]),
                    {'fulfillment_line_id': line_id,
                     'reservation_id': reservation_id},
                    http_status=409)
        return released

    def _sync_line_reservation(self, line_id: int, line: Dict[str, Any],
                               qty: float, location_id: int,
                               item_id: Optional[int], moment: str,
                               reason: str = '',
                               create_if_missing: bool = True
                               ) -> Dict[str, Any]:
        """履约行数量/地点/商品变化后同步库存硬预留（唯一预占事实）。"""
        if not table_has_column(self.ds, 'inventory_reservations', 'id'):
            return {'action': 'skipped', 'released': [],
                    'reservation': None}
        line_id = as_int(line_id)
        location_id = as_int(location_id or line.get('location_id'))
        item_id = as_int(item_id or line.get('item_id'))
        active = self._active_line_reservations(line_id)
        if qty <= 1e-9:
            released = self._release_line_reservations(
                line_id, reason or '履约行预留数量归零')
            return {'action': 'released' if released else 'none',
                    'released': released, 'reservation': None}
        if active:
            primary = active[0]
            for extra in active[1:]:
                try:
                    self._reservation_api().release_reservation(
                        as_int(extra.get('id')),
                        reason or '清理重复活跃预留')
                except Exception:  # noqa: BLE001
                    continue
            same_target = (
                as_int(primary.get('location_id')) == location_id and
                as_int(primary.get('item_id')) == item_id)
            if same_target:
                payload = self._reservation_payload(
                    line_id, line, qty, location_id, item_id,
                    str(primary.get('reservation_key') or
                        'fol:%s' % line_id), base=primary)
                result = self._reservation_api().sync_reservation(payload)
                return {'action': 'synced', 'released': [],
                        'reservation': result.get('reservation')}
            new_key = 'fol:%s:loc%s:item%s' % (
                line_id, location_id, item_id)
            payload = self._reservation_payload(
                line_id, line, qty, location_id, item_id, new_key,
                base=primary)
            result = self._reservation_api().rebuild_reservation(
                payload, reason=reason or '重派/替代重建预留')
            return {'action': 'rebuilt',
                    'released': result.get('released_ids') or [],
                    'reservation': result.get('reservation')}
        if not create_if_missing:
            return {'action': 'none', 'released': [], 'reservation': None}
        payload = self._reservation_payload(
            line_id, line, qty, location_id, item_id,
            'fol:%s' % line_id)
        result = self._reservation_api().sync_reservation(payload)
        return {'action': 'created', 'released': [],
                'reservation': result.get('reservation')}

    def _line(self, line_id: int) -> Dict[str, Any]:
        found = rows(
            self.ds, 'SELECT * FROM fulfillment_order_lines WHERE id = ?',
            [as_int(line_id)])
        if not found:
            raise OmniError('FULFILLMENT_LINE_NOT_FOUND',
                            '履约行不存在: %s' % line_id,
                            {'fulfillment_line_id': as_int(line_id)},
                            http_status=404)
        return found[0]

    def _update_line(self, line_id: int, updates: Dict[str, Any]) -> None:
        cols = self._columns(self.LINE_TABLE)
        fields = {key: value for key, value in updates.items() if key in cols}
        if not fields:
            return
        set_clause = ', '.join('%s = ?' % key for key in fields)
        self.ds.execute(
            'UPDATE fulfillment_order_lines SET %s WHERE id = ?' % set_clause,
            list(fields.values()) + [as_int(line_id)])

    def _task(self, kind: str, code: str, title: str, inputs: Dict[str, Any]
              ) -> Optional[str]:
        if not table_has_column(self.ds, 'tasks', 'id'):
            return None
        if table_has_column(self.ds, 'tasks', 'code'):
            existing = rows(self.ds, 'SELECT id FROM tasks WHERE code = ?',
                            [code])
            if existing:
                return str(existing[0].get('id'))
        row = {
            'id': code, 'code': code, 'title': title[:200],
            'description': inputs.get('reason') or title,
            'type': 'task', 'status': 'pending', 'priority': 'P1',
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

    def _candidate_profiles(self, exclude: Optional[int] = None
                            ) -> List[Dict[str, Any]]:
        profiles = scoped_rows(
            self.ds,
            "SELECT * FROM location_fulfillment_profiles WHERE status = 'active' "
            "AND share_policy = 'shared' ORDER BY priority, id",
            [], 'location_fulfillment_profiles')
        result = []
        for row in profiles:
            loc_id = as_int(row.get('location_id'))
            if not loc_id or (exclude is not None and loc_id == as_int(exclude)):
                continue
            result.append(row)
        return result

    @staticmethod
    def _routing_order(order: Optional[Dict[str, Any]], moment: str,
                       candidates: Optional[Sequence[Dict[str, Any]]] = None
                       ) -> Dict[str, Any]:
        ctx = dict(order or {})
        ctx.setdefault('delivery_mode', 'ship')
        ctx['now'] = moment
        if candidates is not None:
            ctx['candidate_locations'] = list(candidates)
        return ctx

    def _route_line(self, line: Dict[str, Any], qty: float, moment: str,
                    order: Optional[Dict[str, Any]] = None,
                    exclude_location: Optional[int] = None,
                    item_id: Optional[int] = None) -> Dict[str, Any]:
        candidates = self._candidate_profiles(exclude=exclude_location)
        if not candidates:
            return {'status': 'hold_order', 'selected': None,
                    'selected_location_id': None,
                    'reason': 'NO_ALTERNATIVE_LOCATION', 'candidates': []}
        ctx = self._routing_order(
            order, moment,
            [{'location_id': as_int(row.get('location_id'))}
             for row in candidates])
        line_spec = {
            'fulfillment_line_id': as_int(line.get('id')),
            'item_id': as_int(item_id or line.get('item_id')),
            'qty': as_float(qty),
            'uom_id': line.get('uom_id'),
            'category_id': line.get('category_id'),
        }
        return self.routing.preview(ctx, [line_spec])

    @staticmethod
    def _infeasible_reasons(result: Dict[str, Any],
                            location_id: int) -> List[str]:
        for entry in result.get('candidates') or []:
            if as_int(entry.get('location_id')) == as_int(location_id):
                return list(entry.get('infeasible_reasons') or [])
        return []

    # ------------------------------------------------------------------
    # §4.10.1 承诺重算
    # ------------------------------------------------------------------
    def recalculate_promises(self, fulfillment_line_ids: Sequence[int] = None,
                             fulfillment_order_id: Optional[int] = None,
                             location_id: Optional[int] = None,
                             reason: str = 'atp_changed',
                             moment: str = None,
                             order: Optional[Dict[str, Any]] = None
                             ) -> Dict[str, Any]:
        moment = str(moment or now())
        if fulfillment_line_ids:
            marks = ','.join('?' for _ in fulfillment_line_ids)
            line_rows = rows(
                self.ds,
                'SELECT * FROM fulfillment_order_lines WHERE id IN (%s) '
                'ORDER BY id' % marks,
                [as_int(item) for item in fulfillment_line_ids])
        elif fulfillment_order_id:
            line_rows = rows(
                self.ds,
                'SELECT * FROM fulfillment_order_lines '
                'WHERE fulfillment_order_id = ? ORDER BY id',
                [as_int(fulfillment_order_id)])
        elif location_id:
            line_rows = rows(
                self.ds,
                'SELECT * FROM fulfillment_order_lines '
                'WHERE location_id = ? ORDER BY id', [as_int(location_id)])
        else:
            line_rows = rows(
                self.ds,
                'SELECT * FROM fulfillment_order_lines ORDER BY id')
        changed: List[Dict[str, Any]] = []
        unchanged: List[int] = []
        skipped: List[Dict[str, Any]] = []
        needs_redispatch: List[Dict[str, Any]] = []
        task_ids: List[str] = []
        for line in line_rows:
            line_id = as_int(line.get('id'))
            status = str(line.get('status') or 'pending')
            if status in TERMINAL_STATUSES:
                skipped.append({'fulfillment_line_id': line_id,
                                'status': status,
                                'reason': 'ALREADY_SHIPPED_OR_CLOSED'})
                continue
            line_location = as_int(line.get('location_id'))
            open_qty = self._open_qty(line)
            if not line_location or open_qty <= 0:
                skipped.append({'fulfillment_line_id': line_id,
                                'status': status,
                                'reason': 'NO_LOCATION_OR_OPEN_QTY'})
                continue
            ctx_order = self._routing_order(order, moment)
            ctx_order['candidate_locations'] = [line_location]
            line_spec = {
                'fulfillment_line_id': line_id,
                'item_id': as_int(line.get('item_id')),
                'qty': open_qty,
                'uom_id': line.get('uom_id'),
                'category_id': line.get('category_id'),
            }
            result = self.routing.preview(ctx_order, [line_spec])
            chosen = result.get('selected') or {}
            feasible = (result.get('status') == 'selected'
                        and as_int(result.get('selected_location_id'))
                        == line_location and chosen.get('feasible'))
            if not feasible:
                reasons = self._infeasible_reasons(result, line_location) \
                    or ['NO_FEASIBLE_CANDIDATE']
                needs_redispatch.append({
                    'fulfillment_line_id': line_id,
                    'location_id': line_location,
                    'reasons': reasons})
                task_id = self._task(
                    'promise_recalc',
                    'promise:fol:%s:redispatch' % line_id,
                    '承诺重算不满足硬过滤，需重派/拆单/取消 fol=%s' % line_id,
                    {'fulfillment_line_id': line_id,
                     'fulfillment_order_id': line.get('fulfillment_order_id'),
                     'location_id': line_location,
                     'trigger': reason, 'reasons': reasons,
                     'action': 'needs_redispatch'})
                if task_id:
                    task_ids.append(task_id)
                continue
            new_ship = chosen.get('promised_ship_date')
            new_delivery = chosen.get('promised_delivery_date')
            old_ship = parse_date(line.get('promised_ship_date'))
            old_delivery = parse_date(line.get('promised_delivery_date'))
            if old_ship == parse_date(new_ship) and \
                    old_delivery == parse_date(new_delivery):
                unchanged.append(line_id)
                continue
            self._update_line(line_id, {
                'promised_ship_date': new_ship,
                'promised_delivery_date': new_delivery,
                'updated_at': moment,
            })
            entry = {
                'fulfillment_line_id': line_id,
                'location_id': line_location,
                'original_promised_ship_date': line.get('promised_ship_date'),
                'new_promised_ship_date': new_ship,
                'original_promised_delivery_date':
                    line.get('promised_delivery_date'),
                'new_promised_delivery_date': new_delivery,
                'reason': reason,
            }
            changed.append(entry)
            task_id = self._task(
                'promise_recalc',
                'promise:fol:%s:%s' % (line_id, parse_date(new_delivery)),
                '承诺重算 fol=%s' % line_id,
                dict(entry, trigger=reason, action='recalculated'))
            if task_id:
                task_ids.append(task_id)
        return {'moment': moment, 'changed': changed, 'unchanged': unchanged,
                'skipped': skipped, 'needs_redispatch': needs_redispatch,
                'task_ids': task_ids}

    # ------------------------------------------------------------------
    # 拆行 / 重写履约行
    # ------------------------------------------------------------------
    def _next_line_no(self, original: Dict[str, Any]) -> str:
        base = str(original.get('fulfillment_line_no') or (
            'FL-%s' % as_int(original.get('id'))))
        if len(base) > 34:
            base = base[:34]
        cols = self._columns(self.LINE_TABLE)
        if 'parent_line_id' in cols:
            found = rows(
                self.ds,
                'SELECT COUNT(*) AS c FROM fulfillment_order_lines '
                'WHERE parent_line_id = ?', [as_int(original.get('id'))])
            seq = as_int(found[0].get('c')) + 1 if found else 1
        else:
            seq = 1
        for attempt in range(seq, seq + 100):
            candidate = '%s-S%d' % (base, attempt)
            exists = rows(
                self.ds,
                'SELECT id FROM fulfillment_order_lines '
                'WHERE fulfillment_order_id = ? AND fulfillment_line_no = ?',
                [as_int(original.get('fulfillment_order_id')), candidate])
            if not exists:
                return candidate
        return '%s-S%s' % (base, int(time.time() * 1000) % 100000)

    def _create_split_line(self, original: Dict[str, Any], qty: float,
                           chosen: Dict[str, Any], split_reason: str,
                           moment: str, item_id: Optional[int] = None,
                           decision_key: Optional[str] = None
                           ) -> int:
        cols = self._columns(self.LINE_TABLE)
        if not cols:
            raise OmniError('FULFILLMENT_LINE_SPLIT_FAILED',
                            '履约行表不可用，无法拆行')
        row = dict(original)
        row.pop('id', None)
        location_id = as_int(chosen.get('location_id'))
        row.update({
            'fulfillment_line_no': self._next_line_no(original),
            'item_id': as_int(item_id or original.get('item_id')),
            'location_id': location_id,
            'qty_requested': as_float(qty),
            'qty_allocated': 0, 'qty_shipped': 0, 'qty_fulfilled': 0,
            'qty_cancelled': 0, 'qty_backordered': 0,
            'open_qty_at_build': as_float(qty),
            'status': 'pending', 'status_reason': None,
            'short_reason': None, 'reject_reason': None,
            'split_reason': split_reason,
            'parent_line_id': as_int(original.get('id')),
            'split_seq': 1,
            'decision_key': decision_key or (
                'rule:0:v0:%s' % location_id),
            'decided_at': moment,
            'promised_ship_date': chosen.get('promised_ship_date'),
            'promised_delivery_date': chosen.get('promised_delivery_date'),
            'picked_up_at': None, 'shipped_at': None, 'delivered_at': None,
            'cancelled_at': None,
            'created_at': moment, 'updated_at': moment,
            'tenant_id': original.get('tenant_id') or tenant_id(),
        })
        for key in ('source_line_object_type', 'source_line_id'):
            if key in original:
                row[key] = original.get(key)
        keys = [key for key in row if key in cols]
        cursor = self.ds.execute(
            'INSERT INTO fulfillment_order_lines (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        new_id = as_int(getattr(cursor, 'lastrowid', 0))
        if not new_id:
            raise OmniError('FULFILLMENT_LINE_SPLIT_FAILED',
                            '拆行写入失败', {'fulfillment_line_id':
                                            as_int(original.get('id'))})
        return new_id

    def _reroute_or_split(self, line: Dict[str, Any], qty: float,
                          chosen: Dict[str, Any], moment: str,
                          short_reason: Optional[str] = None,
                          split_reason: str = 'insufficient_inventory',
                          item_id: Optional[int] = None,
                          mode_hint: str = 'reroute',
                          decision_key: Optional[str] = None
                          ) -> Dict[str, Any]:
        """整行/剩余量重选门店：未履约时原地改派，已有履约则拆子行。

        同步联动 inventory_reservations：改量 sync、改地点/替代品 rebuild、
        拆行时原子行减量 + 子行新建硬预留，避免履约数量与库存预占脱节。
        """
        line_id = as_int(line.get('id'))
        location_id = as_int(chosen.get('location_id'))
        fulfilled = as_float(line.get('qty_fulfilled'))
        open_qty = self._open_qty(line)
        target_item = as_int(item_id or line.get('item_id'))
        pointer = decision_key or ('rule:0:v0:%s' % location_id)
        updates: Dict[str, Any] = {
            'location_id': location_id,
            'decision_key': pointer,
            'decided_at': moment,
            'promised_ship_date': chosen.get('promised_ship_date'),
            'promised_delivery_date': chosen.get('promised_delivery_date'),
            'updated_at': moment,
        }
        if short_reason:
            updates['short_reason'] = short_reason
        if fulfilled <= 0 and abs(qty - open_qty) < 1e-9:
            self._update_line(line_id, updates)
            merged = dict(line, **updates)
            sync = self._sync_line_reservation(
                line_id, merged, self._reserved_target(merged),
                location_id, target_item, moment,
                reason=short_reason or '原地改派', create_if_missing=True)
            return {'mode': mode_hint, 'location_id': location_id,
                    'new_line_id': None,
                    'decision_key': pointer,
                    'promised_ship_date': chosen.get('promised_ship_date'),
                    'promised_delivery_date': chosen.get('promised_delivery_date'),
                    'reservation_sync': sync}
        new_line_id = self._create_split_line(
            line, qty, chosen, split_reason, moment, item_id=item_id,
            decision_key=pointer)
        new_requested = max(
            0.0, as_float(line.get('qty_requested')) - as_float(qty))
        updates['qty_requested'] = new_requested
        if short_reason:
            updates['short_reason'] = short_reason
        self._update_line(line_id, updates)
        merged = dict(line, **updates)
        original_sync = self._sync_line_reservation(
            line_id, merged, self._reserved_target(merged),
            line.get('location_id'), line.get('item_id'), moment,
            reason=short_reason or '拆行减量', create_if_missing=False)
        child_line = dict(merged, id=new_line_id, location_id=location_id,
                          item_id=target_item, qty_requested=as_float(qty))
        child_sync = self._sync_line_reservation(
            new_line_id, child_line, as_float(qty), location_id, target_item,
            moment, reason=short_reason or '拆行子行新建预留',
            create_if_missing=True)
        return {'mode': 'split', 'location_id': location_id,
                'new_line_id': new_line_id,
                'decision_key': pointer,
                'promised_ship_date': chosen.get('promised_ship_date'),
                'promised_delivery_date': chosen.get('promised_delivery_date'),
                'reservation_sync': {
                    'original': original_sync, 'child': child_sync}}

    # ------------------------------------------------------------------
    # §4.10.2 门店短拣/缺货上报与 redispatch 动作
    # ------------------------------------------------------------------
    def report_short_pick(self, fulfillment_line_id: int, short_qty: float,
                          reason: str = 'damaged', evidence: Dict[str, Any] = None,
                          actor: Any = None, moment: str = None,
                          strategy: str = None,
                          substitute_item_id: Optional[int] = None,
                          consent: Optional[bool] = None,
                          approved: Optional[bool] = None,
                          order: Optional[Dict[str, Any]] = None
                          ) -> Dict[str, Any]:
        moment = str(moment or now())
        line = self._line(fulfillment_line_id)
        line_id = as_int(line.get('id'))
        status = str(line.get('status') or 'pending')
        if status in TERMINAL_STATUSES:
            raise OmniError('SHORT_PICK_LINE_LOCKED',
                            '已发货/终态履约行不可上报短拣',
                            {'status': status, 'fulfillment_line_id': line_id},
                            http_status=409)
        qty = as_float(short_qty)
        if qty <= 0:
            raise OmniError('SHORT_PICK_QTY_INVALID', '短拣数量必须大于 0',
                            {'short_qty': short_qty})
        open_qty = self._open_qty(line)
        if qty > open_qty + 1e-9:
            raise OmniError('SHORT_PICK_QTY_EXCEEDED',
                            '短拣数量超过未履约数量',
                            {'short_qty': qty, 'open_qty': open_qty},
                            http_status=409)
        reason = str(reason or 'damaged')
        evidence_min = {
            key: (evidence or {}).get(key)
            for key in ('photo_ref', 'note') if (evidence or {}).get(key)}
        task_id = self._task(
            'store_short_pick',
            'short_pick:fol:%s:%s:%s' % (line_id, qty, reason),
            '门店短拣上报 fol=%s qty=%s' % (line_id, qty),
            {'fulfillment_line_id': line_id,
             'fulfillment_order_id': line.get('fulfillment_order_id'),
             'location_id': line.get('location_id'),
             'item_id': line.get('item_id'),
             'short_qty': qty, 'reason': reason,
             'evidence': evidence_min, 'status': 'open'})
        channel = (order or {}).get('channel') or line.get('channel') or 'all'
        context = {
            'channel': channel, 'shop_id': (order or {}).get('shop_id'),
            'location_id': line.get('location_id'),
            'item_id': line.get('item_id'),
            'category_id': line.get('category_id'),
            'delay_minutes': 0, 'stock_status': 'short_pick',
            'quantity': qty, 'short_pick_reason': reason,
            'strategy': strategy or '',
        }
        trace_key = 'short_pick:fol:%s:%s:%s' % (line_id, qty, reason)
        evaluation = self.policy.evaluate_rules(
            'redispatch', context, channel=channel,
            shop_id=(order or {}).get('shop_id'),
            biz_object_type='fulfillment_order_line',
            biz_object_id=line_id, biz_line_id=line_id,
            trace_key=trace_key, persist=False, at=moment)
        hits = evaluation.get('hits') or []
        if strategy:
            action = {'type': strategy, 'params': {}}
        elif hits:
            action = hits[0].get('action') or {}
        else:
            action = {'type': 're_allocate', 'params': {}}
        action_type = str(action.get('type') or 're_allocate')
        params = dict(action.get('params') or {})
        rule_id = as_int((hits[0] if hits else {}).get('rule_id'))
        rule_version = as_int((hits[0] if hits else {}).get('rule_version'))
        if action_type == 'substitute_item':
            detail = self._do_substitute(
                line, qty, params, substitute_item_id, consent, approved,
                moment, order)
        elif action_type in ('re_allocate', 'reroute_order'):
            detail = self._do_reallocate(
                line, qty, moment, order, reason, params)
        elif action_type == 'cancel_and_refund':
            detail = self._do_cancel_refund(
                line, qty, moment, actor, reason)
        else:
            detail = {'status': 'manual', 'reason': 'ACTION_REQUIRES_MANUAL',
                      'action': action_type}
        outcome = 'applied' if detail.get('status') in (
            'applied', 'pending_consent', 'pending_approval') else 'blocked'
        self.policy.log_rule_hit(
            rule_id, rule_version, 'redispatch', 'fulfillment_order_line',
            line_id, line_id, trace_key, bool(hits), outcome,
            dict(detail, action=action_type, short_qty=qty, reason=reason),
            decided_at=moment, actor=str(actor) if actor else None)
        return {
            'fulfillment_line_id': line_id,
            'location_id': line.get('location_id'),
            'short_qty': qty, 'reason': reason,
            'action': action_type, 'status': detail.get('status'),
            'task_id': task_id,
            'rule': {'id': rule_id, 'version': rule_version,
                     'matched': bool(hits)},
            'result': detail,
            'trace_key': trace_key,
        }

    def _do_reallocate(self, line: Dict[str, Any], qty: float, moment: str,
                       order: Optional[Dict[str, Any]], short_reason: str,
                       params: Dict[str, Any],
                       hold_kind: str = 'store_short_pick',
                       hold_code: Optional[str] = None) -> Dict[str, Any]:
        line_id = as_int(line.get('id'))
        current_location = as_int(line.get('location_id'))
        result = self._route_line(
            line, qty, moment, order=order,
            exclude_location=current_location)
        chosen = result.get('selected') or {}
        if result.get('status') != 'selected' or not chosen.get('feasible'):
            reasons = []
            if result.get('reason'):
                reasons.append(result['reason'])
            for entry in result.get('candidates') or []:
                reasons.extend(entry.get('infeasible_reasons') or [])
            task_id = self._task(
                hold_kind,
                hold_code or 'short_pick:fol:%s:reroute_hold' % line_id,
                '重派无可行门店，需人工处理 fol=%s' % line_id,
                {'fulfillment_line_id': line_id,
                 'short_qty': qty, 'reason': short_reason,
                 'status': 'needs_manual_redispatch',
                 'infeasible_reasons': sorted(set(reasons))})
            return {'status': 'blocked', 'reason': 'NO_FEASIBLE_LOCATION',
                    'infeasible_reasons': sorted(set(reasons)),
                    'task_id': task_id,
                    'candidates': self._compact_candidates(result)}
        detail = self._reroute_or_split(
            line, qty, chosen, moment, short_reason=short_reason,
            split_reason='insufficient_inventory', mode_hint='reroute',
            decision_key=result.get('decision_key'))
        return dict(detail, status='applied',
                    candidates=self._compact_candidates(result))

    def _do_substitute(self, line: Dict[str, Any], qty: float,
                       params: Dict[str, Any],
                       substitute_item_id: Optional[int],
                       consent: Optional[bool], approved: Optional[bool],
                       moment: str, order: Optional[Dict[str, Any]]
                       ) -> Dict[str, Any]:
        line_id = as_int(line.get('id'))
        sub_id = as_int(substitute_item_id or params.get('substitute_item_id'))
        if not sub_id:
            mapping = params.get('substitutes') or {}
            sub_id = as_int(mapping.get(str(line.get('item_id'))) or
                            mapping.get(line.get('item_id')))
        if not sub_id:
            return {'status': 'blocked', 'reason': 'SUBSTITUTE_ITEM_REQUIRED'}
        current_location = as_int(line.get('location_id'))
        scope = 'same_store'
        location_id = current_location
        chosen: Dict[str, Any] = {}
        decision_key: Optional[str] = None
        line_spec = {'fulfillment_line_id': line_id, 'item_id': sub_id,
                     'qty': qty, 'uom_id': line.get('uom_id')}
        same_ctx = self._routing_order(
            order, moment, [{'location_id': current_location}])
        same_result = self.routing.preview(same_ctx, [line_spec])
        same_selected = same_result.get('selected') or {}
        same_ok = (
            same_result.get('status') == 'selected' and
            as_int(same_result.get('selected_location_id')) ==
            current_location and bool(same_selected.get('feasible')))
        if same_ok:
            chosen = same_selected
            decision_key = same_result.get('decision_key')
        else:
            candidates = self._candidate_profiles()
            if not candidates:
                return {'status': 'blocked', 'reason': 'SUBSTITUTE_UNAVAILABLE'}
            ctx = self._routing_order(
                order, moment,
                [{'location_id': as_int(row.get('location_id'))}
                 for row in candidates])
            result = self.routing.preview(ctx, [line_spec])
            selected = result.get('selected') or {}
            if result.get('status') != 'selected' or not selected.get('feasible'):
                task_id = self._task(
                    'store_short_pick',
                    'short_pick:fol:%s:substitute_blocked' % line_id,
                    '短拣替代无可用 ATP，需人工处理 fol=%s' % line_id,
                    {'fulfillment_line_id': line_id,
                     'substitute_item_id': sub_id, 'short_qty': qty,
                     'status': 'needs_manual_substitute',
                     'infeasible_reasons': sorted({
                         reason
                         for entry in result.get('candidates') or []
                         for reason in entry.get('infeasible_reasons') or []})})
                return {'status': 'blocked',
                        'reason': 'SUBSTITUTE_UNAVAILABLE',
                        'task_id': task_id,
                        'candidates': self._compact_candidates(result)}
            scope = 'cross_store'
            location_id = as_int(selected.get('location_id'))
            chosen = selected
            decision_key = result.get('decision_key')
        proposal = {
            'item_id': sub_id,
            'location_id': location_id,
            'scope': scope,
            'qty': qty,
            'promised_ship_date': chosen.get('promised_ship_date'),
            'promised_delivery_date': chosen.get('promised_delivery_date'),
        }
        if as_bool(params.get('require_approval'), False) and approved is not True:
            task_id = self._task(
                'store_short_pick',
                'short_pick:fol:%s:substitute_approval' % line_id,
                '短拣替代待审批 fol=%s' % line_id,
                {'fulfillment_line_id': line_id, 'proposal': proposal,
                 'status': 'pending_approval'})
            return {'status': 'pending_approval', 'proposal': proposal,
                    'task_id': task_id}
        require_consent = params.get('require_consent', True)
        if as_bool(require_consent, True) and consent is not True:
            task_id = self._task(
                'store_short_pick',
                'short_pick:fol:%s:substitute_consent:%s:%s' % (
                    line_id, sub_id, location_id),
                '短拣替代待顾客同意 fol=%s' % line_id,
                {'fulfillment_line_id': line_id, 'proposal': proposal,
                 'reason': line.get('short_reason'),
                 'status': 'pending_consent'})
            return {'status': 'pending_consent', 'proposal': proposal,
                    'consent_required': True, 'task_id': task_id}
        detail = self._reroute_or_split(
            line, qty, chosen, moment,
            short_reason=str(line.get('short_reason') or 'short_pick'),
            split_reason='customer_request', item_id=sub_id,
            mode_hint='substitute', decision_key=decision_key)
        # 子行已按替代品创建；整行改派场景需把原行商品替换为替代品
        if detail.get('mode') == 'substitute' and not detail.get('new_line_id'):
            self._update_line(line_id, {'item_id': sub_id})
        return dict(detail, status='applied', proposal=proposal)

    def _do_cancel_refund(self, line: Dict[str, Any], qty: float,
                          moment: str, actor: Any,
                          reason: str = 'short_pick') -> Dict[str, Any]:
        line_id = as_int(line.get('id'))
        order_id = as_int(line.get('fulfillment_order_id')) or \
            as_int(line.get('order_id'))
        idem_key = 'order:%s:line:%s:cancel' % (order_id, line_id)
        existing = rows(
            self.ds,
            "SELECT id, action_result FROM rule_hit_logs WHERE tenant_id = ? "
            "AND trace_key = ? AND rule_type = 'redispatch' LIMIT 1",
            [tenant_id(), idem_key])
        if existing:
            return {'status': 'applied', 'idempotent': True,
                    'refund_request': loads_json(
                        existing[0].get('action_result'), {}) or {},
                    'reservation_sync': {'action': 'idempotent_skip'},
                    'task_id': None}
        cancelled = as_float(line.get('qty_cancelled')) + qty
        requested = as_float(line.get('qty_requested'))
        fulfilled = as_float(line.get('qty_fulfilled'))
        fully_cancelled = fulfilled + cancelled + 1e-9 >= requested
        updates: Dict[str, Any] = {'qty_cancelled': cancelled}
        if 'updated_at' in self._columns(self.LINE_TABLE):
            updates['updated_at'] = moment
        if fully_cancelled:
            updates['status'] = 'cancelled'
            updates['cancelled_at'] = moment
            updates['status_reason'] = 'short_pick_cancel_and_refund'
        self._update_line(line_id, updates)
        merged = dict(line, **updates)
        reservation_sync = self._sync_line_reservation(
            line_id, merged, self._reserved_target(merged),
            line.get('location_id'), line.get('item_id'), moment,
            reason='short_pick_cancel_and_refund', create_if_missing=False)
        refund_request = {
            'idempotency_key': idem_key,
            'order_id': order_id,
            'fulfillment_line_id': line_id,
            'item_id': as_int(line.get('item_id')),
            'qty': qty,
            'reason': 'short_pick_%s' % reason,
            'requested_at': moment,
            'requested_by': str(actor or 'system:omni'),
            'status': 'requested',
        }
        self.policy.log_rule_hit(
            0, 0, 'redispatch', 'fulfillment_order_line', line_id, line_id,
            idem_key, True, 'applied', refund_request,
            decided_at=moment, actor=str(actor) if actor else None)
        return {'status': 'applied', 'idempotent': False,
                'refund_request': refund_request,
                'qty_cancelled': cancelled,
                'reservation_sync': reservation_sync,
                'line_status': 'cancelled' if fully_cancelled
                else str(line.get('status') or 'pending')}

    @staticmethod
    def _compact_candidates(result: Dict[str, Any]) -> List[Dict[str, Any]]:
        return [{'location_id': entry.get('location_id'),
                 'feasible': entry.get('feasible'),
                 'reasons': entry.get('infeasible_reasons')}
                for entry in result.get('candidates') or []]

    def _ensure_redispatch_request(self, line: Dict[str, Any],
                                   action_type: str,
                                   detail: Dict[str, Any], moment: str,
                                   actor: Any = None) -> Optional[int]:
        """超时重派落 OMS change_requests（复用既有改派申请事实）。"""
        if not table_has_column(self.ds, 'change_requests', 'id'):
            return None
        line_id = str(as_int(line.get('id')))
        existing = rows(
            self.ds,
            "SELECT id FROM change_requests WHERE target_object_type = "
            "'fulfillment_order_line' AND target_object_id = ? AND "
            "reason_code = 'REDISPATCH_TIMEOUT' AND status IN "
            "('draft', 'submitted') ORDER BY id DESC LIMIT 1", [line_id])
        if existing:
            return as_int(existing[0].get('id')) or None
        applied = detail.get('status') == 'applied'
        new_location = detail.get('location_id')
        summary = '超时重派 %s：门店 %s → %s' % (
            action_type, line.get('location_id'), new_location or '待人工')
        cols = self._columns('change_requests')
        row = {
            'target_object_type': 'fulfillment_order_line',
            'target_object_id': line_id,
            'target_revision_no': as_int(line.get('change_version'), 1) or 1,
            'status': 'submitted' if applied else 'draft',
            'reason_code': 'REDISPATCH_TIMEOUT',
            'summary': summary[:500],
            'submitted_by': str(actor or 'system:omni') if applied else None,
            'submitted_at': moment if applied else None,
            'created_by': str(actor or 'system:omni'),
            'updated_by': str(actor or 'system:omni'),
            'created_at': moment, 'updated_at': moment,
            'tenant_id': tenant_id(),
        }
        keys = [key for key in row if key in cols]
        cursor = self.ds.execute(
            'INSERT INTO change_requests (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        request_id = as_int(getattr(cursor, 'lastrowid', 0))
        if request_id and table_has_column(
                self.ds, 'change_request_lines', 'id'):
            line_cols = self._columns('change_request_lines')
            line_row = {
                'change_request_id': request_id,
                'line_key': 'location',
                'field_name': 'location_id',
                'old_value': str(line.get('location_id') or ''),
                'new_value': str(new_location or ''),
                'tenant_id': tenant_id(),
            }
            lkeys = [key for key in line_row if key in line_cols]
            self.ds.execute(
                'INSERT INTO change_request_lines (%s) VALUES (%s)'
                % (', '.join(lkeys), ', '.join('?' for _ in lkeys)),
                [line_row[key] for key in lkeys])
        return request_id or None

    # ------------------------------------------------------------------
    # §4.10 / A9 超时重派
    # ------------------------------------------------------------------
    def redispatch_overdue(self, moment: str = None,
                           location_id: Optional[int] = None,
                           actor: Any = None,
                           order: Optional[Dict[str, Any]] = None
                           ) -> Dict[str, Any]:
        moment = str(moment or now())
        day = parse_date(moment) or today()
        if location_id:
            line_rows = rows(
                self.ds,
                'SELECT * FROM fulfillment_order_lines WHERE location_id = ? '
                'ORDER BY id', [as_int(location_id)])
        else:
            line_rows = rows(
                self.ds,
                'SELECT * FROM fulfillment_order_lines ORDER BY id')
        results: List[Dict[str, Any]] = []
        blocked_count = 0
        for line in line_rows:
            status = str(line.get('status') or 'pending')
            if status in TERMINAL_STATUSES:
                continue
            promise = str(line.get('promised_ship_date') or '').strip()
            if not promise:
                continue
            if len(promise) <= 10:
                overdue = promise < day
            else:
                overdue = promise <= moment
            if not overdue:
                continue
            line_id = as_int(line.get('id'))
            open_qty = self._open_qty(line)
            if open_qty <= 0:
                continue
            delay_minutes = self._delay_minutes(promise, moment)
            channel = (order or {}).get('channel') or 'all'
            context = {
                'channel': channel, 'shop_id': (order or {}).get('shop_id'),
                'location_id': line.get('location_id'),
                'item_id': line.get('item_id'),
                'category_id': line.get('category_id'),
                'delay_minutes': delay_minutes,
                'stock_status': line.get('status'),
                'quantity': open_qty,
            }
            trace_key = 'redispatch:fol:%s:%s' % (line_id, promise[:19])
            evaluation = self.policy.evaluate_rules(
                'redispatch', context, channel=channel,
                shop_id=(order or {}).get('shop_id'),
                biz_object_type='fulfillment_order_line',
                biz_object_id=line_id, biz_line_id=line_id,
                trace_key=trace_key, persist=False, at=moment)
            hits = evaluation.get('hits') or []
            action = (hits[0].get('action') if hits else
                      {'type': 'reroute_order', 'params': {}})
            action_type = str(action.get('type') or 'reroute_order')
            params = dict(action.get('params') or {})
            rule_id = as_int((hits[0] if hits else {}).get('rule_id'))
            rule_version = as_int((hits[0] if hits else {}).get('rule_version'))
            if action_type in ('reroute_order', 're_allocate'):
                detail = self._do_reallocate(
                    line, open_qty, moment, order, 'timeout', params,
                    hold_kind='promise_recalc',
                    hold_code='redispatch:fol:%s:manual' % line_id)
            elif action_type == 'cancel_and_refund':
                detail = self._do_cancel_refund(
                    line, open_qty, moment, actor, reason='timeout')
            else:
                detail = {'status': 'manual',
                          'reason': 'ACTION_REQUIRES_MANUAL',
                          'action': action_type}
            if action_type in ('reroute_order', 're_allocate'):
                detail['change_request_id'] = \
                    self._ensure_redispatch_request(
                        line, action_type, detail, moment, actor)
            outcome = 'applied' if detail.get('status') == 'applied' \
                else 'blocked'
            if outcome != 'applied':
                blocked_count += 1
                detail['task_id'] = detail.get('task_id') or self._task(
                    'promise_recalc',
                    'redispatch:fol:%s:manual' % line_id,
                    '超时重派需人工处理 fol=%s' % line_id,
                    {'fulfillment_line_id': line_id,
                     'fulfillment_order_id': line.get('fulfillment_order_id'),
                     'promised_ship_date': promise,
                     'delay_minutes': delay_minutes,
                     'status': 'needs_manual_redispatch'})
            self.policy.log_rule_hit(
                rule_id, rule_version, 'redispatch',
                'fulfillment_order_line', line_id, line_id, trace_key,
                bool(hits), outcome,
                dict(detail, action=action_type,
                     delay_minutes=delay_minutes, open_qty=open_qty),
                decided_at=moment, actor=str(actor) if actor else None)
            results.append({
                'fulfillment_line_id': line_id,
                'action': action_type,
                'status': detail.get('status'),
                'delay_minutes': delay_minutes,
                'rule': {'id': rule_id, 'version': rule_version,
                         'matched': bool(hits)},
                'result': detail,
                'trace_key': trace_key,
            })
        return {'moment': moment, 'evaluated': len(results),
                'blocked_count': blocked_count, 'results': results}

    @staticmethod
    def _delay_minutes(promise: str, moment: str) -> int:
        try:
            promised_at = datetime.strptime(promise[:19], '%Y-%m-%d %H:%M:%S')
        except ValueError:
            try:
                promised_at = datetime.strptime(promise[:10], '%Y-%m-%d')
            except ValueError:
                return 1440
        try:
            current = datetime.strptime(moment[:19], '%Y-%m-%d %H:%M:%S')
        except ValueError:
            current = datetime.strptime(moment[:10], '%Y-%m-%d')
        return max(0, int((current - promised_at).total_seconds() // 60))
