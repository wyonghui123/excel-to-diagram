# -*- coding: utf-8 -*-
"""工单执行入口 API（项目侧 G13）

    POST /api/v1/work-orders/<id>/start   开始作业
    POST /api/v1/work-orders/<id>/close   关单（Resolved → Closed，成本定稿）
    POST /api/v1/work-orders/<id>/cancel  取消（未领料未退为前置）

口径:
  · New → In Progress；`source_demand_type='project_task'` 的工单在同一事务内
    调用 `create_operation_tasks` 生成执行 tasks（幂等），其它来源不生成。
  · 桥接失败整体回滚，不出现「工单已开工但无任务」的半成品。
  · 关闭/取消只允许走本文件专用入口；通用 BO 更新写终态由拦截器拒绝。
  · 权限沿用 `work_order:update`（与通用 BO 更新同一动作码）。
"""

import logging
from typing import Optional

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import get_current_user, require_permission
from meta.services.work_order_closure_service import WorkOrderClosureService
from meta.services.work_order_execution_service import BridgeError
from meta.services.work_order_service import WorkOrderError, WorkOrderService

logger = logging.getLogger(__name__)

work_order_bp = Blueprint(
    'work_order_execution', __name__, url_prefix='/api/v1/work-orders')

_service: Optional[WorkOrderService] = None


def init_service(data_source=None) -> WorkOrderService:
    """测试传内存 / 临时数据源；生产懒取 meta 库（路径走 get_meta_db_path）。"""
    global _service
    if data_source is not None:
        _service = WorkOrderService(data_source)
    elif _service is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        data_source = get_data_source('sqlite', database=get_meta_db_path())
        _service = WorkOrderService(data_source)
    return _service


def _get_service() -> WorkOrderService:
    init_service()
    return _service


def _actor() -> str:
    user = get_current_user() or {}
    return (user.get('username') or user.get('display_name')
            or str(user.get('user_id') or ''))


def _work_order_error(error: WorkOrderError):
    """WorkOrderError → 统一错误响应（404 仅用于工单不存在）。"""
    status = 404 if error.rule == 'ST_NOT_FOUND' else 400
    return error_response(str(error), code=error.rule or 'INVALID_PARAMETER',
                          status=status,
                          details=error.details or (
                              {'field': error.field_name}
                              if error.field_name else None))


#: 技术完成事件允许透传的 payload 键（故障码/原因/处置措施）
_RESOLVE_PAYLOAD_KEYS = ('failure_code', 'failure_code_id', 'root_cause',
                         'action_taken')


@work_order_bp.route('/<int:work_order_id>/start', methods=['POST'])
@require_permission('work_order:update')
def start_work_order(work_order_id):
    payload = request.get_json(silent=True) or {}
    service = _get_service()
    try:
        with service.ds.transaction():
            result = service.start_work_order(
                work_order_id,
                actor=_actor(),
                created_by=_actor(),
                executor_type=payload.get('executor_type') or 'human',
            )
    except BridgeError as e:
        return error_response(str(e), code=e.rule or 'BRIDGE_ERROR', status=400,
                              details=e.details or None)
    except WorkOrderError as e:
        status = 404 if e.rule == 'ST_NOT_FOUND' else 400
        return error_response(str(e), code=e.rule or 'INVALID_PARAMETER',
                              status=status,
                              details={'field': e.field_name} if e.field_name
                              else None)
    except Exception as e:  # noqa: BLE001
        logger.exception('[work_order] 开始作业失败: id=%s', work_order_id)
        return error_response('开始作业失败', code='WORK_ORDER_START_ERROR',
                              status=500, details=str(e))
    return ok(result)


@work_order_bp.route('/<int:work_order_id>/hold', methods=['POST'])
@require_permission('work_order:update')
def hold_work_order(work_order_id):
    """In Progress → Waiting：挂起工单并暂停 SLA 里程碑。"""
    payload = request.get_json(silent=True) or {}
    service = _get_service()
    try:
        with service.ds.transaction():
            result = service.pause(
                work_order_id, actor=_actor(),
                note=payload.get('note') or payload.get('reason'))
    except WorkOrderError as e:
        return _work_order_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[work_order] 挂起失败: id=%s', work_order_id)
        return error_response('挂起失败', code='WORK_ORDER_HOLD_ERROR',
                              status=500, details=str(e))
    return ok(result)


@work_order_bp.route('/<int:work_order_id>/resume', methods=['POST'])
@require_permission('work_order:update')
def resume_work_order(work_order_id):
    """Waiting → In Progress：恢复工单并顺延 SLA 到期时间。"""
    payload = request.get_json(silent=True) or {}
    service = _get_service()
    try:
        with service.ds.transaction():
            result = service.resume(
                work_order_id, actor=_actor(),
                note=payload.get('note') or payload.get('reason'))
    except WorkOrderError as e:
        return _work_order_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[work_order] 恢复失败: id=%s', work_order_id)
        return error_response('恢复失败', code='WORK_ORDER_RESUME_ERROR',
                              status=500, details=str(e))
    return ok(result)


@work_order_bp.route('/<int:work_order_id>/resolve', methods=['POST'])
@require_permission('work_order:update')
def resolve_work_order(work_order_id):
    """New / In Progress / Waiting → Resolved：技术完成结算（TECO）。"""
    payload = request.get_json(silent=True) or {}
    event_payload = {key: payload[key] for key in _RESOLVE_PAYLOAD_KEYS
                     if payload.get(key) not in (None, '')}
    service = _get_service()
    try:
        with service.ds.transaction():
            result = service.resolve_event(
                work_order_id, occurred_at=payload.get('occurred_at'),
                actor=_actor(), payload=event_payload or None,
                note=payload.get('note'),
                override_reason=(payload.get('override_reason')
                                 or payload.get('teco_override_reason')))
    except WorkOrderError as e:
        return _work_order_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[work_order] 技术完成失败: id=%s', work_order_id)
        return error_response('技术完成失败', code='WORK_ORDER_RESOLVE_ERROR',
                              status=500, details=str(e))
    return ok(result)


@work_order_bp.route('/<int:work_order_id>/close', methods=['POST'])
@require_permission('work_order:update')
def close_work_order(work_order_id):
    """Resolved → Closed：校验无未清事项 → 成本定稿 → 写 closed_at（幂等）。"""
    payload = request.get_json(silent=True) or {}
    service = _get_service()
    try:
        with service.ds.transaction():
            result = WorkOrderClosureService(service.ds).close_work_order(
                work_order_id, actor=_actor(),
                reason=payload.get('reason'), payload=payload)
    except WorkOrderError as e:
        status = 404 if e.rule == 'ST_NOT_FOUND' else 400
        return error_response(str(e), code=e.rule or 'INVALID_PARAMETER',
                              status=status,
                              details=e.details or (
                                  {'field': e.field_name} if e.field_name else None))
    except Exception as e:  # noqa: BLE001
        logger.exception('[work_order] 关单失败: id=%s', work_order_id)
        return error_response('关单失败', code='WORK_ORDER_CLOSE_ERROR',
                              status=500, details=str(e))
    return ok(result)


@work_order_bp.route('/<int:work_order_id>/cancel', methods=['POST'])
@require_permission('work_order:update')
def cancel_work_order(work_order_id):
    """New / In Progress / Waiting → Cancelled；有已领未退则阻断。"""
    payload = request.get_json(silent=True) or {}
    service = _get_service()
    try:
        with service.ds.transaction():
            result = WorkOrderClosureService(service.ds).cancel_work_order(
                work_order_id, actor=_actor(),
                reason=payload.get('reason'), payload=payload)
    except WorkOrderError as e:
        status = 404 if e.rule == 'ST_NOT_FOUND' else 400
        return error_response(str(e), code=e.rule or 'INVALID_PARAMETER',
                              status=status,
                              details=e.details or (
                                  {'field': e.field_name} if e.field_name else None))
    except Exception as e:  # noqa: BLE001
        logger.exception('[work_order] 取消失败: id=%s', work_order_id)
        return error_response('取消失败', code='WORK_ORDER_CANCEL_ERROR',
                              status=500, details=str(e))
    return ok(result)


def _blockers(work_order_id, mode):
    service = _get_service()
    closure = WorkOrderClosureService(service.ds)
    try:
        return ok(closure.list_blockers(work_order_id, mode))
    except WorkOrderError as e:
        return _work_order_error(e)


@work_order_bp.route('/<int:work_order_id>/close-blockers', methods=['GET'])
@require_permission('work_order:read')
def close_blockers(work_order_id):
    """只读：关单前置阻断清单（无阻断时 closeable=true）。"""
    return _blockers(work_order_id, 'close')


@work_order_bp.route('/<int:work_order_id>/cancel-blockers', methods=['GET'])
@require_permission('work_order:read')
def cancel_blockers(work_order_id):
    """只读：取消前置阻断清单（已领未退物料）。"""
    return _blockers(work_order_id, 'cancel')
