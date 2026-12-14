# -*- coding: utf-8 -*-
"""零售 D11 · 门店只读端点（R1.5 / R2）。

用途：
  · ``GET /api/v1/retail/stores/<id>``：POS 开单前确认「今天能否开单」，直接复用
    服务层单点 ``StoreProfileService.is_store_open``（D-R31 / SSOT #1）。
  · ``GET /api/v1/retail/availability``：门店可售量（只读投影），复用唯一口径
    ``RetailAvailabilityService.available``（SSOT #10），不直写余额。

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

from flask import Blueprint, jsonify, request

from meta.core.coercion import as_int
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.services.retail_availability_service import RetailAvailabilityService
from meta.services.retail_common import RetailError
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
