# -*- coding: utf-8 -*-
"""B2C 电商 C4-T3 客服工作台入口：代理下单 / 补偿补发 / case 360 只读聚合。"""
from __future__ import annotations

from flask import jsonify, request

from meta.api._response_contract import error_response
from meta.services.auth_middleware import require_permission
from meta.services.channel_common import as_int
from meta.services.channel_exception_service import ChannelExceptionService


def register_ecommerce_c4_routes(bp):
    from meta.api import ecommerce_api as api
    _body = api._body
    _actor = api._actor
    _ds = api._ds
    _fail = api._fail
    _allowed_shop_ids = api._allowed_shop_ids

    @bp.route('/orders/<int:order_id>/agent-intake', methods=['POST'])
    @require_permission('sales_order:update')
    def agent_intake_channel_order(order_id: int):
        """客服代理下单：统一走 intake_order(source='agent', operator_id)。"""
        body = _body()
        try:
            result = ChannelExceptionService(_ds()).agent_intake(
                order_id, context=body.get('context') or body,
                actor=_actor(), moment=body.get('now') or None,
                operator_id=body.get('operator_id'))
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        validation = result.get('validation') or {}
        status = str(result.get('status') or '')
        if not result.get('routed') and (
                str(validation.get('status') or 'allowed') != 'allowed'
                or status in ('hold', 'held', 'blocked', 'flagged',
                              'rejected')):
            if str(validation.get('status')) == 'rejected' \
                    or status == 'rejected':
                code = 'VALIDATION_REJECTED'
            elif str(validation.get('error_code')
                     or result.get('error_code')) == 'RULE_FIELD_MISSING':
                code = 'RULE_FIELD_MISSING'
            else:
                code = 'VALIDATION_HOLD'
            return error_response(
                '订单预占前资格校验未通过', error_code=code, status=409,
                details=validation or {'status': status})
        return jsonify({'success': True, 'data': result})

    @bp.route('/orders/<int:order_id>/compensation', methods=['POST'])
    @require_permission('sales_order:update')
    def request_channel_order_compensation(order_id: int):
        """客服补偿/免费补发：预算上限复用审批阈值参数，超限挂审批不建表。"""
        body = _body()
        context = dict(body.get('context') or {})
        for key in ('approval_threshold_params', 'compensation_budget',
                    'approval_threshold', 'period_days', 'buyer_profile'):
            if key in body and key not in context:
                context[key] = body[key]
        try:
            result = ChannelExceptionService(_ds()).request_compensation(
                order_id, amount=body.get('amount', 0),
                compensation_type=body.get('compensation_type')
                or 'appeasement',
                operator_id=body.get('operator_id'),
                reason=body.get('reason'),
                buyer_profile=body.get('buyer_profile'),
                context=context or None,
                approval_id=body.get('approval_id'),
                actor=_actor(), moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})

    @bp.route('/orders/<int:order_id>/case-360', methods=['GET'])
    @require_permission('sales_order:read')
    def get_channel_order_case_360(order_id: int):
        """case 360 只读聚合（omni read model，带店铺范围）。"""
        try:
            result = ChannelExceptionService(_ds()).case_360(
                sales_order_id=order_id,
                allowed_shop_ids=_allowed_shop_ids(),
                event_limit=as_int(request.args.get('event_limit'), 100)
                or 100)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})
