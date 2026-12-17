# -*- coding: utf-8 -*-
"""全渠道 D12（O1）API：门店履约档案 / 策略预览 / ATP / 锁生命周期。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §7.2（O1-T2/T3/T4）

路由（v1）:
  GET    /api/v1/omni/location-fulfillment-profiles
  POST   /api/v1/omni/location-fulfillment-profiles
  GET    /api/v1/omni/location-fulfillment-profiles/<id>
  PUT    /api/v1/omni/location-fulfillment-profiles/<id>
  POST   /api/v1/omni/location-fulfillment-profiles/<id>/actions/<action>
  GET    /api/v1/omni/inventory-policies/resolve
  POST   /api/v1/omni/inventory-policies/refresh
  POST   /api/v1/omni/inventory-policies/reconcile
  GET    /api/v1/omni/atp
  POST   /api/v1/omni/atp/query   (+ 兼容别名 POST /api/omni/atp/query)
  POST   /api/v1/omni/locks/soft
  POST   /api/v1/omni/locks/<id>/convert-to-hard
  POST   /api/v1/omni/locks/<id>/cancel
  POST   /api/v1/omni/locks/expire
  POST   /api/v1/omni/rules/evaluate
"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from meta.api._response_contract import error_response
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.core.permission_gate import evaluate_code
from meta.services.auth_middleware import login_required, require_permission
from meta.services.omni_atp_service import OmniAtpService
from meta.services.omni_common import OmniError, as_int
from meta.services.omni_order_flow_service import OmniOrderFlowService
from meta.services.omni_order_rule_service import OmniOrderRuleService
from meta.services.omni_policy_service import OmniPolicyService
from meta.services.omni_pickup_service import OmniPickupService
from meta.services.omni_promise_service import OmniPromiseService
from meta.services.omni_kpi_service import OmniKpiService
from meta.services.omni_profile_service import OmniProfileService
from meta.services.omni_read_model_service import OmniReadModelService
from meta.services.omni_routing_service import OmniRoutingService
from meta.services.omni_store_fulfillment_service import (
    OmniStoreFulfillmentService,
)

omni_bp = Blueprint('omni', __name__, url_prefix='/api/v1/omni')
omni_compat_bp = Blueprint('omni_compat', __name__, url_prefix='/api/omni')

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


def _allowed_org_ids():
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return None
    for key in ('data_scope_org_ids', 'manageable_org_ids', 'org_ids'):
        value = user.get(key)
        if value:
            return [as_int(item) for item in value if as_int(item)]
    return None


def _body() -> dict:
    return request.get_json(silent=True) or {}


def _fail(exc):
    if isinstance(exc, OmniError):
        return jsonify(exc.to_dict()), exc.http_status
    code = getattr(exc, 'code', None)
    if code:
        return jsonify({'success': False, 'code': code,
                        'message': str(exc),
                        'details': getattr(exc, 'details', {}) or {}}), 400
    return jsonify({'success': False, 'code': 'OMNI_INTERNAL_ERROR',
                    'message': str(exc), 'details': {}}), 500


def _allowed_location_ids():
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return None
    for key in ('data_scope_location_ids', 'manageable_location_ids',
                'location_ids'):
        value = user.get(key)
        if value:
            return [as_int(item) for item in value if as_int(item)]
    return None


def _ensure_location_scope(location_id: int):
    """门店工作台数据范围：显式门店范围或组织范围校验。"""
    loc_id = as_int(location_id)
    org_ids = _allowed_org_ids()
    loc_ids = _allowed_location_ids()
    if org_ids is None and loc_ids is None:
        return None
    if loc_ids is not None and loc_id not in loc_ids:
        return error_response(
            '无权访问该门店数据', error_code='OMNI_DATA_SCOPE_DENIED',
            status=403, details={'location_id': loc_id})
    if org_ids is not None:
        try:
            found = _ds().query(
                'SELECT org_id FROM locations WHERE id = ?', [loc_id]) or []
        except Exception:  # noqa: BLE001
            found = []
        org_id = as_int(found[0].get('org_id')) if found else 0
        if org_id and org_id not in org_ids:
            return error_response(
                '无权访问该门店数据', error_code='OMNI_DATA_SCOPE_DENIED',
                status=403, details={'location_id': loc_id,
                                     'org_id': org_id})
    return None


def _is_self_service() -> bool:
    try:
        from meta.services.auth_middleware import is_self_service
        return bool(is_self_service())
    except Exception:  # noqa: BLE001
        return False


def _ensure_permission(code: str):
    if _is_self_service():
        return None
    if not evaluate_code(getattr(g, 'current_user', None), code):
        return error_response(
            '您没有执行该操作的权限', error_code='forbidden', status=403,
            details={'required_permission': code})
    return None


# ----------------------------------------------------------------------
# 门店履约档案
# ----------------------------------------------------------------------
@omni_bp.route('/location-fulfillment-profiles', methods=['GET'])
@require_permission('location_fulfillment_profile:read')
def list_fulfillment_profiles():
    try:
        items = OmniProfileService(_ds()).list_profiles(
            org_id=as_int(request.args.get('org_id')) or None,
            location_id=as_int(request.args.get('location_id')) or None,
            status=request.args.get('status') or None,
            share_policy=request.args.get('share_policy') or None,
            allowed_org_ids=_allowed_org_ids())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


@omni_bp.route('/location-fulfillment-profiles', methods=['POST'])
@require_permission('location_fulfillment_profile:create')
def create_fulfillment_profile():
    try:
        record = OmniProfileService(_ds()).create_profile(
            _body(), actor=_actor(), allowed_org_ids=_allowed_org_ids())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record}), 201


@omni_bp.route('/location-fulfillment-profiles/<int:profile_id>', methods=['GET'])
@require_permission('location_fulfillment_profile:read')
def get_fulfillment_profile(profile_id: int):
    try:
        record = OmniProfileService(_ds()).get_profile(
            profile_id, allowed_org_ids=_allowed_org_ids())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


@omni_bp.route('/location-fulfillment-profiles/<int:profile_id>', methods=['PUT'])
@require_permission('location_fulfillment_profile:update')
def update_fulfillment_profile(profile_id: int):
    try:
        record = OmniProfileService(_ds()).update_profile(
            profile_id, _body(), actor=_actor(),
            allowed_org_ids=_allowed_org_ids())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


@omni_bp.route('/location-fulfillment-profiles/<int:profile_id>/actions/<action>',
               methods=['POST'])
@login_required
def act_fulfillment_profile(profile_id: int, action: str):
    action = str(action or '').strip().lower()
    permission = 'location_fulfillment_profile:%s' % action
    denied = _ensure_permission(permission)
    if denied is not None:
        return denied
    body = _body()
    try:
        record = OmniProfileService(_ds()).transition(
            profile_id, action,
            reason=body.get('pause_reason') or body.get('reason'),
            actor=_actor(), allowed_org_ids=_allowed_org_ids())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


def _actor():
    user = getattr(g, 'current_user', None) or {}
    if isinstance(user, dict):
        return (user.get('username') or user.get('user_id') or
                user.get('id') or 'system')
    return 'system'


# ----------------------------------------------------------------------
# 策略预览 / 刷新 / 对账
# ----------------------------------------------------------------------
@omni_bp.route('/inventory-policies/resolve', methods=['GET'])
@require_permission('inventory_policy:read')
def resolve_inventory_policy():
    try:
        args = request.args
        result = OmniPolicyService(_ds()).resolve_policy(
            channel=args.get('channel') or 'all',
            location_id=as_int(args.get('location_id')) or None,
            item_id=as_int(args.get('item_id')) or None,
            category_id=as_int(args.get('category_id')) or None,
            location_group_ids=[
                as_int(x) for x in (args.get('location_group_ids') or '').split(',')
                if as_int(x)],
            on_date=args.get('on_date') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/inventory-policies/refresh', methods=['POST'])
@require_permission('inventory_policy:update')
def refresh_inventory_buffers():
    body = _body()
    try:
        result = OmniPolicyService(_ds()).refresh_buffers(
            org_id=as_int(body.get('org_id')) or None,
            location_id=as_int(body.get('location_id')),
            item_id=as_int(body.get('item_id')),
            channel=body.get('channel') or 'retail',
            uom_id=as_int(body.get('uom_id')) or None,
            avg_daily_sales=body.get('avg_daily_sales'),
            on_date=body.get('on_date'),
            actor=_actor(), trigger='api')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/inventory-policies/reconcile', methods=['POST'])
@require_permission('inventory_policy:update')
def reconcile_inventory_buffers():
    body = _body()
    try:
        result = OmniPolicyService(_ds()).reconcile_reservations(
            location_ids=body.get('location_ids'),
            item_ids=body.get('item_ids'),
            channel=body.get('channel') or 'retail',
            on_date=body.get('on_date'),
            dry_run=bool(body.get('dry_run')),
            actor=_actor(), trigger='api')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ----------------------------------------------------------------------
# ATP 查询 / 批量 / 实时校验
# ----------------------------------------------------------------------
def _listing_override_from(source: dict) -> dict:
    keys = ('safety_stock_buffer', 'off_shelf_threshold', 'stock_sync_mode',
            'virtual_stock_qty', 'fixed_virtual_approval_id',
            'fixed_virtual_approval_approved', 'is_pre_sale', 'is_presale',
            'approval_valid')
    result = {}
    for key in keys:
        if key in source and source.get(key) not in (None, ''):
            result[key] = source.get(key)
    return result or None


@omni_bp.route('/atp', methods=['GET'])
@login_required
def get_atp():
    try:
        args = request.args
        listing = _listing_override_from(args)
        result = OmniAtpService(_ds()).compute_atp(
            location_id=as_int(args.get('location_id')),
            item_id=as_int(args.get('item_id')),
            channel=args.get('channel') or 'retail',
            uom_id=as_int(args.get('uom_id')) or None,
            category_id=as_int(args.get('category_id')) or None,
            listing_override=listing,
            on_date=args.get('on_date') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/atp/query', methods=['POST'])
@login_required
def query_atp():
    return _query_atp_impl()


@omni_compat_bp.route('/atp/query', methods=['POST'])
@login_required
def query_atp_compat():
    return _query_atp_impl()


def _query_atp_impl():
    body = _body()
    try:
        service = OmniAtpService(_ds())
        listing = body.get('listing_override')
        if listing is None:
            listing = _listing_override_from(body)
        common = {
            'channel': body.get('channel') or 'retail',
            'uom_id': as_int(body.get('uom_id')) or None,
            'category_id': as_int(body.get('category_id')) or None,
            'listing_override': listing,
            'on_date': body.get('on_date') or None,
        }
        if body.get('qty') is not None and body.get('location_id') \
                and body.get('item_id'):
            result = service.check_availability(
                as_int(body.get('location_id')), as_int(body.get('item_id')),
                body.get('qty'), **common)
            return jsonify({'success': True, 'data': result})
        items = body.get('items') or []
        if items:
            results = service.query(items, **common)
        else:
            results = [service.compute_atp(
                location_id=as_int(body.get('location_id')),
                item_id=as_int(body.get('item_id')), **common)]
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': results,
                                              'total': len(results)}})


# ----------------------------------------------------------------------
# 锁生命周期
# ----------------------------------------------------------------------
@omni_bp.route('/locks/soft', methods=['POST'])
@login_required
def create_soft_lock():
    body = _body()
    try:
        result = OmniAtpService(_ds()).create_soft_lock(
            location_id=as_int(body.get('location_id')),
            item_id=as_int(body.get('item_id')),
            qty=body.get('qty'),
            org_id=as_int(body.get('org_id')) or None,
            uom_id=as_int(body.get('uom_id')) or None,
            channel=body.get('channel') or 'retail',
            order_id=as_int(body.get('order_id')) or None,
            line_id=as_int(body.get('line_id')) or None,
            reservation_key=body.get('reservation_key'),
            ttl_minutes=as_int(body.get('ttl_minutes')) or None,
            batch_id=as_int(body.get('batch_id')) or None,
            category_id=as_int(body.get('category_id')) or None,
            listing_override=body.get('listing_override'),
            actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result}), 201


@omni_bp.route('/locks/<int:reservation_id>/convert-to-hard', methods=['POST'])
@login_required
def convert_soft_lock(reservation_id: int):
    body = _body()
    try:
        result = OmniAtpService(_ds()).convert_soft_to_hard(
            reservation_id,
            fulfillment_line_id=as_int(body.get('fulfillment_line_id')) or None,
            reservation_key=body.get('reservation_key'),
            actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/locks/<int:reservation_id>/cancel', methods=['POST'])
@login_required
def cancel_lock(reservation_id: int):
    body = _body()
    try:
        result = OmniAtpService(_ds()).cancel_lock(
            reservation_id, reason=body.get('reason') or 'cancelled')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/locks/expire', methods=['POST'])
@login_required
def expire_soft_locks():
    body = _body()
    try:
        result = OmniAtpService(_ds()).expire_soft_locks(
            moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ----------------------------------------------------------------------
# 规则评估（解释预览）
# ----------------------------------------------------------------------
@omni_bp.route('/routing/preview', methods=['POST'])
@require_permission('order_processing_rule:read')
def routing_preview():
    return _routing_impl(commit=False)


@omni_bp.route('/routing/decide', methods=['POST'])
@require_permission('order_processing_rule:update')
def routing_decide():
    return _routing_impl(commit=True)


@omni_compat_bp.route('/routing/preview', methods=['POST'])
@require_permission('order_processing_rule:read')
def routing_preview_compat():
    return _routing_impl(commit=False)


@omni_compat_bp.route('/routing/decide', methods=['POST'])
@require_permission('order_processing_rule:update')
def routing_decide_compat():
    return _routing_impl(commit=True)


def _routing_impl(commit: bool):
    body = _body()
    order = body.get('order') or {}
    if body.get('delivery_mode') and not order.get('delivery_mode'):
        order['delivery_mode'] = body.get('delivery_mode')
    lines = body.get('lines') or []
    options = dict(body.get('options') or {})
    for key in ('force_location_id', 'dry_run', 'preview'):
        if key in body and key not in options:
            options[key] = body.get(key)
    force_location_id = as_int(options.get('force_location_id'))
    if force_location_id:
        denied = _ensure_location_scope(force_location_id)
        if denied is not None:
            return denied
    allowed_locations = _allowed_location_ids()
    if allowed_locations is not None:
        options['allowed_location_ids'] = allowed_locations
    try:
        service = OmniRoutingService(_ds())
        result = service.decide(order, lines, options=options) if commit \
            else service.preview(order, lines, options=options)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ----------------------------------------------------------------------
# O2-T3 自提 / 时段 / 门店工作台
# ----------------------------------------------------------------------
@omni_bp.route('/pickup/stores/query', methods=['POST'])
@omni_compat_bp.route('/pickup/stores/query', methods=['POST'])
@require_permission('sales_order:read')
def pickup_query_stores():
    body = _body()
    try:
        items = OmniPickupService(_ds()).query_stores(
            items=body.get('items') or [],
            distances=body.get('distances') or {},
            mode=body.get('mode') or 'pickup',
            limit=as_int(body.get('limit'), 20) or 20,
            day=body.get('day'))
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


@omni_bp.route('/pickup/slots', methods=['GET'])
@omni_compat_bp.route('/pickup/slots', methods=['GET'])
@require_permission('sales_order:read')
def pickup_query_slots():
    try:
        items = OmniPickupService(_ds()).query_slots(
            location_id=as_int(request.args.get('location_id')),
            day=request.args.get('day') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


@omni_bp.route('/pickup/slots/<int:slot_id>/reserve', methods=['POST'])
@omni_compat_bp.route('/pickup/slots/<int:slot_id>/reserve', methods=['POST'])
@require_permission('sales_order:update')
def pickup_reserve_slot(slot_id: int):
    body = _body()
    try:
        result = OmniPickupService(_ds()).reserve_slot(
            slot_id, as_int(body.get('qty'), 1) or 1,
            idempotency_key=body.get('idempotency_key') or
            request.headers.get('Idempotency-Key'),
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/pickup/slots/<int:slot_id>/release', methods=['POST'])
@omni_compat_bp.route('/pickup/slots/<int:slot_id>/release', methods=['POST'])
@require_permission('sales_order:update')
def pickup_release_slot(slot_id: int):
    body = _body()
    try:
        result = OmniPickupService(_ds()).release_slot(
            slot_id, as_int(body.get('qty'), 1) or 1,
            idempotency_key=body.get('idempotency_key') or
            request.headers.get('Idempotency-Key'),
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/pickup/slots/reserve', methods=['POST'])
@omni_compat_bp.route('/pickup/slots/reserve', methods=['POST'])
@require_permission('sales_order:update')
def pickup_reserve_slot_by_body():
    body = _body()
    try:
        result = OmniPickupService(_ds()).reserve_slot(
            as_int(body.get('slot_id')), as_int(body.get('qty'), 1) or 1,
            idempotency_key=body.get('idempotency_key') or
            request.headers.get('Idempotency-Key'),
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/pickup/slots/release', methods=['POST'])
@omni_compat_bp.route('/pickup/slots/release', methods=['POST'])
@require_permission('sales_order:update')
def pickup_release_slot_by_body():
    body = _body()
    try:
        result = OmniPickupService(_ds()).release_slot(
            as_int(body.get('slot_id')), as_int(body.get('qty'), 1) or 1,
            idempotency_key=body.get('idempotency_key') or
            request.headers.get('Idempotency-Key'),
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/pickup/slots/release-order', methods=['POST'])
@omni_compat_bp.route('/pickup/slots/release-order', methods=['POST'])
@require_permission('sales_order:update')
def pickup_release_order_slots():
    body = _body()
    try:
        result = OmniPickupService(_ds()).release_order_slots(
            as_int(body.get('order_id')),
            reason=body.get('reason') or 'order_cancelled',
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/pickup', methods=['POST'])
@omni_compat_bp.route('/pickup', methods=['POST'])
@require_permission('sales_order:update')
def pickup_create():
    body = _body()
    try:
        result = OmniPickupService(_ds()).create_pickup(
            fulfillment_order_id=as_int(body.get('fulfillment_order_id')),
            pickup_location_id=as_int(body.get('pickup_location_id')),
            lines=body.get('lines') or [],
            pickup_mode=body.get('pickup_mode') or 'in_store',
            authorized_pickup_name=body.get('authorized_pickup_name'),
            authorized_pickup_phone=body.get('authorized_pickup_phone'),
            keep_hours=as_int(body.get('keep_hours'), 72) or 72,
            actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result}), 201


@omni_bp.route('/pickup/<int:pickup_id>/ready', methods=['POST'])
@omni_compat_bp.route('/pickup/<int:pickup_id>/ready', methods=['POST'])
@require_permission('sales_order:update')
def pickup_mark_ready(pickup_id: int):
    body = _body()
    try:
        result = OmniPickupService(_ds()).mark_ready(
            pickup_id, keep_hours=as_int(body.get('keep_hours'), 72) or 72,
            actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/pickup/confirm', methods=['POST'])
@omni_compat_bp.route('/pickup/confirm', methods=['POST'])
@login_required
def pickup_confirm():
    denied = _ensure_permission('fulfillment_pickup:confirm')
    if denied is not None:
        return denied
    body = _body()
    try:
        result = OmniPickupService(_ds()).confirm_pickup(
            pickup_id=as_int(body.get('pickup_id')),
            pickup_code=body.get('pickup_code'),
            items=body.get('items') or [],
            idempotency_key=body.get('idempotency_key'),
            operator_id=body.get('operator_id') or _actor(),
            authorized_pickup_name=body.get('authorized_pickup_name'),
            authorized_pickup_phone=body.get('authorized_pickup_phone'))
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/pickup/<int:pickup_id>/curbside-checkin', methods=['POST'])
@omni_compat_bp.route('/pickup/<int:pickup_id>/curbside-checkin',
                      methods=['POST'])
@require_permission('fulfillment_pickup:confirm')
def pickup_curbside_checkin(pickup_id: int):
    body = _body()
    try:
        result = OmniPickupService(_ds()).checkin_curbside(
            pickup_id, idempotency_key=body.get('idempotency_key'),
            arrival_at=body.get('arrival_at'),
            parking_space_ref=body.get('parking_space_ref'),
            vehicle_plate_mask=body.get('vehicle_plate_mask'),
            operator_id=body.get('operator_id') or _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/pickup/curbside/checkin', methods=['POST'])
@omni_compat_bp.route('/pickup/curbside/checkin', methods=['POST'])
@require_permission('fulfillment_pickup:confirm')
def pickup_curbside_checkin_by_body():
    body = _body()
    try:
        result = OmniPickupService(_ds()).checkin_curbside(
            as_int(body.get('pickup_id')),
            idempotency_key=body.get('idempotency_key'),
            arrival_at=body.get('arrival_at'),
            parking_space_ref=body.get('parking_space_ref'),
            vehicle_plate_mask=body.get('vehicle_plate_mask'),
            operator_id=body.get('operator_id') or _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/pickup/expire', methods=['POST'])
@omni_compat_bp.route('/pickup/expire', methods=['POST'])
@require_permission('sales_order:update')
def pickup_expire():
    try:
        result = OmniPickupService(_ds()).expire_pickups(
            moment=_body().get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/store-workspace', methods=['GET'])
@omni_bp.route('/store/workspace', methods=['GET'])
@omni_compat_bp.route('/store-workspace', methods=['GET'])
@omni_compat_bp.route('/store/workspace', methods=['GET'])
@require_permission('task:read')
def store_workspace():
    location_id = as_int(request.args.get('location_id'))
    denied = _ensure_location_scope(location_id)
    if denied is not None:
        return denied
    try:
        result = OmniStoreFulfillmentService(_ds()).workspace(location_id)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ----------------------------------------------------------------------
# O2-T4 承诺重算 / 短拣替代 / 超时重派
# ----------------------------------------------------------------------
@omni_bp.route('/fulfillment/promises/recalc', methods=['POST'])
@omni_compat_bp.route('/fulfillment/promises/recalc', methods=['POST'])
@require_permission('order_processing_rule:update')
def promise_recalc():
    body = _body()
    try:
        result = OmniPromiseService(_ds()).recalculate_promises(
            fulfillment_line_ids=body.get('fulfillment_line_ids'),
            fulfillment_order_id=as_int(body.get('fulfillment_order_id'))
            or None,
            location_id=as_int(body.get('location_id')) or None,
            reason=body.get('reason') or 'atp_changed',
            moment=body.get('now') or None,
            order=body.get('order') or {})
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/fulfillment/short-picks', methods=['POST'])
@omni_compat_bp.route('/fulfillment/short-picks', methods=['POST'])
@require_permission('order_processing_rule:update')
def fulfillment_short_pick():
    body = _body()
    try:
        result = OmniPromiseService(_ds()).report_short_pick(
            fulfillment_line_id=as_int(body.get('fulfillment_line_id')),
            short_qty=body.get('short_qty'),
            reason=body.get('reason') or 'damaged',
            evidence=body.get('evidence') or {},
            actor=_actor(),
            moment=body.get('now') or None,
            strategy=body.get('strategy'),
            substitute_item_id=body.get('substitute_item_id'),
            consent=body.get('consent'),
            approved=body.get('approved'),
            order=body.get('order') or {})
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/fulfillment/redispatch', methods=['POST'])
@omni_compat_bp.route('/fulfillment/redispatch', methods=['POST'])
@require_permission('order_processing_rule:update')
def fulfillment_redispatch():
    body = _body()
    try:
        result = OmniPromiseService(_ds()).redispatch_overdue(
            moment=body.get('now') or None,
            location_id=as_int(body.get('location_id')) or None,
            actor=_actor(),
            order=body.get('order') or {})
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/rules/evaluate', methods=['POST'])
@require_permission('order_processing_rule:read')
def evaluate_rules():
    body = _body()
    try:
        result = OmniPolicyService(_ds()).evaluate_rules(
            rule_type=body.get('rule_type') or 'route',
            context=body.get('context') or {},
            channel=body.get('channel') or 'all',
            shop_id=as_int(body.get('shop_id')) or None,
            biz_object_type=body.get('biz_object_type') or 'sales_order',
            biz_object_id=body.get('biz_object_id') or 0,
            biz_line_id=body.get('biz_line_id'),
            trace_key=body.get('trace_key'),
            persist=bool(body.get('persist', True)),
            at=body.get('at'))
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/rules/explain', methods=['POST'])
@omni_compat_bp.route('/rules/explain', methods=['POST'])
@require_permission('order_processing_rule:read')
def explain_rules():
    body = _body()
    try:
        result = OmniPolicyService(_ds()).explain_rules(
            body.get('rule_type') or 'route',
            body.get('context') or {},
            channel=body.get('channel') or 'all',
            shop_id=as_int(body.get('shop_id')) or None,
            at=body.get('at') or body.get('now'))
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/rules', methods=['GET'])
@omni_compat_bp.route('/rules', methods=['GET'])
@require_permission('order_processing_rule:read')
def list_processing_rules():
    try:
        service = OmniPolicyService(_ds())
        items = service.list_rules(
            rule_type=request.args.get('rule_type') or None,
            channel=request.args.get('channel') or None,
            shop_id=as_int(request.args.get('shop_id')) or None,
            is_enabled=(None if request.args.get('is_enabled') is None
                        else request.args.get('is_enabled').lower()
                        in ('1', 'true', 'yes')))
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {'items': items,
                                              'total': len(items)}})


@omni_bp.route('/rules', methods=['POST'])
@omni_compat_bp.route('/rules', methods=['POST'])
@require_permission('order_processing_rule:create')
def create_processing_rule():
    try:
        record = OmniPolicyService(_ds()).create_rule(_body(), _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record}), 201


@omni_bp.route('/rules/<int:rule_id>', methods=['GET'])
@omni_compat_bp.route('/rules/<int:rule_id>', methods=['GET'])
@require_permission('order_processing_rule:read')
def get_processing_rule(rule_id: int):
    try:
        record = OmniPolicyService(_ds()).get_rule(rule_id)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


@omni_bp.route('/rules/<int:rule_id>', methods=['PUT'])
@omni_compat_bp.route('/rules/<int:rule_id>', methods=['PUT'])
@require_permission('order_processing_rule:update')
def update_processing_rule(rule_id: int):
    try:
        record = OmniPolicyService(_ds()).update_rule(
            rule_id, _body(), _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


@omni_bp.route('/rules/<int:rule_id>', methods=['DELETE'])
@omni_compat_bp.route('/rules/<int:rule_id>', methods=['DELETE'])
@require_permission('order_processing_rule:delete')
def delete_processing_rule(rule_id: int):
    try:
        result = OmniPolicyService(_ds()).delete_rule(rule_id, _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/rules/<int:rule_id>/toggle', methods=['POST'])
@omni_compat_bp.route('/rules/<int:rule_id>/toggle', methods=['POST'])
@require_permission('order_processing_rule:update')
def toggle_processing_rule(rule_id: int):
    body = _body()
    try:
        record = OmniPolicyService(_ds()).toggle_rule(
            rule_id, bool(body.get('is_enabled')),
            _actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': record})


# ----------------------------------------------------------------------
# O2-T5 订单自动路由 / 履约回传 / 全链路追踪
# ----------------------------------------------------------------------
@omni_bp.route('/orders/<int:sales_order_id>/intake', methods=['POST'])
@omni_compat_bp.route('/orders/<int:sales_order_id>/intake', methods=['POST'])
@require_permission('sales_order:update')
def intake_omni_order(sales_order_id: int):
    body = _body()
    try:
        result = OmniOrderFlowService(_ds()).intake_order(
            sales_order_id, context=body.get('context') or body,
            actor=_actor(), source=body.get('source'),
            operator_id=body.get('operator_id'))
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


@omni_bp.route('/orders/<int:sales_order_id>/validate', methods=['POST'])
@omni_compat_bp.route('/orders/<int:sales_order_id>/validate',
                      methods=['POST'])
@require_permission('sales_order:update')
def validate_omni_order(sales_order_id: int):
    body = _body()
    try:
        result = OmniOrderRuleService(_ds()).validate_order(
            sales_order_id, context=body.get('context') or body,
            actor=_actor(), moment=body.get('now') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    status = str(result.get('status') or 'allowed')
    if status == 'rejected':
        return error_response(
            '订单预占前资格校验拒绝', error_code='VALIDATION_REJECTED',
            status=409, details=result)
    if status != 'allowed':
        error_code = ('RULE_FIELD_MISSING'
                      if str(result.get('error_code')) == 'RULE_FIELD_MISSING'
                      else 'VALIDATION_HOLD')
        return error_response(
            '订单预占前资格校验挂起', error_code=error_code,
            status=409, details=result)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/orders/<int:sales_order_id>/view', methods=['GET'])
@omni_compat_bp.route('/orders/<int:sales_order_id>/view', methods=['GET'])
@require_permission('sales_order:read')
def view_omni_order(sales_order_id: int):
    try:
        result = OmniOrderFlowService(_ds()).order_trace(sales_order_id)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/orders/<int:sales_order_id>/shipping-context', methods=['GET'])
@omni_compat_bp.route('/orders/<int:sales_order_id>/shipping-context',
                     methods=['GET'])
@require_permission('sales_order:read')
def omni_order_shipping_context(sales_order_id: int):
    try:
        result = OmniOrderFlowService(_ds()).shipping_context(sales_order_id)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/orders/<int:sales_order_id>/shipments/report',
               methods=['POST'])
@omni_compat_bp.route('/orders/<int:sales_order_id>/shipments/report',
                      methods=['POST'])
@require_permission('sales_order:update')
def report_omni_shipment(sales_order_id: int):
    body = _body()
    try:
        result = OmniOrderFlowService(_ds()).report_shipment(
            sales_order_id, body.get('shipment') or body,
            idempotency_key=body.get('idempotency_key'),
            actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@omni_bp.route('/orders/<int:sales_order_id>/pickup-completed',
               methods=['POST'])
@omni_compat_bp.route('/orders/<int:sales_order_id>/pickup-completed',
                      methods=['POST'])
@require_permission('sales_order:update')
def report_omni_pickup_completed(sales_order_id: int):
    body = _body()
    try:
        result = OmniOrderFlowService(_ds()).report_pickup_completed(
            sales_order_id,
            pickup_id=as_int(body.get('pickup_id')) or None,
            idempotency_key=body.get('idempotency_key'),
            actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ----------------------------------------------------------------------
# 统一读模型（O4-T5）：订单视图 / 会员客户 / KPI / 门店表现 / 客服工作台
# ----------------------------------------------------------------------
def _allowed_shop_ids():
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return None
    for key in ('data_scope_shop_ids', 'manageable_shop_ids', 'shop_ids',
                'data_scope_channel_shop_ids'):
        value = user.get(key)
        if value:
            return [as_int(item) for item in value if as_int(item)]
    loc_ids = _allowed_location_ids()
    if loc_ids is not None:
        try:
            places = ', '.join('?' for _ in loc_ids)
            found = _ds().query(
                'SELECT id FROM channel_shops WHERE default_location_id IN '
                '(%s)' % places, list(loc_ids)) or []
            return [as_int(row.get('id')) for row in found if as_int(row.get('id'))]
        except Exception:  # noqa: BLE001
            return []
    return None


def _has_cross_store_permission() -> bool:
    return bool(evaluate_code(getattr(g, 'current_user', None),
                              'omni_order:cross_store_read'))


def _audit_cross_store_read(query_args: dict, result_count: int) -> None:
    try:
        from meta.services.channel_common import write_audit
        write_audit(_ds(), 'omni_order_view', 0,
                    'omni_order_cross_store_read', actor=_actor(),
                    extra={'query': dict(query_args or {}),
                           'result_count': result_count})
    except Exception:  # noqa: BLE001 - 审计失败不阻断只读查询
        pass


@omni_bp.route('/orders', methods=['GET'])
@omni_compat_bp.route('/orders', methods=['GET'])
@require_permission('omni_order:read')
def list_omni_order_view():
    args = request.args
    shop_id = as_int(args.get('shop_id')) or None
    store_id = as_int(args.get('store_id')) or None
    location_id = as_int(args.get('location_id')) or None
    cross = _has_cross_store_permission()
    allowed_shops = _allowed_shop_ids()
    allowed_locations = _allowed_location_ids()
    if not cross:
        if location_id:
            denied = _ensure_location_scope(location_id)
            if denied is not None:
                return denied
        if shop_id and allowed_shops is not None \
                and shop_id not in allowed_shops:
            return error_response('无权访问该店铺订单',
                                  error_code='OMNI_DATA_SCOPE_DENIED',
                                  status=403,
                                  details={'shop_id': shop_id})
    query_scope = {key: args.get(key) for key in (
        'shop_id', 'store_id', 'location_id', 'channel', 'source_type',
        'member_ref', 'keyword', 'q', 'status', 'limit') if args.get(key)}
    keyword = args.get('keyword') or args.get('q') or None
    limit = as_int(args.get('limit')) or 100
    try:
        items = OmniReadModelService(_ds()).order_view(
            shop_id=shop_id, store_id=store_id, location_id=location_id,
            channel=args.get('channel') or None,
            source_type=args.get('source_type') or None,
            member_ref=args.get('member_ref') or None,
            keyword=keyword or None,
            status=args.get('status') or None,
            limit=limit,
            allowed_shop_ids=None if cross else allowed_shops,
            allowed_location_ids=None if cross else allowed_locations)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    cross_query = cross and bool(
        query_scope or args.get('cross_store') in ('1', 'true', 'yes'))
    if cross_query:
        _audit_cross_store_read(query_scope, len(items))
    return jsonify({'success': True, 'data': {
        'items': items, 'total': len(items), 'read_only': True,
        'view_id_rule': {
            'sales_order': 'sales_order:{id}',
            'pos': 'retail_tx:{id}',
        },
    }})


@omni_bp.route('/orders/sources', methods=['GET'])
@omni_compat_bp.route('/orders/sources', methods=['GET'])
@require_permission('omni_order:read')
def omni_read_model_sources():
    return jsonify({'success': True, 'data': {
        'order': OmniReadModelService.sources(),
        'customer': OmniReadModelService.customer_sources(),
        'store_performance': OmniReadModelService.store_performance_sources(),
    }})


@omni_bp.route('/customers', methods=['GET'])
@omni_compat_bp.route('/customers', methods=['GET'])
@require_permission('member_account:read')
def list_omni_customers():
    args = request.args
    try:
        items = OmniReadModelService(_ds()).customers(
            keyword=args.get('keyword') or args.get('q') or None,
            status=args.get('status') or None,
            tier_id=as_int(args.get('tier_id')) or None,
            limit=as_int(args.get('limit')) or 100)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {
        'items': items, 'total': len(items), 'masked': True,
        'no_second_truth': True,
    }})


@omni_bp.route('/kpi', methods=['GET'])
@omni_compat_bp.route('/kpi', methods=['GET'])
@require_permission('omni_kpi:read')
def get_omni_kpi():
    args = request.args
    generate = str(args.get('generate_tasks', '1')).lower() not in (
        '0', 'false', 'no')
    try:
        snapshot = OmniKpiService(_ds()).snapshot(
            limit=as_int(args.get('limit')) or 500,
            generate_tasks=generate,
            metric_date=args.get('metric_date') or None,
            actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': snapshot})


@omni_bp.route('/store/performance', methods=['GET'])
@omni_compat_bp.route('/store/performance', methods=['GET'])
@require_permission('omni_kpi:read')
def get_store_performance():
    args = request.args
    location_id = as_int(args.get('location_id')) or None
    if location_id:
        denied = _ensure_location_scope(location_id)
        if denied is not None:
            return denied
    try:
        items = OmniReadModelService(_ds()).store_performance(
            location_id=location_id,
            allowed_location_ids=_allowed_location_ids(),
            limit=as_int(args.get('limit')) or 200)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {
        'items': items, 'total': len(items),
        'settlement_included': False,
    }})


@omni_bp.route('/service/workspace', methods=['GET'])
@omni_compat_bp.route('/service/workspace', methods=['GET'])
@require_permission('omni_order:read')
def get_service_workspace():
    args = request.args
    try:
        items = OmniReadModelService(_ds()).service_workspace(
            limit=as_int(args.get('limit')) or 50,
            allowed_shop_ids=_allowed_shop_ids(),
            status=args.get('status') or None)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': {
        'items': items, 'total': len(items), 'read_only': True,
    }})
