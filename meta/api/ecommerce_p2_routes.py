# -*- coding: utf-8 -*-
"""B2C 电商 P2 API 路由：售后镜像 / 结算账单 / 利润只读输入 / 发票上传回写。"""
from __future__ import annotations

from flask import jsonify, request

from meta.services.auth_middleware import require_permission
from meta.services.channel_after_sale_service import ChannelAfterSaleService
from meta.services.channel_common import as_int
from meta.services.channel_invoice_service import ChannelInvoiceService
from meta.services.channel_settlement_service import ChannelSettlementService


def register_ecommerce_p2_routes(bp):
    from meta.api import ecommerce_api as api
    _body = api._body
    _actor = api._actor
    _ds = api._ds
    _fail = api._fail
    _allowed_shop_ids = api._allowed_shop_ids

    # ------------------------------------------------------------------ P2 售后镜像
    def _shop_scope_denied(shop_id) -> bool:
        allowed = _allowed_shop_ids()
        return allowed is not None and as_int(shop_id) not in allowed


    @bp.route('/after-sales/sync', methods=['POST'])
    @require_permission('channel_after_sale:sync')
    def sync_channel_after_sale():
        body = _body()
        if _shop_scope_denied(body.get('shop_id')):
            return jsonify({'success': False, 'code': 'CHANNEL_SHOP_SCOPE_DENIED',
                            'message': '跨店访问被拒绝', 'details': {}}), 403
        try:
            result = ChannelAfterSaleService(_ds()).sync_from_platform(
                body, actor=_actor(), moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    @bp.route('/after-sales', methods=['GET'])
    @require_permission('channel_after_sale:read')
    def list_channel_after_sales():
        filters = {
            'shop_id': as_int(request.args.get('shop_id')) or None,
            'sales_order_id': as_int(request.args.get('sales_order_id')) or None,
            'status': request.args.get('status') or None,
            'after_sale_type': request.args.get('after_sale_type') or None,
            'external_order_no': request.args.get('external_order_no') or None,
            'arbitration_status': request.args.get('arbitration_status') or None,
        }
        try:
            items = ChannelAfterSaleService(_ds()).list_after_sales(filters)
            allowed = _allowed_shop_ids()
            if allowed is not None:
                items = [x for x in items if as_int(x.get('shop_id')) in allowed]
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': {'items': items,
                                                  'total': len(items)}})


    @bp.route('/after-sales/<int:after_sale_id>', methods=['GET'])
    @require_permission('channel_after_sale:read')
    def get_channel_after_sale(after_sale_id: int):
        try:
            record = ChannelAfterSaleService(_ds()).get_after_sale(after_sale_id)
            if record and _shop_scope_denied(record.get('shop_id')):
                return jsonify({'success': False,
                                'code': 'CHANNEL_SHOP_SCOPE_DENIED',
                                'message': '跨店访问被拒绝', 'details': {}}), 403
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': record})


    @bp.route('/after-sales/<int:after_sale_id>/bridge',
                        methods=['POST'])
    @require_permission('channel_after_sale:handle')
    def bridge_channel_after_sale(after_sale_id: int):
        body = _body()
        try:
            result = ChannelAfterSaleService(_ds()).bridge_after_sale(
                after_sale_id, body, actor=_actor(),
                moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    @bp.route('/after-sales/<int:after_sale_id>/evidence',
                        methods=['POST'])
    @require_permission('channel_after_sale:handle')
    def submit_channel_after_sale_evidence(after_sale_id: int):
        body = _body()
        try:
            result = ChannelAfterSaleService(_ds()).submit_evidence(
                after_sale_id, body, actor=_actor(),
                moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    @bp.route('/after-sales/<int:after_sale_id>/return-label',
                        methods=['POST'])
    @require_permission('channel_after_sale:handle')
    def request_channel_return_label(after_sale_id: int):
        body = _body()
        try:
            result = ChannelAfterSaleService(_ds()).request_return_label(
                after_sale_id, body, actor=_actor(),
                moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    @bp.route('/after-sales/<int:after_sale_id>/return-logistics',
                        methods=['POST'])
    @require_permission('channel_after_sale:handle')
    def register_channel_return_logistics(after_sale_id: int):
        body = _body()
        try:
            result = ChannelAfterSaleService(_ds()).register_return_logistics(
                after_sale_id, body, actor=_actor(),
                moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    @bp.route('/after-sales/check-deadlines', methods=['POST'])
    @require_permission('channel_after_sale:handle')
    def check_channel_after_sale_deadlines():
        body = _body()
        try:
            result = ChannelAfterSaleService(_ds()).check_deadlines(
                now_value=body.get('now') or None, actor=_actor())
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    # ------------------------------------------------------------------ P2 结算账单
    @bp.route('/settlement-bills/import', methods=['POST'])
    @require_permission('channel_settlement_bill:import')
    def import_channel_settlement_bill():
        body = _body()
        if _shop_scope_denied(body.get('shop_id')):
            return jsonify({'success': False, 'code': 'CHANNEL_SHOP_SCOPE_DENIED',
                            'message': '跨店访问被拒绝', 'details': {}}), 403
        try:
            result = ChannelSettlementService(_ds()).import_bill(
                body, actor=_actor(), moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result}), 201


    @bp.route('/settlement-bills', methods=['GET'])
    @require_permission('channel_settlement_bill:read')
    def list_channel_settlement_bills():
        filters = {
            'shop_id': as_int(request.args.get('shop_id')) or None,
            'status': request.args.get('status') or None,
            'bill_type': request.args.get('bill_type') or None,
            'period_start': request.args.get('period_start') or None,
            'period_end': request.args.get('period_end') or None,
        }
        try:
            items = ChannelSettlementService(_ds()).list_bills(filters)
            allowed = _allowed_shop_ids()
            if allowed is not None:
                items = [x for x in items if as_int(x.get('shop_id')) in allowed]
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': {'items': items,
                                                  'total': len(items)}})


    @bp.route('/settlement-bills/<int:bill_id>', methods=['GET'])
    @require_permission('channel_settlement_bill:read')
    def get_channel_settlement_bill(bill_id: int):
        try:
            record = ChannelSettlementService(_ds()).get_bill(bill_id)
            if record and _shop_scope_denied(record.get('shop_id')):
                return jsonify({'success': False,
                                'code': 'CHANNEL_SHOP_SCOPE_DENIED',
                                'message': '跨店访问被拒绝', 'details': {}}), 403
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': record})


    @bp.route('/settlement-bills/<int:bill_id>/match',
                        methods=['POST'])
    @require_permission('channel_settlement_bill:match')
    def match_channel_settlement_bill(bill_id: int):
        body = _body()
        try:
            result = ChannelSettlementService(_ds()).match_bill(
                bill_id, actor=_actor(), moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    @bp.route('/settlement-lines/<int:line_id>/ignore',
                        methods=['POST'])
    @require_permission('channel_settlement_bill:match')
    def ignore_channel_settlement_line(line_id: int):
        body = _body()
        try:
            result = ChannelSettlementService(_ds()).mark_ignored(
                line_id, body, actor=_actor(), moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    @bp.route('/settlement-bills/<int:bill_id>/confirm',
                        methods=['POST'])
    @require_permission('channel_settlement_bill:confirm')
    def confirm_channel_settlement_bill(bill_id: int):
        body = _body()
        try:
            result = ChannelSettlementService(_ds()).confirm_bill(
                bill_id, body, actor=_actor(),
                permissions=['*'], moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    @bp.route('/finance/profit-inputs', methods=['GET'])
    @require_permission('channel_settlement_bill:read')
    def get_channel_profit_inputs():
        filters = {
            'shop_id': as_int(request.args.get('shop_id')) or None,
            'status': request.args.get('status') or None,
            'period_start': request.args.get('period_start') or None,
            'period_end': request.args.get('period_end') or None,
        }
        try:
            result = ChannelSettlementService(_ds()).profit_inputs(filters)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    # ------------------------------------------------------------------ P2 发票上传回写
    @bp.route('/orders/<int:order_id>/invoice-upload',
                        methods=['POST'])
    @require_permission('channel_order_ext:update')
    def upload_channel_order_invoice(order_id: int):
        body = _body()
        try:
            result = ChannelInvoiceService(_ds()).upload_invoice(
                order_id, body, actor=_actor(), moment=body.get('now') or None)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})


    @bp.route('/orders/<int:order_id>/invoice-info', methods=['GET'])
    @require_permission('channel_order_ext:read')
    def get_channel_order_invoice_info(order_id: int):
        try:
            result = ChannelInvoiceService(_ds()).get_invoice_info(order_id)
        except Exception as exc:  # noqa: BLE001
            return _fail(exc)
        return jsonify({'success': True, 'data': result})
