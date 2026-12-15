# -*- coding: utf-8 -*-
"""零售 D11 · 门店只读端点（R1.5 / R2）。

用途：
  · ``GET /api/v1/retail/stores/<id>``：POS 开单前确认「今天能否开单」，直接复用
    服务层单点 ``StoreProfileService.is_store_open``（D-R31 / SSOT #1）。
  · ``GET /api/v1/retail/availability``：门店可售量（只读投影），复用唯一口径
    ``RetailAvailabilityService.available``（SSOT #10），不直写余额。
  · ``GET /api/v1/retail/prices``：门店取价 + 促销命中预览（R3，只读），
    基础价走 pricing 取价链路（``LK_STORE_ITEM``：门店价优先、缺失回落），
    促销经 ``PromotionService.evaluate_line`` 单一入口求值（D-R37）。

路由：
  GET /api/v1/retail/stores/<store_id>
    → 200 {success, data: {profile, store_open}}（不可营业也返回 200，
      ``store_open.open=false`` + ``reason`` 供 POS 展示）；
    → 404 STORE_PROFILE_MISSING（门店未配置经营属性）。
  GET /api/v1/retail/availability?store_id=&item_ids=1,2
    → 200 {success, data: {store_id, items: [{item_id, on_hand, reserved,
      available}]}}；门店不存在 → 404，参数缺失 → 400。
"""
from __future__ import annotations

import json

from flask import Blueprint, jsonify, request

from meta.core.calc_procedure_executor import CalculationError
from meta.core.coercion import as_int
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.core.lookup_resolver import ResolutionError
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.core.lookup_sequence_validator import normalize_steps
from meta.services.pricing_determination_service import (
    PricingDeterminationService,
)
from meta.services.pricing_service import PricingError, PricingService
from meta.services.promotion_service import PromotionService
from meta.services.retail_availability_service import RetailAvailabilityService
from meta.services.retail_common import RetailError
from meta.services.auth_middleware import (
    login_required, require_permission, require_permission_any,
)
from meta.services.retail_transaction_service import RetailTransactionService
from meta.services.store_day_close_service import StoreDayCloseService
from meta.services.store_profile_service import StoreProfileService

retail_bp = Blueprint('retail', __name__, url_prefix='/api/v1/retail')

_data_source = None


def init_services(data_source=None):
    """注入数据源；未注入时按平台绝对路径惰性创建。"""
    global _data_source
    if data_source is not None:
        _data_source = data_source
    elif _data_source is None:
        _data_source = get_data_source(
            'sqlite', database=get_meta_db_path())


def _service() -> StoreProfileService:
    if _data_source is None:
        init_services()
    return StoreProfileService(_data_source)


@retail_bp.route('/availability', methods=['GET'])
@login_required
def get_availability():
    """门店可售量（只读投影，唯一口径在服务层）。"""
    store_id = as_int(request.args.get('store_id'))
    item_ids = request.args.get('item_ids') or ''
    try:
        if not store_id:
            raise RetailError('STORE_LOCATION_REQUIRED', '必须指定门店',
                              {'field_name': 'store_id'})
        if not [p for p in item_ids.split(',') if p.strip()]:
            raise RetailError('ITEM_IDS_REQUIRED', '必须指定 item_ids',
                              {'field_name': 'item_ids'})
        if _data_source is None:
            init_services()
        items = RetailAvailabilityService(_data_source).available(
            store_id, item_ids)
    except RetailError as exc:
        status = 404 if exc.code in (
            'STORE_LOCATION_NOT_FOUND', 'STORE_LOCATION_NOT_STORE',
            'STORE_LOCATION_INACTIVE') else 400
        return jsonify(exc.to_dict()), status
    return jsonify({
        'success': True,
        'data': {'store_id': store_id, 'items': items},
    })


@retail_bp.route('/stores/<int:store_id>', methods=['GET'])
@login_required
def get_store(store_id: int):
    """门店经营属性 + 当前可营业判定。"""
    service = _service()
    try:
        profile = service.require_profile(store_id)
    except RetailError as exc:
        status = 404 if exc.code == 'STORE_PROFILE_MISSING' else 400
        return jsonify(exc.to_dict()), status
    return jsonify({
        'success': True,
        'data': {
            'profile': profile,
            'store_open': service.is_store_open(store_id),
        },
    })


@retail_bp.route('/prices', methods=['GET'])
@login_required
def get_prices():
    """门店取价 + 促销命中预览（只读，复用取价链路与求值器，D-R37）。

    基础价走 ``PricingDeterminationService.determine_line``（唯一取价链路，
    门店价优先 / 缺失回落基础价），促销只在基础价上叠加，由
    ``PromotionService.evaluate_line`` 单一入口求值；本端点不落库。
    """
    store_id = as_int(request.args.get('store_id'))
    raw_items = [p for p in (request.args.get('item_ids') or '').split(',')
                 if p.strip()]
    at = request.args.get('at') or None
    try:
        if not store_id:
            raise RetailError('STORE_LOCATION_REQUIRED', '必须指定门店',
                              {'field_name': 'store_id'})
        if not raw_items:
            raise RetailError('ITEM_IDS_REQUIRED', '必须指定 item_ids',
                              {'field_name': 'item_ids'})
        if _data_source is None:
            init_services()
        store = RetailAvailabilityService(_data_source).require_store(store_id)
    except RetailError as exc:
        status = 404 if exc.code in (
            'STORE_LOCATION_NOT_FOUND', 'STORE_LOCATION_NOT_STORE',
            'STORE_LOCATION_INACTIVE', 'STORE_PROFILE_MISSING') else 400
        return jsonify(exc.to_dict()), status

    sales_org_id = as_int(store.get('org_id'))
    pricing = PricingDeterminationService(_data_source)
    promotions = PromotionService(_data_source)
    resolved = pricing.resolve(sales_org_id=sales_org_id, price_date=at)
    items = []
    for raw in raw_items:
        item_id = as_int(raw)
        if not item_id:
            continue
        base = _base_price(pricing, resolved, store_id, item_id, at)
        base_price = base.get('unit_price')
        if base_price is None:
            items.append({
                'item_id': item_id,
                'base_price': None,
                'pricing_status': 'failed',
                'reason': base.get('reason'),
                'unit_price': None,
                'price_source': None,
                'discount_amount': 0.0,
                'promotion_hits': [],
            })
            continue
        priced = promotions.evaluate_line(
            base_price=base_price, qty=1, at=at, store_id=store_id,
            item_id=item_id)
        items.append({
            'item_id': item_id,
            'base_price': base_price,
            'pricing_status': 'determined',
            'reason': None,
            'price_source_base': base.get('price_source'),
            **priced,
        })
    return jsonify({
        'success': True,
        'data': {'store_id': store_id, 'at': at, 'items': items},
    })


#: 门店价查找序列（pricing 种子：门店 × 物料 → 物料）
STORE_LOOKUP_SEQUENCE = 'LK_STORE_ITEM'


# ---------------------------------------------------------------- 日结（R6）
def _day_close_service() -> StoreDayCloseService:
    if _data_source is None:
        init_services()
    return StoreDayCloseService(_data_source)


def _day_close_status(exc: RetailError) -> int:
    if exc.code == 'RETAIL_DAY_CLOSE_NOT_FOUND':
        return 404
    if exc.code == 'RETAIL_DAY_CLOSE_LOCKED':
        return 409
    return 400


@retail_bp.route('/day-close', methods=['POST'])
@require_permission('retail:reconcile_day_close')
def create_day_close():
    """幂等取 / 建日结单并返回当前快照（``store_id`` + ``business_date``）。"""
    payload = request.get_json(silent=True) or {}
    try:
        service = _day_close_service()
        day_close = service.ensure_day_close(
            payload.get('store_id'), payload.get('business_date'),
            actor=_actor())
        data = service.snapshot(service.require_day_close(day_close.get('id')))
    except RetailError as exc:
        return jsonify(exc.to_dict()), _day_close_status(exc)
    return jsonify({'success': True, 'data': data})


@retail_bp.route('/day-close/<int:day_close_id>/reconcile', methods=['POST'])
@require_permission('retail:reconcile_day_close')
def reconcile_day_close(day_close_id: int):
    """重算期望 / 声明 / 差异；``closed`` 拒绝（409）。"""
    try:
        data = _day_close_service().reconcile(
            day_close_id, actor=_actor())
    except RetailError as exc:
        return jsonify(exc.to_dict()), _day_close_status(exc)
    return jsonify({'success': True, 'data': data,
                    'message': '日结已重算（%s）' % data.get('status')})


@retail_bp.route('/day-close/<int:day_close_id>/close', methods=['POST'])
@require_permission('retail:close_day')
def close_day_close(day_close_id: int):
    """关账：守卫通过后置 ``closed`` 并落地差异任务（幂等）。"""
    payload = request.get_json(silent=True) or {}
    try:
        data = _day_close_service().close(
            day_close_id, payload, actor=_actor())
    except RetailError as exc:
        return jsonify(exc.to_dict()), _day_close_status(exc)
    message = ('日结已关账，返回原快照' if data.get('duplicate')
               else '日结已关账')
    return jsonify({'success': True, 'data': data, 'message': message})


@retail_bp.route('/day-close/<int:day_close_id>', methods=['GET'])
@login_required
def get_day_close(day_close_id: int):
    """读日结快照 + blockers + 迟到交易数。"""
    service = _day_close_service()
    try:
        day_close = service.require_day_close(day_close_id)
    except RetailError as exc:
        return jsonify(exc.to_dict()), _day_close_status(exc)
    return jsonify({'success': True, 'data': service.snapshot(day_close)})


@retail_bp.route('/day-close/<int:day_close_id>/payments', methods=['GET'])
@login_required
def get_day_close_payments(day_close_id: int):
    """按 ``tender_type`` 下钻支付行 / 交易 / 抹零 / 退款（回事实表）。"""
    service = _day_close_service()
    try:
        data = service.payment_detail(
            day_close_id, request.args.get('tender_type'))
    except RetailError as exc:
        return jsonify(exc.to_dict()), _day_close_status(exc)
    return jsonify({'success': True, 'data': data})


# ---------------------------------------------------------------- POS 交易（R4）
def _txn_service() -> RetailTransactionService:
    if _data_source is None:
        init_services()
    return RetailTransactionService(_data_source)


def _actor() -> str:
    try:
        from meta.core.user_context import current_user

        user = current_user() or {}
    except Exception:  # noqa: BLE001 - 无请求上下文时回落 system
        user = {}
    return (user.get('user_id') or user.get('id') or user.get('username')
            or 'system')


def _txn_status(exc: RetailError) -> int:
    return 404 if exc.code == 'RETAIL_TXN_NOT_FOUND' else 400


@retail_bp.route('/transactions', methods=['POST'])
@require_permission('retail:submit_transaction')
def submit_transaction():
    """提交 / 离线补传（幂等键命中返回原单，HTTP 200）。"""
    payload = request.get_json(silent=True) or {}
    try:
        receipt = _txn_service().submit(payload, actor=_actor())
    except RetailError as exc:
        return jsonify(exc.to_dict()), _txn_status(exc)
    message = ('交易已存在，返回原单' if receipt.get('duplicate')
               else ('交易已落账（迟到交易）'
                     if not receipt.get('settlement_posted', True)
                     else '交易已落账，库存过账待执行'))
    return jsonify({'success': True, 'data': receipt, 'message': message})


@retail_bp.route('/transactions/<int:transaction_id>/sync', methods=['POST'])
# 补传可能触发库存过账（服务层 sync → post），持提交或过账权限其一即可
@require_permission_any('retail:submit_transaction', 'retail:post_transaction')
def sync_transaction(transaction_id: int):
    """迟到交易同步：推进过账状态并回执 ``settlement_posted``，不改金额。"""
    payload = request.get_json(silent=True) or {}
    try:
        receipt = _txn_service().sync(transaction_id, payload, actor=_actor())
    except RetailError as exc:
        return jsonify(exc.to_dict()), _txn_status(exc)
    return jsonify({'success': True, 'data': receipt, 'message': '交易状态已同步'})


# ---------------------------------------------------------------- 退货（R5）
def _return_service():
    if _data_source is None:
        init_services()
    from meta.services.retail_return_service import RetailReturnService

    return RetailReturnService(_data_source)


def _return_status(exc: RetailError) -> int:
    if exc.code == 'RETAIL_RETURN_NOT_FOUND':
        return 404
    if exc.code == 'RETAIL_RETURN_FORBIDDEN':
        return 403
    if exc.code in (
            'RETAIL_RETURN_STATE_INVALID',
            'RETAIL_RETURN_IDEMPOTENCY_CONFLICT',
            'RETAIL_RETURN_REVERSAL_CONFLICT',
            'RETAIL_RETURN_EXCHANGE_CONFLICT',
            'RETAIL_RETURN_STOCK_DOC_ALREADY_POSTED',
            'RETAIL_RETURN_STOCK_DOC_STATE_INVALID',
            'RETAIL_RETURN_APPROVAL_TASK_FAILED',
            'RETAIL_RETURN_APPROVAL_RESOLVE_FAILED'):
        return 409
    return 400


@retail_bp.route('/returns', methods=['POST'])
@require_permission('retail:create_return')
def create_return():
    """建单（V1–V11；免审直通 approved / 否则 pending_approval）。"""
    payload = request.get_json(silent=True) or {}
    try:
        data = _return_service().create_return(payload, actor=_actor())
    except RetailError as exc:
        return jsonify(exc.to_dict()), _return_status(exc)
    message = ('退货单已存在，返回原单' if data.get('duplicate')
               else ('退货单已建单（待审批）' if data.get('approval_required')
                     else '退货单已建单（已审批）'))
    return jsonify({'success': True, 'data': data, 'message': message})


@retail_bp.route('/returns/returnable-lines', methods=['GET'])
@login_required
def get_returnable_lines():
    """可退量投影（每行 sold_qty / returned_qty / returnable_qty / remaining_net / window_ok）。"""
    from meta.services.retail_return_service import query_returnable_lines

    store_id = as_int(request.args.get('store_id')) or None
    transaction_no = request.args.get('transaction_no') or None
    raw_ids = [p.strip() for p in
               (request.args.get('original_line_ids') or '').split(',')
               if p.strip()]
    try:
        if _data_source is None:
            init_services()
        rows = query_returnable_lines(
            _data_source, store_id=store_id,
            original_line_ids=raw_ids or None, transaction_no=transaction_no)
    except RetailError as exc:
        return jsonify(exc.to_dict()), _return_status(exc)
    return jsonify({'success': True,
                    'data': {'store_id': store_id,
                             'transaction_no': transaction_no,
                             'lines': rows}})


@retail_bp.route('/returns/<int:return_id>/post', methods=['POST'])
@require_permission('retail:post_return')
def post_return(return_id: int):
    """过账：二次校验可退量 + 三账相等 + 处置映射 + 退款支付行。"""
    payload = request.get_json(silent=True) or {}
    try:
        data = _return_service().post_return(
            return_id, payload, actor=_actor())
    except RetailError as exc:
        return jsonify(exc.to_dict()), _return_status(exc)
    return jsonify({'success': True, 'data': data,
                    'message': '退货单已过账'})


@retail_bp.route('/returns/<int:return_id>/reverse', methods=['POST'])
@require_permission('retail:reverse_return')
def reverse_return(return_id: int):
    """冲正：新建冲正单并置原单 reversed。"""
    payload = request.get_json(silent=True) or {}
    try:
        data = _return_service().reverse_return(
            return_id, payload, actor=_actor())
    except RetailError as exc:
        return jsonify(exc.to_dict()), _return_status(exc)
    return jsonify({'success': True, 'data': data,
                    'message': '退货单已冲正'})


@retail_bp.route('/returns/<int:return_id>', methods=['GET'])
@login_required
def get_return(return_id: int):
    """读退货单：头 + 行 + 逐 tender 退款汇总（只读）。"""
    try:
        data = _return_service().snapshot(return_id)
    except RetailError as exc:
        return jsonify(exc.to_dict()), _return_status(exc)
    return jsonify({'success': True, 'data': data})


@retail_bp.route('/transactions', methods=['GET'])
@login_required
def list_member_transactions():
    """按会员标识反查原单（只读；缺 member_ref → 400）。"""
    member_ref = (request.args.get('member_ref') or '').strip()
    if not member_ref:
        error = RetailError('RETAIL_TXN_MEMBER_REF_REQUIRED',
                            '必须指定 member_ref',
                            {'field_name': 'member_ref'})
        return jsonify(error.to_dict()), 400
    store_id = as_int(request.args.get('store_id'))
    limit = as_int(request.args.get('limit')) or 50
    try:
        rows = _txn_service().list_by_member(
            member_ref, store_id=store_id, limit=limit)
    except RetailError as exc:
        return jsonify(exc.to_dict()), _txn_status(exc)
    return jsonify({
        'success': True,
        'data': {'member_ref': member_ref, 'transactions': rows},
    })


@retail_bp.route('/transactions/<int:transaction_id>', methods=['GET'])
@login_required
def get_transaction(transaction_id: int):
    """重放 / 对账读回执（含交易头、行、支付与折扣明细）。"""
    service = _txn_service()
    try:
        transaction = service.require_transaction(transaction_id)
    except RetailError as exc:
        return jsonify(exc.to_dict()), _txn_status(exc)
    receipt = service._receipt(transaction, duplicate=False)
    receipt['lines'] = service.list_lines(transaction_id)
    receipt['payments'] = service.list_payments(transaction_id)
    receipt['discounts'] = service.list_discounts(transaction_id)
    return jsonify({'success': True, 'data': receipt})


def _base_price(pricing, resolved, store_id, item_id, at):
    """基础价：门店价优先、缺失回落基础价（门店价真源 = rate_record，D-R36）。

    直接复用 ``PricingService.price_line``（取价唯一链路），只把查找序列换成
    ``LK_STORE_ITEM`` 并在槽位里带上门店；不新写取价算法、不落库。
    """
    if not resolved.get('matched'):
        return {'unit_price': None, 'reason': resolved.get('reason')}
    table = resolved.get('rate_table') or {}
    sequence_code = (STORE_LOOKUP_SEQUENCE
                     if pricing.pricing.get_sequence(STORE_LOOKUP_SEQUENCE)
                     else resolved.get('sequence_code'))
    slots = _slot_keys(pricing, sequence_code,
                       {'location_id': store_id, 'item_id': item_id})
    try:
        result = PricingService(pricing.ds).price_line(
            process_code=resolved['procedure_code'],
            rate_table_id=table['id'],
            slot_keys=slots,
            base=1,
            sequence_code=sequence_code,
            valid_on=_date_text(at),
            persist=False,
        )
    except (PricingError, ResolutionError, CalculationError):
        return {'unit_price': None, 'reason': 'NO_CANDIDATE'}
    if not result.get('hit_ids'):
        return {'unit_price': None, 'reason': 'NO_CANDIDATE'}
    traces = result.get('traces') or []
    source = 'store' if traces and traces[0].get('hit_ids') else 'base'
    return {
        'unit_price': round(float(result.get('net_amount') or 0.0), 2),
        'reason': None,
        'price_source': source,
    }


def _date_text(at):
    text = str(at or '').strip()[:10]
    return text or None


def _slot_keys(pricing, sequence_code, values):
    """按序列槽位与 ``key_schemas.key_fields`` 组键（缺因子即该槽跳过）。"""
    if not sequence_code:
        return [{'item_id': values.get('item_id')}]
    rows = tenant_scoped_query(
        pricing.ds,
        'SELECT steps FROM lookup_sequences WHERE code = ?', [sequence_code])
    row = rows[0] if rows else None
    steps, _errors, _warnings = normalize_steps(
        (row or {}).get('steps'), source='lookup_sequence:%s' % sequence_code)
    slots = []
    for step in steps:
        schema = pricing._one('SELECT key_fields FROM key_schemas WHERE id = ?',
                              [step.get('key_schema_id')])
        try:
            fields = json.loads((schema or {}).get('key_fields') or '[]')
        except (TypeError, ValueError):
            fields = []
        keys = {}
        for field in fields:
            value = values.get(field)
            if value in (None, ''):
                keys = None
                break
            keys[field] = value
        slots.append(keys)
    return slots
