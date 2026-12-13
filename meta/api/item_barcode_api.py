# -*- coding: utf-8 -*-
"""条码解析 API（统一扫码入口）

    GET /api/v1/items/resolve-barcode?code=<码>&location_id=<门店>

用途: POS 收银、WMS 作业扫码、导入预检三个入口共用同一套解析规则，
禁止各自复制条码匹配逻辑（spec §6.1 / §12.2 T12；I-35 条码唯一真源）。
解析顺序、店内码覆盖、PLU 优先、单位回退均由
`ItemBarcodeService.resolve_by_barcode` 决定，本层只做参数与响应契约转换。
"""

import logging
from typing import Any, Optional

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.services.auth_middleware import require_permission
from meta.services.item_barcode_service import ItemBarcodeError, ItemBarcodeService

logger = logging.getLogger(__name__)

item_barcode_bp = Blueprint(
    'item_barcode_resolve', __name__, url_prefix='/api/v1/items')

_service: Optional[ItemBarcodeService] = None


def init_item_barcode_service(data_source=None) -> ItemBarcodeService:
    """测试传临时数据源；生产懒取 meta 库。"""
    global _service
    if data_source is not None:
        _service = ItemBarcodeService(data_source)
    elif _service is None:
        _service = ItemBarcodeService(
            get_data_source('sqlite', database=get_meta_db_path()))
    return _service


def _get_service() -> ItemBarcodeService:
    init_item_barcode_service()
    return _service


def _location_id() -> Any:
    raw = request.args.get('location_id')
    if raw in (None, ''):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return raw


@item_barcode_bp.route('/resolve-barcode', methods=['GET'])
@require_permission('item:read')
def resolve_barcode():
    code = (request.args.get('code') or '').strip()
    if not code:
        return error_response('条码不能为空', code='barcode_required', status=400)
    try:
        hit = _get_service().resolve_by_barcode(code, location_id=_location_id())
    except ItemBarcodeError as e:
        status = 409 if e.code == 'BARCODE_CONFLICT' else 400
        return error_response(str(e), code=e.code or 'barcode_invalid',
                              status=status, details={'field': e.field_name})
    if hit is None:
        return error_response('条码未建档', code='barcode_not_found', status=404)
    return ok(hit)