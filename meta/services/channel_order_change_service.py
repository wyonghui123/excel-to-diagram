# -*- coding: utf-8 -*-
"""B2C P1-T5 取消 / 改址 / 缺货协同（渠道薄适配层）。

职责（C1-T4）:
  - 平台取消/买家取消: 只做平台回传 + 渠道幂等（`order_cancel / cancel:{sid}`，
    失败落 task 可重试）；释放预占 / 释放挂起 / change_requests 闭环 / 状态机取消
    统一委托 OMS 域 `OmniOrderChangeService`（G-GEN-5）；
  - 平台改址/拦截: 只做渠道幂等（`order_change` hold）与事件映射，三阶段门禁、
    `change_requests` + `change_request_lines` 与承运商回执均由 `OmniOrderChangeService`
    与交付域 `DeliveryChangeService` 判定；
  - 缺货/无法履约: 复用 `OmniPromiseService.report_short_pick` 的规则动作（改派/补发/
    取消退款）与退款请求；幂等键 `order_shortage / shortage:{sid}:{line_id}`。
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from meta.core.repository_support import column_exists
from meta.services.channel_adapter_registry import (
    DEFAULT_CAPABILITIES, get_adapter,
)
from meta.services.channel_common import (
    OmniError, as_float, as_int, dumps_json, loads_json, now, rows,
    table_has_column, write_audit,
)
from meta.services.delivery_change_service import (
    CARRIER_CAPABILITY_TABLE, CRL_TABLE, CR_TABLE,
    DELIVERY_LINE_TABLE, DELIVERY_TABLE, HU_TABLE,
    DeliveryChangeService,
)
from meta.services.omni_order_change_service import OmniOrderChangeService

CANCEL_OBJECT = 'order_cancel'
CHANGE_OBJECT = 'order_change'
SHORTAGE_OBJECT = 'order_shortage'

CARRIER_SUCCESS_STATUSES = ('completed', 'succeeded', 'success')
CARRIER_FAILED_STATUSES = ('rejected', 'failed', 'expired', 'cancelled')


def _digest(value: Any) -> str:
    return hashlib.sha1(
        dumps_json(value).encode('utf-8')).hexdigest()


def _register_tables() -> None:
    """登记非 BO 表名，避免 ds.update / ds.insert 的表名校验。"""
    try:
        from meta.core.table_name_validator import register_table_name
    except Exception:  # noqa: BLE001
        return
    for name in (CR_TABLE, CRL_TABLE, HU_TABLE, CARRIER_CAPABILITY_TABLE,
                 DELIVERY_TABLE, DELIVERY_LINE_TABLE, 'tasks'):
        try:
            register_table_name(name)
        except Exception:  # noqa: BLE001
            pass


class ChannelOrderChangeService:
    def __init__(self, data_source, rule_service: Optional[Any] = None,
                 delivery_change_service: Optional[DeliveryChangeService] = None,
                 promise_service: Any = None, refund_port: Any = None):
        self.ds = data_source
        self._col_cache: Dict[str, Dict[str, bool]] = {}
        _register_tables()
        self.delivery_change = delivery_change_service or DeliveryChangeService(data_source)
        self.promise = promise_service
        self.refund_port = refund_port
        self.omni = OmniOrderChangeService(
            data_source, rule_service=rule_service,
            delivery_change_service=self.delivery_change,
            refund_port=refund_port)

    # ------------------------------------------------------------------ helpers
    def _has_col(self, table: str, column: str) -> bool:
        cache = self._col_cache.setdefault(table, {})
        if column not in cache:
            cache[column] = bool(column_exists(self.ds, table, column))
        return cache[column]

    def _insert_row(self, table: str, row: Dict[str, Any]) -> int:
        keys = [key for key in row if self._has_col(table, key)]
        if not keys:
            return 0
        cursor = self.ds.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        return as_int(getattr(cursor, 'lastrowid', 0))

    def _update_row(self, table: str, row_id: Any, values: Dict[str, Any]) -> None:
        updates = {k: v for k, v in (values or {}).items()
                   if self._has_col(table, k)}
        if not updates:
            return
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (table, ', '.join('%s = ?' % key for key in updates)),
            list(updates.values()) + [row_id])

    def _order(self, sales_order_id: Any) -> Dict[str, Any]:
        found = rows(self.ds, 'SELECT * FROM sales_orders WHERE id = ?',
                     [as_int(sales_order_id)])
        if not found:
            raise OmniError('SALES_ORDER_NOT_FOUND', '销售订单不存在',
                            {'sales_order_id': sales_order_id}, http_status=404)
        return found[0]

    def _ext(self, sales_order_id: Any) -> Optional[Dict[str, Any]]:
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

    def _adapter(self, shop: Optional[Dict[str, Any]]):
        if not shop:
            return None
        try:
            return get_adapter(shop.get('channel_code'))
        except Exception:  # noqa: BLE001
            return None

    def _caps(self, adapter) -> Dict[str, Any]:
        caps = dict(DEFAULT_CAPABILITIES)
        if adapter is not None:
            try:
                caps.update(adapter.capabilities() or {})
            except Exception:  # noqa: BLE001
                pass
        return caps

    def _hold(self, object_type: str, record_id: int,
              key: str) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'holds', 'rule_key'):
            return None
        sql = ('SELECT * FROM holds WHERE object_type = ? AND record_id = ? '
               'AND rule_key = ?')
        if table_has_column(self.ds, 'holds', 'status'):
            sql += " AND status = 'active'"
        if table_has_column(self.ds, 'holds', 'released_at'):
            sql += ' AND released_at IS NULL'
        found = rows(self.ds, sql + ' ORDER BY id DESC LIMIT 1',
                     [object_type, as_int(record_id), str(key)])
        return found[0] if found else None

    def _create_hold(self, object_type: str, record_id: int, key: str,
                     payload: Dict[str, Any], actor: Any, moment: str) -> int:
        row = {
            'object_type': object_type,
            'record_id': as_int(record_id),
            'rule_key': str(key),
            'qty': 1,
            'reason': dumps_json(payload or {}),
            'status': 'active',
            'applied_at': moment,
            'applied_by': str(actor or 'system:ecommerce'),
            'created_at': moment,
            'created_by': str(actor or 'system:ecommerce'),
            'tenant_id': 1,
        }
        return self._insert_row('holds', row)

    def _update_hold_payload(self, hold_id: int, payload: Dict[str, Any]) -> None:
        if not hold_id:
            return
        self._update_row('holds', hold_id, {'reason': dumps_json(payload or {})})

    @staticmethod
    def _mask_changes(changes: Dict[str, Any]) -> Dict[str, Any]:
        """审计不落地址明文（PII），仅记录脱敏值。"""
        masked: Dict[str, Any] = {}
        for key, value in (changes or {}).items():
            if key == 'to_address_text' and value:
                text = str(value)
                masked[key] = (text[:2] + '***') if len(text) > 2 else '***'
            else:
                masked[key] = value
        return masked

    def _task(self, code: str, title: str, kind: str,
              inputs: Dict[str, Any], moment: str,
              priority: str = 'P1') -> str:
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
            'priority': priority, 'executor_type': 'human',
            'task_kind': kind, 'inputs': dumps_json(inputs or {}),
            'created_at': moment, 'created_by': 'system:omni',
        }
        self._insert_row('tasks', row)
        return code

    def _close_task(self, code: str, moment: str) -> None:
        if not table_has_column(self.ds, 'tasks', 'code') or not code:
            return
        found = rows(self.ds, 'SELECT * FROM tasks WHERE code = ?', [code])
        if not found:
            return
        self._update_row('tasks', found[0].get('id'), {
            'status': 'done',
            'updated_at': moment,
        })

    # ------------------------------------------------------------------ 取消
    def _cancel_feedback(self, order: Dict[str, Any], reason_code: str,
                         reason: Optional[str], actor: Any,
                         moment: str) -> Dict[str, Any]:
        sid = as_int(order.get('id'))
        ext = self._ext(sid)
        if not ext:
            return {'synced': True, 'status': 'self', 'external_ref': None}
        shop = self._shop(ext.get('shop_id'))
        if not shop:
            task_id = self._task(
                'order_cancel_feedback_failed:%s' % sid,
                '订单取消回传失败（店铺缺失）：%s' % sid,
                'channel_order_exception',
                {'sales_order_id': sid, 'shop_id': ext.get('shop_id')},
                moment)
            return {'synced': False, 'status': 'failed', 'task_id': task_id,
                    'error': 'CHANNEL_SHOP_NOT_FOUND', 'retryable': True}
        adapter = self._adapter(shop)
        caps = self._caps(adapter)
        if adapter is None or not caps.get('cancel_feedback'):
            task_id = self._task(
                'order_cancel_feedback_unsupported:%s' % sid,
                '平台不支持取消回传：%s' % sid,
                'channel_order_exception',
                {'sales_order_id': sid, 'shop_id': shop.get('id'),
                 'channel_code': shop.get('channel_code')},
                moment)
            return {'synced': False, 'status': 'unsupported',
                    'task_id': task_id}
        payload = {
            'external_order_no': ext.get('external_order_no'),
            'sales_order_id': sid,
            'reason_code': reason_code,
            'reason': reason or '',
        }
        try:
            result = adapter.notify_order_cancel(dict(shop), payload) or {}
        except Exception as exc:  # noqa: BLE001
            result = {'accepted': False,
                      'error_code': getattr(exc, 'code', 'ADAPTER_ERROR'),
                      'error_message': str(exc)}
        if result.get('accepted'):
            self._close_task('order_cancel_feedback_failed:%s' % sid, moment)
            self._close_task('order_cancel_feedback_unsupported:%s' % sid,
                             moment)
            return {'synced': True, 'status': 'synced',
                    'external_ref': result.get('external_ref')}
        error = result.get('error_code') or 'CANCEL_FEEDBACK_FAILED'
        task_id = self._task(
            'order_cancel_feedback_failed:%s' % sid,
            '订单取消回传失败：%s' % sid,
            'channel_order_exception',
            {'sales_order_id': sid, 'shop_id': shop.get('id'),
             'external_order_no': ext.get('external_order_no'),
             'error': error, 'error_message': result.get('error_message'),
             'reason_code': reason_code},
            moment)
        return {'synced': False, 'status': 'failed', 'task_id': task_id,
                'error': error, 'retryable': True}

    def cancel_order(self, sales_order_id: Any,
                     reason_code: str = 'PLATFORM_CANCEL',
                     reason: Optional[str] = None,
                     source: str = 'platform',
                     notify_platform: bool = True,
                     actor: Any = None, moment: Optional[str] = None
                     ) -> Dict[str, Any]:
        moment = str(moment or now())
        sid = as_int(sales_order_id)
        order = self._order(sid)
        key = 'cancel:%s' % sid
        existing = self._hold(CANCEL_OBJECT, sid, key)
        if existing:
            payload = loads_json(existing.get('reason'), {}) or {}
            feedback = payload.get('feedback')
            if notify_platform and not payload.get('feedback_synced'):
                feedback = self._cancel_feedback(
                    order, str(payload.get('reason_code') or reason_code),
                    payload.get('reason') if payload.get('reason') is not None
                    else reason, actor, moment)
                payload['feedback'] = feedback
                payload['feedback_synced'] = bool(feedback.get('synced'))
                self._update_hold_payload(as_int(existing.get('id')), payload)
            return {
                'sales_order_id': sid, 'cancelled': True, 'idempotent': True,
                'order_status': 'cancelled',
                'reason_code': str(payload.get('reason_code') or reason_code),
                'released_reservation_ids':
                    payload.get('released_reservation_ids') or [],
                'released_hold_ids': payload.get('released_hold_ids') or [],
                'feedback': feedback or {'synced': False, 'status': 'skipped'},
            }

        omni_result = self.omni.cancel_order(
            sid, reason_code=reason_code, reason=reason,
            source=source, actor=actor, moment=moment,
            refund_port=self.refund_port)
        previous_status = omni_result.get('previous_status')
        idempotent = bool(omni_result.get('idempotent'))
        released_reservation_ids: List[int] = (
            omni_result.get('released_reservation_ids') or [])
        released_hold_ids: List[int] = (
            omni_result.get('released_hold_ids') or [])

        feedback: Dict[str, Any] = {'synced': False, 'status': 'skipped'}
        if notify_platform:
            feedback = self._cancel_feedback(order, reason_code, reason,
                                             actor, moment)
        result = {
            'sales_order_id': sid, 'cancelled': True, 'idempotent': idempotent,
            'order_status': 'cancelled', 'reason_code': reason_code,
            'released_reservation_ids': released_reservation_ids,
            'released_hold_ids': released_hold_ids,
            'feedback': feedback,
            'order_amount': omni_result.get('order_amount'),
            'cancel_fee': omni_result.get('cancel_fee'),
            'refundable': omni_result.get('refundable'),
            'rule_refs': omni_result.get('rule_refs') or [],
            'cancel_refund': omni_result.get('cancel_refund'),
        }
        payload = dict(result)
        payload.pop('idempotent', None)
        payload['source'] = source
        payload['reason'] = reason
        payload['cancelled_at'] = moment
        payload['feedback_synced'] = bool(feedback.get('synced'))
        payload['change_request_id'] = omni_result.get('change_request_id')
        self._create_hold(CANCEL_OBJECT, sid, key, payload, actor, moment)
        write_audit(
            self.ds, 'sales_order', sid, 'channel_order_cancel',
            old={'status': previous_status},
            new={'status': 'cancelled', 'reason_code': reason_code},
            actor=actor,
            extra={'released_reservation_ids': released_reservation_ids,
                   'released_hold_ids': released_hold_ids,
                   'feedback': feedback, 'source': source})
        return result

    # ------------------------------------------------------------------ 改址
    def _latest_delivery(self, sales_order_id: int) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'deliveries', 'order_id'):
            return None
        found = rows(
            self.ds,
            'SELECT * FROM deliveries WHERE order_id = ? '
            'ORDER BY id DESC LIMIT 1',
            [sales_order_id])
        return found[0] if found else None

    def _delivery(self, sales_order_id: int,
                  delivery_id: Any) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'deliveries', 'order_id'):
            raise OmniError('DELIVERY_NOT_FOUND', '交付单表不存在',
                            http_status=404)
        found = rows(
            self.ds, 'SELECT * FROM deliveries WHERE id = ? AND order_id = ?',
            [as_int(delivery_id), sales_order_id])
        if not found:
            raise OmniError(
                'DELIVERY_NOT_FOUND', '交付单不存在或不属于该订单',
                {'delivery_id': delivery_id,
                 'sales_order_id': sales_order_id}, http_status=404)
        return found[0]

    def request_address_change(self, sales_order_id: Any,
                               changes: Optional[Dict[str, Any]] = None,
                               delivery_id: Any = None,
                               reason_code: str = 'reroute',
                               external_ref_no: Optional[str] = None,
                               external_status: Optional[str] = None,
                               fee_amount: Any = None,
                               currency: Optional[str] = None,
                               actor: Any = None,
                               moment: Optional[str] = None) -> Dict[str, Any]:
        moment = str(moment or now())
        sid = as_int(sales_order_id)
        self._order(sid)
        changes = dict(changes or {})
        if delivery_id is None:
            delivery = self._latest_delivery(sid)
            if not delivery:
                raise OmniError('DELIVERY_NOT_FOUND', '订单尚无交付单',
                                {'sales_order_id': sid}, http_status=404)
            delivery_id = delivery.get('id')
        else:
            self._delivery(sid, delivery_id)
        delivery_id = as_int(delivery_id)
        reason = str(reason_code or 'reroute')
        key = 'change:%s:%s:%s:%s' % (
            sid, delivery_id, reason, _digest(changes)[:12])
        existing = self._hold(CHANGE_OBJECT, sid, key)
        if existing:
            result = dict(loads_json(existing.get('reason'), {}) or {})
            result['idempotent'] = True
            return result

        result = self.omni.request_address_change(
            sid, changes=changes, delivery_id=delivery_id,
            reason_code=reason, external_ref_no=external_ref_no,
            external_status=external_status, fee_amount=fee_amount,
            currency=currency, actor=actor, moment=moment)
        payload = dict(result)
        payload.pop('idempotent', None)
        self._create_hold(CHANGE_OBJECT, sid, key, payload, actor, moment)
        write_audit(
            self.ds, 'delivery', delivery_id, 'channel_address_change',
            old={'stage': result.get('stage')},
            new={'change_request_id': result.get('change_request_id'),
                 'changes': self._mask_changes(changes),
                 'reason_code': reason},
            actor=actor,
            extra={'sales_order_id': sid, 'stage': result.get('stage')})
        return result

    def record_change_result(self, change_request_id: Any,
                             external_ref_no: Optional[str] = None,
                             external_status: Optional[str] = None,
                             fee_amount: Any = None,
                             currency: Optional[str] = None,
                             actor: Any = None,
                             moment: Optional[str] = None) -> Dict[str, Any]:
        moment = str(moment or now())
        cr_id = as_int(change_request_id)
        result = self.omni.record_change_result(
            cr_id, external_ref_no=external_ref_no,
            external_status=external_status, fee_amount=fee_amount,
            currency=currency, actor=actor, moment=moment)
        status = result.get('external_status')
        delivery_id = as_int(result.get('delivery_id'))
        order_id = as_int(result.get('sales_order_id'))
        billed = result.get('billed')
        fee = result.get('fee_amount')
        hold = None
        if order_id and table_has_column(self.ds, 'holds', 'rule_key'):
            candidates = rows(
                self.ds,
                "SELECT * FROM holds WHERE object_type = ? AND record_id = ? "
                "AND rule_key LIKE ? ORDER BY id DESC LIMIT 1",
                [CHANGE_OBJECT, order_id,
                 'change:%s:%s:%%' % (order_id, delivery_id)])
            hold = candidates[0] if candidates else None
        if hold:
            payload = loads_json(hold.get('reason'), {}) or {}
            payload.update({
                'external_ref_no': external_ref_no,
                'external_status': status,
                'billed': billed,
                'fee_amount': fee,
            })
            self._update_hold_payload(as_int(hold.get('id')), payload)
        write_audit(
            self.ds, 'delivery', delivery_id, 'channel_change_carrier_result',
            new={'change_request_id': cr_id, 'external_status': status,
                 'external_ref_no': external_ref_no, 'billed': billed},
            actor=actor, extra={'sales_order_id': order_id})
        return {
            'change_request_id': cr_id, 'external_ref_no': external_ref_no,
            'external_status': status, 'billed': billed,
            'fee_amount': fee, 'applied': bool(result.get('applied')),
        }

    # ------------------------------------------------------------------ 缺货/无法履约
    def _promise_service(self):
        if self.promise is None:
            from meta.services.omni_promise_service import OmniPromiseService
            self.promise = OmniPromiseService(self.ds)
        return self.promise

    def _fulfillment_line(self, sales_order_id: int,
                          fulfillment_line_id: Any) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'fulfillment_order_lines', 'id'):
            return None
        found = rows(
            self.ds,
            'SELECT l.* FROM fulfillment_order_lines l '
            'JOIN fulfillment_orders o ON o.id = l.fulfillment_order_id '
            'WHERE l.id = ? AND o.order_id = ?',
            [as_int(fulfillment_line_id), sales_order_id])
        return found[0] if found else None

    def _first_open_line(self, sales_order_id: int) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'fulfillment_order_lines', 'id'):
            return None
        found = rows(
            self.ds,
            "SELECT l.* FROM fulfillment_order_lines l "
            "JOIN fulfillment_orders o ON o.id = l.fulfillment_order_id "
            "WHERE o.order_id = ? AND l.status NOT IN "
            "('shipped', 'fulfilled', 'cancelled', 'closed') "
            "ORDER BY l.id LIMIT 1",
            [sales_order_id])
        return found[0] if found else None

    def handle_shortage(self, sales_order_id: Any,
                        fulfillment_line_id: Any = None,
                        short_qty: Any = None,
                        reason: str = 'out_of_stock',
                        evidence: Optional[Dict[str, Any]] = None,
                        strategy: Optional[str] = None,
                        substitute_item_id: Optional[int] = None,
                        consent: Optional[bool] = None,
                        approved: Optional[bool] = None,
                        actor: Any = None,
                        moment: Optional[str] = None) -> Dict[str, Any]:
        moment = str(moment or now())
        sid = as_int(sales_order_id)
        order = self._order(sid)
        line = None
        if fulfillment_line_id:
            line = self._fulfillment_line(sid, fulfillment_line_id)
            if not line:
                raise OmniError(
                    'FULFILLMENT_LINE_NOT_FOUND',
                    '履约行不存在或不属于该订单',
                    {'fulfillment_line_id': fulfillment_line_id,
                     'sales_order_id': sid}, http_status=404)
        else:
            line = self._first_open_line(sid)
            if not line:
                task_id = self._task(
                    'order_shortage_manual:%s' % sid,
                    '订单缺货/无法履约需人工处理：%s' % sid,
                    'channel_order_exception',
                    {'sales_order_id': sid, 'reason': reason}, moment)
                return {'sales_order_id': sid, 'handled': False,
                        'status': 'manual', 'action': 'manual',
                        'task_id': task_id, 'idempotent': False}
        line_id = as_int(line.get('id'))
        key = 'shortage:%s:%s' % (sid, line_id)
        existing = self._hold(SHORTAGE_OBJECT, sid, key)
        if existing:
            result = dict(loads_json(existing.get('reason'), {}) or {})
            result['sales_order_id'] = sid
            result['idempotent'] = True
            return result
        qty = as_float(short_qty) if short_qty not in (None, '') else (
            as_float(line.get('qty_requested')) -
            as_float(line.get('qty_fulfilled')) -
            as_float(line.get('qty_cancelled')))
        if qty <= 0:
            raise OmniError(
                'SHORT_PICK_QTY_INVALID', '缺货数量必须大于 0',
                {'fulfillment_line_id': line_id, 'short_qty': qty},
                http_status=400)
        ext = self._ext(sid)
        context = {'channel': order.get('channel') or 'ecommerce',
                   'shop_id': ext.get('shop_id') if ext else None}
        result = self._promise_service().report_short_pick(
            line_id, qty, reason=reason, evidence=evidence, actor=actor,
            moment=moment, strategy=strategy,
            substitute_item_id=substitute_item_id, consent=consent,
            approved=approved, order=context)
        detail = result.get('result') or {}
        payload = {
            'sales_order_id': sid, 'fulfillment_line_id': line_id,
            'short_qty': qty, 'reason': reason,
            'action': result.get('action'),
            'refund_request': detail.get('refund_request'),
            'result': detail,
        }
        self._create_hold(SHORTAGE_OBJECT, sid, key, payload, actor, moment)
        write_audit(
            self.ds, 'sales_order', sid, 'channel_order_shortage',
            new={'fulfillment_line_id': line_id, 'short_qty': qty,
                 'action': payload.get('action'), 'reason': reason},
            actor=actor, extra={'refund_request': payload.get('refund_request')})
        out = dict(payload)
        out['handled'] = True
        out['idempotent'] = False
        out['status'] = 'handled'
        return out
