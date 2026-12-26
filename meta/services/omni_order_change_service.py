# -*- coding: utf-8 -*-
"""OMS 域统一订单变更协同（取消 / 改址 / 拦截）。

职责（全渠道 spec §1.7.5 G-GEN-5 / B2C spec C1-T4）:
  - 平台取消/买家取消: 经 change_requests（target=sales_order）闭环，释放预占
    （ATP 预留 -> cancelled）+ 释放挂起 + 状态机取消；
  - 平台改址/拦截: 复用 DeliveryChangeService 三阶段门禁（A 直接改 / B 作废面单重建 /
    C 仅 intercept·reroute 且校验承运商能力），落 change_requests + change_request_lines；
  - 承运商回执: record_change_result 推进 change_requests 至 applied。
渠道模块只保留平台回传 / 幂等 / 事件映射，禁止直接取消订单或释放预占。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.repository_support import column_exists
from meta.core.state_action import apply_state
from meta.core.alert_type_profile import ALERT_TYPE_CODES
from meta.services import alert_event_service
from meta.services.delivery_change_service import (
    ADDRESS_FIELDS, CARRIER_CAPABILITY_TABLE, CRL_TABLE, CR_TABLE,
    DELIVERY_LINE_TABLE, DELIVERY_TABLE, HU_TABLE, DeliveryChangeError,
    DeliveryChangeService,
)
from meta.services.omni_common import (
    OmniError, as_float, as_int, dumps_json, now, table_has_column,
    transaction_scope, write_audit,
)
from meta.services.omni_order_rule_service import OmniOrderRuleService

CARRIER_SUCCESS_STATUSES = ('completed', 'succeeded', 'success')
CARRIER_FAILED_STATUSES = ('rejected', 'failed', 'expired', 'cancelled')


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


class OmniOrderChangeService:
    def __init__(self, data_source,
                 rule_service: Optional[OmniOrderRuleService] = None,
                 delivery_change_service: Optional[DeliveryChangeService] = None,
                 refund_port: Any = None):
        self.ds = data_source
        self._col_cache: Dict[str, Dict[str, bool]] = {}
        _register_tables()
        self.rule = rule_service or OmniOrderRuleService(data_source)
        self.delivery_change = (
            delivery_change_service or DeliveryChangeService(data_source))
        self.refund_port = refund_port

    # ------------------------------------------------------------------ helpers
    def _has_col(self, table: str, column: str) -> bool:
        cache = self._col_cache.setdefault(table, {})
        if column not in cache:
            cache[column] = bool(column_exists(self.ds, table, column))
        return cache[column]

    def _filter_cols(self, table: str,
                     row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        return {key: value for key, value in (row or {}).items()
                if self._has_col(table, key)}

    def _insert_row(self, table: str, row: Dict[str, Any]) -> int:
        data = self._filter_cols(table, row)
        if not data:
            return 0
        return as_int(self.ds.insert(table, data))

    def _update_row(self, table: str, row_id: Any,
                    values: Dict[str, Any]) -> None:
        if not row_id:
            return
        data = self._filter_cols(table, values)
        if not data:
            return
        self.ds.update(table, row_id, data)

    def _order(self, sales_order_id: Any) -> Dict[str, Any]:
        found = self.ds.find_by_id('sales_orders', as_int(sales_order_id))
        if not found:
            raise OmniError('SALES_ORDER_NOT_FOUND', '销售订单不存在',
                            {'sales_order_id': sales_order_id},
                            http_status=404)
        return found

    def _latest_delivery(self, sales_order_id: int,
                         ) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'deliveries', 'order_id'):
            return None
        found = self.ds.find(
            DELIVERY_TABLE, {'order_id': sales_order_id},
            order_by='id DESC', limit=1) or []
        return found[0] if found else None

    def _delivery(self, sales_order_id: int,
                  delivery_id: Any) -> Dict[str, Any]:
        if not table_has_column(self.ds, 'deliveries', 'order_id'):
            raise OmniError('DELIVERY_NOT_FOUND', '交付单表不存在',
                            http_status=404)
        found = self.ds.find_by_id(DELIVERY_TABLE, as_int(delivery_id))
        if not found or as_int(found.get('order_id')) != sales_order_id:
            raise OmniError(
                'DELIVERY_NOT_FOUND', '交付单不存在或不属于该订单',
                {'delivery_id': delivery_id,
                 'sales_order_id': sales_order_id}, http_status=404)
        return found

    def _task(self, code: str, title: str, kind: str,
              inputs: Dict[str, Any], moment: str,
              priority: str = 'P1') -> str:
        if kind in ALERT_TYPE_CODES:
            result = alert_event_service.report(
                self.ds, alert_type=kind, alert_key=code, title=title[:200],
                summary=title, payload=inputs or {},
                source='omni_order_change')
            return str(result.get('alert_key') or code)
        if not table_has_column(self.ds, 'tasks', 'id'):
            return ''
        if table_has_column(self.ds, 'tasks', 'code'):
            existing = self.ds.find('tasks', {'code': code}, limit=1) or []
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
        if not code:
            return
        alert_event_service.report(
            self.ds, alert_type='channel_order_exception', alert_key=code,
            summary='承运商处理成功，关闭告警', event_action='resolve')

    def _insert_change_request(self, delivery: Dict[str, Any], reason: str,
                               changes: Dict[str, Any], stage: str,
                               actor: Any, moment: str) -> int:
        actor_name = str(actor or 'system:ecommerce')
        summary_fields = (', '.join(sorted(changes)) if changes
                          else 'carrier_reroute')
        row = {
            'target_object_type': 'delivery',
            'target_object_id': str(delivery.get('id')),
            'target_revision_no': delivery.get('revision_no'),
            'status': 'submitted',
            'reason_code': reason,
            'summary': '%s[%s]: %s' % (reason, stage, summary_fields),
            'submitted_by': actor_name,
            'submitted_at': moment,
            'created_by': actor_name,
            'updated_by': actor_name,
            'created_at': moment, 'updated_at': moment,
            'tenant_id': 1,
        }
        cr_id = self._insert_row(CR_TABLE, row)
        if cr_id and stage != 'intercept_only':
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

    # ------------------------------------------------------------------ 取消
    def _cancel_request(self, sales_order_id: int) -> Optional[Dict[str, Any]]:
        try:
            found = self.ds.find(
                CR_TABLE,
                {'target_object_type': 'sales_order',
                 'target_object_id': str(sales_order_id)},
                order_by='id DESC') or []
        except Exception:  # noqa: BLE001 - 旧库无变更申请表时按无记录处理
            return None
        for item in found:
            if str(item.get('status') or '') in ('submitted', 'applied'):
                return item
        return None

    def _insert_order_cancel_request(self, sales_order_id: int,
                                     reason_code: str, reason: Optional[str],
                                     source: str, previous_status: str,
                                     actor: Any, moment: str) -> int:
        actor_name = str(actor or 'system:ecommerce')
        code = str(reason_code or 'PLATFORM_CANCEL')
        cr_id = self._insert_row(CR_TABLE, {
            'target_object_type': 'sales_order',
            'target_object_id': str(sales_order_id),
            'target_revision_no': None,
            'status': 'submitted',
            'reason_code': code,
            'summary': 'cancel[%s]: %s' % (source, reason or code),
            'submitted_by': actor_name,
            'submitted_at': moment,
            'created_by': actor_name,
            'updated_by': actor_name,
            'created_at': moment, 'updated_at': moment,
            'tenant_id': 1,
        })
        if cr_id:
            self._insert_row(CRL_TABLE, {
                'change_request_id': cr_id,
                'line_key': None,
                'field_name': 'status',
                'old_value': previous_status or None,
                'new_value': 'cancelled',
                'created_at': moment,
            })
        return cr_id

    def _cancel_policy(self, sid: int, order: Dict[str, Any],
                       reason_code: str, moment: str) -> Dict[str, Any]:
        """未发货取消规则判定 + 预估退款（规则 > 参数 > 0）。"""
        from meta.services.omni_after_sale_service import OmniAfterSaleService
        channel = order.get('channel')
        shop_id = None
        if table_has_column(self.ds, 'channel_order_exts', 'sales_order_id'):
            ext = self.ds.find('channel_order_exts',
                               {'sales_order_id': sid}, limit=1) or []
            if ext:
                shop_id = as_int(ext[0].get('shop_id')) or None
        return OmniAfterSaleService(self.ds).estimate_cancel_refund(
            order_id=sid, channel=channel, shop_id=shop_id, at=moment,
            payload={'sales_order_id': sid, 'reason_code': reason_code})

    def _auto_cancel_refund(self, sid: int, policy: Dict[str, Any],
                            reason_code: str, moment: str,
                            actor_name: str, refund_port: Any = None
                            ) -> Dict[str, Any]:
        """取消后自动退款（未发货 + 可退金额 > 0 + 退款端口可用）。"""
        amount = as_float(policy.get('refundable'), 0.0)
        base: Dict[str, Any] = {
            'amount': amount,
            'cancel_fee': as_float(policy.get('cancel_fee'), 0.0),
            'currency': policy.get('currency'),
        }
        if amount <= 0:
            return dict(base, status='skipped', reason='ZERO_REFUNDABLE')
        port = refund_port if refund_port is not None else self.refund_port
        if port is None:
            try:
                from meta.services.sales_order_refund_service import (
                    get_refund_port,
                )
                port = get_refund_port()
            except Exception:  # noqa: BLE001 - 未接 L1 时降级
                port = None
        if port is None:
            result = dict(base, status='skipped',
                          reason='REFUND_PORT_UNAVAILABLE')
        else:
            request = {
                'order_id': sid, 'sales_order_id': sid,
                'amount': amount, 'currency': policy.get('currency'),
                'refund_seq': 1, 'reason': reason_code,
                'reason_code': reason_code, 'source': 'order_cancel',
                'idempotency_key': 'cancel:%s' % sid,
                'cancel_fee': as_float(policy.get('cancel_fee'), 0.0),
            }
            try:
                if hasattr(port, 'request_refund'):
                    response = port.request_refund(request)
                elif callable(port):
                    response = port(request)
                else:
                    raise RuntimeError('refund_port 不支持调用')
                ok = not (isinstance(response, dict)
                          and response.get('success') is False)
                result = dict(base, status='requested' if ok else 'failed',
                              ok=ok, response=response, request=request)
            except Exception as exc:  # noqa: BLE001 - 退款失败不阻断取消主流程
                result = dict(base, status='failed', ok=False,
                              error=str(exc)[:200], request=request)
        try:
            write_audit(self.ds, 'sales_order', sid, 'order_cancel_refund',
                        None, result, actor_name)
        except Exception:  # noqa: BLE001 - 审计失败不阻断
            pass
        return result

    def cancel_order(self, sales_order_id: Any,
                     reason_code: str = 'PLATFORM_CANCEL',
                     reason: Optional[str] = None,
                     source: str = 'platform',
                     actor: Any = None, moment: Optional[str] = None,
                     refund_port: Any = None
                     ) -> Dict[str, Any]:
        """取消订单：change_requests 闭环 + 释放预占/挂起 + 状态机取消。"""
        moment = str(moment or now())
        sid = as_int(sales_order_id)
        order = self._order(sid)
        actor_name = str(actor or 'system:ecommerce')
        previous_status = str(order.get('status') or '')
        existing = self._cancel_request(sid)
        if existing:
            return {
                'sales_order_id': sid, 'cancelled': True,
                'idempotent': True, 'order_status': 'cancelled',
                'reason_code': str(existing.get('reason_code') or reason_code),
                'released_reservation_ids': [],
                'released_hold_ids': [],
                'change_request_id': as_int(existing.get('id')),
                'previous_status': previous_status,
            }
        policy = self._cancel_policy(sid, order, reason_code, moment)
        if not policy.get('allowed'):
            raise OmniError(
                policy.get('code') or 'AFTER_SALE_CANCEL_NOT_ALLOWED',
                '未发货取消规则拒绝：%s' % (policy.get('code') or ''),
                {'sales_order_id': sid, 'code': policy.get('code')},
                http_status=409)
        idempotent = previous_status == 'cancelled'
        with transaction_scope(self.ds):
            cr_id = self._insert_order_cancel_request(
                sid, reason_code, reason, source, previous_status,
                actor, moment)
            released_reservation_ids = self.rule.release_order_locks(
                sid, reason='cancelled:%s' % reason_code)
            hold_result = self.rule.release_hold(
                sid, actor=actor, moment=moment)
            if not idempotent:
                apply_state(
                    self.ds, 'sales_order', 'sales_orders', 'cancel', sid,
                    extra_fields={'updated_at': moment},
                    audit=True, record=order)
            if cr_id:
                self._update_row(CR_TABLE, cr_id, {
                    'status': 'applied', 'applied_at': moment,
                    'applied_by': actor_name, 'updated_by': actor_name,
                    'updated_at': moment})
        cancel_refund = None
        if not idempotent:
            cancel_refund = self._auto_cancel_refund(
                sid, policy, reason_code, moment, actor_name, refund_port)
        return {
            'sales_order_id': sid, 'cancelled': True,
            'idempotent': idempotent, 'order_status': 'cancelled',
            'reason_code': reason_code,
            'released_reservation_ids': released_reservation_ids,
            'released_hold_ids': hold_result.get('hold_ids') or [],
            'change_request_id': cr_id,
            'previous_status': previous_status,
            'order_amount': policy.get('order_amount'),
            'cancel_fee': policy.get('cancel_fee'),
            'refundable': policy.get('refundable'),
            'rule_refs': policy.get('rule_refs') or [],
            'cancel_refund': cancel_refund,
        }

    # ------------------------------------------------------------------ 改址/拦截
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
        actor_name = str(actor or 'system:ecommerce')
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

        pending = None
        try:
            candidates = self.ds.find(
                CR_TABLE,
                {'target_object_type': 'delivery',
                 'target_object_id': str(delivery_id)},
                order_by='id DESC') or []
        except Exception:  # noqa: BLE001 - 旧库无变更申请表时跳过冲突检查
            candidates = []
        for item in candidates:
            if str(item.get('status') or '') in ('submitted', 'approved'):
                pending = item
                break
        if pending:
            raise OmniError(
                'TARGET_HAS_PENDING_REQUEST',
                '目标单据已有在途变更申请 #%s' % pending.get('id'),
                {'change_request_id': pending.get('id')}, http_status=409)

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
                self.delivery_change.apply_fields(
                    delivery_id, changes, moment)
                self._update_row(CR_TABLE, cr_id, {
                    'status': 'applied', 'applied_at': moment,
                    'applied_by': actor_name, 'updated_at': moment})
                result.update({
                    'applied': True, 'rebuild_required': False,
                    'voided_hu_ids': [], 'old_tracking_nos': [],
                })
            elif stage == 'void_and_rebuild':
                voided = self.delivery_change.void_labels(
                    delivery_id, change_request_id=cr_id, reason_code=reason)
                self.delivery_change.apply_fields(
                    delivery_id, changes, moment)
                self._update_row(CR_TABLE, cr_id, {
                    'status': 'applied', 'applied_at': moment,
                    'applied_by': actor_name, 'updated_at': moment})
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
        return result

    def record_change_result(self, change_request_id: Any,
                             external_ref_no: Optional[str] = None,
                             external_status: Optional[str] = None,
                             fee_amount: Any = None,
                             currency: Optional[str] = None,
                             actor: Any = None,
                             moment: Optional[str] = None) -> Dict[str, Any]:
        moment = str(moment or now())
        actor_name = str(actor or 'system:ecommerce')
        cr_id = as_int(change_request_id)
        cr = self.ds.find_by_id(CR_TABLE, cr_id)
        if not cr:
            raise OmniError('CHANGE_REQUEST_NOT_FOUND', '变更申请不存在',
                            {'change_request_id': change_request_id},
                            http_status=404)
        carrier = self.delivery_change.record_carrier_result(
            cr_id, external_ref_no=external_ref_no,
            external_status=external_status, fee_amount=fee_amount,
            currency=currency)
        status = str(external_status or cr.get('external_status') or '')
        delivery_id = as_int(cr.get('target_object_id'))
        delivery = (self.ds.find_by_id(DELIVERY_TABLE, delivery_id)
                    if delivery_id else None)
        order_id = as_int(delivery.get('order_id')) if delivery else 0
        task_code = 'order_change_carrier_failed:%s:%s' % (order_id, cr_id)
        applied = False
        if status in CARRIER_FAILED_STATUSES:
            self._task(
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
                'applied_by': actor_name, 'updated_at': moment})
            applied = True
        return {
            'change_request_id': cr_id, 'external_ref_no': external_ref_no,
            'external_status': status, 'billed': carrier.get('billed'),
            'fee_amount': carrier.get('fee_amount'), 'applied': applied,
            'sales_order_id': order_id, 'delivery_id': delivery_id,
        }
