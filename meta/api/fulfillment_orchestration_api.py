# -*- coding: utf-8 -*-
"""履约编排 API —— 只透传 `FulfillmentOrchestrationService` 的口径（§7）。

    GET  /api/v1/fulfillment-orders/<id>/orchestration        编排状态（单 ↔ run）
    POST /api/v1/fulfillment-orders/<id>/orchestration/retry  重试启动（幂等）
    POST /api/v1/fulfillment-orders/<id>/orchestration/holds  挂步骤级 hold（P1-A）
    POST /api/v1/fulfillment-orders/<id>/orchestration/holds/<hold_code>/release  释放
    POST /api/v1/fulfillment-orders/<id>/orchestration/change  变更三分支（P1-4）

口径:
  · 本文件不做任何判定/推导（F5）：字段全部来自 `describe_order()` / `start_for_order()`;
  · 权限沿用 `fulfillment_order:update`（与行级动作同一动作码）；
  · 建单链路的自动启动不在本文件（§8 V5 调用点），这里只处理「查询 / 人工重试 / 变更」。
"""

import logging

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import get_current_user, require_permission
from meta.services.fulfillment_orchestration_service import (
    ALREADY_STARTED,
    CHANGE_NOT_ALLOWED,
    CHANGE_REJECTED_BY_FULFILLMENT,
    ORDER_NOT_FOUND,
    RUN_NOT_FOUND,
    FulfillmentOrchestrationService,
    OrchestrationStartError,
)

logger = logging.getLogger(__name__)

fulfillment_orchestration_bp = Blueprint(
    'fulfillment_orchestration', __name__, url_prefix='/api/v1/fulfillment-orders')

_service = None


def init_service(data_source=None):
    """测试传临时数据源；生产懒取 meta 库。"""
    global _service
    if data_source is not None:
        _service = FulfillmentOrchestrationService(data_source)
    elif _service is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path

        _service = FulfillmentOrchestrationService(
            get_data_source('sqlite', database=get_meta_db_path()))
    return _service


def _get_service():
    init_service()
    return _service


def _actor() -> str:
    user = get_current_user() or {}
    return (user.get('username') or user.get('display_name')
            or str(user.get('user_id') or ''))


def _error(error: OrchestrationStartError):
    if error.rule == ORDER_NOT_FOUND:
        status = 404
    elif error.rule in (RUN_NOT_FOUND, ALREADY_STARTED,
                        CHANGE_NOT_ALLOWED, CHANGE_REJECTED_BY_FULFILLMENT):
        status = 409          # 编排状态冲突：尚未启动 / 已终结 / 对端拒绝变更
    else:
        status = 400
    return error_response(str(error), code=error.rule, status=status,
                          details=error.details or None)


@fulfillment_orchestration_bp.route('/<int:order_id>/orchestration', methods=['GET'])
@require_permission('fulfillment_order:update')
def get_orchestration(order_id):
    """`?run_id=` 可查看历史 run（重规划后的旧 run 报 `replaced`）。"""
    try:
        result = _get_service().orchestration_progress(
            order_id, run_id=request.args.get('run_id') or None)
    except OrchestrationStartError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[fulfillment_orchestration] 查询失败: id=%s', order_id)
        return error_response('查询编排状态失败',
                              code='FULFILLMENT_ORCHESTRATION_QUERY_ERROR',
                              status=500, details=str(e))
    return ok(result)


@fulfillment_orchestration_bp.route('/<int:order_id>/orchestration/retry',
                                    methods=['POST'])
@require_permission('fulfillment_order:update')
def retry_orchestration(order_id):
    """仅在 `workflow_run_id` 为空或 run 缺失时补建（§7）。"""
    service = _get_service()
    try:
        current = service.describe_order(order_id)
        if current.get('workflow_run_id') and not current.get('run_missing'):
            return error_response(
                '该履约单已启动编排，无需重试', code=ALREADY_STARTED, status=409,
                details={'workflow_run_id': current['workflow_run_id']})
        with service.ds.transaction():
            service.start_for_order(order_id, trigger_kind='manual_retry',
                                    created_by=_actor() or 'system',
                                    force=bool(current.get('workflow_run_id')))
            result = service.describe_order(order_id)
    except OrchestrationStartError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[fulfillment_orchestration] 重试失败: id=%s', order_id)
        return error_response('启动编排失败', code='FULFILLMENT_ORCHESTRATION_START_FAILED',
                              status=500, details=str(e))
    return ok(result)


@fulfillment_orchestration_bp.route('/<int:order_id>/orchestration/holds',
                                    methods=['POST'])
@require_permission('fulfillment_order:update')
def apply_orchestration_hold(order_id):
    """挂步骤级 hold（P1-A）。body: {hold_code(必填), reason?}。"""
    body = request.get_json(silent=True) or {}
    try:
        result = _get_service().apply_hold(
            order_id, body.get('hold_code'),
            reason=str(body.get('reason') or ''), actor=_actor())
    except OrchestrationStartError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[fulfillment_orchestration] 挂 hold 失败: id=%s', order_id)
        return error_response('挂起步骤失败', code='FULFILLMENT_ORCHESTRATION_HOLD_FAILED',
                              status=500, details=str(e))
    return ok(result)


@fulfillment_orchestration_bp.route(
    '/<int:order_id>/orchestration/holds/<hold_code>/release', methods=['POST'])
@require_permission('fulfillment_order:update')
def release_orchestration_hold(order_id, hold_code):
    """释放 hold 并重推（pending→ready）。幂等：未激活时 released=0。"""
    body = request.get_json(silent=True) or {}
    try:
        result = _get_service().release_hold(
            order_id, hold_code,
            reason=str(body.get('reason') or ''), actor=_actor())
    except OrchestrationStartError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[fulfillment_orchestration] 释放 hold 失败: id=%s code=%s',
                         order_id, hold_code)
        return error_response('释放挂起失败',
                              code='FULFILLMENT_ORCHESTRATION_RELEASE_FAILED',
                              status=500, details=str(e))
    return ok(result)


@fulfillment_orchestration_bp.route('/<int:order_id>/orchestration/change',
                                    methods=['POST'])
@require_permission('fulfillment_order:update')
def apply_orchestration_change(order_id):
    """变更三分支（P1-4）。body: {delta(必填), reason?}。

    注意：**不包外层事务** —— 对端拒绝时 hold 必须保留（§7.2 失败出口），
    由 `apply_change` 自己控制「hold 先提交、补偿后判定」的分段事务。
    """
    body = request.get_json(silent=True) or {}
    try:
        result = _get_service().apply_change(
            order_id, body.get('delta'),
            reason=str(body.get('reason') or ''), actor=_actor())
    except OrchestrationStartError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[fulfillment_orchestration] 变更失败: id=%s', order_id)
        return error_response('变更处理失败',
                              code='FULFILLMENT_ORCHESTRATION_CHANGE_FAILED',
                              status=500, details=str(e))
    return ok(result)