# -*- coding: utf-8 -*-
"""全渠道 O-C0 · 订单规则执行服务（审单 / 拆合 / 赠品 / 预占释放 / 挂起释放）。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §7.8 O-C0 / §11.6 M-OC-5
纪律:
  · 规则白名单与求值只走 omni_rules_dsl + OmniPolicyService（不建第二规则表）；
  · 审单动作落 sales_orders 状态机 / holds / task，规则未命中 fail-closed 挂起；
  · 拆合单只写 fulfillment_orders/fulfillment_order_lines 血缘，不改订单行、
    不新建合并销售订单；赠品行只落履约行；
  · 停发区域由 delivery_restriction 计算后作为 is_stop_ship_region 规则条件；
  · 所有命中/落空写 rule_hit_log（可回溯、可统计自动审单率）；
  · 依赖方向：本服务只依赖 omni_* 与共享领域服务，禁止 import channel_*；
    B2C 的 channel_rule_service 仅作为兼容薄壳转发到本服务。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.state_action import apply_state
from meta.services.delivery_restriction_service import (
    DeliveryRestrictionService,
)
from meta.services.omni_atp_service import OmniAtpService
from meta.services.omni_common import (
    OmniError, as_float, as_int, dumps_json, loads_json, now, rows,
    scoped_rows, table_has_column, tenant_id, transaction_scope,
)
from meta.services.omni_policy_service import OmniPolicyService


class OmniOrderRuleService:
    def __init__(self, data_source, policy_service=None, atp_service=None):
        self.ds = data_source
        self.policy = policy_service or OmniPolicyService(data_source)
        self.atp = atp_service or OmniAtpService(
            data_source, policy_service=self.policy)
        self.restrictions = DeliveryRestrictionService(data_source)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _order(self, sales_order_id: int) -> Dict[str, Any]:
        found = rows(
            self.ds, 'SELECT * FROM sales_orders WHERE id = ?',
            [as_int(sales_order_id)])
        if not found:
            raise OmniError('SALES_ORDER_NOT_FOUND',
                            '销售单不存在: %s' % sales_order_id,
                            {'sales_order_id': sales_order_id},
                            http_status=404)
        return found[0]

    def _ext(self, sales_order_id: int) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'channel_order_exts', 'sales_order_id'):
            return {}
        found = rows(
            self.ds,
            'SELECT * FROM channel_order_exts WHERE sales_order_id = ? '
            'ORDER BY id DESC LIMIT 1', [as_int(sales_order_id)])
        return found[0] if found else {}

    def _order_lines(self, sales_order_id: int) -> List[Dict[str, Any]]:
        if not table_has_column(self.ds, 'sales_order_lines', 'order_id'):
            return []
        return rows(
            self.ds,
            'SELECT * FROM sales_order_lines WHERE order_id = ? ORDER BY id',
            [as_int(sales_order_id)])

    def _shop(self, shop_id: Any) -> Dict[str, Any]:
        if not as_int(shop_id) or \
                not table_has_column(self.ds, 'channel_shops', 'id'):
            return {}
        found = rows(self.ds, 'SELECT * FROM channel_shops WHERE id = ?',
                     [as_int(shop_id)])
        return found[0] if found else {}

    def _task(self, kind: str, code: str, title: str, inputs: Dict[str, Any],
              priority: str = 'P1') -> Optional[str]:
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
            'type': 'exception', 'status': 'pending', 'priority': priority,
            'executor_type': 'human', 'task_kind': kind,
            'inputs': dumps_json(inputs or {}), 'created_at': now(),
        }
        cols = [key for key in row if table_has_column(self.ds, 'tasks', key)]
        self.ds.execute(
            'INSERT INTO tasks (%s) VALUES (%s)'
            % (', '.join(cols), ', '.join('?' for _ in cols)),
            [row[key] for key in cols])
        return code

    @staticmethod
    def _hours_until(value: Any, moment: str) -> Optional[float]:
        text = str(value or '').strip()
        if not text:
            return None
        try:
            target = datetime.strptime(text[:19], '%Y-%m-%d %H:%M:%S')
        except ValueError:
            try:
                target = datetime.strptime(text[:10], '%Y-%m-%d')
            except ValueError:
                return None
        try:
            current = datetime.strptime(moment[:19], '%Y-%m-%d %H:%M:%S')
        except ValueError:
            current = datetime.strptime(moment[:10], '%Y-%m-%d')
        return round((target - current).total_seconds() / 3600.0, 2)

    def _base_context(self, order: Dict[str, Any], ext: Dict[str, Any],
                      lines: List[Dict[str, Any]], context: Optional[Dict],
                      moment: str) -> Dict[str, Any]:
        ctx: Dict[str, Any] = {}
        provided = dict(context or {})
        channel = provided.get('channel') or order.get('channel') or 'ecommerce'
        shop_id = provided.get('shop_id')
        if shop_id is None:
            shop_id = ext.get('shop_id')
        line_qty = round(sum(as_float(line.get('qty')) for line in lines), 4)
        is_pre_sale = bool(as_int(ext.get('is_pre_sale')))
        promised_ship_hours = None
        schedule_fields = ('pre_sale_ship_at',) if is_pre_sale and \
            ext.get('pre_sale_ship_at') else (
                'promised_ship_at', 'ship_deadline_at')
        for field in schedule_fields:
            if ext.get(field):
                promised_ship_hours = self._hours_until(ext.get(field), moment)
                if promised_ship_hours is not None:
                    break
        receiver_region = provided.get('receiver_region_code')
        if receiver_region is None:
            receiver_region = (provided.get('receiver_city_code') or
                               provided.get('receiver_province_code'))
        is_stop_ship = provided.get('is_stop_ship_region')
        if is_stop_ship is None:
            try:
                is_stop_ship = bool(receiver_region) and \
                    self.restrictions.is_stop_ship_region(
                        receiver_region, moment=moment)
            except Exception:  # noqa: BLE001
                is_stop_ship = False
        receiver_region_code = provided.get('receiver_region_code')
        if receiver_region_code is None:
            receiver_region_code = provided.get(
                'receiver_city_code') or provided.get(
                'receiver_province_code') or receiver_region
        ctx.update({
            'channel': channel, 'shop_id': as_int(shop_id) or None,
            'order_source': order.get('order_source'),
            'external_status': ext.get('external_status'),
            'order_amount': as_float(
                order.get('net_amount') if order.get('net_amount') is not None
                else order.get('gross_amount'), 0.0),
            'paid_amount': as_float(order.get('net_amount'), 0.0),
            'line_qty': line_qty, 'quantity': line_qty,
            'payment_status': 'paid',
            'is_pre_sale': is_pre_sale, 'is_presale': is_pre_sale,
            'has_buyer_message': bool(str(ext.get('buyer_message') or '').strip()),
            'seller_flag': ext.get('seller_flag'),
            'promised_ship_hours': promised_ship_hours,
            'risk_level': 0,
            'receiver_province_code': provided.get('receiver_province_code'),
            'receiver_city_code': provided.get('receiver_city_code'),
            'receiver_region_code': receiver_region_code,
            'is_stop_ship_region': bool(is_stop_ship),
            'has_buyer_history_orders': 0,
        })
        for key, value in provided.items():
            if value is not None or key not in ctx:
                ctx[key] = value
        if ctx.get('receiver_region_code') is None and receiver_region_code:
            ctx['receiver_region_code'] = receiver_region_code
        if ctx.get('buyer_history_orders') is not None:
            ctx['buyer_history_orders'] = as_int(
                ctx.get('buyer_history_orders'))
        return ctx

    # ------------------------------------------------------------------
    # 审单（review）
    # ------------------------------------------------------------------
    def review_order(self, sales_order_id: int,
                     context: Optional[Dict[str, Any]] = None,
                     actor: Any = None, moment: Optional[str] = None
                     ) -> Dict[str, Any]:
        moment = str(moment or now())
        order = self._order(sales_order_id)
        ext = self._ext(sales_order_id)
        lines = self._order_lines(sales_order_id)
        ctx = self._base_context(order, ext, lines, context, moment)
        trace_key = 'sales_order:%s:review' % as_int(sales_order_id)
        evaluation = self.policy.evaluate_rules(
            'review', ctx, channel=ctx.get('channel') or 'ecommerce',
            shop_id=ctx.get('shop_id'), biz_object_type='sales_order',
            biz_object_id=as_int(sales_order_id), biz_line_id=None,
            trace_key=trace_key, persist=True, at=moment)
        hits = evaluation.get('hits') or []
        if hits:
            action = hits[0].get('action') or {}
        else:
            action = {'type': 'hold_order', 'params': {
                'reason_code': 'REVIEW_NO_RULE',
                'task_kind': 'channel_order_exception'}}
        action_type = str(action.get('type') or 'hold_order')
        params = dict(action.get('params') or {})
        if hits:
            rule_id = as_int(hits[0].get('rule_id'))
            rule_version = as_int(hits[0].get('rule_version'))
        else:
            rule_id = 0
            rule_version = 0
        detail: Dict[str, Any] = {}
        if action_type == 'auto_confirm':
            detail = self._confirm_order(order, actor=actor, moment=moment)
        elif action_type == 'reject_order':
            detail = self._reject_order(
                order, params, actor=actor, moment=moment)
        elif action_type == 'flag_risk':
            detail = self._flag_risk(
                order, params, ctx, actor=actor, moment=moment)
        else:
            action_type = 'hold_order'
            detail = self._hold_order(
                order, params, ctx, actor=actor, moment=moment)
        if detail.get('status') == 'blocked':
            self.policy.log_rule_hit(
                rule_id, rule_version, 'review', 'sales_order',
                as_int(sales_order_id), None,
                '%s:blocked' % trace_key, bool(hits), 'blocked',
                {'action': action_type, 'params': params, 'detail': detail},
                decided_at=moment, actor=str(actor) if actor else None)
        return {
            'sales_order_id': as_int(sales_order_id),
            'action': action_type,
            'status': detail.get('status'),
            'matched': bool(hits),
            'rule': {'id': rule_id, 'version': rule_version},
            'trace_key': trace_key,
            'detail': detail,
        }

    def _confirm_order(self, order: Dict[str, Any], actor: Any = None,
                       moment: str = None) -> Dict[str, Any]:
        order_id = as_int(order.get('id'))
        status = str(order.get('status') or 'draft')
        try:
            if status == 'draft':
                apply_state(
                    self.ds, 'sales_order', 'sales_orders', 'submit', order_id,
                    extra_fields={'updated_at': moment}, audit=True,
                    record=order)
                status = 'submitted'
            if status == 'submitted':
                apply_state(
                    self.ds, 'sales_order', 'sales_orders', 'confirm', order_id,
                    extra_fields={'updated_at': moment}, audit=True,
                    record=dict(order, status='submitted'))
                status = 'confirmed'
        except Exception as exc:  # noqa: BLE001
            task_id = self._task(
                'channel_order_exception',
                'channel_review_confirm_failed:%s' % order_id,
                '审单自动确认失败 sales_order=%s' % order_id,
                {'biz_type': 'sales_order', 'biz_id': order_id,
                 'sales_order_id': order_id,
                 'reason': 'CONFIRM_TRANSITION_FAILED',
                 'error': str(exc)[:200]})
            return {'status': 'blocked', 'error': str(exc)[:200],
                    'task_id': task_id}
        return {'status': 'confirmed', 'order_status': status,
                'order_id': order_id}

    def _hold_order(self, order: Dict[str, Any], params: Dict[str, Any],
                    ctx: Dict[str, Any], actor: Any = None,
                    moment: str = None) -> Dict[str, Any]:
        order_id = as_int(order.get('id'))
        reason_code = str(params.get('reason_code') or 'REVIEW_HOLD')
        task_kind = str(params.get('task_kind') or 'channel_order_exception')
        hold_id = None
        if table_has_column(self.ds, 'holds', 'id'):
            row = {
                'object_type': 'sales_order', 'record_id': order_id,
                'rule_key': 'review:%s' % reason_code,
                'code': reason_code, 'reason': reason_code,
                'applied_by': str(actor or 'system:ecommerce'),
                'applied_at': moment, 'tenant_id': tenant_id(),
            }
            cols = [key for key in row
                    if table_has_column(self.ds, 'holds', key)]
            cursor = self.ds.execute(
                'INSERT INTO holds (%s) VALUES (%s)'
                % (', '.join(cols), ', '.join('?' for _ in cols)),
                [row[key] for key in cols])
            hold_id = as_int(getattr(cursor, 'lastrowid', 0))
        task_id = self._task(
            task_kind, 'channel_hold:%s:%s' % (order_id, reason_code),
            '审单挂起 sales_order=%s 原因=%s' % (order_id, reason_code),
            {'biz_type': 'sales_order', 'biz_id': order_id,
             'sales_order_id': order_id, 'reason': reason_code,
             'hold_id': hold_id,
             'context': {k: ctx.get(k) for k in (
                 'is_stop_ship_region', 'payment_status', 'order_amount')}})
        return {'status': 'held', 'hold_id': hold_id, 'task_id': task_id,
                'reason_code': reason_code, 'task_kind': task_kind}

    def _flag_risk(self, order: Dict[str, Any], params: Dict[str, Any],
                   ctx: Dict[str, Any], actor: Any = None,
                   moment: str = None) -> Dict[str, Any]:
        order_id = as_int(order.get('id'))
        level = as_int(params.get('level'), 1) or 1
        task_id = self._task(
            'channel_order_exception',
            'channel_risk:%s:%s' % (order_id, level),
            '订单风控标记 sales_order=%s level=%s' % (order_id, level),
            {'biz_type': 'sales_order', 'biz_id': order_id,
             'sales_order_id': order_id, 'risk_level': level,
             'reason': 'RISK_FLAGGED'})
        return {'status': 'flagged', 'risk_level': level, 'task_id': task_id}

    def _reject_order(self, order: Dict[str, Any], params: Dict[str, Any],
                      actor: Any = None, moment: str = None
                      ) -> Dict[str, Any]:
        order_id = as_int(order.get('id'))
        reason_code = str(params.get('reason_code') or 'REVIEW_REJECTED')
        released = self._release_order_locks(order_id, reason=reason_code)
        order_status = order.get('status')
        try:
            if str(order_status) != 'cancelled':
                apply_state(
                    self.ds, 'sales_order', 'sales_orders', 'cancel', order_id,
                    extra_fields={'updated_at': moment}, audit=True,
                    record=order)
                order_status = 'cancelled'
        except Exception as exc:  # noqa: BLE001
            task_id = self._task(
                'channel_order_exception',
                'channel_reject_failed:%s' % order_id,
                '审单拦截取消失败 sales_order=%s' % order_id,
                {'biz_type': 'sales_order', 'biz_id': order_id,
                 'sales_order_id': order_id, 'reason': reason_code,
                 'error': str(exc)[:200]})
            return {'status': 'blocked', 'error': str(exc)[:200],
                    'task_id': task_id}
        task_id = self._task(
            'channel_order_exception',
            'channel_reject:%s:%s' % (order_id, reason_code),
            '审单拦截 sales_order=%s 原因=%s' % (order_id, reason_code),
            {'biz_type': 'sales_order', 'biz_id': order_id,
             'sales_order_id': order_id, 'reason': reason_code,
             'released_reservation_ids': released})
        return {'status': 'rejected', 'order_status': order_status,
                'reason_code': reason_code, 'task_id': task_id,
                'released_reservation_ids': released}

    def release_order_locks(self, sales_order_id: int,
                            reason: str = 'cancelled') -> List[int]:
        """公开预占释放入口（P1-T5 取消协同复用，避免跨服务调用私有方法）。"""
        return self._release_order_locks(sales_order_id, reason=reason)

    def _release_order_locks(self, sales_order_id: int,
                             reason: str = 'cancelled') -> List[int]:
        if not table_has_column(self.ds, 'inventory_reservations', 'id'):
            return []
        lines = self._order_lines(sales_order_id)
        line_ids = [as_int(line.get('id')) for line in lines]
        if not line_ids:
            return []
        marks = ','.join('?' for _ in line_ids)
        try:
            reservations = rows(
                self.ds,
                'SELECT id FROM inventory_reservations WHERE '
                "status IN ('open', 'partially_fulfilled') AND "
                'demand_object_type = ? AND demand_object_id IN (%s)' % marks,
                ['sales_order_line'] + line_ids)
        except Exception:  # noqa: BLE001
            return []
        released: List[int] = []
        for row in reservations:
            reservation_id = as_int(row.get('id'))
            try:
                self.atp.cancel_lock(reservation_id, reason=reason)
                released.append(reservation_id)
            except Exception:  # noqa: BLE001
                continue
        return released

    def release_hold(self, sales_order_id: int, actor: Any = None,
                     moment: Optional[str] = None) -> Dict[str, Any]:
        moment = str(moment or now())
        if not table_has_column(self.ds, 'holds', 'id'):
            return {'sales_order_id': as_int(sales_order_id),
                    'released': 0, 'hold_ids': []}
        active = rows(
            self.ds,
            "SELECT id FROM holds WHERE object_type = 'sales_order' "
            'AND record_id = ? AND released_at IS NULL',
            [as_int(sales_order_id)])
        hold_ids = [as_int(row.get('id')) for row in active]
        if not hold_ids:
            return {'sales_order_id': as_int(sales_order_id),
                    'released': 0, 'hold_ids': []}
        fields = {'released_at': moment,
                  'released_by': str(actor or 'system:ecommerce')}
        cols = self._columns('holds')
        fields = {k: v for k, v in fields.items() if k in cols}
        marks = ','.join('?' for _ in hold_ids)
        set_clause = ', '.join('%s = ?' % key for key in fields)
        self.ds.execute(
            'UPDATE holds SET %s WHERE id IN (%s)' % (set_clause, marks),
            list(fields.values()) + hold_ids)
        return {'sales_order_id': as_int(sales_order_id),
                'released': len(hold_ids), 'hold_ids': hold_ids}

    def _columns(self, table: str) -> set:
        try:
            return {(row.get('name') if isinstance(row, dict) else row[1])
                    for row in self.ds.query(
                        'PRAGMA table_info("%s")' % table)}
        except Exception:  # noqa: BLE001
            return set()

    # ------------------------------------------------------------------
    # 拆合单 / 赠品 / 履约计划（只改履约行）
    # ------------------------------------------------------------------
    def _ensure_fulfillment_order(self, order: Dict[str, Any],
                                  moment: str, actor: Any = None
                                  ) -> Optional[int]:
        if not table_has_column(self.ds, 'fulfillment_orders', 'id'):
            return None
        order_id = as_int(order.get('id'))
        existing = rows(
            self.ds,
            'SELECT * FROM fulfillment_orders WHERE order_id = ? '
            "AND status NOT IN ('cancelled') ORDER BY id DESC LIMIT 1",
            [order_id])
        if existing:
            return as_int(existing[0].get('id'))
        cols = self._columns('fulfillment_orders')
        stamp = moment.replace('-', '').replace(':', '').replace(' ', '')
        record = {
            'fulfillment_no': ('FO%s%s' % (order_id, stamp))[:32],
            'order_id': order_id, 'source_object_type': 'sales_order',
            'source_object_id': order_id, 'execution_channel': 'ship',
            'direction': 'outbound', 'fulfillment_type': 'delivery',
            'status': 'draft', 'planned_date': moment,
            'notes': 'B2C 规则引擎生成',
            'created_by': str(actor or 'system:ecommerce'),
            'updated_by': str(actor or 'system:ecommerce'),
            'created_at': moment, 'updated_at': moment,
            'tenant_id': tenant_id(),
        }
        rows_to_insert = {k: v for k, v in record.items() if k in cols}
        keys = list(rows_to_insert.keys())
        cursor = self.ds.execute(
            'INSERT INTO fulfillment_orders (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [rows_to_insert[key] for key in keys])
        return as_int(getattr(cursor, 'lastrowid', 0))

    def _insert_fulfillment_line(self, fulfillment_order_id: int,
                                 order_line: Dict[str, Any], qty: float,
                                 location_id: Optional[int], moment: str,
                                 seq: int = 1, parent_line_id: Optional[int]
                                 = None, split_reason: Optional[str] = None,
                                 item_id: Optional[int] = None,
                                 actor: Any = None) -> Optional[int]:
        if not table_has_column(self.ds, 'fulfillment_order_lines', 'id'):
            return None
        cols = self._columns('fulfillment_order_lines')
        order_line_id = as_int(order_line.get('id'))
        item = as_int(item_id or order_line.get('item_id'))
        line_no = ('FL%s-%s-%s' % (
            fulfillment_order_id, order_line_id, seq))[:40]
        record = {
            'fulfillment_order_id': fulfillment_order_id,
            'fulfillment_line_no': line_no,
            'order_line_id': order_line_id,
            'source_line_object_type': 'sales_order_line',
            'source_line_id': order_line_id,
            'parent_line_id': parent_line_id,
            'split_seq': seq, 'change_version': 1,
            'item_id': item,
            'uom_id': as_int(order_line.get('uom_id')) or 3,
            'location_id': location_id,
            'qty_requested': as_float(qty),
            'status': 'pending', 'split_reason': split_reason,
            'created_by': str(actor or 'system:ecommerce'),
            'updated_by': str(actor or 'system:ecommerce'),
            'created_at': moment, 'updated_at': moment,
            'tenant_id': tenant_id(),
        }
        row = {k: v for k, v in record.items() if k in cols}
        keys = list(row.keys())
        cursor = self.ds.execute(
            'INSERT INTO fulfillment_order_lines (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        return as_int(getattr(cursor, 'lastrowid', 0))

    @staticmethod
    def _allocations_for_line(line: Dict[str, Any], mode: str,
                              context: Dict[str, Any], explicit: List[Dict],
                              preferred: Optional[int]
                              ) -> List[Dict[str, Any]]:
        order_line_id = as_int(line.get('id'))
        if explicit:
            return [item for item in explicit
                    if as_int(item.get('order_line_id')) == order_line_id]
        qty = as_float(line.get('qty'))
        warehouse_stock = context.get('warehouse_stock') or {}
        if not warehouse_stock or mode == 'never':
            return [{'location_id': preferred, 'qty': qty}]
        item_id = as_int(line.get('item_id'))
        candidates = context.get('candidate_locations') or list(
            warehouse_stock.keys())
        allocations: List[Dict[str, Any]] = []
        remaining = qty
        for loc_key in candidates:
            if remaining <= 0:
                break
            loc_id = as_int(loc_key)
            stock_map = warehouse_stock.get(loc_key)
            if stock_map is None:
                stock_map = warehouse_stock.get(loc_id) or {}
            stock = as_float((stock_map or {}).get(item_id) or 0)
            take = min(remaining, stock)
            if take <= 0:
                continue
            allocations.append({'location_id': loc_id,
                                'qty': round(take, 4)})
            remaining = round(remaining - take, 4)
            if mode == 'first_fit' and take > 0:
                # first_fit: 优先整单落第一个足够仓，不足才拆
                continue
        if remaining > 1e-9:
            allocations.append({'location_id': preferred, 'qty': remaining,
                                'short': True})
        return allocations

    def plan_fulfillment(self, sales_order_id: int,
                         context: Optional[Dict[str, Any]] = None,
                         actor: Any = None, moment: Optional[str] = None
                         ) -> Dict[str, Any]:
        moment = str(moment or now())
        order = self._order(sales_order_id)
        ext = self._ext(sales_order_id)
        lines = self._order_lines(sales_order_id)
        ctx = self._base_context(order, ext, lines, context, moment)
        trace_key = 'sales_order:%s:split_merge' % as_int(sales_order_id)
        evaluation = self.policy.evaluate_rules(
            'split_merge', ctx, channel=ctx.get('channel') or 'ecommerce',
            shop_id=ctx.get('shop_id'), biz_object_type='sales_order',
            biz_object_id=as_int(sales_order_id), biz_line_id=None,
            trace_key=trace_key, persist=True, at=moment)
        hits = evaluation.get('hits') or []
        action = hits[0].get('action') if hits else {
            'type': 'split_order', 'params': {'mode': 'first_fit'}}
        action_type = str(action.get('type') or 'split_order')
        params = dict(action.get('params') or {})
        rule_id = as_int((hits[0] if hits else {}).get('rule_id'))
        rule_version = as_int(
            (hits[0] if hits else {}).get('rule_version'))
        shop = self._shop(ctx.get('shop_id'))
        preferred = as_int(ctx.get('warehouse_id') or
                           context.get('warehouse_id') if context else None) \
            or as_int(ctx.get('location_id')) \
            or as_int(shop.get('default_location_id'))
        result: Dict[str, Any] = {
            'sales_order_id': as_int(sales_order_id),
            'action': action_type,
            'rule': {'id': rule_id, 'version': rule_version,
                     'matched': bool(hits)},
            'trace_key': trace_key,
            'fulfillment_order_id': None,
            'lines': [], 'gift_lines': [],
            'require_combined_ship': False,
            'exceptions': [],
        }
        if action_type == 'hold_for_combine':
            task_id = self._task(
                'channel_order_exception',
                'channel_hold_combine:%s' % as_int(sales_order_id),
                '审单等待合单 sales_order=%s' % sales_order_id,
                {'biz_type': 'sales_order',
                 'biz_id': as_int(sales_order_id),
                 'reason': 'HOLD_FOR_COMBINE',
                 'params': params})
            result.update({'status': 'hold_for_combine', 'task_id': task_id})
            return result
        if action_type == 'merge_orders':
            task_id = self._task(
                'channel_order_exception',
                'channel_merge_candidate:%s' % as_int(sales_order_id),
                '审单候选合单 sales_order=%s' % sales_order_id,
                {'biz_type': 'sales_order',
                 'biz_id': as_int(sales_order_id),
                 'reason': 'MERGE_ORDERS',
                 'window_minutes': params.get('window_minutes'),
                 'require_same_receiver_mask': params.get(
                     'require_same_receiver_mask')})
            result.update({'status': 'merge_planned', 'task_id': task_id})
            return result
        mode = str(params.get('mode') or 'first_fit')
        explicit = list(ctx.get('allocations') or
                        (context or {}).get('allocations') or [])
        fulfillment_order_id = self._ensure_fulfillment_order(
            order, moment, actor=actor)
        result['fulfillment_order_id'] = fulfillment_order_id
        created_lines: List[Dict[str, Any]] = []
        for line in lines:
            allocations = self._allocations_for_line(
                line, mode, ctx, explicit, preferred)
            first_line_id = None
            split = len(allocations) > 1
            for seq, alloc in enumerate(allocations, start=1):
                new_id = self._insert_fulfillment_line(
                    fulfillment_order_id, line, alloc.get('qty'),
                    as_int(alloc.get('location_id')) or preferred, moment,
                    seq=seq, parent_line_id=(first_line_id if seq > 1 else None),
                    split_reason=('multi_location' if split else None),
                    actor=actor)
                if first_line_id is None:
                    first_line_id = new_id
                entry = {
                    'id': new_id, 'order_line_id': as_int(line.get('id')),
                    'item_id': as_int(line.get('item_id')),
                    'location_id': as_int(alloc.get('location_id')) or preferred,
                    'qty_requested': alloc.get('qty'),
                    'parent_line_id': first_line_id if seq > 1 else None,
                    'split_seq': seq,
                    'split_reason': 'multi_location' if split else None,
                }
                created_lines.append(entry)
                if alloc.get('short'):
                    result['exceptions'].append({
                        'order_line_id': as_int(line.get('id')),
                        'reason': 'INSUFFICIENT_WAREHOUSE_STOCK'})
        result['lines'] = created_lines
        if result['exceptions']:
            result['exception_task_id'] = self._task(
                'channel_order_exception',
                'channel_fulfillment_exception:%s' % as_int(sales_order_id),
                '拆仓缺货异常 sales_order=%s' % sales_order_id,
                {'biz_type': 'sales_order',
                 'biz_id': as_int(sales_order_id),
                 'reason': 'INSUFFICIENT_WAREHOUSE_STOCK',
                 'exceptions': result['exceptions']})
        gift_trace = 'sales_order:%s:gift' % as_int(sales_order_id)
        gift_eval = self.policy.evaluate_rules(
            'gift', ctx, channel=ctx.get('channel') or 'ecommerce',
            shop_id=ctx.get('shop_id'), biz_object_type='sales_order',
            biz_object_id=as_int(sales_order_id), biz_line_id=None,
            trace_key=gift_trace, persist=True, at=moment)
        for hit in gift_eval.get('hits') or []:
            gift_action = hit.get('action') or {}
            gift_params = dict(gift_action.get('params') or {})
            if str(gift_action.get('type')) == 'add_gift_line':
                gift_item = as_int(gift_params.get('gift_item_id'))
                gift_qty = as_float(gift_params.get('qty'), 1.0) or 1.0
                if gift_item and lines:
                    base_line = lines[0]
                    gift_id = self._insert_fulfillment_line(
                        fulfillment_order_id, base_line, gift_qty,
                        preferred, moment,
                        seq=len(created_lines) + 1,
                        parent_line_id=None,
                        split_reason='channel_rule',
                        item_id=gift_item, actor=actor)
                    result['gift_lines'].append({
                        'id': gift_id, 'item_id': gift_item,
                        'qty_requested': gift_qty,
                        'location_id': preferred,
                        'gift_rule_id': as_int(hit.get('rule_id'))})
            elif str(gift_action.get('type')) == 'require_combined_ship':
                result['require_combined_ship'] = True
        result['status'] = 'planned'
        return result

    # ------------------------------------------------------------------
    # 指标：自动审单率
    # ------------------------------------------------------------------
    def review_stats(self, shop_id: Optional[int] = None) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'rule_hit_logs', 'id'):
            return {'total_orders': 0, 'auto_confirmed': 0, 'held': 0,
                    'rejected': 0, 'auto_confirm_rate': 0.0}
        sql = ("SELECT rule_id, biz_object_id, is_matched, outcome, "
               "action_result FROM rule_hit_logs WHERE tenant_id = ? "
               "AND rule_type = 'review'")
        params: List[Any] = [tenant_id()]
        if shop_id:
            ext_rows = rows(
                self.ds,
                'SELECT sales_order_id FROM channel_order_exts '
                'WHERE shop_id = ?', [as_int(shop_id)]) \
                if table_has_column(self.ds, 'channel_order_exts',
                                    'shop_id') else []
            order_ids = [as_int(row.get('sales_order_id'))
                         for row in ext_rows]
            if not order_ids:
                return {'total_orders': 0, 'auto_confirmed': 0, 'held': 0,
                        'rejected': 0, 'auto_confirm_rate': 0.0}
            marks = ','.join('?' for _ in order_ids)
            sql += ' AND biz_object_id IN (%s)' % marks
            params.extend(order_ids)
        logs = scoped_rows(self.ds, sql, params, 'rule_hit_logs')
        states: Dict[int, Dict[str, bool]] = {}
        for log in logs:
            order_id = as_int(log.get('biz_object_id'))
            if not order_id:
                continue
            state = states.setdefault(
                order_id, {'auto': False, 'hold': False, 'reject': False})
            if as_int(log.get('is_matched')):
                result = loads_json(log.get('action_result'), {}) or {}
                action = result.get('action') if isinstance(result, dict) \
                    else None
                if isinstance(action, dict):
                    action = action.get('type')
                if action == 'auto_confirm':
                    state['auto'] = True
                elif action == 'hold_order':
                    state['hold'] = True
                elif action == 'reject_order':
                    state['reject'] = True
            elif str(log.get('outcome')) == 'fallback':
                state['hold'] = True
        total = len(states)
        auto = sum(1 for v in states.values() if v['auto'])
        held = sum(1 for v in states.values()
                   if v['hold'] and not v['auto'] and not v['reject'])
        rejected = sum(1 for v in states.values() if v['reject'])
        return {
            'total_orders': total,
            'auto_confirmed': auto,
            'held': held,
            'rejected': rejected,
            'auto_confirm_rate': round(auto / total, 4) if total else 0.0,
        }
