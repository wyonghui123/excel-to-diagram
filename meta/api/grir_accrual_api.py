# -*- coding: utf-8 -*-
"""GR/IR 期间暂估只读 API（spec-supplier-uninvoiced-ledger-2026-11-29 §13.8）。

    GET /api/v2/grir-accrual/runs            批次列表
    GET /api/v2/grir-accrual/runs/<run_id>   批次明细
    GET /api/v2/grir-accrual/reconciliation  视图勾稽（SUM(open_amount)）

口径:
  · 写操作（generate/post/reverse）走 BO Action，不在此蓝图；
  · 读接口直读批次快照表，勾稽只聚合视图，不自行复算。
"""

import logging
from typing import Optional

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import require_permission
from meta.services.grir_accrual_service import GrirAccrualError, GrirAccrualService

logger = logging.getLogger(__name__)

grir_accrual_bp = Blueprint(
    'grir_accrual', __name__, url_prefix='/api/v2/grir-accrual')

READ_PERMISSION = 'grir_accrual:read'
ERR_GRIR_QUERY = 'ERR_GRIR_QUERY'

_service: Optional[GrirAccrualService] = None


def init_service(data_source=None) -> GrirAccrualService:
    """测试传临时数据源；生产懒取 meta 库。"""
    global _service
    if data_source is not None:
        _service = GrirAccrualService(data_source)
    elif _service is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        data_source = get_data_source('sqlite', database=get_meta_db_path())
        _service = GrirAccrualService(data_source)
    return _service


def _get_service() -> GrirAccrualService:
    init_service()
    return _service


def _arg_int(name: str):
    value = request.args.get(name)
    if value is None or str(value).strip() == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise GrirAccrualError('查询参数 %s 必须为整数' % name,
                               field_name=name, rule='INVALID_ARGUMENT')


def _grir_error(error: GrirAccrualError):
    return error_response(error.message, code=error.rule or 'GRIR_FAILED',
                          status=400)


@grir_accrual_bp.route('/runs', methods=['GET'])
@require_permission(READ_PERMISSION)
def grir_accrual_runs():
    try:
        data = _get_service().list_runs(
            period_code=request.args.get('period_code'),
            status=request.args.get('status'),
            org_id=_arg_int('org_id'),
            currency_code=request.args.get('currency_code'),
            page=_arg_int('page') or 1,
            page_size=_arg_int('page_size') or 50)
    except GrirAccrualError as error:
        return _grir_error(error)
    except Exception as error:  # noqa: BLE001 - 只读查询失败不放大 500 细节
        logger.exception('[grir] 批次列表读取失败: args=%s', dict(request.args))
        return error_response('暂估批次读取失败', code=ERR_GRIR_QUERY,
                              status=500, details=str(error))
    return ok({
        'items': data['rows'],
        'total': data['total'],
        'page': data['page'],
        'page_size': data['page_size'],
    })


@grir_accrual_bp.route('/runs/<int:run_id>', methods=['GET'])
@require_permission(READ_PERMISSION)
def grir_accrual_run_detail(run_id: int):
    try:
        data = _get_service().get_run(run_id)
    except GrirAccrualError as error:
        return _grir_error(error)
    except Exception as error:  # noqa: BLE001
        logger.exception('[grir] 批次明细读取失败: run_id=%s', run_id)
        return error_response('暂估批次读取失败', code=ERR_GRIR_QUERY,
                              status=500, details=str(error))
    return ok({'header': data['header'], 'lines': data['lines']})


@grir_accrual_bp.route('/reconciliation', methods=['GET'])
@require_permission(READ_PERMISSION)
def grir_accrual_reconciliation():
    try:
        data = _get_service().reconciliation({
            'org_id': _arg_int('org_id'),
            'currency_code': request.args.get('currency_code'),
            'as_of': request.args.get('as_of'),
        })
    except GrirAccrualError as error:
        return _grir_error(error)
    except Exception as error:  # noqa: BLE001
        logger.exception('[grir] 勾稽查询失败: args=%s', dict(request.args))
        return error_response('暂估勾稽查询失败', code=ERR_GRIR_QUERY,
                              status=500, details=str(error))
    return ok(data)