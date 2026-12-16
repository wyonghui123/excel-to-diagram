# -*- coding: utf-8 -*-
"""B2C P1-T5 取消 / 改址 / 缺货协同。

职责:
  - 平台取消/买家取消: 释放预占（ATP 预留 -> cancelled）+ 释放挂起 + 状态机取消
    + 平台取消回传；幂等键 `order_cancel / cancel:{sales_order_id}`，失败落 task 可重试；
  - 平台改址: 复用 `DeliveryChangeService` 三阶段门禁（A 直接改 / B 作废面单重建 /
    C 仅 intercept·reroute 且校验承运商能力），落 `change_requests` + `change_request_lines`；
  - 缺货/无法履约: 复用 `OmniPromiseService.report_short_pick` 的规则动作（改派/补发/
    取消退款）与退款请求；幂等键 `order_shortage / shortage:{sid}:{line_id}`。
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from meta.core.state_action import apply_state
from meta.services.channel_adapter_registry import (
    DEFAULT_CAPABILITIES, get_adapter,
)
from meta.services.channel_common import (
    OmniError, as_float, as_int, dumps_json, loads_json, now, rows,
    table_has_column, transaction_scope, write_audit,
)
from meta.services.channel_rule_service import ChannelRuleService
from meta.services.delivery_change_service import (
    ADDRESS_FIELDS, CARRIER_CAPABILITY_TABLE, CRL_TABLE, CR_TABLE,
    DELIVERY_LINE_TABLE, DELIVERY_TABLE, HU_TABLE, DeliveryChangeError,
    DeliveryChangeService,
)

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
    def __init__(self, data_source, rule_service: Optional[ChannelRuleService] = None,
                 delivery_change_service: Optional[DeliveryChangeService] = None,
                 promise_service: Any = None):
        self.ds = data_source
        _register_tables()
        self.rule = rule_service or ChannelRuleService(data_source)
        self.delivery_change = delivery_change_service or DeliveryChangeService(data_source)
        self.promise = promise_service

    # ------------------------------------------------------------------ helpers
    def _cols(self, table: str) -> set:
        try:
            return {
                (item.get('name') if isinstance(item, dict) else item[1])
                for item in self.ds.query('PRAGMA table_info("%s")' % table)}
        except Exception:  # noqa: BLE001
            return set()

    def _insert_row(self, table: str, row: Dict[str, Any]) -> int:
        cols = self._cols(table)
        keys = [key for key in row if key in cols]
        if not keys:
            return 0
        cursor = self.ds.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        return as_int(getattr(cursor, 'lastrowid', 0))

    def _update_row(self, table: str, row_id: Any, values: Dict[str, Any]) -> None:
        cols = self._cols(table)
        updates = {k: v for k, v in (values or {}).items() if k in cols}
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

        previous_status = str(order.get('status') or '')
        idempotent = False
        released_reservation_ids: List[int] = []
        hold_result: Dict[str, Any] = {'released': 0, 'hold_ids': []}
        with transaction_scope(self.ds):
            released_reservation_ids = self.rule.release_order_locks(
                sid, reason='cancelled:%s' % reason_code)
            hold_result = self.rule.release_hold(sid, actor=actor, moment=moment)
            if previous_status != 'cancelled':
                apply_state(
                    self.ds, 'sales_order', 'sales_orders', 'cancel', sid,
                    extra_fields={'updated_at': moment},
                    audit=True, record=order)
            else:
                idempotent = True

        feedback: Dict[str, Any] = {'synced': False, 'status': 'skipped'}
        if notify_platform:
            feedback = self._cancel_feedback(order, reason_code, reason,
                                             actor, moment)
        result = {
            'sales_order_id': sid, 'cancelled': True, 'idempotent': idempotent,
            'order_status': 'cancelled', 'reason_code': reason_code,
            'released_reservation_ids': released_reservation_ids,
            'released_hold_ids': hold_result.get('hold_ids') or [],
            'feedback': feedback,
        }
        payload = dict(result)
        payload.pop('idempotent', None)
        payload['source'] = source
        payload['reason'] = reason
        payload['cancelled_at'] = moment
        payload['feedback_synced'] = bool(feedback.get('synced'))
        self._create_hold(CANCEL_OBJECT, sid, key, payload, actor, moment)
        write_audit(
            self.ds, 'sales_order', sid, 'channel_order_cancel',
            old={'status': previous_status},
            new={'status': 'cancelled', 'reason_code': reason_code},
            actor=actor,
            extra={'released_reservation_ids': released_reservation_ids,
                   'released_hold_ids': hold_result.get('hold_ids') or [],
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

    def _insert_change_request(self, delivery: Dict[str, Any], reason: str,
                               changes: Dict[str, Any], stage: str,
                               actor: Any, moment: str) -> int:
        summary_fields = ', '.join(sorted(changes)) if changes else 'carrier_reroute'
        row = {
            'target_object_type': 'delivery',
            'target_object_id': str(delivery.get('id')),
            'target_revision_no': delivery.get('revision_no'),
            'status': 'submitted',
            'reason_code': reason,
            'summary': '%s[%s]: %s' % (reason, stage, summary_fields),
            'submitted_by': str(actor or 'system:ecommerce'),
            'submitted_at': moment,
            'created_by': str(actor or 'system:ecommerce'),
            'updated_by': str(actor or 'system:ecommerce'),
            'created_at': moment, 'updated_at': moment,
            'tenant_id': 1,
        }
        cr_id = self._insert_row(CR_TABLE, row)
        if stage != 'intercept_only':
            for field_name in sorted(changes):
                self._insert_row(CRL_TABLE, {
                    'change_request_id': cr_id,
                    'line_key': None,
                    'field_name': field_name,
                    'old_value': (str(delivery.get(field_name))
                                  if delivery.get(field_name) is not None
                                  else None),
                    'new_value': str(changes.get(field_name)),
                    'created_at': moment,
                })
        return cr_id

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
        invalid_fields = sorted(
            key for key in changes if key not in ADDRESS_FIELDS)
        if invalid_fields:
            raise OmniError(
                'INVALID_CHANGE_FIELD',
                '不支持的改址字段: %s' % ', '.join(invalid_fields),
                {'allowed': sorted(ADDRESS_FIELDS)}, http_status=400)
        if delivery_id is None:
            delivery = self._latest_delivery(sid)
            if not delivery:
                raise OmniError('DELIVERY_NOT_FOUND', '订单尚无交付单',
                                {'sales_order_id': sid}, http_status=404)
            delivery_id = delivery.get('id')
        else:
            delivery = self._delivery(sid, delivery_id)
        delivery_id = as_int(delivery_id)
        reason = str(reason_code or 'reroute')
        key = 'change:%s:%s:%s:%s' % (
            sid, delivery_id, reason, _digest(changes)[:12])
        existing = self._hold(CHANGE_OBJECT, sid, key)
        if existing:
            result = dict(loads_json(existing.get('reason'), {}) or {})
            result['idempotent'] = True
            return result

        try:
            stage_info = self.delivery_change.classify_stage(delivery_id)
            stage = stage_info.get('stage')
            validation = self.delivery_change.validate_request(
                delivery_id, reason, changed_fields=sorted(changes.keys()))
        except DeliveryChangeError as exc:
            raise OmniError(
                getattr(exc, 'code', 'DELIVERY_CHANGE_INVALID'), str(exc),
                {'stage': getattr(exc, 'stage', ''),
                 'field_name': getattr(exc, 'field_name', '')},
                http_status=400) from exc

        pending = rows(
            self.ds,
            "SELECT id FROM change_requests WHERE target_object_type = "
            "'delivery' AND target_object_id = ? AND status IN "
            "('submitted', 'approved') LIMIT 1",
            [str(delivery_id)])
        if pending:
            raise OmniError(
                'TARGET_HAS_PENDING_REQUEST',
                '目标单据已有在途变更申请 #%s' % pending[0].get('id'),
                {'change_request_id': pending[0].get('id')}, http_status=409)

        cr_id = self._insert_change_request(
            delivery, reason, changes, stage, actor, moment)
        result: Dict[str, Any] = {
            'sales_order_id': sid, 'delivery_id': delivery_id,
            'change_request_id': cr_id, 'stage': stage, 'reason_code': reason,
            'carrier_capability': validation.get('carrier_capability'),
            'applied_fields': sorted(changes), 'idempotent': False,
        }
        with transaction_scope(self.ds):
            if stage == 'editable':
                self._apply_delivery_fields(delivery_id, changes, moment)
                self._update_row(CR_TABLE, cr_id, {
                    'status': 'applied', 'applied_at': moment,
                    'applied_by': str(actor or 'system:ecommerce'),
                    'updated_at': moment})
                result.update({
                    'applied': True, 'rebuild_required': False,
                    'voided_hu_ids': [], 'old_tracking_nos': [],
                })
            elif stage == 'void_and_rebuild':
                voided = self.delivery_change.void_labels(
                    delivery_id, change_request_id=cr_id, reason_code=reason)
                self._apply_delivery_fields(delivery_id, changes, moment)
                self._update_row(CR_TABLE, cr_id, {
                    'status': 'applied', 'applied_at': moment,
                    'applied_by': str(actor or 'system:ecommerce'),
                    'updated_at': moment})
                result.update({
                    'applied': True,
                    'rebuild_required': bool(voided.get('rebuild_required')),
                    'voided_hu_ids': voided.get('voided_hu_ids') or [],
                    'old_tracking_nos': voided.get('old_tracking_nos') or [],
                })
                if result['rebuild_required']:
                    task_id = self._task(
                        'waybill_rebuild_required:%s:%s' % (sid, cr_id),
                        '改址后需重建面单：%s/%s' % (sid, delivery_id),
                        'channel_waybill_manual',
                        {'sales_order_id': sid, 'delivery_id': delivery_id,
                         'change_request_id': cr_id,
                         'old_tracking_nos': result['old_tracking_nos']},
                        moment)
                    result['task_id'] = task_id
            else:  # intercept_only
                status = str(external_status or 'requested')
                carrier = self.delivery_change.record_carrier_result(
                    cr_id, external_ref_no=external_ref_no,
                    external_status=status, fee_amount=fee_amount,
                    currency=currency)
                result.update({
                    'applied': False, 'rebuild_required': False,
                    'external_ref_no': external_ref_no,
                    'external_status': status,
                    'billed': carrier.get('billed'),
                    'fee_amount': carrier.get('fee_amount'),
                })
                if status in CARRIER_FAILED_STATUSES:
                    result['task_id'] = self._task(
                        'order_change_carrier_failed:%s:%s' % (sid, cr_id),
                        '改址拦截失败：%s/%s' % (sid, cr_id),
                        'channel_order_exception',
                        {'sales_order_id': sid, 'delivery_id': delivery_id,
                         'change_request_id': cr_id, 'external_status': status,
                         'external_ref_no': external_ref_no},
                        moment)
        payload = dict(result)
        payload.pop('idempotent', None)
        self._create_hold(CHANGE_OBJECT, sid, key, payload, actor, moment)
        write_audit(
            self.ds, 'delivery', delivery_id, 'channel_address_change',
            old={'stage': stage},
            new={'change_request_id': cr_id,
                 'changes': self._mask_changes(changes),
                 'reason_code': reason},
            actor=actor,
            extra={'sales_order_id': sid, 'stage': stage})
        return result

    def _apply_delivery_fields(self, delivery_id: int,
                               changes: Dict[str, Any], moment: str) -> None:
        updates = dict(changes)
        cols = self._cols(DELIVERY_TABLE)
        if 'updated_at' in cols:
            updates['updated_at'] = moment
        if 'revision_no' in cols:
            header = rows(self.ds,
                          'SELECT revision_no FROM deliveries WHERE id = ?',
                          [delivery_id])
            current = as_int(header[0].get('revision_no')) if header else 0
            updates['revision_no'] = current + 1
        self._update_row(DELIVERY_TABLE, delivery_id, updates)

    def record_change_result(self, change_request_id: Any,
                             external_ref_no: Optional[str] = None,
                             external_status: Optional[str] = None,
                             fee_amount: Any = None,
                             currency: Optional[str] = None,
                             actor: Any = None,
                             moment: Optional[str] = None) -> Dict[str, Any]:
        moment = str(moment or now())
        cr_id = as_int(change_request_id)
        found = rows(self.ds, 'SELECT * FROM %s WHERE id = ?' % CR_TABLE,
                     [cr_id])
        if not found:
            raise OmniError('CHANGE_REQUEST_NOT_FOUND', '变更申请不存在',
                            {'change_request_id': change_request_id},
                            http_status=404)
        cr = found[0]
        carrier = self.delivery_change.record_carrier_result(
            cr_id, external_ref_no=external_ref_no,
            external_status=external_status, fee_amount=fee_amount,
            currency=currency)
        status = str(external_status or cr.get('external_status') or '')
        delivery_id = as_int(cr.get('target_object_id'))
        delivery = rows(self.ds, 'SELECT * FROM deliveries WHERE id = ?',
                        [delivery_id])
        order_id = as_int(delivery[0].get('order_id')) if delivery else 0
        task_code = 'order_change_carrier_failed:%s:%s' % (order_id, cr_id)
        applied = False
        if status in CARRIER_FAILED_STATUSES:
            task_id = self._task(
                task_code, '改址拦截失败：%s/%s' % (order_id, cr_id),
                'channel_order_exception',
                {'sales_order_id': order_id, 'delivery_id': delivery_id,
                 'change_request_id': cr_id, 'external_status': status,
                 'external_ref_no': external_ref_no},
                moment)
        elif status in CARRIER_SUCCESS_STATUSES:
            self._close_task(task_code, moment)
            self._update_row(CR_TABLE, cr_id, {
                'status': 'applied', 'applied_at': moment,
                'applied_by': str(actor or 'system:ecommerce'),
                'updated_at': moment})
            applied = True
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
                'billed': carrier.get('billed'),
                'fee_amount': carrier.get('fee_amount'),
            })
            self._update_hold_payload(as_int(hold.get('id')), payload)
        write_audit(
            self.ds, 'delivery', delivery_id, 'channel_change_carrier_result',
            new={'change_request_id': cr_id, 'external_status': status,
                 'external_ref_no': external_ref_no, 'billed': carrier.get('billed')},
            actor=actor, extra={'sales_order_id': order_id})
        return {
            'change_request_id': cr_id, 'external_ref_no': external_ref_no,
            'external_status': status, 'billed': carrier.get('billed'),
            'fee_amount': carrier.get('fee_amount'), 'applied': applied,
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
