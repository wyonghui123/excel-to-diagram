# -*- coding: utf-8 -*-
"""款式聚合只读 API（I-40：款式是标签，不是实体）

    GET /api/v1/items/style-variants?style_code=<款式编码>

同款聚合只允许「按等值分组查询」：不建款式主数据表、不建父行、不建外键。
判定与投影全部由 `ItemStyleService.list_variants` 决定，本层只做参数与响应转换。
"""

import logging
from typing import Optional

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.services.auth_middleware import require_permission
from meta.services.item_style_service import ItemStyleError, ItemStyleService

logger = logging.getLogger(__name__)

item_style_bp = Blueprint(
    'item_style_variants', __name__, url_prefix='/api/v1/items')

_service: Optional[ItemStyleService] = None


def init_item_style_service(data_source=None) -> ItemStyleService:
    """测试传临时数据源；生产懒取 meta 库。"""
    global _service
    if data_source is not None:
        _service = ItemStyleService(data_source)
    elif _service is None:
        _service = ItemStyleService(
            get_data_source('sqlite', database=get_meta_db_path()))
    return _service


def _get_service() -> ItemStyleService:
    init_item_style_service()
    return _service


@item_style_bp.route('/style-variants', methods=['GET'])
@require_permission('item:read')
def list_style_variants():
    style_code = (request.args.get('style_code') or '').strip()
    try:
        result = _get_service().list_variants(style_code)
    except ItemStyleError as e:
        return error_response(str(e), code=e.code or 'style_code_invalid',
                              status=400)
    return ok(result)