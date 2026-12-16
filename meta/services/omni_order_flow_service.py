# -*- coding: utf-8 -*-
"""O2-T5 订单接入自动路由与履约回传联调。

职责:
  - 自营/平台订单进入 sales_orders 后幂等触发: 规则审单 → 建履约单/行 → 路由决策
    → 门店作业任务 / 自提单;
  - 发货/自提完成后按幂等键回传渠道适配器（失败落异常 task 可重试，成功写 holds
    幂等凭证，重复回传不重复发货）;
  - 退货地址/面单资料引用 location_fulfillment_profile 与 channel_shops。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.adapter_registry import get_adapter
from meta.services.omni_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now,
    rows, table_has_column, transaction_scope, write_audit,
)
from meta.services.omni_order_rule_service import OmniOrderRuleService
from meta.services.omni_pickup_service import OmniPickupService
from meta.services.omni_routing_service import OmniRoutingService
from meta.services.omni_store_fulfillment_service import (
    OmniStoreFulfillmentService,
)

FEEDBACK_OBJECT_TYPE = 'order_feedback'
ROUTABLE_STATUSES = ('selected', 'split', 'fallback_warehouse')


class OmniOrderFlowService:
    def __init__(self, data_source,
                 rule_service: Optional[OmniOrderRuleService] = None,
                 routing_service: Optional[OmniRoutingService] = None,
                 pickup_service: Optional[OmniPickupService] = None,
                 store_service: Optional[OmniStoreFulfillmentService] = None):
        self.ds = data_source
        self.rules = rule_service or OmniOrderRuleService(data_source)
        self.routing = routing_service or OmniRoutingService(data_source)
        self.pickup = pickup_service or OmniPickupService(data_source)
        self.store = store_service or OmniStoreFulfillmentService(data_source)

    # ------------------------------------------------------------------ queries
    def _order(self, sales_order_id: int) -> Dict[str, Any]:
        found = rows(self.ds, 'SELECT * FROM sales_orders WHERE id = ?',
                     [as_int(sales_order_id)]) if table_has_column(
                         self.ds, 'sales_orders', 'id') else []
        if not found:
            raise OmniError('SALES_ORDER_NOT_FOUND', '销售订单不存在', 404)
        return found[0]

    def _order_lines(self, sales_order_id: int) -> List[Dict[str, Any]]:
        if not table_has_column(self.ds, 'sales_order_lines', 'order_id'):
            return []
        return rows(
            self.ds,
            'SELECT * FROM sales_order_lines WHERE order_id = ? ORDER BY id',
            [as_int(sales_order_id)])

    def _ext(self, sales_order_id: int) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'channel_order_exts', 'sales_order_id'):
            return None
        found = rows(
            self.ds,
            'SELECT * FROM channel_order_exts WHERE sales_order_id = ? LIMIT 1',
            [as_int(sales_order_id)])
        return found[0] if found else None

    def _shop(self, shop_id: Any) -> Optional[Dict[str, Any]]:
        shop_id = as_int(shop_id)
        if not shop_id or not table_has_column(self.ds, 'channel_shops', 'id'):
            return None
        found = rows(self.ds, 'SELECT * FROM channel_shops WHERE id = ?',
                     [shop_id])
        return found[0] if found else None

    def _fulfillment_order(self, sales_order_id: int) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'fulfillment_orders', 'order_id'):
            return None
        found = rows(
            self.ds,
            'SELECT * FROM fulfillment_orders WHERE order_id = ? '
            "AND status NOT IN ('cancelled') ORDER BY id LIMIT 1",
            [as_int(sales_order_id)])
        return found[0] if found else None

    def _fulfillment_lines(self, order_id: int) -> List[Dict[str, Any]]:
        column = 'fulfillment_order_id' if table_has_column(
            self.ds, 'fulfillment_order_lines', 'fulfillment_order_id') \
            else 'order_id'
        if not table_has_column(self.ds, 'fulfillment_order_lines', column):
            return []
        return rows(
            self.ds,
            'SELECT * FROM fulfillment_order_lines WHERE %s = ? '
            'ORDER BY id' % column, [as_int(order_id)])

    @staticmethod
    def _to_route_line(line: Dict[str, Any],
                       fulfillment_line_id: Optional[int] = None
                       ) -> Dict[str, Any]:
        fid = (as_int(fulfillment_line_id) if fulfillment_line_id is not None
               else as_int(line.get('id')))
        return {
            'fulfillment_line_id': fid,
            'id': fid,
            'order_line_id': as_int(line.get('order_line_id')) or as_int(
                line.get('id')),
            'item_id': as_int(line.get('item_id')),
            'uom_id': as_int(line.get('uom_id')) or None,
            'qty': as_float(line.get('qty_requested') or line.get('qty')),
            'location_id': as_int(line.get('location_id')) or None,
        }

    def _pickup_for_order(self, sales_order_id: int,
                          pickup_id: Any = None) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'fulfillment_pickups', 'id'):
            return None
        if pickup_id:
            found = rows(self.ds, 'SELECT * FROM fulfillment_pickups WHERE id = ?',
                         [as_int(pickup_id)])
            return found[0] if found else None
        fo = self._fulfillment_order(sales_order_id)
        if not fo:
            return None
        found = rows(
            self.ds,
            'SELECT * FROM fulfillment_pickups WHERE fulfillment_order_id = ? '
            'ORDER BY id DESC LIMIT 1', [as_int(fo.get('id'))])
        return found[0] if found else None

    def _hold(self, sales_order_id: int, key: str) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'holds', 'rule_key'):
            return None
        sql = ('SELECT * FROM holds WHERE object_type = ? AND record_id = ? '
               'AND rule_key = ?')
        if table_has_column(self.ds, 'holds', 'status'):
            sql += " AND status = 'active'"
        if table_has_column(self.ds, 'holds', 'released_at'):
            sql += ' AND released_at IS NULL'
        rows_found = rows(
            self.ds, sql + ' ORDER BY id DESC LIMIT 1',
            [FEEDBACK_OBJECT_TYPE, as_int(sales_order_id), str(key)])
        return rows_found[0] if rows_found else None

    def _create_hold(self, sales_order_id: int, key: str,
                     payload: Dict[str, Any], actor: str,
                     moment: str) -> None:
        if not table_has_column(self.ds, 'holds', 'rule_key'):
            return
        cols_available = {
            (item.get('name') if isinstance(item, dict) else item[1])
            for item in self.ds.query('PRAGMA table_info("holds")')}
        row = {
            'object_type': FEEDBACK_OBJECT_TYPE,
            'record_id': as_int(sales_order_id),
            'rule_key': str(key),
            'qty': 1,
            'reason': dumps_json(payload or {}),
            'status': 'active',
            'applied_at': moment,
            'applied_by': actor or 'system:omni',
            'created_at': moment,
            'created_by': actor or 'system:omni',
            'tenant_id': 1,
        }
        cols = [name for name in row if name in cols_available]
        self.ds.execute(
            'INSERT INTO holds (%s) VALUES (%s)'
            % (', '.join(cols), ', '.join('?' for _ in cols)),
            [row[name] for name in cols])

    # ------------------------------------------------------------------- intake
    def intake_order(self, sales_order_id: int,
                     context: Optional[Dict[str, Any]] = None,
                     actor: Optional[str] = None,
                     moment: Optional[str] = None,
                     channel: Optional[str] = None) -> Dict[str, Any]:
        """订单进入 sales_orders 后自动审单 + 路由 + 生成履约/自提任务。幂等。

        channel 非空且上下文未指定时注入审单/路由上下文，使 B2B 等原生渠道
        与平台单共用 review / route / redispatch 规则。
        """
        moment = str(moment or now())
        actor = actor or 'system:omni'
        order = self._order(sales_order_id)
        ctx = dict(context or {})
        if channel and not ctx.get('channel'):
            ctx['channel'] = channel
        ext = self._ext(sales_order_id)
        shop = self._shop(ext.get('shop_id')) if ext else None

        with transaction_scope(self.ds):
            rules_result = self.rules.run_order_rules(
                sales_order_id, context=ctx, actor=actor, moment=moment)
            validation = rules_result.get('validation') or {}
            if str(validation.get('status')) != 'allowed':
                write_audit(self.ds, 'sales_order', sales_order_id,
                            'omni_order_intake', actor=actor,
                            new={'validation_status': validation.get('status'),
                                 'validation_error_code':
                                     validation.get('error_code')},
                            extra={'reason': '预占前资格校验未通过'})
                return {
                    'status': validation.get('status'),
                    'validation': validation, 'review': None, 'routed': False,
                    'error_code': validation.get('error_code'),
                    'reason_code': validation.get('reason_code')
                    or (validation.get('detail') or {}).get('reason_code'),
                    'sales_order_id': as_int(sales_order_id)}
            review = rules_result.get('review') or {}
            if str(review.get('status')) in ('held', 'rejected', 'blocked',
                                             'flagged'):
                write_audit(self.ds, 'sales_order', sales_order_id,
                            'omni_order_intake', actor=actor,
                            new={'review_status': review.get('status'),
                                 'hold_reasons': review.get('hold_reasons') or []},
                            extra={'reason': '自动审单未通过'})
                return {'status': review.get('status'),
                        'validation': validation,
                        'review': review, 'routed': False,
                        'reason_code': (review.get('detail') or {}).get(
                            'reason_code'),
                        'sales_order_id': as_int(sales_order_id)}

            delivery_mode = str(
                ctx.get('delivery_mode') or ctx.get('fulfillment_type')
                or order.get('fulfillment_type') or
                ('pickup' if as_bool(ctx.get('pickup_mode')) else 'ship'))
            route_order = self._route_order(
                order, ext, shop, ctx, delivery_mode, moment)
            existing_fo = self._fulfillment_order(sales_order_id)
            existing_lines = self._fulfillment_lines(
                as_int(existing_fo['id'])) if existing_fo else []
            if existing_lines:
                preview_lines = [self._to_route_line(line)
                                 for line in existing_lines]
            else:
                preview_lines = [self._to_route_line(line)
                                 for line in self._order_lines(sales_order_id)
                                 if as_float(line.get('qty')
                                             or line.get('quantity'), 0.0) > 0]
            # 先只读预判：停发/无库存等无可行候选时不生成履约单/履约行
            if preview_lines:
                preview = self.routing.preview(route_order, preview_lines)
                preview_status = str(preview.get('status') or '')
            else:
                preview = {'status': 'hold_order'}
                preview_status = 'hold_order'
            if preview_status not in ROUTABLE_STATUSES:
                decision = (self.routing.decide(route_order, preview_lines)
                            if preview_lines else preview)
                status = str(decision.get('status') or preview_status)
                write_audit(
                    self.ds, 'sales_order', sales_order_id, 'omni_order_route',
                    actor=actor,
                    new={'route_status': status,
                         'fulfillment_order_id': as_int(
                             (existing_fo or {}).get('id')) or None},
                    extra={'reason': '路由未选中候选'})
                return {
                    'status': 'route_' + status if status else 'route_hold',
                    'review': review, 'routed': False,
                    'fulfillment_order_id': as_int(
                        (existing_fo or {}).get('id')) or None,
                    'route': decision,
                    'sales_order_id': as_int(sales_order_id),
                }

            fo = self._ensure_fulfillment(order, ext, ctx, actor, moment)
            order_id = as_int(fo['id'])
            lines = self._fulfillment_lines(order_id)
            if not lines:
                lines = self._ensure_fulfillment_lines(
                    fo, self._order_lines(sales_order_id), actor, moment)
            route_lines = [self._to_route_line(line) for line in lines]
            decision = self.routing.decide(route_order, route_lines)
            status = str(decision.get('status') or '')
            if status not in ROUTABLE_STATUSES:
                write_audit(
                    self.ds, 'sales_order', sales_order_id, 'omni_order_route',
                    actor=actor,
                    new={'route_status': status,
                         'fulfillment_order_id': order_id},
                    extra={'reason': '路由未选中候选'})
                return {
                    'status': 'route_' + status if status else 'route_hold',
                    'review': review, 'routed': False,
                    'fulfillment_order_id': order_id,
                    'route': decision,
                    'sales_order_id': as_int(sales_order_id),
                }

            task_ids, pickup = self._dispatch_after_route(
                order_id, fo, decision, delivery_mode, ctx, actor, moment)
            self._mark_order_routed(order, fo, delivery_mode, moment)
            write_audit(
                self.ds, 'sales_order', sales_order_id, 'omni_order_intake',
                actor=actor,
                new={
                    'review_status': review.get('status'),
                    'fulfillment_order_id': order_id,
                    'route_status': status,
                    'delivery_mode': delivery_mode,
                    'task_count': len(task_ids),
                    'pickup_id': pickup.get('id') if pickup else None,
                }, extra={'reason': '订单自动路由完成'})
            return {
                'status': 'routed',
                'routed': True,
                'review': review,
                'sales_order_id': as_int(sales_order_id),
                'fulfillment_order_id': order_id,
                'delivery_mode': delivery_mode,
                'route': decision,
                'task_ids': task_ids,
                'pickup': pickup,
            }

    def _ensure_fulfillment(self, order: Dict[str, Any],
                            ext: Optional[Dict[str, Any]],
                            ctx: Dict[str, Any], actor: str,
                            moment: str) -> Dict[str, Any]:
        sales_order_id = as_int(order.get('id'))
        existing = self._fulfillment_order(sales_order_id)
        if existing:
            return existing
        created_id = as_int(self.rules._ensure_fulfillment_order(
            order, moment, actor=actor))
        fo = self._fulfillment_order(sales_order_id)
        if fo:
            return fo
        if created_id:
            return {'id': created_id}
        raise OmniError('FULFILLMENT_ORDER_UNAVAILABLE',
                        '无法创建履约单', 409)

    def _ensure_fulfillment_lines(self, fo: Dict[str, Any],
                                  order_lines: List[Dict[str, Any]],
                                  actor: str, moment: str) -> List[Dict[str, Any]]:
        order_id = as_int(fo.get('id'))
        for index, line in enumerate(order_lines):
            qty = as_float(line.get('qty') or line.get('quantity'), 0.0)
            if qty <= 0:
                continue
            self.rules._insert_fulfillment_line(
                order_id, line, qty, None, moment,
                seq=index + 1, actor=actor)
        return self._fulfillment_lines(order_id)

    def _route_order(self, order: Dict[str, Any],
                     ext: Optional[Dict[str, Any]],
                     shop: Optional[Dict[str, Any]],
                     ctx: Dict[str, Any], delivery_mode: str,
                     moment: str) -> Dict[str, Any]:
        merged = dict(ctx)
        channel = (merged.get('channel') or order.get('channel')
                   or (shop or {}).get('channel_code') or 'all')
        route_order = {
            'order_id': as_int(order.get('id')),
            'sales_order_id': as_int(order.get('id')),
            'order_no': order.get('order_no'),
            'biz_object_type': 'sales_order',
            'biz_object_id': as_int(order.get('id')),
            'channel': channel,
            'shop_id': as_int((shop or {}).get('id')) or as_int(
                merged.get('shop_id')) or None,
            'delivery_mode': delivery_mode,
            'pickup_mode': delivery_mode == 'pickup',
            'order_amount': as_float(
                order.get('net_amount') or order.get('total_amount'), 0.0),
            'now': moment,
            'external_order_no': (ext or {}).get('external_order_no'),
            'receiver_region_code': merged.get(
                'receiver_region_code') or order.get('receiver_region_code'),
            'receiver_province_code': merged.get(
                'receiver_province_code') or order.get(
                    'receiver_province_code'),
            'receiver_city_code': merged.get(
                'receiver_city_code') or order.get('receiver_city_code'),
            'carrier_id': merged.get('carrier_id'),
            'is_stop_ship_region': merged.get('is_stop_ship_region', False),
            'blocked_carrier_ids': merged.get('blocked_carrier_ids') or [],
        }
        for key in ('need_by', 'distance_by_location',
                    'candidate_locations', 'carrier_service_pref',
                    'location_group_id', 'is_instant', 'has_cold_chain'):
            if key in merged:
                route_order[key] = merged[key]
        return route_order

    def _dispatch_after_route(self, order_id: int, fo: Dict[str, Any],
                              decision: Dict[str, Any], delivery_mode: str,
                              ctx: Dict[str, Any], actor: str,
                              moment: str):
        decisions = decision.get('line_decisions') or []
        task_ids: List[str] = []
        pickup = None
        chosen_lines = []
        for item in decisions:
            if not isinstance(item, dict):
                continue
            loc_id = as_int(item.get('location_id') or item.get('chosen_location_id'))
            line_id = as_int(item.get('line_id') or item.get(
                'fulfillment_line_id') or item.get('id'))
            if not line_id:
                continue
            chosen_lines.append((line_id, loc_id))
        if not chosen_lines:
            for line in self._fulfillment_lines(order_id):
                chosen_lines.append((as_int(line.get('id')),
                                     as_int(line.get('location_id'))))

        if delivery_mode == 'pickup':
            location_id = next((loc for _lid, loc in chosen_lines if loc), 0)
            if not location_id:
                raise OmniError('ROUTE_LOCATION_MISSING',
                                '自提路由未确定门店', 409)
            sales_order_id = as_int(fo.get('order_id'))
            existing_pickup = self._pickup_for_order(sales_order_id)
            if existing_pickup:
                pickup = existing_pickup
            else:
                created = self.pickup.create_pickup(
                    order_id,
                    pickup_location_id=location_id,
                    lines=[{'fulfillment_line_id': lid,
                            'qty': self._line_qty(lid)}
                           for lid, _loc in chosen_lines],
                    pickup_mode=str(ctx.get('pickup_mode') or 'in_store'),
                    actor=actor)
                pickup = created.get('pickup') if isinstance(created, dict) \
                    else created
            if isinstance(pickup, dict) and pickup.get('pickup'):
                pickup = pickup.get('pickup')
            # 核销任务
            pickup_id = as_int((pickup or {}).get('id')) or as_int(
                (pickup or {}).get('pickup_id'))
            if pickup_id:
                code = 'pickup:%s:verify' % pickup_id
                task_ids.append(self._task(
                    code, '自提核销 pickup=%s' % pickup_id, 'pickup_verify',
                    {'pickup_id': pickup_id, 'location_id': location_id,
                     'sales_order_id': as_int(fo.get('order_id'))}, moment))
        else:
            for line_id, loc_id in chosen_lines:
                created = self.store.ensure_store_tasks(
                    line_id, location_id=loc_id,
                    kinds=['store_pick', 'store_pack', 'store_handover'])
                task_ids.extend(created or [])
        return task_ids, pickup

    def _line_qty(self, fulfillment_line_id: int) -> float:
        found = rows(
            self.ds,
            'SELECT * FROM fulfillment_order_lines WHERE id = ?',
            [as_int(fulfillment_line_id)])
        if not found:
            return 0.0
        line = found[0]
        return as_float(line.get('qty_requested') or line.get('qty'), 0.0)

    def _mark_order_routed(self, order: Dict[str, Any], fo: Dict[str, Any],
                           delivery_mode: str, moment: str) -> None:
        order_id = as_int(fo.get('id'))
        cols = {
            (item.get('name') if isinstance(item, dict) else item[1])
            for item in self.ds.query(
                'PRAGMA table_info("fulfillment_orders")')}
        updates = {}
        if 'fulfillment_type' in cols:
            updates['fulfillment_type'] = (
                'pickup' if delivery_mode == 'pickup' else 'ship')
        if 'updated_at' in cols:
            updates['updated_at'] = moment
        if updates:
            self.ds.execute(
                'UPDATE fulfillment_orders SET %s WHERE id = ?'
                % ', '.join('%s = ?' % key for key in updates),
                list(updates.values()) + [order_id])

    # ---------------------------------------------------------- return/waybill
    def shipping_context(self, sales_order_id: int) -> Dict[str, Any]:
        """面单/退货地址引用: 优先 location_fulfillment_profile，回落渠道店铺。"""
        ext = self._ext(sales_order_id)
        shop = self._shop(ext.get('shop_id')) if ext else None
        fo = self._fulfillment_order(sales_order_id)
        lines = self._fulfillment_lines(as_int(fo.get('id'))) if fo else []
        line_location = next(
            (as_int(line.get('location_id')) for line in lines
             if as_int(line.get('location_id'))), 0)
        location_id = line_location or as_int(
            (shop or {}).get('default_location_id')) or None
        profile = None
        if location_id and table_has_column(
                self.ds, 'location_fulfillment_profiles', 'location_id'):
            found = rows(
                self.ds,
                'SELECT * FROM location_fulfillment_profiles WHERE location_id = ? '
                'ORDER BY id DESC LIMIT 1', [location_id])
            profile = found[0] if found else None
        profile = profile or {}
        shop = shop or {}
        return {
            'location_id': location_id,
            'profile_id': as_int(profile.get('id')) or None,
            'return_to_location_id': as_int(
                profile.get('return_to_location_id'))
            or as_int(shop.get('default_return_location_id')) or location_id,
            'return_address_id': as_int(profile.get('return_address_id'))
            or as_int(shop.get('return_address_id')) or None,
            'waybill_account_ref': shop.get('waybill_account_ref'),
            'sender_address_id': as_int(profile.get('sender_address_id'))
            or as_int(shop.get('sender_address_id')) or None,
            'shop_id': as_int(shop.get('id')) or None,
            'shop_return_address': shop.get('return_address'),
        }

    # -------------------------------------------------------------- feedback
    def report_shipment(self, sales_order_id: int, shipment: Dict[str, Any],
                        idempotency_key: Optional[str] = None,
                        actor: Optional[str] = None,
                        moment: Optional[str] = None) -> Dict[str, Any]:
        data = dict(shipment or {})
        shipment_no = str(
            data.get('shipment_no') or data.get('delivery_no') or '')
        if not shipment_no:
            raise OmniError('SHIPMENT_NO_REQUIRED', '缺少 shipment_no', 400)
        key = str(idempotency_key or ('ship:%s' % shipment_no))
        return self._notify_feedback(
            sales_order_id, mode='ship', key=key, payload=data,
            actor=actor, moment=moment)

    def report_pickup_completed(self, sales_order_id: int,
                                pickup_id: Any = None,
                                idempotency_key: Optional[str] = None,
                                actor: Optional[str] = None,
                                moment: Optional[str] = None) -> Dict[str, Any]:
        pickup = self._pickup_for_order(sales_order_id, pickup_id)
        if not pickup:
            raise OmniError('PICKUP_NOT_FOUND', '自提单不存在', 404)
        pid = as_int(pickup.get('id'))
        key = str(idempotency_key or ('pickup:%s' % pid))
        return self._notify_feedback(
            sales_order_id, mode='pickup', key=key, payload={
                'pickup_id': pid,
                'pickup_status': pickup.get('status'),
                'pickup_mode': pickup.get('pickup_mode'),
                'picked_up_at': pickup.get('picked_up_at'),
            }, actor=actor, moment=moment)

    def _notify_feedback(self, sales_order_id: int, mode: str, key: str,
                         payload: Dict[str, Any], actor: Optional[str],
                         moment: Optional[str]) -> Dict[str, Any]:
        moment = str(moment or now())
        actor = actor or 'system:omni'
        order = self._order(sales_order_id)
        sales_order_id = as_int(order.get('id'))
        hold = self._hold(sales_order_id, key)
        if hold:
            cached = loads_json(hold.get('reason'), {}) or {}
            return {'synced': True, 'idempotent': True,
                    'sales_order_id': sales_order_id, 'mode': mode,
                    'key': key,
                    'external_ref': cached.get('external_ref'),
                    'result': cached}

        ext = self._ext(sales_order_id)
        shop = self._shop(ext.get('shop_id')) if ext else None
        if mode == 'pickup':
            pickup = self._pickup_for_order(sales_order_id, payload.get('pickup_id'))
            if not pickup or str(pickup.get('status')) not in (
                    'completed', 'picked_up'):
                raise OmniError('PICKUP_NOT_COMPLETED',
                                '自提单尚未完成核销, 不能回传', 409)
        elif mode == 'ship':
            if not payload.get('waybill_no') and not payload.get('tracking_no'):
                payload['waybill_no'] = payload.get('waybill_no') or ''
        shipping = self.shipping_context(sales_order_id)
        payload = dict(payload)
        payload.update({
            'sales_order_id': sales_order_id,
            'order_no': order.get('order_no'),
            'external_order_no': (ext or {}).get('external_order_no')
            or order.get('order_no'),
            'shop_id': as_int((shop or {}).get('id')) or shipping['shop_id'],
            'mode': mode,
            'return_to_location_id': shipping['return_to_location_id'],
            'return_address_id': shipping['return_address_id'],
        })

        if not ext or not shop:
            # 自营订单无需平台回传
            result = {'accepted': True,
                      'external_ref': 'SELF:%s' % key}
            with transaction_scope(self.ds):
                if mode == 'ship':
                    self._record_shipment(
                        sales_order_id, payload,
                        result.get('external_ref'), actor, moment)
                    self._mark_lines_shipped(sales_order_id, moment)
                self._create_hold(sales_order_id, key, result, actor, moment)
                write_audit(self.ds, 'sales_order', sales_order_id,
                            'omni_%s_feedback' % mode, actor=actor,
                            new={'key': key, 'channel': 'self',
                                 'external_ref': result['external_ref']},
                            extra={'reason': '自营履约完成'})
            return {'synced': True, 'idempotent': False,
                    'sales_order_id': sales_order_id, 'mode': mode,
                    'key': key, 'channel': 'self',
                    'external_ref': result['external_ref'], 'result': result}

        channel_code = str(shop.get('channel_code') or '')
        try:
            adapter = get_adapter(channel_code)
        except Exception as exc:  # noqa: BLE001 - 适配器缺失转可见失败
            return self._feedback_failed(
                sales_order_id, mode, key, actor, moment,
                {'error_code': 'CHANNEL_ADAPTER_NOT_FOUND',
                 'error_message': str(exc), 'channel_code': channel_code})
        config = dict(shop)
        try:
            if mode == 'ship':
                result = adapter.notify_shipment(config, payload)
            else:
                result = adapter.notify_pickup_completed(config, payload)
        except Exception as exc:  # noqa: BLE001
            return self._feedback_failed(
                sales_order_id, mode, key, actor, moment,
                {'error_code': 'CHANNEL_FEEDBACK_ERROR',
                 'error_message': str(exc), 'channel_code': channel_code})
        if not isinstance(result, dict) or not result.get('accepted'):
            return self._feedback_failed(
                sales_order_id, mode, key, actor, moment,
                {'error_code': str((result or {}).get('error_code')
                                   or 'CHANNEL_FEEDBACK_REJECTED'),
                 'error_message': str((result or {}).get('error_message')
                                      or '平台未接收回传'),
                 'channel_code': channel_code,
                 'raw': result if isinstance(result, dict) else None})

        with transaction_scope(self.ds):
            if mode == 'ship':
                self._record_shipment(
                    sales_order_id, payload, result.get('external_ref'),
                    actor, moment)
                self._mark_lines_shipped(sales_order_id, moment)
            self._create_hold(sales_order_id, key, result, actor, moment)
            write_audit(self.ds, 'sales_order', sales_order_id,
                        'omni_%s_feedback' % mode, actor=actor,
                        new={'key': key, 'channel': channel_code,
                             'external_ref': result.get('external_ref')},
                        extra={'reason': '平台履约回传成功'})
        return {'synced': True, 'idempotent': False,
                'sales_order_id': sales_order_id, 'mode': mode, 'key': key,
                'channel': channel_code,
                'external_ref': result.get('external_ref'), 'result': result}

    def _feedback_failed(self, sales_order_id: int, mode: str, key: str,
                         actor: str, moment: str,
                         error: Dict[str, Any]) -> Dict[str, Any]:
        code = 'order_feedback_failed:%s:%s' % (sales_order_id, key)
        with transaction_scope(self.ds):
            task_id = self._task(
                code, '履约回传失败 %s %s' % (mode, key),
                'channel_order_exception',
                {'sales_order_id': sales_order_id, 'mode': mode,
                 'idempotency_key': key, **error}, moment)
            write_audit(self.ds, 'sales_order', sales_order_id,
                        'omni_%s_feedback_failed' % mode, actor=actor,
                        new={'key': key, **error},
                        extra={'reason': '履约回传失败, 待重试'})
        return {'synced': False, 'idempotent': False,
                'sales_order_id': sales_order_id, 'mode': mode, 'key': key,
                'status': 'failed', 'task_id': task_id, 'error': error}

    # -------------------------------------------------------- delivery writer
    def record_delivery(self, sales_order_id: int, shipment_no: str,
                        waybill_no: Optional[str] = None,
                        carrier_id: Any = None,
                        carrier_name: Optional[str] = None,
                        external_ref: Optional[str] = None,
                        tracking_no: Optional[str] = None,
                        status: Optional[str] = None,
                        actor: Optional[str] = None,
                        moment: Optional[str] = None,
                        shipped_at: Optional[str] = None,
                        location_id: Any = None) -> int:
        """G-GEN-4: deliveries/shipments 落库唯一 writer（面单/发货共用）。

        幂等键为 order_id + delivery_no：重复回传只更新已有包裹，不重复插入。
        """
        if not table_has_column(self.ds, 'deliveries', 'id'):
            return 0
        moment = str(moment or now())
        actor = actor or 'system:omni'
        shipment_no = str(shipment_no or '').strip()
        if not shipment_no:
            return 0
        cols = {
            (item.get('name') if isinstance(item, dict) else item[1])
            for item in self.ds.query('PRAGMA table_info("deliveries")')}
        found = rows(
            self.ds,
            'SELECT id FROM deliveries WHERE order_id = ? AND delivery_no = ? '
            'ORDER BY id LIMIT 1',
            [as_int(sales_order_id), shipment_no]) if 'delivery_no' in cols \
            else []
        if found:
            updates: Dict[str, Any] = {}
            if waybill_no and 'waybill_no' in cols:
                updates['waybill_no'] = waybill_no
            if tracking_no and 'tracking_no' in cols:
                updates['tracking_no'] = tracking_no
            if carrier_id and 'carrier_id' in cols:
                updates['carrier_id'] = as_int(carrier_id)
            if carrier_name and 'carrier_name' in cols:
                updates['carrier_name'] = carrier_name
            if external_ref and 'external_ref' in cols:
                updates['external_ref'] = external_ref
            if status and 'status' in cols:
                updates['status'] = status
            if shipped_at and 'shipped_at' in cols:
                updates['shipped_at'] = shipped_at
            if 'updated_at' in cols:
                updates['updated_at'] = moment
            if updates:
                self.ds.execute(
                    'UPDATE deliveries SET %s WHERE id = ?'
                    % ', '.join('%s = ?' % key for key in updates),
                    list(updates.values()) + [as_int(found[0]['id'])])
            return as_int(found[0]['id'])
        row = {
            'delivery_no': shipment_no,
            'doc_type': 'shipment',
            'direction': 'outbound',
            'status': status or 'draft',
            'order_id': as_int(sales_order_id),
            'waybill_no': waybill_no,
            'tracking_no': tracking_no or waybill_no,
            'carrier_id': as_int(carrier_id) if carrier_id else None,
            'carrier_name': carrier_name,
            'from_location_id': as_int(location_id) if location_id else None,
            'external_ref': external_ref,
            'shipped_at': shipped_at,
            'created_by': actor,
            'created_at': moment,
            'updated_at': moment,
            'tenant_id': 1,
        }
        insert_cols = [key for key in row if key in cols]
        if not insert_cols:
            return 0
        self.ds.execute(
            'INSERT INTO deliveries (%s) VALUES (%s)'
            % (', '.join(insert_cols), ', '.join('?' for _ in insert_cols)),
            [row[key] for key in insert_cols])
        created = rows(
            self.ds,
            'SELECT id FROM deliveries WHERE order_id = ? AND delivery_no = ? '
            'ORDER BY id DESC LIMIT 1',
            [as_int(sales_order_id), shipment_no]) if 'delivery_no' in cols \
            else []
        return as_int(created[0].get('id')) if created else 0

    def _record_shipment(self, sales_order_id: int, payload: Dict[str, Any],
                         external_ref: Optional[str], actor: str,
                         moment: str) -> None:
        shipment_no = str(
            payload.get('shipment_no') or payload.get('delivery_no') or '')
        self.record_delivery(
            sales_order_id, shipment_no,
            waybill_no=payload.get('waybill_no'),
            carrier_id=payload.get('carrier_id'),
            carrier_name=payload.get('carrier_name'),
            external_ref=external_ref or payload.get('external_ref'),
            tracking_no=payload.get('tracking_no'),
            status='shipped', actor=actor, moment=moment,
            shipped_at=moment,
            location_id=payload.get('location_id')
            or payload.get('return_to_location_id'))

    def _mark_lines_shipped(self, sales_order_id: int, moment: str) -> None:
        fo = self._fulfillment_order(sales_order_id)
        if not fo or not table_has_column(
                self.ds, 'fulfillment_order_lines', 'status'):
            return
        cols = {
            (item.get('name') if isinstance(item, dict) else item[1])
            for item in self.ds.query(
                'PRAGMA table_info("fulfillment_order_lines")')}
        updates = {'status': 'shipped'}
        if 'shipped_at' in cols:
            updates['shipped_at'] = moment
        if 'updated_at' in cols:
            updates['updated_at'] = moment
        column = 'fulfillment_order_id' if 'fulfillment_order_id' in cols \
            else 'order_id'
        self.ds.execute(
            'UPDATE fulfillment_order_lines SET '
            + ', '.join('%s = ?' % key for key in updates)
            + " WHERE %s = ? AND COALESCE(status, '') NOT IN "
              "('shipped', 'delivered', 'cancelled')" % column,
            list(updates.values()) + [as_int(fo.get('id'))])

    # ------------------------------------------------------------------- tasks
    def _task(self, code: str, title: str, kind: str,
              inputs: Dict[str, Any], moment: str) -> str:
        if not table_has_column(self.ds, 'tasks', 'id'):
            return ''
        if table_has_column(self.ds, 'tasks', 'code'):
            existing = rows(self.ds, 'SELECT id FROM tasks WHERE code = ?',
                            [code])
            if existing:
                return str(existing[0].get('id'))
        row = {
            'id': code, 'code': code, 'title': title,
            'description': title, 'type': 'task', 'status': 'pending',
            'priority': 'P1', 'executor_type': 'human', 'task_kind': kind,
            'inputs': dumps_json(inputs or {}), 'created_at': moment,
            'created_by': 'system:omni',
        }
        cols = [key for key in row if table_has_column(self.ds, 'tasks', key)]
        self.ds.execute(
            'INSERT INTO tasks (%s) VALUES (%s)'
            % (', '.join(cols), ', '.join('?' for _ in cols)),
            [row[key] for key in cols])
        return code

    # -------------------------------------------------------------- order view
    def order_trace(self, sales_order_id: int) -> Dict[str, Any]:
        """全链路只读追踪（供 O2-T5 验收与 O4-T5 读模型复用）。"""
        order = self._order(sales_order_id)
        ext = self._ext(sales_order_id)
        fo = self._fulfillment_order(sales_order_id)
        lines = self._fulfillment_lines(as_int(fo.get('id'))) if fo else []
        pickup = self._pickup_for_order(sales_order_id)
        deliveries = []
        if table_has_column(self.ds, 'deliveries', 'order_id'):
            deliveries = rows(
                self.ds,
                'SELECT * FROM deliveries WHERE order_id = ? ORDER BY id',
                [as_int(sales_order_id)])
        tasks = []
        if table_has_column(self.ds, 'tasks', 'code'):
            tasks = rows(
                self.ds,
                "SELECT * FROM tasks WHERE code LIKE 'fol:%' "
                "OR code LIKE 'pickup:%' OR code LIKE ? ORDER BY id",
                ['order_feedback_failed:%s:%%' % as_int(sales_order_id)])
        feedback = []
        if table_has_column(self.ds, 'holds', 'rule_key'):
            status_expr = 'status' if table_has_column(
                self.ds, 'holds', 'status') else "'' AS status"
            feedback = rows(
                self.ds,
                'SELECT rule_key, %s, reason FROM holds '
                'WHERE object_type = ? AND record_id = ? ORDER BY id'
                % status_expr,
                [FEEDBACK_OBJECT_TYPE, as_int(sales_order_id)])
        return {
            'sales_order': order,
            'channel_ext': ext,
            'fulfillment_order': fo,
            'fulfillment_lines': lines,
            'pickup': pickup,
            'deliveries': deliveries,
            'tasks': tasks,
            'feedback': [{
                'key': row.get('rule_key'), 'status': row.get('status'),
                'result': loads_json(row.get('reason'), {}) or {},
            } for row in feedback],
        }
