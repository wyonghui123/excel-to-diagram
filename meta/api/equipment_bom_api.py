# -*- coding: utf-8 -*-
"""设备装配 BOM 只读 API（spec-equipment-bom T-B3）。

    GET /api/v1/equipment-bom/<int:equipment_id>?as_of=YYYY-MM-DD
    GET /api/v1/equipment-bom/<int:equipment_id>/diff?structure_id=&as_of=YYYY-MM-DD

只读：装配行与设计 BOM 差异统一取自 `EquipmentBomService`，本层只做参数
校验、错误码 → HTTP 状态映射与响应封装；不写任何表。
"""

import logging

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import require_permission
from meta.services.equipment_bom_service import (
    EquipmentBomError,
    EquipmentBomService,
    parse_as_of,
)

logger = logging.getLogger(__name__)

equipment_bom_bp = Blueprint(
    'equipment_bom', __name__, url_prefix='/api/v1/equipment-bom')

HTTP_STATUS_BY_CODE = {
    'VALIDATION_ERROR': 400,
    'QTY_INVALID': 400,
    'EQUIPMENT_NOT_FOUND': 404,
    'STRUCTURE_NOT_FOUND': 404,
    'POSITION_NOT_FOUND': 404,
    'STRUCTURE_AMBIGUOUS': 409,
    'STRUCTURE_EMPTY': 409,
    'STRUCTURE_LINE_INVALID': 409,
    'ITEM_NOT_IN_STRUCTURE': 409,
    'SOURCE_LINE_REQUIRED': 409,
    'SOURCE_LINE_FORBIDDEN': 409,
    'DEVIATION_REASON_REQUIRED': 409,
    'EQUIPMENT_NOT_ACTIVE': 409,
    'EFFECTIVE_DATE_BEFORE_CURRENT': 409,
    'EFFECTIVE_DATE_TOO_FAR': 409,
    'CURRENT_ROW_CONFLICT': 409,
    'POSITION_CONFLICT': 409,
    'UOM_INVALID': 409,
    'SERIAL_NOT_FOUND': 409,
    'SERIAL_ITEM_MISMATCH': 409,
    'SERIAL_ALREADY_ACTIVE': 409,
    'ALREADY_INITIALIZED': 409,
    'DIRECT_WRITE_FORBIDDEN': 403,
}

_ds = None


def init_equipment_bom_ds(data_source=None):
    """测试注入临时数据源；生产懒取 meta 库。"""
    global _ds
    if data_source is not None:
        _ds = data_source
    elif _ds is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        _ds = get_data_source('sqlite', database=get_meta_db_path())
    return _ds


def _service() -> EquipmentBomService:
    return EquipmentBomService(init_equipment_bom_ds())


def _error_response(error: EquipmentBomError):
    status = HTTP_STATUS_BY_CODE.get(error.code, 500)
    return error_response(error.message, code=error.code, status=status)


def _parse_structure_id():
    raw = request.args.get('structure_id')
    if raw is None or str(raw).strip() == '':
        return None
    text = str(raw).strip()
    if not text.isdigit() or int(text) <= 0:
        raise EquipmentBomError('VALIDATION_ERROR', 'structure_id 必须是正整数')
    return int(text)


@equipment_bom_bp.route('/<int:equipment_id>', methods=['GET'])
@require_permission('equipment_bom_line:read')
def equipment_bom_detail(equipment_id):
    """设备装配行时点视图（valid_from <= as_of <= valid_to）。"""
    if equipment_id <= 0:
        return error_response(
            'equipment_id 必须是正整数', code='VALIDATION_ERROR', status=400)
    service = _service()
    try:
        as_of = parse_as_of(request.args.get('as_of'))
        rows = service.get_valid_rows(equipment_id, as_of=as_of)
        info = service.structure_info(equipment_id, as_of=as_of)
    except EquipmentBomError as error:
        return _error_response(error)
    except Exception:  # noqa: BLE001
        logger.exception('[equipment_bom_api] 查询装配行失败 equipment_id=%s', equipment_id)
        return error_response('查询设备装配行失败', code='INTERNAL_ERROR', status=500)
    return ok({
        'equipment_id': equipment_id,
        'as_of': as_of,
        'structure_id': info.get('structure_id'),
        'structure_revision': info.get('structure_revision'),
        'rows': rows,
    })


@equipment_bom_bp.route('/<int:equipment_id>/diff', methods=['GET'])
@require_permission('equipment_bom_line:read')
def equipment_bom_diff(equipment_id):
    """设备装配行与设计 BOM 差异对账（只读，不修数据）。"""
    if equipment_id <= 0:
        return error_response(
            'equipment_id 必须是正整数', code='VALIDATION_ERROR', status=400)
    service = _service()
    try:
        structure_id = _parse_structure_id()
        data = service.diff_design_bom(
            equipment_id, structure_id=structure_id,
            as_of=request.args.get('as_of'))
    except EquipmentBomError as error:
        return _error_response(error)
    except Exception:  # noqa: BLE001
        logger.exception('[equipment_bom_api] 差异对账失败 equipment_id=%s', equipment_id)
        return error_response('设备装配 BOM 差异对账失败', code='INTERNAL_ERROR', status=500)
    return ok(data)
