# -*- coding: utf-8 -*-
"""零售 D11 · 门店可营业状态只读端点（R1.5 / §12.7.1 D-7）。

用途：POS 开单前确认「今天能否开单」，直接复用服务层单点
``StoreProfileService.is_store_open``（D-R31 / SSOT #1），不另写判定。

路由：
  GET /api/v1/retail/stores/<store_id>
    → 200 {success, data: {profile, store_open}}（不可营业也返回 200，
      ``store_open.open=false`` + ``reason`` 供 POS 展示）；
    → 404 STORE_PROFILE_MISSING（门店未配置经营属性）。
"""
from __future__ import annotations

from flask import Blueprint, jsonify

from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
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
