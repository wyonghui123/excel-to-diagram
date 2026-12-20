# -*- coding: utf-8 -*-
"""设备在保只读提示 API（P2-16）。

    GET /api/v2/equipment-warranty/coverage?equipment_id=&on_date=
    GET /api/v2/equipment-warranty/coverages?equipment_ids=1,2,3&on_date=
    GET /api/v2/equipment-warranty/work-orders/<id>/hints?on_date=
    GET /api/v2/equipment-warranty/cases/<id>/hint?on_date=
    GET /api/v2/equipment-warranty/summary?org_id=&on_date=&expiring_days=30

只读：提示 DTO 统一取自 EquipmentWarrantyService.coverage_view(s)，
本层只做参数校验、实体存在性判断与响应封装。
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import require_permission
from meta.services.equipment_warranty_service import (
    EquipmentWarrantyService,
    parse_on_date,
)

logger = logging.getLogger(__name__)

equipment_warranty_bp = Blueprint(
    'equipment_warranty', __name__, url_prefix='/api/v2/equipment-warranty')

MAX_BATCH_IDS = 200

_ds = None


def init_equipment_warranty_ds(data_source=None):
    """测试注入临时数据源；生产懒取 meta 库。"""
    global _ds
    if data_source is not None:
        _ds = data_source
    elif _ds is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        _ds = get_data_source('sqlite', database=get_meta_db_path())
    return _ds


def _get_ds():
    return init_equipment_warranty_ds()


def _service() -> EquipmentWarrantyService:
    return EquipmentWarrantyService(_get_ds())


def _parse_positive_int(raw: Any, field: str) -> int:
    if raw is None or str(raw).strip() == '':
        raise ValueError('缺少 {0}'.format(field))
    text = str(raw).strip()
    if not text.isdigit() or int(text) <= 0:
        raise ValueError('{0} 必须是正整数'.format(field))
    return int(text)


def _parse_on_date_arg() -> str:
    return parse_on_date(request.args.get('on_date'))


def _parse_on_date_for_400() -> Tuple[Optional[str], Any]:
    try:
        return _parse_on_date_arg(), None
    except ValueError as error:
        return None, error_response(str(error), code='INVALID_ARGUMENT')


# --------------------------------------------------------------------- A1
@equipment_warranty_bp.route('/coverage', methods=['GET'])
@require_permission('equipment:read')
def equipment_warranty_coverage():
    """单设备在保判定。"""
    try:
        equipment_id = _parse_positive_int(
            request.args.get('equipment_id'), 'equipment_id')
    except ValueError as error:
        return error_response(str(error), code='INVALID_ARGUMENT')

    on_date, error = _parse_on_date_for_400()
    if error is not None:
        return error

    service = _service()
    if not service.equipment_exists(equipment_id):
        return error_response(
            '设备不存在：{0}'.format(equipment_id),
            code='EQUIPMENT_NOT_FOUND', status=404)

    view = service.coverage_view(equipment_id, on_date=on_date)
    data = dict(view)
    data['on_date'] = on_date
    return ok(data)


# --------------------------------------------------------------------- A2
@equipment_warranty_bp.route('/coverages', methods=['GET'])
@require_permission('equipment:read')
def equipment_warranty_coverages():
    """批量判定（最多 200 个 id，按请求顺序去重）。"""
    raw_ids = request.args.get('equipment_ids')
    if raw_ids is None or str(raw_ids).strip() == '':
        return error_response('缺少 equipment_ids', code='INVALID_ARGUMENT')
    tokens = [token.strip() for token in str(raw_ids).split(',')]
    if any(not token for token in tokens):
        return error_response('equipment_ids 含非法 id', code='INVALID_ARGUMENT')
    if len(tokens) > MAX_BATCH_IDS:
        return error_response(
            'equipment_ids 最多 {0} 个'.format(MAX_BATCH_IDS),
            code='INVALID_ARGUMENT')

    equipment_ids: List[int] = []
    try:
        for token in tokens:
            equipment_ids.append(_parse_positive_int(token, 'equipment_id'))
    except ValueError as error:
        return error_response(str(error), code='INVALID_ARGUMENT')

    on_date, error = _parse_on_date_for_400()
    if error is not None:
        return error

    service = _service()
    items = service.coverage_views(equipment_ids, on_date=on_date)
    return ok({'on_date': on_date, 'items': items})


# --------------------------------------------------------------------- A3
@equipment_warranty_bp.route('/work-orders/<int:work_order_id>/hints',
                             methods=['GET'])
@require_permission('work_order:read')
def equipment_warranty_work_order_hints(work_order_id):
    """工单关联设备的在保提示（主设备 + work_order_equipments）。"""
    if work_order_id <= 0:
        return error_response('work_order_id 必须是正整数',
                              code='INVALID_ARGUMENT')
    on_date, error = _parse_on_date_for_400()
    if error is not None:
        return error

    service = _service()
    equipment_ids = service.work_order_equipment_ids(work_order_id)
    if equipment_ids is None:
        return error_response(
            '工单不存在：{0}'.format(work_order_id),
            code='WORK_ORDER_NOT_FOUND', status=404)

    hints: List[Dict[str, Any]] = []
    if equipment_ids:
        views = service.coverage_views(equipment_ids, on_date=on_date)
        briefs = service.equipment_briefs(equipment_ids)
        for view in views:
            equipment_id = view['equipment_id']
            brief = briefs.get(equipment_id) or {}
            hints.append({
                'equipment_id': equipment_id,
                'equipment_no': brief.get('equipment_no'),
                'equipment_name': brief.get('name'),
                'covered': view['covered'],
                'hit': view['hit'],
                'text': view['text'],
            })
    return ok({
        'work_order_id': work_order_id,
        'on_date': on_date,
        'hints': hints,
    })


# --------------------------------------------------------------------- A4
@equipment_warranty_bp.route('/cases/<int:case_id>/hint', methods=['GET'])
@require_permission('case:read')
def equipment_warranty_case_hint(case_id):
    """报修来源设备的在保提示。"""
    if case_id <= 0:
        return error_response('case_id 必须是正整数',
                              code='INVALID_ARGUMENT')
    on_date, error = _parse_on_date_for_400()
    if error is not None:
        return error

    service = _service()
    ref = service.case_equipment_ref(case_id)
    if ref is None:
        return error_response(
            '案例不存在：{0}'.format(case_id),
            code='CASE_NOT_FOUND', status=404)

    if not ref.get('applicable'):
        return ok({
            'case_id': case_id,
            'on_date': on_date,
            'applicable': False,
            'equipment_id': None,
            'equipment_no': None,
            'covered': False,
            'hit': None,
            'text': None,
        })

    equipment_id = ref.get('equipment_id')
    brief = service.equipment_briefs([equipment_id]).get(equipment_id)
    if brief is None:
        covered, hit, text = False, None, None
        equipment_no, equipment_name = None, None
    else:
        view = service.coverage_view(equipment_id, on_date=on_date)
        covered, hit, text = view['covered'], view['hit'], view['text']
        equipment_no = brief.get('equipment_no')
        equipment_name = brief.get('name')
    return ok({
        'case_id': case_id,
        'on_date': on_date,
        'applicable': True,
        'equipment_id': equipment_id,
        'equipment_no': equipment_no,
        'equipment_name': equipment_name,
        'covered': covered,
        'hit': hit,
        'text': text,
    })


# --------------------------------------------------------------------- A5
@equipment_warranty_bp.route('/summary', methods=['GET'])
@require_permission('equipment:read')
def equipment_warranty_summary():
    """概览统计（在保设备数 / 到期清单 / 分布）。"""
    try:
        org_id = None
        raw_org = request.args.get('org_id')
        if raw_org is not None and str(raw_org).strip() != '':
            org_id = _parse_positive_int(raw_org, 'org_id')
        on_date = _parse_on_date_arg()
        raw_days = request.args.get('expiring_days')
        expiring_days = 30 if raw_days is None else raw_days
        data = _service().summary(
            org_id=org_id, on_date=on_date, expiring_days=expiring_days)
    except ValueError as error:
        return error_response(str(error), code='INVALID_ARGUMENT')
    return ok(data)
