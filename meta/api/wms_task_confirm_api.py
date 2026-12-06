# -*- coding: utf-8 -*-
"""作业层任务确认 / 读数冲销 REST 蓝图（A15 §2 / §5）。

路由::

    POST /api/v1/tasks/<task_id>/confirm
    POST /api/v1/tasks/<task_id>/measurements/<record_id>/reverse

纪律（SOT-E32）:
  · 入口层只做鉴权 + 结构校验 + 分流 + 错误映射 + 审计，零业务写入；
    所有写库只能经 `WorkExecutionService` / `ProductionReportingService`。
  · 分流按 `task_kind_profile` 配置（SOT-E14），不按 task_kind 硬编码。
  · 响应只透传服务投影，不自行拼装数量/状态。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.auth_middleware import (
    get_current_user, require_permission)
from meta.services.asset_task_service import AssetTaskService
from meta.services.inventory_guard_service import InventoryError
from meta.services.production_reporting_service import ProductionReportingService
from meta.services.work_execution_service import WorkExecutionService

logger = logging.getLogger(__name__)

wms_task_confirm_bp = Blueprint('wms_task_confirm', __name__)

#: A15 未收口前的兜底权限码
CONFIRM_PERMISSION = 'warehouse_task:confirm'
REVERSE_PERMISSION = 'measurement_record:reverse'

#: 业务错误码 → HTTP 状态（未列出的一律 422）
_HTTP_STATUS = {
    'TASK_QTY_EXCEEDED': 409,
    'TASK_STATUS_INVALID': 409,
    'TASK_BATCH_MISMATCH': 409,
    'TASK_SERIAL_MISMATCH': 409,
    'TASK_SERIAL_DUPLICATE': 409,
    'TASK_SERIAL_NOT_FOUND': 409,
    'TASK_SERIAL_STATUS_INVALID': 409,
    'TASK_SERIAL_LOCATION_MISMATCH': 409,
    'TASK_HU_CONTENT_MISMATCH': 409,
    'TASK_HU_CONTENT_UOM_MISMATCH': 409,
    'TASK_EXCEPTION_OPEN': 409,
    'TASK_WT_REQUIRED': 409,
    # RF 扫码证据（提供即校验；见 assert_scan_evidence）
    'TASK_SCAN_LOCATION_MISMATCH': 409,
    'TASK_SCAN_ITEM_MISMATCH': 409,
    'TASK_SCAN_BATCH_MISMATCH': 409,
    'TASK_SCAN_HU_MISMATCH': 409,
    'TASK_SCAN_EVIDENCE_INCOMPLETE': 422,
    'TASK_SCAN_EQUIPMENT_MISMATCH': 409,
    'TASK_SCAN_CONTEXT_UNSUPPORTED': 409,
    'TASK_NOTE_REQUIRED': 422,
    'TASK_CONCLUSION_INVALID': 422,
    'TASK_BATCH_EXPIRED': 409,
    'TASK_STOCK_FROZEN': 409,
    'PRODUCTION_OUTPUT_ALREADY_REPORTED': 409,
    'MEASUREMENT_ALREADY_REVERSED': 409,
    'MEASUREMENT_TASK_MISMATCH': 409,
    'TASK_FEATURE_DISABLED': 403,
    'TASK_ORG_FEATURE_DISABLED': 403,
    'INV_POSTING_DISABLED': 403,
    'TASK_USE_PRODUCTION_REPORTING': 409,
    'TASK_NOT_FOUND': 404,
    'MEASUREMENT_NOT_FOUND': 404,
    'TASK_EXCEPTION_NOT_FOUND': 404,
    # 资产作业（P1-1）：物理事实缺失 / 配置错误
    'ASSET_TASK_NOT_FOUND': 404,
    'ASSET_EQUIPMENT_NOT_FOUND': 404,
    'ASSET_WT_NOT_ALLOWED': 409,
    # 移动步骤模板未注册（I4 fail-closed）
    'MOBILE_PROFILE_INVALID': 409,
    # 离线回放复核（P2-5 / S14）；NOT_ALLOWED / EXPIRED 走默认 422
    'TASK_OFFLINE_NOT_OWNER': 403,
    'TASK_OFFLINE_CONFLICT': 409,
    'TASK_OFFLINE_STATUS_INVALID': 409,
    'TASK_OFFLINE_CLOCK_SKEW': 409,
    # 照片/签名证据（P2-6 / S15）；未注册结果类型走 409
    'TASK_EVIDENCE_UNSUPPORTED': 409,
    'TASK_EVIDENCE_REQUIRED': 422,
    'TASK_EVIDENCE_TOO_MANY': 422,
    'TASK_EVIDENCE_INVALID': 422,
}

#: 后端已知的移动步骤模板键（§5.1：取值域由代码注册表决定，DB 只存键）
KNOWN_MOBILE_PROFILES = frozenset({
    'none', 'wms_default', 'count_default', 'asset_default',
    'acceptance_default', 'service_default',
})

_ds_override = None


def init_wms_task_confirm_data_source(data_source=None):
    """测试注入临时数据源；生产缺省懒取 meta 库。"""
    global _ds_override
    if data_source is not None:
        _ds_override = data_source
    return _ds_override


def _data_source():
    if _ds_override is not None:
        return _ds_override
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _actor(user) -> Optional[str]:
    from meta.core.actor_directory import canonical_actor_id
    return canonical_actor_id(user) or None


def _error(error: InventoryError):
    status = _HTTP_STATUS.get(error.code, 422)
    details = dict(error.details or {})
    if error.code == 'TASK_USE_PRODUCTION_REPORTING':
        details['hint'] = 'report'
    return error_response(error.message, code=error.code, status=status,
                          details=details or None)


def _validate_confirm_payload(payload: Any) -> None:
    """结构校验（不做业务校验；业务校验归服务）。"""
    if not isinstance(payload, dict):
        raise InventoryError('TASK_PAYLOAD_INVALID', '请求体必须为 JSON 对象')
    if not str(payload.get('client_token') or '').strip():
        raise InventoryError('TASK_TOKEN_REQUIRED', '确认缺少 client_token')
    lines = payload.get('lines')
    if lines is None:
        lines = []
    if not isinstance(lines, list):
        raise InventoryError('TASK_LINE_REQUIRED', '确认行必须为数组')
    # 行数需求归服务（S8）：结果型 profile 允许零行，其余仍要求 ≥1 行


def _use_production_reporting(profile: Dict[str, Any]) -> bool:
    """生产报工分流（D2）：result_profile=operation_qty 走报工服务。

    wo_pair 的其它结果型（如 service_result）走通用确认 → 结果落点，
    服务作业零行确认不应进入报工链路。
    """
    return (profile.get('result_profile') or '') == 'operation_qty'


def _has_asset_task(ds, task_id) -> bool:
    """任务是否挂资产作业事实行；缺表按否（兼容未装资产模块的库）。"""
    try:
        sql, params = apply_tenant_scope(
            'SELECT 1 FROM asset_tasks WHERE task_id = ? LIMIT 1', [task_id],
            'asset_tasks', data_source=ds)
        return bool(ds.query(sql, params))
    except Exception:  # noqa: BLE001 - 缺表按不存在
        return False


def _assert_mobile_profile(profile: Dict[str, Any]) -> None:
    """未知移动模板一律 fail-closed（I4）；缺列/缺省值不阻断桌面端确认。"""
    mobile_profile = profile.get('mobile_profile')
    if mobile_profile and mobile_profile != 'none' \
            and mobile_profile not in KNOWN_MOBILE_PROFILES:
        raise InventoryError(
            'MOBILE_PROFILE_INVALID',
            '移动步骤模板未注册：%s' % mobile_profile,
            {'mobile_profile': mobile_profile})


@wms_task_confirm_bp.route('/api/v1/tasks/<task_id>/confirm',
                           methods=['POST'])
@require_permission(CONFIRM_PERMISSION)
def confirm_task_route(task_id):
    payload = request.get_json(silent=True)
    try:
        _validate_confirm_payload(payload)
        ds = _data_source()
        service = WorkExecutionService(ds)
        task = service.load_task(task_id)
        kind = task.get('task_kind')
        # §C3 路由顺序：空 kind 仅当挂 asset_tasks 事实行时才进入资产分支
        has_asset = _has_asset_task(ds, task_id) if not kind else False
        if not kind and not has_asset:
            raise InventoryError('TASK_NOT_WORK_TASK', '任务不是作业类任务',
                                 {'task_id': task_id})
        profile = service.profile_for(kind) if kind else {}
        _assert_mobile_profile(profile)
        actor = _actor(get_current_user())
        is_asset = (profile.get('result_profile') or '') == 'asset_result' \
            or has_asset
        if is_asset:
            # 资产确认不读库存扫码证据（无 warehouse_tasks / inventory_transactions）
            result = AssetTaskService(ds).confirm(task_id, payload, actor)
        else:
            # RF 扫码证据：两条分支（生产报工 / 通用确认）之前统一校验
            if payload.get('scan_evidence') is not None:
                service.assert_scan_evidence(task_id, payload, task=task)
            if _use_production_reporting(profile):
                result = ProductionReportingService(ds).report(
                    task_id, payload, actor)
            else:
                result = service.confirm_task(task_id, payload, actor)
    except InventoryError as error:
        return _error(error)
    data = dict(result or {})
    data.setdefault('idempotent_replay', False)
    return ok(data)


@wms_task_confirm_bp.route('/api/v1/tasks/<task_id>/exceptions',
                           methods=['POST'])
@require_permission(CONFIRM_PERMISSION)
def report_exception_route(task_id):
    """RF 独立异常上报（不移动货物、不产生库存事务）。

    幂等锚 = `client_token`（写入 `task_events.event_type='exception_report'`）。
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response('请求体必须为 JSON 对象',
                              code='TASK_PAYLOAD_INVALID', status=422)
    try:
        service = WorkExecutionService(_data_source())
        task = service.load_task(task_id)
        if not task.get('task_kind'):
            raise InventoryError('TASK_NOT_WORK_TASK', '任务不是作业类任务',
                                 {'task_id': task_id})
        result = service.report_exception(
            task_id, payload, _actor(get_current_user()))
    except InventoryError as error:
        return _error(error)
    data = dict(result or {})
    data.setdefault('idempotent_replay', False)
    return ok(data)


@wms_task_confirm_bp.route(
    '/api/v1/tasks/<task_id>/measurements/<record_id>/reverse',
    methods=['POST'])
@require_permission(REVERSE_PERMISSION)
def reverse_measurement_route(task_id, record_id):
    payload = request.get_json(silent=True) or {}
    try:
        result = WorkExecutionService(_data_source()).reverse_measurement(
            task_id, record_id, payload, _actor(get_current_user()))
    except InventoryError as error:
        return _error(error)
    return ok(result)


@wms_task_confirm_bp.route(
    '/api/v1/tasks/<task_id>/exceptions/<exception_id>/escalate',
    methods=['POST'])
@require_permission(CONFIRM_PERMISSION)
def escalate_exception_route(task_id, exception_id):
    payload = request.get_json(silent=True) or {}
    try:
        ds = _data_source()
        if not ds.query(
                'SELECT 1 FROM task_exceptions WHERE id = ? AND task_id = ?',
                [exception_id, task_id]):
            raise InventoryError(
                'TASK_EXCEPTION_NOT_FOUND', '异常不存在或不属于该任务',
                {'task_id': task_id, 'exception_id': exception_id})
        result = WorkExecutionService(ds).escalate_exception(
            exception_id, payload, _actor(get_current_user()))
    except InventoryError as error:
        return _error(error)
    return ok(result)
