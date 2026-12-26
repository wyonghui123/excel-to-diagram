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

from meta.core.omni_rules_dsl import (
    evaluate_condition, validate_action, validate_condition,
)
from meta.core.state_action import apply_state
from meta.core.alert_type_profile import ALERT_TYPE_CODES
from meta.services import alert_event_service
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
        if kind in ALERT_TYPE_CODES:
            result = alert_event_service.report(
                self.ds, alert_type=kind, alert_key=code, title=title[:200],
                summary=title, payload=inputs or {},
                source='omni_order_rule')
            return str(result.get('alert_key') or code)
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
        order_source = self._pick_value(
            provided, ('order_source',), [order, ext])
        payment_status = self._pick_value(
            provided, ('payment_status',), [ext, order])
        if payment_status in (None, ''):
            payment_status = 'paid'
        risk_level = self._pick_value(
            provided, ('risk_level',), [ext, order])
        item_tag = self._pick_value(provided, ('item_tag',), [ext, order])
        if item_tag is None:
            for line in lines or []:
                if line.get('item_tag') not in (None, ''):
                    item_tag = line.get('item_tag')
                    break
        ctx.update({
            'channel': channel, 'shop_id': as_int(shop_id) or None,
            'order_source': order_source,
            'external_status': ext.get('external_status'),
            'order_amount': as_float(
                order.get('net_amount') if order.get('net_amount') is not None
                else order.get('gross_amount'), 0.0),
            'paid_amount': as_float(order.get('net_amount'), 0.0),
            'line_qty': line_qty, 'quantity': line_qty,
            'payment_status': payment_status,
            'is_pre_sale': is_pre_sale, 'is_presale': is_pre_sale,
            'has_buyer_message': bool(str(ext.get('buyer_message') or '').strip()),
            'seller_flag': ext.get('seller_flag'),
            'promised_ship_hours': promised_ship_hours,
            'risk_level': as_int(risk_level, 0),
            'item_tag': item_tag,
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
    # 预占前资格校验（validate，M-OC-3 / M-OC-5）
    # ------------------------------------------------------------------
    def _customer_account(self, customer_account_id: Any) -> Dict[str, Any]:
        if not as_int(customer_account_id) or not table_has_column(
                self.ds, 'customer_accounts', 'id'):
            return {}
        found = rows(self.ds, 'SELECT * FROM customer_accounts WHERE id = ?',
                     [as_int(customer_account_id)])
        return found[0] if found else {}

    @staticmethod
    def _pick_value(provided: Dict[str, Any], keys, sources):
        for key in keys:
            if key in provided:
                return provided.get(key)
        for source in sources or ():
            if not isinstance(source, dict):
                continue
            for key in keys:
                value = source.get(key)
                if value not in (None, ''):
                    return value
        return None

    def _payment_terms(self, customer: Dict[str, Any]) -> Optional[str]:
        term_id = as_int(customer.get('default_payment_term_id'))
        if term_id and table_has_column(self.ds, 'payment_terms', 'id'):
            found = rows(self.ds, 'SELECT * FROM payment_terms WHERE id = ?',
                         [term_id])
            if found:
                row = found[0]
                for key in ('code', 'payment_terms_code', 'name'):
                    if row.get(key):
                        return str(row.get(key))
        return None

    @staticmethod
    def _condition_fields(condition: Any) -> List[str]:
        fields = set()

        def _walk(node: Any) -> None:
            if not isinstance(node, dict):
                return
            if 'not' in node:
                _walk(node.get('not'))
            for group in ('all', 'any'):
                for child in node.get(group) or []:
                    _walk(child)
            if 'field' in node:
                fields.add(str(node.get('field')))

        _walk(condition)
        return sorted(fields)

    def _validate_context(self, order: Dict[str, Any], ext: Dict[str, Any],
                          lines: List[Dict[str, Any]],
                          context: Optional[Dict[str, Any]],
                          moment: str) -> Dict[str, Any]:
        base = self._base_context(order, ext, lines, context, moment)
        provided = dict(context or {})
        customer = self._customer_account(order.get('customer_account_id'))
        po_raw = self._pick_value(
            provided, ('po_number', 'buyer_po', 'purchase_order_no'),
            [ext, order])
        if 'po_present' in provided:
            po_present = provided.get('po_present')
        elif po_raw is not None:
            po_present = bool(str(po_raw).strip())
        else:
            po_present = None
        item_tag = base.get('item_tag')
        payment_terms = self._pick_value(
            provided, ('payment_terms', 'payment_terms_code',
                       'payment_terms_name'), [customer])
        if payment_terms is None:
            payment_terms = self._payment_terms(customer)
        snapshot_sources = {
            'customer_tier': (
                ('customer_tier', 'customer_tier_code', 'tier_code', 'tier'),
                [customer]),
            'customer_status': (('customer_status', 'status'), [customer]),
            'credit_status': (('credit_status',), [customer]),
            'credit_available': (
                ('credit_available', 'available_credit', 'credit_balance'),
                [customer]),
            'credit_hold': (('credit_hold',), [customer]),
            'po_required': (('po_required',), [customer, ext, order]),
            'contract_price_status': (('contract_price_status',), []),
            'qty_rule_violation': (('qty_rule_violation',), []),
        }
        ctx = dict(base)
        for field, (keys, sources) in snapshot_sources.items():
            ctx[field] = self._pick_value(provided, keys, sources)
        ctx['payment_terms'] = payment_terms
        ctx['po_present'] = po_present
        ctx['item_tag'] = item_tag
        for key in ('customer_tier', 'customer_status', 'credit_status',
                    'credit_available', 'credit_hold', 'payment_terms',
                    'po_required', 'po_present', 'contract_price_status',
                    'qty_rule_violation', 'order_amount', 'line_qty',
                    'payment_status', 'risk_level', 'item_tag'):
            if key not in ctx:
                ctx[key] = None
        return ctx

    def _create_validation_hold(self, order_id: int, reason_code: str,
                                hold_reason: str, rule_key: str,
                                actor: Any, moment: str) -> Optional[int]:
        if not table_has_column(self.ds, 'holds', 'id'):
            return None
        if table_has_column(self.ds, 'holds', 'rule_key') and \
                table_has_column(self.ds, 'holds', 'released_at'):
            existing = rows(
                self.ds,
                "SELECT id FROM holds WHERE object_type = 'sales_order' "
                'AND record_id = ? AND rule_key = ? AND released_at IS NULL '
                'ORDER BY id LIMIT 1', [order_id, rule_key])
            if existing:
                return as_int(existing[0].get('id'))
        row = {
            'object_type': 'sales_order', 'record_id': order_id,
            'rule_key': rule_key, 'code': reason_code,
            'reason': hold_reason, 'applied_by': str(actor or 'system:omni'),
            'applied_at': moment, 'tenant_id': tenant_id(),
        }
        cols = [key for key in row if table_has_column(self.ds, 'holds', key)]
        cursor = self.ds.execute(
            'INSERT INTO holds (%s) VALUES (%s)'
            % (', '.join(cols), ', '.join('?' for _ in cols)),
            [row[key] for key in cols])
        return as_int(getattr(cursor, 'lastrowid', 0))

    def _validate_hold(self, order: Dict[str, Any], params: Dict[str, Any],
                       ctx: Dict[str, Any], actor: Any = None,
                       moment: str = None) -> Dict[str, Any]:
        order_id = as_int(order.get('id'))
        reason_code = str(params.get('reason_code') or 'VALIDATION_HOLD')
        hold_reason = str(params.get('hold_reason') or reason_code)
        required_evidence = list(params.get('required_evidence') or [])
        hold_id = self._create_validation_hold(
            order_id, reason_code, hold_reason,
            'validation:%s' % reason_code, actor, moment)
        task_id = self._task(
            'validation_exception',
            'validation_hold:%s:%s' % (order_id, reason_code),
            '订单资格校验挂起 sales_order=%s 原因=%s' % (order_id, reason_code),
            {'biz_type': 'sales_order', 'biz_id': order_id,
             'sales_order_id': order_id, 'reason': reason_code,
             'reason_code': reason_code, 'hold_reason': hold_reason,
             'hold_id': hold_id, 'hold_type': 'validation',
             'sla_hours': params.get('sla_hours'),
             'required_evidence': required_evidence})
        return {
            'status': 'held', 'action': 'hold_for_validation',
            'hold_type': 'validation', 'hold_id': hold_id,
            'task_id': task_id, 'reason_code': reason_code,
            'hold_reason': hold_reason,
            'sla_hours': params.get('sla_hours'),
            'required_evidence': required_evidence,
        }

    def _validate_approval(self, order: Dict[str, Any], params: Dict[str, Any],
                           ctx: Dict[str, Any], actor: Any = None,
                           moment: str = None) -> Dict[str, Any]:
        order_id = as_int(order.get('id'))
        approval_type = str(params.get('approval_type')
                            or 'validation_approval')
        code = 'validation_approval:%s:%s' % (order_id, approval_type)
        existing_task = None
        if table_has_column(self.ds, 'tasks', 'code'):
            found = rows(self.ds, 'SELECT id FROM tasks WHERE code = ?',
                         [code])
            existing_task = found[0].get('id') if found else None
        approval_id = None
        if not existing_task and table_has_column(self.ds, 'approvals', 'id'):
            record = {
                'status': 'pending', 'approval_type': approval_type,
                'object_type': 'sales_order', 'object_id': order_id,
                'requested_by': str(actor or 'system:omni'),
                'created_at': moment, 'tenant_id': tenant_id(),
            }
            cols = [key for key in record
                    if table_has_column(self.ds, 'approvals', key)]
            cursor = self.ds.execute(
                'INSERT INTO approvals (%s) VALUES (%s)'
                % (', '.join(cols), ', '.join('?' for _ in cols)),
                [record[key] for key in cols])
            approval_id = as_int(getattr(cursor, 'lastrowid', 0))
        hold_id = self._create_validation_hold(
            order_id, 'APPROVAL_%s' % approval_type,
            '等待审批:%s' % approval_type,
            'validation:approval:%s' % approval_type, actor, moment)
        task_id = self._task(
            'validation_approval', code,
            '订单校验待审批 sales_order=%s 类型=%s' % (order_id, approval_type),
            {'biz_type': 'sales_order', 'biz_id': order_id,
             'sales_order_id': order_id,
             'reason': 'VALIDATION_APPROVAL_REQUIRED',
             'approval_type': approval_type, 'approval_id': approval_id,
             'approvers_role': params.get('approvers_role'),
             'sla_hours': params.get('sla_hours'), 'hold_id': hold_id})
        return {
            'status': 'pending_approval', 'action': 'require_approval',
            'hold_type': 'validation', 'approval_id': approval_id,
            'approval_type': approval_type,
            'approvers_role': params.get('approvers_role'),
            'sla_hours': params.get('sla_hours'),
            'hold_id': hold_id, 'task_id': task_id,
        }

    def _validate_reject(self, order: Dict[str, Any], params: Dict[str, Any],
                         actor: Any = None, moment: str = None
                         ) -> Dict[str, Any]:
        order_id = as_int(order.get('id'))
        reason_code = str(params.get('reason_code') or 'VALIDATION_REJECTED')
        message = params.get('message')
        from meta.services.omni_order_change_service import (
            OmniOrderChangeService,
        )
        cancel = OmniOrderChangeService(
            self.ds, rule_service=self).cancel_order(
                order_id, reason_code=reason_code, reason=message,
                source='validate_rule', actor=actor, moment=moment)
        return {
            'status': 'rejected', 'action': 'reject_order',
            'delegated': 'OmniOrderChangeService',
            'order_status': cancel.get('order_status'),
            'cancelled': bool(cancel.get('cancelled')),
            'reason_code': reason_code, 'message': message,
            'change_request_id': cancel.get('change_request_id'),
            'released_reservation_ids':
                cancel.get('released_reservation_ids') or [],
        }

    @staticmethod
    def _validation_status(detail: Dict[str, Any]) -> str:
        status = str(detail.get('status') or 'held')
        if status in ('allowed', 'held', 'pending_approval', 'rejected'):
            return status
        return 'held'

    def _apply_validate_action(self, order: Dict[str, Any],
                               ctx: Dict[str, Any], action: Dict[str, Any],
                               actor: Any = None, moment: str = None
                               ) -> Dict[str, Any]:
        action_type = str(action.get('type') or 'allow_order')
        params = dict(action.get('params') or {})
        if action_type == 'allow_order':
            return {'status': 'allowed', 'action': 'allow_order'}
        if action_type == 'reject_order':
            return self._validate_reject(
                order, params, actor=actor, moment=moment)
        if action_type == 'require_approval':
            return self._validate_approval(
                order, params, ctx, actor=actor, moment=moment)
        return self._validate_hold(
            order, params, ctx, actor=actor, moment=moment)

    def validate_order(self, sales_order_id: Any = None,
                       context: Optional[Dict[str, Any]] = None,
                       actor: Any = None, moment: Optional[str] = None
                       ) -> Dict[str, Any]:
        """预占前资格校验：只读快照 + fail-closed + 四动作；无规则直接放行。"""
        moment = str(moment or now())
        if isinstance(sales_order_id, dict) and context is None:
            context = dict(sales_order_id)
            sales_order_id = context.get('sales_order_id') or \
                context.get('order_id') or context.get('biz_object_id')
        order_id = as_int(sales_order_id)
        if order_id:
            order = self._order(order_id)
            ext = self._ext(order_id)
            lines = self._order_lines(order_id)
            ctx = self._validate_context(order, ext, lines, context, moment)
        else:
            order = {'id': 0}
            ctx = dict(context or {})
            ctx.setdefault('channel', 'ecommerce')
        trace_key = 'so:%s:validate' % order_id
        channel = str(ctx.get('channel') or 'ecommerce')
        rules = self.policy.candidate_rules(
            'validate', channel, ctx.get('shop_id'), moment[:10])
        matched = None
        missing = None
        for row in rules:
            rule_id = as_int(row.get('id'))
            rule_version = as_int(row.get('version'), 1)
            condition = loads_json(row.get('condition'), {})
            action = loads_json(row.get('action'), {})
            if validate_condition('validate', condition) or validate_action(
                    'validate', action):
                continue
            missing_fields = [
                field for field in self._condition_fields(condition)
                if ctx.get(field) is None]
            if missing_fields:
                missing = {'rule_id': rule_id,
                           'rule_version': rule_version,
                           'action': action,
                           'missing_fields': missing_fields}
                break
            if evaluate_condition(condition, ctx):
                matched = {'rule_id': rule_id, 'rule_version': rule_version,
                           'action': action}
                break
        base_result = {
            'sales_order_id': order_id, 'rule_type': 'validate',
            'trace_key': trace_key, 'matched': False, 'skipped': False,
            'action': 'skipped', 'status': 'allowed', 'error_code': None,
            'reason_code': None, 'rule': {'id': 0, 'version': 0},
            'detail': {},
        }
        if missing is not None:
            action = dict(missing.get('action') or {})
            params = dict(action.get('params') or {})
            default_action = str(params.get('default_action')
                                 or 'hold_for_validation')
            fallback_params = dict(params)
            fallback_params['reason_code'] = str(
                params.get('reason_code') or 'RULE_FIELD_MISSING')
            detail = self._apply_validate_action(
                order, ctx, {'type': default_action,
                             'params': fallback_params},
                actor=actor, moment=moment)
            status = self._validation_status(detail)
            result = dict(base_result)
            result.update({
                'matched': False, 'action': default_action,
                'status': status, 'error_code': 'RULE_FIELD_MISSING',
                'reason_code': 'RULE_FIELD_MISSING',
                'rule': {'id': missing['rule_id'],
                         'version': missing['rule_version']},
                'missing_fields': missing['missing_fields'],
                'detail': detail,
            })
            self.policy.log_rule_hit(
                missing['rule_id'], missing['rule_version'], 'validate',
                'sales_order', order_id, None, trace_key, False, 'fallback',
                {'error_code': 'RULE_FIELD_MISSING',
                 'missing_fields': missing['missing_fields'],
                 'action': default_action, 'detail': detail},
                decided_at=moment,
                actor=str(actor) if actor else None)
            return result
        if matched is not None:
            action = dict(matched.get('action') or {})
            params = dict(action.get('params') or {})
            action_type = str(action.get('type') or 'allow_order')
            detail = self._apply_validate_action(
                order, ctx, action, actor=actor, moment=moment)
            status = self._validation_status(detail)
            if status == 'rejected':
                error_code = 'VALIDATION_REJECTED'
                outcome = 'blocked'
            elif status == 'allowed':
                error_code = None
                outcome = 'applied'
            else:
                error_code = 'VALIDATION_HOLD'
                outcome = 'blocked'
            result = dict(base_result)
            result.update({
                'matched': True, 'action': action_type, 'status': status,
                'error_code': error_code,
                'reason_code': str(params.get('reason_code') or '') or None,
                'rule': {'id': matched['rule_id'],
                         'version': matched['rule_version']},
                'detail': detail,
            })
            self.policy.log_rule_hit(
                matched['rule_id'], matched['rule_version'], 'validate',
                'sales_order', order_id, None, trace_key, True, outcome,
                {'action': action_type, 'params': params,
                 'status': status, 'error_code': error_code,
                 'detail': detail},
                decided_at=moment,
                actor=str(actor) if actor else None)
            return result
        self.policy.log_rule_hit(
            0, 0, 'validate', 'sales_order', order_id, None, trace_key,
            False, 'skipped',
            {'reason': 'NO_VALIDATE_RULE' if not rules else 'NO_MATCH',
             'action': 'skipped'},
            decided_at=moment, actor=str(actor) if actor else None)
        result = dict(base_result)
        result['skipped'] = True
        result['detail'] = {'skipped': True, 'outcome': 'skipped',
                            'evaluated_rules': len(rules)}
        return result

    def run_order_rules(self, sales_order_id: int,
                        context: Optional[Dict[str, Any]] = None,
                        actor: Any = None, moment: Optional[str] = None
                        ) -> Dict[str, Any]:
        """固定顺序：validate → review（后续 split_merge/gift/route 由履约计划执行）。"""
        moment = str(moment or now())
        validation = self.validate_order(
            sales_order_id, context=context, actor=actor, moment=moment)
        result: Dict[str, Any] = {
            'sales_order_id': as_int(sales_order_id),
            'validation': validation,
        }
        if str(validation.get('status')) != 'allowed':
            result.update({'status': validation.get('status'),
                           'review': None, 'routed': False})
            return result
        review = self.review_order(
            sales_order_id, context=context, actor=actor, moment=moment)
        result.update({'status': review.get('status'), 'review': review})
        return result

    def review_order_with_validation(
            self, sales_order_id: int,
            context: Optional[Dict[str, Any]] = None,
            actor: Any = None, moment: Optional[str] = None
            ) -> Dict[str, Any]:
        """平台审单入口：run_order_rules（validate 先于 review）+ 平铺兼容响应。"""
        moment = str(moment or now())
        outcome = self.run_order_rules(
            sales_order_id, context=context, actor=actor, moment=moment)
        validation = dict(outcome.get('validation') or {})
        if str(validation.get('status')) != 'allowed':
            return {
                'sales_order_id': as_int(sales_order_id),
                'action': validation.get('action'),
                'status': validation.get('status'),
                'matched': bool(validation.get('matched')),
                'error_code': validation.get('error_code'),
                'reason_code': validation.get('reason_code'),
                'rule': validation.get('rule') or {'id': 0, 'version': 0},
                'trace_key': validation.get('trace_key'),
                'detail': validation.get('detail'),
                'validation': validation,
                'review': None,
                'routed': False,
            }
        review = dict(outcome.get('review') or {})
        review['validation'] = validation
        review.setdefault('sales_order_id', as_int(sales_order_id))
        return review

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

    def _fo_lines(self, fulfillment_order_id: int) -> List[Dict[str, Any]]:
        if not table_has_column(self.ds, 'fulfillment_order_lines',
                                'fulfillment_order_id'):
            return []
        return rows(
            self.ds,
            'SELECT * FROM fulfillment_order_lines '
            'WHERE fulfillment_order_id = ? ORDER BY id',
            [as_int(fulfillment_order_id)])

    def plan_fulfillment(self, sales_order_id: int,
                         context: Optional[Dict[str, Any]] = None,
                         actor: Any = None, moment: Optional[str] = None
                         ) -> Dict[str, Any]:
        """拆合/赠品计划门面：路由与履约行统一委托 OmniOrderFlowService。"""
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
            'type': 'split_order', 'params': {}}
        action_type = str(action.get('type') or 'split_order')
        params = dict(action.get('params') or {})
        rule_id = as_int((hits[0] if hits else {}).get('rule_id'))
        rule_version = as_int(
            (hits[0] if hits else {}).get('rule_version'))
        shop = self._shop(ctx.get('shop_id')) or {}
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
        # 路由/履约行唯一入口：intake_order → routing.decide → 派工
        from meta.services.omni_order_flow_service import (
            OmniOrderFlowService,
        )
        flow = OmniOrderFlowService(self.ds, rule_service=self)
        intake = flow.intake_order(
            sales_order_id, context=ctx, actor=actor, moment=moment)
        result['intake_status'] = intake.get('status')
        result['route'] = intake.get('route')
        route = intake.get('route') or {}
        result['route_status'] = route.get('status')
        result['decision_key'] = route.get('decision_key')
        result['candidates'] = route.get('candidates') or []
        result['excluded_best'] = route.get('excluded_best')
        result['decision_cost_gap'] = route.get('decision_cost_gap')
        result['policy_reason'] = route.get('policy_reason')
        if not intake.get('routed'):
            result['review'] = intake.get('review')
            result['status'] = str(intake.get('status') or 'route_hold')
            return result
        fulfillment_order_id = as_int(intake.get('fulfillment_order_id'))
        result['fulfillment_order_id'] = fulfillment_order_id
        created_lines: List[Dict[str, Any]] = []
        for fo_line in self._fo_lines(fulfillment_order_id):
            if str(fo_line.get('split_reason') or '') == 'channel_rule':
                continue
            created_lines.append({
                'id': as_int(fo_line.get('id')),
                'order_line_id': as_int(fo_line.get('order_line_id')),
                'item_id': as_int(fo_line.get('item_id')),
                'location_id': as_int(fo_line.get('location_id')) or None,
                'qty_requested': as_float(fo_line.get('qty_requested')),
                'parent_line_id': as_int(fo_line.get('parent_line_id'))
                or None,
                'split_seq': as_int(fo_line.get('split_seq')) or 1,
                'split_reason': fo_line.get('split_reason'),
                'decision_key': fo_line.get('decision_key'),
            })
        result['lines'] = created_lines
        if created_lines and not result.get('decision_key'):
            result['decision_key'] = created_lines[0].get('decision_key')
        preferred = next((item['location_id'] for item in created_lines
                          if item.get('location_id')), None) \
            or as_int(shop.get('default_location_id'))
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
                        seq=(len(created_lines) + len(
                            result['gift_lines']) + 1),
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
