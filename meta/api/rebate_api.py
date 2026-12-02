# -*- coding: utf-8 -*-
"""[W4 2026-12-02] 返利三张报表只读 API（RB-26）

    GET /api/v2/rebate/volume-report            业务量报表（快照优先）
    GET /api/v2/rebate/volume-drilldown         业务量下钻到事实行
    GET /api/v2/rebate/accrual-report           应计台账 + 滚动余额
    GET /api/v2/rebate/settlement-report        结算单列表
    GET /api/v2/rebate/settlements/<id>         结算单下钻（行/快照/回放）
    GET /api/v2/rebate/settlements/<id>/replay  结算单只读回放

口径:
  · 写操作（合同/应计/结算动作）走 BO Action，不在此蓝图；
  · 报表只读，不写业务表、不触发重算。
"""

import logging
from typing import Optional

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import require_permission
from meta.services.rebate_report_service import RebateReportService
from meta.services.rebate_volume_service import RebateVolumeError

logger = logging.getLogger(__name__)

rebate_bp = Blueprint('rebate', __name__, url_prefix='/api/v2/rebate')

CONTRACT_READ = 'rebate_contract:read'
ACCRUAL_READ = 'rebate_accrual:read'
SETTLEMENT_READ = 'rebate_settlement:read'
ERR_REBATE_QUERY = 'ERR_REBATE_QUERY'

_service: Optional[RebateReportService] = None


def init_service(data_source=None) -> RebateReportService:
    """测试传临时数据源；生产懒取 meta 库。"""
    global _service
    if data_source is not None:
        _service = RebateReportService(data_source)
    elif _service is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        data_source = get_data_source('sqlite', database=get_meta_db_path())
        _service = RebateReportService(data_source)
    return _service


def _get_service() -> RebateReportService:
    init_service()
    return _service


def _arg_int(name: str):
    value = request.args.get(name)
    if value is None or str(value).strip() == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise RebateVolumeError(
            'INVALID_ARGUMENT', '查询参数 {0} 必须为整数'.format(name))


def _arg_bool(name: str, default: bool = False) -> bool:
    value = request.args.get(name)
    if value is None or str(value).strip() == '':
        return default
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _rebate_error(error: RebateVolumeError):
    return error_response(str(error), code=error.code or 'REBATE_FAILED',
                          status=400)


@rebate_bp.route('/volume-report', methods=['GET'])
@require_permission(CONTRACT_READ)
def rebate_volume_report():
    try:
        data = _get_service().volume_report(
            contract_id=_arg_int('contract_id'),
            period_from=request.args.get('period_from'),
            period_to=request.args.get('period_to'),
            use_accrual_basis=_arg_bool('use_accrual_basis'),
            snapshot_id=_arg_int('snapshot_id'))
    except RebateVolumeError as error:
        return _rebate_error(error)
    except Exception as error:  # noqa: BLE001 - 只读查询失败不放大 500 细节
        logger.exception('[rebate] 业务量报表读取失败: args=%s', dict(request.args))
        return error_response('业务量报表读取失败', code=ERR_REBATE_QUERY,
                              status=500, details=str(error))
    return ok(data)


@rebate_bp.route('/volume-drilldown', methods=['GET'])
@require_permission(CONTRACT_READ)
def rebate_volume_drilldown():
    try:
        rows = _get_service().volume_drilldown(
            snapshot_id=_arg_int('snapshot_id'),
            item_id=_arg_int('item_id'))
    except RebateVolumeError as error:
        return _rebate_error(error)
    except Exception as error:  # noqa: BLE001
        logger.exception('[rebate] 业务量下钻失败: args=%s', dict(request.args))
        return error_response('业务量下钻失败', code=ERR_REBATE_QUERY,
                              status=500, details=str(error))
    return ok({'rows': rows, 'total': len(rows)})


@rebate_bp.route('/accrual-report', methods=['GET'])
@require_permission(ACCRUAL_READ)
def rebate_accrual_report():
    try:
        data = _get_service().accrual_report(
            contract_id=_arg_int('contract_id'),
            period_from=request.args.get('period_from'),
            period_to=request.args.get('period_to'))
    except RebateVolumeError as error:
        return _rebate_error(error)
    except Exception as error:  # noqa: BLE001
        logger.exception('[rebate] 应计报表读取失败: args=%s', dict(request.args))
        return error_response('应计报表读取失败', code=ERR_REBATE_QUERY,
                              status=500, details=str(error))
    return ok(data)


@rebate_bp.route('/settlement-report', methods=['GET'])
@require_permission(SETTLEMENT_READ)
def rebate_settlement_report():
    try:
        data = _get_service().settlement_report(
            contract_id=_arg_int('contract_id'),
            status=request.args.get('status'))
    except RebateVolumeError as error:
        return _rebate_error(error)
    except Exception as error:  # noqa: BLE001
        logger.exception('[rebate] 结算报表读取失败: args=%s', dict(request.args))
        return error_response('结算报表读取失败', code=ERR_REBATE_QUERY,
                              status=500, details=str(error))
    return ok(data)


@rebate_bp.route('/settlements/<int:settlement_id>', methods=['GET'])
@require_permission(SETTLEMENT_READ)
def rebate_settlement_detail(settlement_id: int):
    try:
        data = _get_service().settlement_drilldown(settlement_id)
    except RebateVolumeError as error:
        return _rebate_error(error)
    except Exception as error:  # noqa: BLE001
        logger.exception('[rebate] 结算单下钻失败: settlement_id=%s', settlement_id)
        return error_response('结算单下钻失败', code=ERR_REBATE_QUERY,
                              status=500, details=str(error))
    return ok(data)


@rebate_bp.route('/settlements/<int:settlement_id>/replay', methods=['GET'])
@require_permission(SETTLEMENT_READ)
def rebate_settlement_replay(settlement_id: int):
    try:
        data = _get_service().replay_settlement(settlement_id)
    except RebateVolumeError as error:
        return _rebate_error(error)
    except Exception as error:  # noqa: BLE001
        logger.exception('[rebate] 结算单回放失败: settlement_id=%s', settlement_id)
        return error_response('结算单回放失败', code=ERR_REBATE_QUERY,
                              status=500, details=str(error))
    return ok(data)