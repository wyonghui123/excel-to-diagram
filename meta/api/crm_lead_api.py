# -*- coding: utf-8 -*-
"""[2026-12-04] CRM 线索 API（spec-crm-platform §5.2 / P0-09）。

    POST /api/v1/crm/leads/<id>/convert   线索转化（幂等，单事务）

口径:
  · 统一响应契约（ok / error_response），禁止直接 jsonify；
  · 权限 crm_lead:convert；
  · 业务规则全部在 CrmLeadService 内强制，本层只做参数解包与 HTTP 映射。
"""
import logging
from typing import Optional

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import get_current_user, require_permission
from meta.services.crm_lead_service import (
    CODE_NOT_FOUND,
    CrmLeadError,
    CrmLeadService,
)

logger = logging.getLogger(__name__)

crm_lead_bp = Blueprint(
    'crm_lead', __name__, url_prefix='/api/v1/crm/leads')

_service: Optional[CrmLeadService] = None


def init_service(data_source=None) -> CrmLeadService:
    """测试传内存 / 临时数据源；生产懒取 meta 库。"""
    global _service
    if data_source is not None:
        _service = CrmLeadService(data_source)
    elif _service is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        data_source = get_data_source('sqlite', database=get_meta_db_path())
        _service = CrmLeadService(data_source)
    return _service


def _get_service() -> CrmLeadService:
    init_service()
    return _service


def _actor() -> str:
    user = get_current_user() or {}
    return (user.get('username') or user.get('display_name')
            or str(user.get('user_id') or ''))


@crm_lead_bp.route('/<int:lead_id>/convert', methods=['POST'])
@require_permission('crm_lead:convert')
def convert_lead(lead_id):
    payload = request.get_json(silent=True) or {}
    service = _get_service()
    try:
        result = service.convert_lead(lead_id, payload=payload, actor=_actor())
    except CrmLeadError as e:
        status = 404 if e.code == CODE_NOT_FOUND else 409
        details = {'field': e.field_name} if e.field_name else None
        return error_response(str(e), code=e.code, status=status,
                              details=details)
    except Exception as e:  # noqa: BLE001
        logger.exception('[crm_lead] 转化失败: id=%s', lead_id)
        return error_response('线索转化失败', code='CRM_LEAD_CONVERT_ERROR',
                              status=500, details=str(e))
    return ok(result)