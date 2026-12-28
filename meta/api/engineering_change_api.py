# -*- coding: utf-8 -*-
"""G4 工程变更单 API

    GET    /api/v1/engineering-changes                      列表
    GET    /api/v1/engineering-changes/<id>                 详情
    POST   /api/v1/engineering-changes                      创建（draft）
    POST   /api/v1/engineering-changes/diff                 diff 预览（只读）
    POST   /api/v1/engineering-changes/<id>/lines           新增明细（draft / in_review）
    PUT    /api/v1/engineering-changes/<id>/lines/<line_id> 修改明细（in_review 改后回 draft）
    DELETE /api/v1/engineering-changes/<id>/lines/<line_id> 删除明细（in_review 改后回 draft）
    POST   /api/v1/engineering-changes/<id>/submit          提交评审
    POST   /api/v1/engineering-changes/<id>/approve         批准
    POST   /api/v1/engineering-changes/<id>/reject          驳回
    POST   /api/v1/engineering-changes/<id>/cancel          取消
    POST   /api/v1/engineering-changes/<id>/apply           应用到生产 BOM
    PUT    /api/v1/engineering-changes/<id>/auto-apply      到期自动应用开关（P2-1）
    GET    /api/v1/engineering-changes/<id>/where-used      影响预览（只读）

依据:
  docs/specs/spec-project-g4-engineering-bom-2026-11-03.md §7 / §13

口径:
  · 统一响应契约（ok / error_response），禁止直接 jsonify。
  · 权限：view / create / approve / apply 四码；submit/cancel 归 create，
    reject 归 approve（与 §7 权限表一致）。回溯生效另需
    `engineering_change:backdated`（AC-G4-18，默认拒绝）。
  · 所有业务规则在服务层强制；本层只做参数解包、权限与 HTTP 映射。
"""
import logging
from typing import Any, Optional

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.core.permission_gate import evaluate_code
from meta.services.auth_middleware import get_current_user, require_permission
from meta.services.engineering_change_service import (
    EngineeringChangeError,
    EngineeringChangeService,
    create_service,
)

logger = logging.getLogger(__name__)

engineering_change_bp = Blueprint(
    'engineering_change', __name__, url_prefix='/api/v1/engineering-changes')

_service: Optional[EngineeringChangeService] = None


def init_service(data_source=None) -> EngineeringChangeService:
    """测试传内存 / 临时数据源；生产懒取 meta 库（与 CLI 共用 create_service）。"""
    global _service
    if data_source is not None:
        _service = EngineeringChangeService(data_source)
    elif _service is None:
        _service = create_service()
    return _service


def _get_service() -> EngineeringChangeService:
    init_service()
    return _service


def _actor() -> str:
    user = get_current_user() or {}
    return (user.get('username') or user.get('display_name')
            or str(user.get('user_id') or ''))


def _payload() -> dict:
    return request.get_json(silent=True) or {}


def _allow_backdated() -> bool:
    """AC-G4-18：具备 engineering_change:backdated 才允许回溯生效。"""
    return bool(evaluate_code(get_current_user(), 'engineering_change:backdated'))


def _error(e: EngineeringChangeError):
    status = 400
    if e.rule in ('EC_NOT_FOUND', 'EC_LINE_NOT_FOUND'):
        status = 404
    elif e.rule in ('EC_CONFLICT_APPROVED', 'EC_REVISION_DRIFT',
                    'EC_LINE_OVERLAP', 'EC_EFFECTIVE_DATE_CONFLICT',
                    'EC_BASELINE_DRIFT', 'EC_DIFF_PATH_AMBIGUOUS',
                    'EFF_AMBIGUOUS', 'EFF_RANGE_OVERLAP',
                    'item_structure_version_ambiguous'):
        status = 409
    elif e.rule in ('EC_SOD_APPROVER', 'EC_SOD_APPLIER'):
        status = 403
    details = dict(e.details or {})
    if e.field_name:
        details.setdefault('field', e.field_name)
    return error_response(e.message, code=e.rule, status=status,
                          details=details or None)


def _int_param(name: str) -> Optional[int]:
    raw = request.args.get(name)
    if raw in (None, ''):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


@engineering_change_bp.route('', methods=['GET'])
@engineering_change_bp.route('/', methods=['GET'])
@require_permission('engineering_change:read')
def list_engineering_changes():
    service = _get_service()
    page = _int_param('page') or 1
    page_size = _int_param('page_size') or 20
    try:
        result = service.list_changes(
            status=request.args.get('status'),
            item_id=_int_param('item_id'),
            project_id=_int_param('project_id'),
            page=page, page_size=page_size,
        )
    except EngineeringChangeError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[engineering_change] 列表查询失败')
        return error_response('工程变更单列表查询失败',
                              code='ENGINEERING_CHANGE_LIST_ERROR', status=500,
                              details=str(e))
    return ok(result)


@engineering_change_bp.route('/diff', methods=['POST'])
@require_permission('engineering_change:read')
def diff_engineering_change():
    payload = _payload()
    service = _get_service()
    try:
        result = service.diff_structures(
            payload.get('source_structure_id'),
            payload.get('target_structure_id'),
            payload.get('as_of'),
            mode=payload.get('mode') or 'single',
            max_depth=payload.get('max_depth'),
            limit=payload.get('limit'),
            effectivity_context=payload.get('effectivity_context'),
        )
    except EngineeringChangeError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[engineering_change] diff 预览失败')
        return error_response('工程 BOM 差异预览失败',
                              code='ENGINEERING_CHANGE_DIFF_ERROR', status=500,
                              details=str(e))
    return ok(result)


@engineering_change_bp.route('/<int:change_id>', methods=['GET'])
@require_permission('engineering_change:read')
def get_engineering_change(change_id):
    service = _get_service()
    try:
        result = service.get_change(change_id)
    except EngineeringChangeError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[engineering_change] 详情查询失败: id=%s', change_id)
        return error_response('工程变更单详情查询失败',
                              code='ENGINEERING_CHANGE_DETAIL_ERROR', status=500,
                              details=str(e))
    return ok(result)


@engineering_change_bp.route('', methods=['POST'])
@engineering_change_bp.route('/', methods=['POST'])
@require_permission('engineering_change:create')
def create_engineering_change():
    payload = _payload()
    lines = payload.get('lines')
    if lines is not None and not isinstance(lines, list):
        return error_response('lines 必须为数组', code='INVALID_PARAMETER',
                              status=400, details={'field': 'lines'})
    service = _get_service()
    try:
        result = service.create_change(
            change_type=payload.get('change_type'),
            title=payload.get('title'),
            reason=payload.get('reason'),
            effective_date=payload.get('effective_date'),
            project_id=payload.get('project_id'),
            lines=lines or [],
            actor=_actor(),
            allow_backdated=_allow_backdated(),
        )
    except EngineeringChangeError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[engineering_change] 创建失败')
        return error_response('工程变更单创建失败',
                              code='ENGINEERING_CHANGE_CREATE_ERROR', status=500,
                              details=str(e))
    return ok(result)


@engineering_change_bp.route('/<int:change_id>/lines', methods=['POST'])
@require_permission('engineering_change:create')
def add_engineering_change_line(change_id):
    try:
        result = _get_service().add_line(change_id, _payload(), actor=_actor())
    except EngineeringChangeError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[engineering_change] 新增明细失败: id=%s', change_id)
        return error_response('工程变更明细新增失败',
                              code='ENGINEERING_CHANGE_LINE_ERROR', status=500,
                              details=str(e))
    return ok(result)


@engineering_change_bp.route('/<int:change_id>/lines/<int:line_id>',
                             methods=['PUT'])
@require_permission('engineering_change:create')
def update_engineering_change_line(change_id, line_id):
    try:
        result = _get_service().update_line(change_id, line_id, _payload(),
                                            actor=_actor())
    except EngineeringChangeError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[engineering_change] 修改明细失败: id=%s line=%s',
                         change_id, line_id)
        return error_response('工程变更明细修改失败',
                              code='ENGINEERING_CHANGE_LINE_ERROR', status=500,
                              details=str(e))
    return ok(result)


@engineering_change_bp.route('/<int:change_id>/lines/<int:line_id>',
                             methods=['DELETE'])
@require_permission('engineering_change:create')
def delete_engineering_change_line(change_id, line_id):
    try:
        result = _get_service().delete_line(change_id, line_id, actor=_actor())
    except EngineeringChangeError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[engineering_change] 删除明细失败: id=%s line=%s',
                         change_id, line_id)
        return error_response('工程变更明细删除失败',
                              code='ENGINEERING_CHANGE_LINE_ERROR', status=500,
                              details=str(e))
    return ok(result)


@engineering_change_bp.route('/<int:change_id>/submit', methods=['POST'])
@require_permission('engineering_change:create')
def submit_engineering_change(change_id):
    payload = _payload()
    try:
        result = _get_service().submit(change_id, actor=_actor(),
                                       note=payload.get('comment'))
    except EngineeringChangeError as e:
        return _error(e)
    return ok(result)


@engineering_change_bp.route('/<int:change_id>/approve', methods=['POST'])
@require_permission('engineering_change:approve')
def approve_engineering_change(change_id):
    payload = _payload()
    try:
        result = _get_service().approve(change_id, actor=_actor(),
                                        comment=payload.get('comment'))
    except EngineeringChangeError as e:
        return _error(e)
    return ok(result)


@engineering_change_bp.route('/<int:change_id>/reject', methods=['POST'])
@require_permission('engineering_change:approve')
def reject_engineering_change(change_id):
    payload = _payload()
    try:
        result = _get_service().reject(change_id, payload.get('reason'),
                                       actor=_actor())
    except EngineeringChangeError as e:
        return _error(e)
    return ok(result)


@engineering_change_bp.route('/<int:change_id>/cancel', methods=['POST'])
@require_permission('engineering_change:create')
def cancel_engineering_change(change_id):
    payload = _payload()
    try:
        result = _get_service().cancel(change_id, actor=_actor(),
                                       reason=payload.get('reason'))
    except EngineeringChangeError as e:
        return _error(e)
    return ok(result)


@engineering_change_bp.route('/<int:change_id>/auto-apply', methods=['PUT'])
@require_permission('engineering_change:apply')
def set_engineering_change_auto_apply(change_id):
    """P2-1：设置 / 取消「到期自动应用」（复用 apply 权限）。"""
    payload = _payload()
    enabled = payload.get('enabled', payload.get('is_auto_apply'))
    if enabled is None:
        return error_response('enabled 不能为空', code='INVALID_PARAMETER',
                              status=400, details={'field': 'enabled'})
    try:
        result = _get_service().set_auto_apply(change_id, enabled, actor=_actor())
    except EngineeringChangeError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[engineering_change] 自动应用开关失败: id=%s', change_id)
        return error_response('到期自动应用设置失败',
                              code='ENGINEERING_CHANGE_AUTO_APPLY_ERROR',
                              status=500, details=str(e))
    return ok(result)


@engineering_change_bp.route('/<int:change_id>/apply', methods=['POST'])
@require_permission('engineering_change:apply')
def apply_engineering_change(change_id):
    try:
        result = _get_service().apply(change_id, actor=_actor(),
                                      allow_backdated=_allow_backdated())
    except EngineeringChangeError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[engineering_change] 应用失败: id=%s', change_id)
        return error_response('工程变更应用失败',
                              code='ENGINEERING_CHANGE_APPLY_ERROR', status=500,
                              details=str(e))
    return ok(result)


@engineering_change_bp.route('/<int:change_id>/where-used', methods=['GET'])
@require_permission('engineering_change:read')
def where_used_engineering_change(change_id):
    service = _get_service()
    try:
        depth = request.args.get('depth', type=int) or 1
        limit = request.args.get('limit', type=int) or 500
        result = service.where_used(change_id, depth=depth, limit=limit)
    except EngineeringChangeError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[engineering_change] 影响预览失败: id=%s', change_id)
        return error_response('工程变更影响预览失败',
                              code='ENGINEERING_CHANGE_WHERE_USED_ERROR', status=500,
                              details=str(e))
    return ok(result)
