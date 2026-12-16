# -*- coding: utf-8 -*-
"""B2C 电商 P0 API（D13）：渠道店铺 / 入站事件 / 原始单 / 货品映射 / 异常与订单读模型。"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from meta.api._response_contract import error_response
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.core.permission_gate import evaluate_code
from meta.services.auth_middleware import login_required, require_permission
from meta.services.channel_common import OmniError, as_int
from meta.services.channel_after_sale_service import ChannelAfterSaleService
from meta.services.channel_exception_service import ChannelExceptionService
from meta.services.channel_invoice_service import ChannelInvoiceService
from meta.services.channel_settlement_service import ChannelSettlementService
from meta.services.channel_ingest_service import ChannelIngestService
from meta.services.channel_listing_service import ChannelListingService
from meta.services.channel_order_change_service import (
    ChannelOrderChangeService,
)
from meta.services.channel_order_map_service import ChannelOrderMapService
from meta.services.channel_rule_service import ChannelRuleService
from meta.services.channel_shop_service import ChannelShopService
from meta.services.channel_waybill_service import ChannelWaybillService
from meta.services.delivery_restriction_service import (
    DeliveryRestrictionService,
)

ecommerce_bp = Blueprint('ecommerce', __name__, url_prefix='/api/ecommerce')
_data_source = None


def init_services(data_source=None):
    global _data_source
    if data_source is not None:
        _data_source = data_source
    elif _data_source is None:
        _data_source = get_data_source('sqlite', database=get_meta_db_path())


def _ds():
    if _data_source is None:
        init_services()
    return _data_source


def _body():
    return request.get_json(silent=True) or {}


def _actor():
    user = getattr(g, 'current_user', None) or {}
    if isinstance(user, dict):
        return (user.get('username') or user.get('user_id') or
                user.get('id') or 'system')
    return 'system'


def _fail(exc):
    if isinstance(exc, OmniError):
        return jsonify(exc.to_dict()), exc.http_status
    code = getattr(exc, 'code', None)
    if code:
        return jsonify({'success': False, 'code': code, 'message': str(exc),
                        'details': getattr(exc, 'details', {}) or {}}), 400
    return jsonify({'success': False, 'code': 'ECOM_INTERNAL_ERROR',
                    'message': str(exc), 'details': {}}), 500


def _allowed_shop_ids():
    user = getattr(g, 'current_user', None) or {}
    if isinstance(user, dict):
        value = user.get('shop_ids') or user.get('allowed_shop_ids')
        if value:
            return [as_int(x) for x in value if as_int(x)]
    return None


def _ensure_permission(code: str):
    try:
        from meta.services.auth_middleware import is_self_service
        if is_self_service():
            return None
    except Exception:  # noqa: BLE001
        pass
    user = getattr(g, 'current_user', None)
    if not evaluate_code(user, code):
        return error_response('您没有执行该操作的权限', error_code='forbidden',
                              status=403,
                              details={'required_permission': code})
    return None


# ------------------------------------------------------------------ 店铺
@ecommerce_bp.route('/channel-shops', methods=['GET'])
@require_permission('channel_shop:read')
def list_channel_shops():
    try:
        items = ChannelShopService(_ds()).list_shops(
            channel_code=request.args.get('channel_code') or None,
            status=request.args.get('status') or None,
            allowed_shop_ids=_allowed_shop_ids())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


@ecommerce_bp.route('/channel-shops', methods=['POST'])
@require_permission('channel_shop:create')
def create_channel_shop():
    try:
        record = ChannelShopService(_ds()).create_shop(_body(), _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record}), 201


@ecommerce_bp.route('/channel-shops/<int:shop_id>', methods=['GET'])
@require_permission('channel_shop:read')
def get_channel_shop(shop_id: int):
    try:
        record = ChannelShopService(_ds()).get_shop(shop_id)
        allowed = _allowed_shop_ids()
        if allowed is not None and shop_id not in allowed:
            return jsonify({'success': False, 'code': 'CHANNEL_SHOP_SCOPE_DENIED',
                            'message': '跨店访问被拒绝', 'details': {}}), 403
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


@ecommerce_bp.route('/channel-shops/<int:shop_id>', methods=['PUT'])
@require_permission('channel_shop:update')
def update_channel_shop(shop_id: int):
    try:
        record = ChannelShopService(_ds()).update_shop(
            shop_id, _body(), _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


@ecommerce_bp.route('/channel-shops/<int:shop_id>/actions/<action>',
                    methods=['POST'])
@login_required
def act_channel_shop(shop_id: int, action: str):
    action = str(action or '').strip().lower()
    denied = _ensure_permission('channel_shop:update')
    if denied is not None:
        return denied
    body = _body()
    try:
        record = ChannelShopService(_ds()).transition(
            shop_id, action, _actor(),
            token_expires_at=body.get('token_expires_at'))
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


# ------------------------------------------------------------------ 入站 / 原始单
@ecommerce_bp.route('/inbound', methods=['POST'])
@require_permission('channel_inbound_event:create')
def receive_inbound():
    body = _body()
    try:
        result = ChannelIngestService(_ds()).receive_event(
            shop_id=as_int(body.get('shop_id')),
            event_type=body.get('event_type'),
            payload=body.get('payload'),
            external_event_id=body.get('external_event_id'),
            occurred_at=body.get('occurred_at'),
            payload_hash=body.get('payload_hash'),
            actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result}), 201


@ecommerce_bp.route('/inbound-events', methods=['GET'])
@require_permission('channel_inbound_event:read')
def list_inbound_events():
    try:
        items = ChannelIngestService(_ds()).list_events(
            shop_id=as_int(request.args.get('shop_id')) or None,
            status=request.args.get('status') or None,
            event_type=request.args.get('event_type') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


@ecommerce_bp.route('/inbound-events/<int:event_id>/process', methods=['POST'])
@require_permission('channel_inbound_event:update')
def process_inbound_event(event_id: int):
    try:
        result = ChannelIngestService(_ds()).process_event(
            event_id, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/order-raw', methods=['GET'])
@require_permission('channel_order_raw:read')
def list_order_raw():
    try:
        items = ChannelIngestService(_ds()).list_raws(
            shop_id=as_int(request.args.get('shop_id')) or None,
            parse_status=request.args.get('parse_status') or None,
            latest_only=request.args.get('latest_only') in ('1', 'true', 'True'))
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


@ecommerce_bp.route('/order-raw/append', methods=['POST'])
@require_permission('channel_order_raw:create')
def append_order_raw():
    body = _body()
    try:
        result = ChannelIngestService(_ds()).append_raw(
            shop_id=as_int(body.get('shop_id')),
            raw_type=body.get('raw_type') or 'order',
            external_order_no=body.get('external_order_no'),
            raw_payload=body.get('raw_payload'),
            external_status=body.get('external_status'),
            fetch_batch_no=body.get('fetch_batch_no'),
            actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result}), 201


@ecommerce_bp.route('/order-raw/<int:raw_id>/map', methods=['POST'])
@require_permission('channel_order_raw:update')
def map_order_raw(raw_id: int):
    try:
        result = ChannelOrderMapService(_ds()).map_raw(raw_id, _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ------------------------------------------------------------------ 货品映射
@ecommerce_bp.route('/channel-listings', methods=['GET'])
@require_permission('channel_listing:read')
def list_channel_listings():
    try:
        items = ChannelListingService(_ds()).list_listings(
            shop_id=as_int(request.args.get('shop_id')) or None,
            mapping_status=request.args.get('mapping_status') or None,
            sync_status=request.args.get('sync_status') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


@ecommerce_bp.route('/channel-listings', methods=['POST'])
@require_permission('channel_listing:create')
def create_channel_listing():
    try:
        record = ChannelListingService(_ds()).create_listing(
            _body(), _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record}), 201


@ecommerce_bp.route('/channel-listings/<int:listing_id>', methods=['PUT'])
@require_permission('channel_listing:update')
def update_channel_listing(listing_id: int):
    try:
        record = ChannelListingService(_ds()).update_listing(
            listing_id, _body(), _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


# ------------------------------------------------------------------ 停发配置
@ecommerce_bp.route('/delivery-restrictions', methods=['GET'])
@require_permission('delivery_restriction:read')
def list_delivery_restrictions():
    try:
        items = DeliveryRestrictionService(_ds()).list_restrictions(
            status=request.args.get('status') or None,
            restriction_type=request.args.get('restriction_type') or None,
            region_code=request.args.get('region_code') or None,
            carrier_id=as_int(request.args.get('carrier_id')) or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


@ecommerce_bp.route('/delivery-restrictions', methods=['POST'])
@require_permission('delivery_restriction:create')
def create_delivery_restriction():
    try:
        record = DeliveryRestrictionService(_ds()).create_restriction(
            _body(), _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record}), 201


@ecommerce_bp.route('/delivery-restrictions/<int:restriction_id>',
                    methods=['GET'])
@require_permission('delivery_restriction:read')
def get_delivery_restriction(restriction_id: int):
    try:
        record = DeliveryRestrictionService(_ds()).get_restriction(
            restriction_id)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


@ecommerce_bp.route('/delivery-restrictions/<int:restriction_id>',
                    methods=['PUT'])
@require_permission('delivery_restriction:update')
def update_delivery_restriction(restriction_id: int):
    try:
        record = DeliveryRestrictionService(_ds()).update_restriction(
            restriction_id, _body(), _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


@ecommerce_bp.route('/delivery-restrictions/<int:restriction_id>/cancel',
                    methods=['POST'])
@require_permission('delivery_restriction:cancel')
def cancel_delivery_restriction(restriction_id: int):
    try:
        record = DeliveryRestrictionService(_ds()).cancel_restriction(
            restriction_id, _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


# ------------------------------------------------------------------ 审单/拆合/指标
@ecommerce_bp.route('/orders/<int:order_id>/review', methods=['POST'])
@require_permission('sales_order:update')
def review_channel_order(order_id: int):
    body = _body()
    try:
        result = ChannelRuleService(_ds()).review_order(
            order_id, context=body.get('context') or body,
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    validation = result.get('validation') or {}
    if validation and str(validation.get('status')) != 'allowed':
        if str(validation.get('status')) == 'rejected':
            code = 'VALIDATION_REJECTED'
        elif str(validation.get('error_code')) == 'RULE_FIELD_MISSING':
            code = 'RULE_FIELD_MISSING'
        else:
            code = 'VALIDATION_HOLD'
        return error_response(
            '订单预占前资格校验未通过', error_code=code, status=409,
            details=validation)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/orders/<int:order_id>/fulfillment-plan',
                    methods=['POST'])
@require_permission('sales_order:update')
def plan_channel_order_fulfillment(order_id: int):
    body = _body()
    try:
        result = ChannelRuleService(_ds()).plan_fulfillment(
            order_id, context=body.get('context') or body,
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/orders/<int:order_id>/release-hold', methods=['POST'])
@require_permission('sales_order:update')
def release_channel_order_hold(order_id: int):
    body = _body()
    try:
        result = ChannelRuleService(_ds()).release_hold(
            order_id, actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/metrics/review', methods=['GET'])
@require_permission('sales_order:read')
def ecommerce_review_metrics():
    try:
        data = ChannelRuleService(_ds()).review_stats(
            shop_id=as_int(request.args.get('shop_id')) or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': data})


# ------------------------------------------------------------------ 面单/发货/轨迹
@ecommerce_bp.route('/channel-shops/<int:shop_id>/capabilities', methods=['GET'])
@require_permission('channel_shop:read')
def get_channel_shop_capabilities(shop_id: int):
    try:
        record = ChannelWaybillService(_ds()).capabilities(shop_id)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


@ecommerce_bp.route('/orders/<int:order_id>/waybills', methods=['POST'])
@require_permission('sales_order:update')
def request_channel_waybill(order_id: int):
    body = _body()
    try:
        result = ChannelWaybillService(_ds()).request_waybill(
            order_id, payload=body.get('waybill') or body,
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/orders/<int:order_id>/waybills/printed',
                    methods=['POST'])
@require_permission('sales_order:update')
def mark_channel_waybill_printed(order_id: int):
    body = _body()
    try:
        result = ChannelWaybillService(_ds()).mark_printed(
            order_id, body.get('shipment_no'), printer=body.get('printer'),
            copies=body.get('copies') or 1, actor=_actor(),
            moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/orders/<int:order_id>/shipments', methods=['POST'])
@require_permission('sales_order:update')
def ship_channel_order_shipments(order_id: int):
    body = _body()
    try:
        result = ChannelWaybillService(_ds()).ship_shipments(
            order_id, shipments=body.get('shipments') or body.get('shipment'),
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/shipments/check-deadlines', methods=['POST'])
@require_permission('sales_order:update')
def check_channel_shipment_deadlines():
    body = _body()
    try:
        result = ChannelWaybillService(_ds()).check_shipment_deadlines(
            moment=body.get('now') or None,
            warning_hours=body.get('warning_hours') or 2)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/orders/<int:order_id>/tracking/pull', methods=['POST'])
@require_permission('sales_order:update')
def pull_channel_order_tracking(order_id: int):
    body = _body()
    try:
        result = ChannelWaybillService(_ds()).pull_tracking(
            order_id, shipment_no=body.get('shipment_no'),
            tracking_events=body.get('tracking_events'),
            actor=_actor(), moment=body.get('now') or None,
            stalled_hours=body.get('stalled_hours') or 72)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/orders/<int:order_id>/privacy-numbers/refresh',
                    methods=['POST'])
@require_permission('sales_order:update')
def refresh_channel_privacy_number(order_id: int):
    body = _body()
    try:
        result = ChannelWaybillService(_ds()).refresh_privacy_number(
            order_id, body.get('shipment_no'),
            privacy_number_ref=body.get('privacy_number_ref'),
            expires_at=body.get('expires_at'),
            force=bool(body.get('force')),
            new_expires_at=body.get('new_expires_at'),
            actor=_actor(), moment=body.get('now') or None,
            within_hours=body.get('within_hours') or 24)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/fulfillment-risks/audit', methods=['POST'])
@require_permission('sales_order:update')
def audit_channel_fulfillment_risks():
    body = _body()
    try:
        result = ChannelWaybillService(_ds()).audit_fulfillment_risks(
            moment=body.get('now') or None,
            collect_hours=body.get('collect_hours') or 24,
            stalled_hours=body.get('stalled_hours') or 72)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ------------------------------------------------------------------ 取消/改址/缺货
@ecommerce_bp.route('/orders/<int:order_id>/cancel', methods=['POST'])
@require_permission('sales_order:update')
def cancel_channel_order(order_id: int):
    body = _body()
    try:
        result = ChannelOrderChangeService(_ds()).cancel_order(
            order_id,
            reason_code=body.get('reason_code') or 'PLATFORM_CANCEL',
            reason=body.get('reason'),
            source=body.get('source') or 'platform',
            notify_platform=bool(body.get('notify_platform', True)),
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/orders/<int:order_id>/address-change',
                    methods=['POST'])
@require_permission('sales_order:update')
def change_channel_order_address(order_id: int):
    body = _body()
    try:
        result = ChannelOrderChangeService(_ds()).request_address_change(
            order_id,
            changes=body.get('changes') or body.get('fields') or {},
            delivery_id=body.get('delivery_id'),
            reason_code=body.get('reason_code') or 'reroute',
            external_ref_no=body.get('external_ref_no'),
            external_status=body.get('external_status'),
            fee_amount=body.get('fee_amount'),
            currency=body.get('currency'),
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/orders/<int:order_id>/shortage', methods=['POST'])
@require_permission('sales_order:update')
def handle_channel_order_shortage(order_id: int):
    body = _body()
    try:
        result = ChannelOrderChangeService(_ds()).handle_shortage(
            order_id,
            fulfillment_line_id=body.get('fulfillment_line_id'),
            short_qty=body.get('short_qty'),
            reason=body.get('reason') or 'out_of_stock',
            evidence=body.get('evidence'),
            strategy=body.get('strategy'),
            substitute_item_id=body.get('substitute_item_id'),
            consent=body.get('consent'),
            approved=body.get('approved'),
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@ecommerce_bp.route('/change-requests/<int:change_request_id>/carrier-result',
                    methods=['POST'])
@require_permission('sales_order:update')
def record_channel_change_carrier_result(change_request_id: int):
    body = _body()
    try:
        result = ChannelOrderChangeService(_ds()).record_change_result(
            change_request_id,
            external_ref_no=body.get('external_ref_no'),
            external_status=body.get('external_status'),
            fee_amount=body.get('fee_amount'),
            currency=body.get('currency'),
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ------------------------------------------------------------------ 只读读模型
@ecommerce_bp.route('/orders', methods=['GET'])
@require_permission('channel_order_ext:read')
def ecommerce_orders():
    """deprecated: 兼容旧读模型入口，委托 OmniReadModelService。

    下线计划：调用方迁到全渠道读模型接口后，在下一 minor 版本移除本路由。
    """
    try:
        items = ChannelExceptionService(_ds()).orders(
            shop_id=as_int(request.args.get('shop_id')) or None,
            limit=as_int(request.args.get('limit'), 100) or 100,
            allowed_shop_ids=_allowed_shop_ids())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


@ecommerce_bp.route('/exceptions', methods=['GET'])
@require_permission('channel_order_raw:read')
def ecommerce_exceptions():
    """deprecated: 兼容旧异常队列入口，委托 OmniReadModelService。

    下线计划：调用方迁到全渠道异常中心接口后，在下一 minor 版本移除本路由。
    """
    try:
        items = ChannelExceptionService(_ds()).exceptions(
            shop_id=as_int(request.args.get('shop_id')) or None,
            limit=as_int(request.args.get('limit'), 100) or 100,
            allowed_shop_ids=_allowed_shop_ids())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


from meta.api.ecommerce_p2_routes import (  # noqa: E402
    register_ecommerce_p2_routes,
)
from meta.api.ecommerce_c4_routes import (  # noqa: E402
    register_ecommerce_c4_routes,
)

register_ecommerce_p2_routes(ecommerce_bp)
register_ecommerce_c4_routes(ecommerce_bp)
