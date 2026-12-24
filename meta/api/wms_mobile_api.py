# -*- coding: utf-8 -*-
"""RF / 移动端执行视图（只读）— `GET /api/v1/tasks/<task_id>/work`。

设计纪律:
  · 只读投影：不落列、不写库；数量/状态一律来自既有权威源。
  · 可见性复用 `meta.core.task_inbox.task_detail`（fail-closed），不复制一套判据。
  · `scan_targets` 由物理事实推导（源/目标库位、batch_id、hu_id、
    serial_tracked），**不按 task_kind 硬编码**，避免新增作业类型时漏配置。
  · 异常类型白名单从 `EXCEPTION_MATRIX` 派生，不新增第二份清单（SSoT §14.2-R2）。
  · 辅助字段（条码/效期/序列号标记）读不到时降级 None，不让整页 500。

对应方案: docs/specs/plan-rf-mobile-batch2-2026-11-27.md §6.1(2) / §13.1-C2
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from flask import Blueprint

from meta.api._response_contract import json_response
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.core.permission_gate import evaluate_code
from meta.core.task_inbox import task_detail
from meta.core.task_kind_profile import TaskKindProfileError, load_profile
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_errors import TenantEnforcementError
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.auth_middleware import get_current_user, login_required
from meta.services.work_execution_service import (
    ACCEPTANCE_RESULTS, CONCLUSION_NOTE_REQUIRED, CONFIRMABLE_STATUSES,
    EXCEPTION_MATRIX, RESULT_EVIDENCE_POLICY, WorkExecutionService,
)
from meta.core.coercion import is_blank

logger = logging.getLogger(__name__)

wms_mobile_bp = Blueprint('wms_mobile', __name__)

CONFIRM_PERMISSION = 'warehouse_task:confirm'

#: 终端形态默认值：后端不做设备识别，前端按「本地覆盖 > 本字段 > 屏宽」兜底。
UI_PROFILES = ('pda', 'tablet', 'desktop')
DEFAULT_UI_PROFILE = 'pda'

#: 主查询：只依赖核心列（可选列走 _scalar 降级读取）
_WORK_SQL = """
SELECT wt.qty, wt.uom_id, wt.stock_status, wt.hu_id, wt.batch_id,
       wt.from_location_id, wt.to_location_id, wt.item_id,
       fl.code AS from_code, tl.code AS to_code,
       i.code AS item_code, i.name AS item_name,
       b.batch_no
FROM warehouse_tasks wt
LEFT JOIN locations fl ON fl.id = wt.from_location_id
LEFT JOIN locations tl ON tl.id = wt.to_location_id
LEFT JOIN items i ON i.id = wt.item_id
LEFT JOIN batches b ON b.id = wt.batch_id
WHERE wt.task_id = ? AND wt.tenant_id = ?
LIMIT 1
"""

#: 资产作业投影：无 warehouse_tasks 行，物理事实来自 asset_tasks + equipment
_ASSET_WORK_SQL = """
SELECT at.asset_action, at.equipment_id, at.to_location_id,
       COALESCE(at.from_location_id, e.location_id) AS from_location_id,
       fl.code AS from_code, tl.code AS to_code,
       e.equipment_no, e.name AS equipment_name
FROM asset_tasks at
LEFT JOIN equipment e ON e.id = at.equipment_id
LEFT JOIN locations fl ON fl.id = COALESCE(at.from_location_id, e.location_id)
LEFT JOIN locations tl ON tl.id = at.to_location_id
WHERE at.task_id = ? AND at.tenant_id = ?
LIMIT 1
"""

#: 盘点作业投影：无 warehouse_tasks 行，物理事实来自 inventory_count_lines
_COUNT_WORK_SQL = """
SELECT cl.id AS count_line_id, cl.count_id, cl.item_id, cl.location_id,
       cl.batch_id, cl.uom_id, cl.stock_status, cl.snapshot_qty, cl.counted_qty,
       l.code AS location_code, i.code AS item_code, i.name AS item_name,
       b.batch_no
FROM inventory_count_lines cl
LEFT JOIN locations l ON l.id = cl.location_id
LEFT JOIN items i ON i.id = cl.item_id
LEFT JOIN batches b ON b.id = cl.batch_id
WHERE cl.id = ? AND cl.tenant_id = ?
LIMIT 1
"""

#: 验收作业投影：无 warehouse_tasks 行，物理事实来自 equipment_installations
_ACCEPTANCE_WORK_SQL = """
SELECT ei.id AS installation_id, ei.equipment_id, ei.location_id,
       ei.installed_at, e.equipment_no, e.name AS equipment_name,
       l.code AS location_code
FROM equipment_installations ei
LEFT JOIN equipment e ON e.id = ei.equipment_id
LEFT JOIN locations l ON l.id = ei.location_id
WHERE ei.id = ? AND ei.tenant_id = ?
LIMIT 1
"""

#: 服务作业投影：无 warehouse_tasks 行，物理事实来自 work_order_operations
_SERVICE_WORK_SQL = """
SELECT o.id AS operation_id, o.work_order_id, o.operation_name,
       o.status AS operation_status, o.planned_duration_minutes,
       w.work_order_no,
       l.id AS location_id, l.code AS location_code
FROM work_order_operations o
LEFT JOIN work_orders w ON w.id = o.work_order_id
LEFT JOIN equipment e ON e.id = w.equipment_id
LEFT JOIN locations l ON l.id = e.location_id
WHERE o.id = ? AND o.tenant_id = ?
LIMIT 1
"""

_ds_override = None


def init_wms_mobile_data_source(data_source=None):
    """测试注入临时数据源；生产缺省懒取 meta 库。"""
    global _ds_override
    if data_source is not None:
        _ds_override = data_source
    return _ds_override


def _data_source():
    if _ds_override is not None:
        return _ds_override
    return get_data_source('sqlite', database=get_meta_db_path())


def _actor(user) -> Optional[str]:
    from meta.core.actor_directory import canonical_actor_id
    return canonical_actor_id(user) or None


#: 执行配置安全默认（profile 缺失 / kind 为空时 fail-closed）
_EXECUTION_DEFAULT = {
    'mobile_enabled': False,
    'mobile_profile': 'none',
    'offline_allowed': False,
    'offline_ttl_minutes': 0,
}


def execution_profile(ds, kind: Any) -> Dict[str, Any]:
    """按 task_kind 读终端执行配置；缺表 / 缺行 / 查询异常一律安全默认。"""
    if is_blank(kind):
        return dict(_EXECUTION_DEFAULT)
    base, base_params = apply_tenant_scope(
        'SELECT is_mobile_enabled, mobile_profile, is_offline_allowed '
        'FROM task_kind_profiles WHERE kind = ? LIMIT 1',
        [kind], 'task_kind_profiles', data_source=ds)
    try:
        sql, params = apply_tenant_scope(
            'SELECT is_mobile_enabled, mobile_profile, is_offline_allowed, '
            'offline_ttl_minutes FROM task_kind_profiles '
            'WHERE kind = ? LIMIT 1', [kind], 'task_kind_profiles',
            data_source=ds)
        rows = ds.query(sql, params)
    except Exception as e:  # noqa: BLE001 - 老库缺列不阻断执行页
        logger.warning('[wms-mobile] 离线时效列缺失，退回基础配置: %s', e)
        try:
            rows = ds.query(base, base_params)
        except Exception as inner:  # noqa: BLE001 - 老库缺列不阻断执行页
            logger.warning('[wms-mobile] 执行配置读取失败，按安全默认: %s', inner)
            return dict(_EXECUTION_DEFAULT)
    if not rows:
        return dict(_EXECUTION_DEFAULT)
    row = rows[0]
    profile = row['mobile_profile']
    return {
        'mobile_enabled': bool(row['is_mobile_enabled']),
        'mobile_profile': profile if not is_blank(profile) else 'none',
        'offline_allowed': bool(row['is_offline_allowed']),
        'offline_ttl_minutes': _int_or_zero(row.get('offline_ttl_minutes')),
    }


def _int_or_zero(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def allowed_exception_types() -> List[str]:
    """可走 manual_review 的异常类型（唯一源 = EXCEPTION_MATRIX）。"""
    return sorted(t for t, resolutions in EXCEPTION_MATRIX.items()
                  if 'manual_review' in resolutions)


def _scalar(ds, table: str, column: str, row_id: Any) -> Any:
    """读单列；缺表 / 缺列 / 无行 / 查询失败一律 None（辅助字段降级）。"""
    if is_blank(row_id):
        return None
    try:
        sql, params = apply_tenant_scope(
            'SELECT {0} AS v FROM {1} WHERE id = ?'.format(column, table),
            [row_id], table, data_source=ds)
        rows = ds.query(sql, params)
    except Exception:  # noqa: BLE001 - 老库缺列不阻断详情
        return None
    return rows[0]['v'] if rows else None


def _primary_barcode(ds, item_id: Any) -> Optional[str]:
    """商品主条码：唯一真源 = item_barcodes（spec I-35），items.barcode 只是派生列。

    取启用态、优先 is_primary；缺表 / 查询失败一律 None（辅助字段降级）。
    """
    if is_blank(item_id):
        return None
    try:
        sql, params = apply_tenant_scope(
            'SELECT barcode AS v FROM item_barcodes WHERE item_id = ? '
            "AND status = 'active' ORDER BY is_primary DESC, id ASC LIMIT 1",
            [item_id], 'item_barcodes', data_source=ds)
        rows = ds.query(sql, params)
    except Exception:  # noqa: BLE001 - 老库缺表不阻断详情
        return None
    return rows[0]['v'] if rows else None


def _open_exceptions(ds, task_id: str) -> List[Dict[str, Any]]:
    """未处置异常（open / 待审核 / 已升级）；v387 起 manual_review 不再写 resolved。"""
    try:
        sql, params = apply_tenant_scope(
            'SELECT id, seq, exception_type, status, resolution, reason_code, '
            'note, created_at FROM task_exceptions WHERE task_id = ? '
            "AND status IN ('open', 'pending_review', 'escalated') "
            'ORDER BY seq', [task_id], 'task_exceptions', data_source=ds)
        rows = ds.query(sql, params)
    except Exception:  # noqa: BLE001 - 缺表时视为无未处置异常
        return []
    return [dict(r) for r in rows]


def _scan_targets(row: Dict[str, Any], serial_tracked: Any) -> Dict[str, Any]:
    """扫码目标推导：源库位优先（取货防错），无源时取目标库位。"""
    role = 'from' if not is_blank(row.get('from_location_id')) else 'to'
    return {
        'location': {'role': role, 'required': True},
        'item': {'required': True},
        'batch': {'required': not is_blank(row.get('batch_id'))},
        'handling_unit': {'required': not is_blank(row.get('hu_id'))},
        'serial': {'required': bool(serial_tracked)},
    }


def _has_asset_task(ds, task_id: Any) -> bool:
    """任务是否挂资产作业事实行；缺表按否（兼容未装资产模块的库）。"""
    try:
        sql, params = apply_tenant_scope(
            'SELECT 1 FROM asset_tasks WHERE task_id = ? LIMIT 1', [task_id],
            'asset_tasks', data_source=ds)
        return bool(ds.query(sql, params))
    except (Exception, TenantEnforcementError):  # noqa: BLE001 - 缺表按不存在
        return False


def _load_asset_work(ds, task: Dict[str, Any]):
    """资产作业只读投影；无 asset_tasks 行返回 None。

    资产任务的物理事实只有 asset_tasks + equipment，不读 warehouse_tasks，
    也不计算库存数量（qty_planned 为 None）。
    """
    task_id = task.get('id')
    try:
        rows = ds.query(_ASSET_WORK_SQL, [str(task_id), current_tenant_id()])
    except Exception as e:  # noqa: BLE001 - 老库缺表不阻断详情
        logger.warning('[wms-mobile] 资产事实读取失败: %s', e)
        return None
    if not rows:
        return None
    row = rows[0]
    from_id = row['from_location_id']
    to_id = row['to_location_id']
    work = {
        'seq': 1,
        'from_location': ({'id': from_id, 'code': row['from_code']}
                          if not is_blank(from_id) else None),
        'to_location': ({'id': to_id, 'code': row['to_code']}
                        if not is_blank(to_id) else None),
        'item': {'id': row['equipment_id'], 'code': row['equipment_no'],
                 'name': row['equipment_name'], 'barcode': row['equipment_no'],
                 'serial_tracked': True},
        'batch': None,
        'handling_unit': None,
        'qty_planned': None,
        'qty_confirmed': 0,
        'qty_remaining': None,
        'uom_code': '',
        'stock_status': None,
        'asset_action': row['asset_action'],
    }
    scan_targets = {'asset': {'required': True}}
    if not is_blank(to_id):
        scan_targets['location'] = {'role': 'to', 'required': True}
    return work, scan_targets


def _blind_count(task: Dict[str, Any]) -> bool:
    """盘点是否盲盘：`tasks.inputs.blind_count`，缺省按盲盘（不暴露账面量）。"""
    inputs = task.get('inputs')
    if isinstance(inputs, str):
        try:
            inputs = json.loads(inputs)
        except (TypeError, ValueError):
            inputs = None
    if not isinstance(inputs, dict):
        return True
    return bool(inputs.get('blind_count', True))


def _load_count_work(ds, task: Dict[str, Any]):
    """盘点作业只读投影；非盘点 doc_ref 或无行返回 None。

    盘点任务的物理事实只有 `inventory_count_lines`（无 warehouse_tasks）。
    盲盘不返回账面量（qty_planned=None），避免手持端被账面数带偏。
    """
    if str(task.get('doc_ref_type') or '') != 'inventory_count_line':
        return None
    line_id = task.get('doc_ref_id')
    if is_blank(line_id):
        return None
    try:
        rows = ds.query(_COUNT_WORK_SQL, [line_id, current_tenant_id()])
    except Exception as e:  # noqa: BLE001 - 老库缺表不阻断详情
        logger.warning('[wms-mobile] 盘点事实读取失败: %s', e)
        return None
    if not rows:
        return None
    row = rows[0]
    blind = _blind_count(task)
    item_id = row['item_id']
    batch_id = row['batch_id']
    snapshot = row['snapshot_qty']
    counted = row['counted_qty']
    work = {
        'seq': 1,
        'from_location': ({'id': row['location_id'],
                           'code': row['location_code']}
                          if not is_blank(row['location_id']) else None),
        'to_location': None,
        'item': {'id': item_id, 'code': row['item_code'],
                 'name': row['item_name'],
                 'barcode': _primary_barcode(ds, item_id),
                 'serial_tracked': bool(_scalar(ds, 'items', 'serial_tracked',
                                                item_id))},
        'batch': ({'id': batch_id, 'batch_no': row['batch_no'],
                   'expiry_date': _scalar(ds, 'batches', 'expiry_date', batch_id)}
                  if not is_blank(batch_id) else None),
        'handling_unit': None,
        'qty_planned': None if blind else snapshot,
        'qty_confirmed': float(counted) if counted is not None else 0.0,
        'qty_remaining': None,
        'uom_code': _scalar(ds, 'uoms', 'code', row['uom_id']),
        'stock_status': row['stock_status'],
        'count_line_id': row['count_line_id'],
        'count_id': row['count_id'],
        # 结果录入契约：前端按 qty_field 渲染「实盘数量」，不读 task_kind
        'result_entry': {'qty_field': 'counted_qty', 'blind': blind},
    }
    scan_targets = {
        'location': {'role': 'from', 'required': True},
        'item': {'required': True},
        'batch': {'required': not is_blank(batch_id)},
    }
    return work, scan_targets


def _load_acceptance_work(ds, task: Dict[str, Any]):
    """验收只读投影；doc_ref 非 equipment_installation / 单据缺失返回 None。"""
    if str(task.get('doc_ref_type') or '') != 'equipment_installation':
        return None
    doc_id = task.get('doc_ref_id')
    if is_blank(doc_id):
        return None
    try:
        rows = ds.query(_ACCEPTANCE_WORK_SQL, [doc_id, current_tenant_id()])
    except Exception as e:  # noqa: BLE001 - 老库缺表不阻断详情
        logger.warning('[wms-mobile] 验收单据查询失败: %s', e)
        return None
    if not rows:
        return None
    row = rows[0]
    location = ({'id': row.get('location_id'), 'code': row.get('location_code')}
                if not is_blank(row.get('location_id')) else None)
    work = {
        'seq': 1,
        'kind': task.get('task_kind'),
        'doc': {'type': 'equipment_installation',
                'id': row.get('installation_id'),
                'equipment_no': row.get('equipment_no'),
                'equipment_name': row.get('equipment_name'),
                'installed_at': row.get('installed_at')},
        'item': None,
        'location': location,
        'from_location': None,
        'to_location': None,
        'batch': None,
        'handling_unit': None,
        'qty_planned': None,
        'qty_confirmed': 0.0,
        'qty_remaining': None,
        'uom_code': '',
        'stock_status': None,
        # S4/S6/S7：结果 UI 由后端下发，前端不硬编码枚举与备注规则
        'result_entry': {
            'kind': 'conclusion',
            'field': 'conclusion',
            'options': list(ACCEPTANCE_RESULTS),
            'note_field': 'note',
            'note_required_for': sorted(CONCLUSION_NOTE_REQUIRED),
            # S15：证据门禁与后端校验共用同一注册表
            'evidence': RESULT_EVIDENCE_POLICY.get('acceptance_result'),
        },
    }
    # S5：扫码目标与 SCAN_CONTEXTS['equipment_installation'].required 同一事实
    scan_targets = {'equipment': {'required': True}}
    return work, scan_targets


def _load_service_work(ds, task: Dict[str, Any]):
    """服务作业只读投影；doc_ref 非 work_order_operation / 工序缺失返回 None。

    服务结果只有备注（工时/里程/备件由桌面端补录），移动端零行确认。
    """
    if str(task.get('doc_ref_type') or '') != 'work_order_operation':
        return None
    doc_id = task.get('doc_ref_id')
    if is_blank(doc_id):
        return None
    try:
        rows = ds.query(_SERVICE_WORK_SQL, [doc_id, current_tenant_id()])
    except Exception as e:  # noqa: BLE001 - 老库缺表不阻断详情
        logger.warning('[wms-mobile] 服务工序查询失败: %s', e)
        return None
    if not rows:
        return None
    row = rows[0]
    location = ({'id': row.get('location_id'), 'code': row.get('location_code')}
                if not is_blank(row.get('location_id')) else None)
    work = {
        'seq': 1,
        'kind': task.get('task_kind'),
        'doc': {'type': 'work_order_operation',
                'id': row.get('operation_id'),
                'work_order_id': row.get('work_order_id'),
                'work_order_no': row.get('work_order_no'),
                'operation_name': row.get('operation_name'),
                'status': row.get('operation_status'),
                'planned_duration_minutes': row.get('planned_duration_minutes')},
        'item': None,
        'location': location,
        'from_location': None,
        'to_location': None,
        'batch': None,
        'handling_unit': None,
        'qty_planned': None,
        'qty_confirmed': 0.0,
        'qty_remaining': None,
        'uom_code': '',
        'stock_status': None,
        # S4：结果录入契约由后端下发（仅备注），前端不按 task_kind 分支
        'result_entry': {
            'kind': 'completion',
            'note_field': 'note',
            'evidence': RESULT_EVIDENCE_POLICY.get('service_result'),
        },
    }
    # 服务作业无扫码校验项：与 SCAN_CONTEXTS['work_order_operation'] 一致
    return work, {}


#: result_profile -> 只读投影装载器（(ds, task) -> (work, scan_targets) | None）
#: 主流程只查表，不按 task_kind / doc_ref 顺序分支（S4）
WORK_PROJECTIONS = {
    'asset_result': _load_asset_work,
    'count_variance': _load_count_work,
    'acceptance_result': _load_acceptance_work,
    'service_result': _load_service_work,
}


def _task_profile(ds, task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """读任务类型配置；空 kind / 未知 / 停用返回 None（由调用方 fail-closed）。"""
    if is_blank(task.get('task_kind')):
        return None
    try:
        return load_profile(ds, task.get('task_kind'))
    except TaskKindProfileError as e:
        logger.warning('[wms-mobile] 任务类型配置不可用: %s', e)
        return None


def work_detail(task_id: Any, *, user, data_source=None):
    """作业执行详情（只读）。Returns: (payload, http_status)"""
    ds = data_source or _data_source()
    actor = _actor(user)
    try:
        # 可见性闸门（fail-closed）：task_detail 不含 task_kind/code，字段源用 load_task
        visible = task_detail(ds, str(task_id), actor=actor)
        if visible is None:
            return {'success': False, 'message': '任务不存在或无权查看',
                    'error_code': 'TASK_NOT_FOUND'}, 404
        task = WorkExecutionService(ds).load_task(task_id)
    except Exception as e:  # noqa: BLE001 - 与详情接口一致的 500 收敛
        logger.error("[wms-mobile] 任务查询失败: %s", e)
        return {'success': False, 'message': '任务查询失败'}, 500
    if is_blank(task.get('task_kind')) and not _has_asset_task(ds, str(task_id)):
        return {'success': False, 'message': '任务不是作业类任务',
                'error_code': 'TASK_NOT_WORK_TASK'}, 409
    try:
        rows = ds.query(_WORK_SQL, [str(task_id), current_tenant_id()])
    except Exception as e:  # noqa: BLE001
        logger.error("[wms-mobile] 物理事实查询失败: %s", e)
        return {'success': False, 'message': '作业详情查询失败'}, 500

    if rows:
        row = dict(rows[0])
        item_id = row.get('item_id')
        batch_id = row.get('batch_id')
        confirmed = WorkExecutionService(ds).confirmed_qty(task_id)
        planned = float(row['qty']) if row.get('qty') is not None else None

        work = {
            # warehouse_tasks 一行 = 一个任务（task_id UNIQUE），无 seq 列；协议固定 seq=1
            'seq': 1,
            'from_location': ({'id': row.get('from_location_id'),
                               'code': row.get('from_code')}
                              if not is_blank(row.get('from_location_id')) else None),
            'to_location': ({'id': row.get('to_location_id'),
                             'code': row.get('to_code')}
                            if not is_blank(row.get('to_location_id')) else None),
            'item': {'id': item_id, 'code': row.get('item_code'),
                     'name': row.get('item_name'),
                     'barcode': _primary_barcode(ds, item_id),
                     'serial_tracked': bool(_scalar(ds, 'items', 'serial_tracked',
                                                    item_id))},
            'batch': ({'id': batch_id, 'batch_no': row.get('batch_no'),
                       'expiry_date': _scalar(ds, 'batches', 'expiry_date', batch_id)}
                      if not is_blank(batch_id) else None),
            'handling_unit': ({'id': row.get('hu_id'),
                               'hu_no': _scalar(ds, 'handling_units', 'hu_no',
                                                row.get('hu_id'))}
                              if not is_blank(row.get('hu_id')) else None),
            'qty_planned': planned,
            'qty_confirmed': confirmed,
            'qty_remaining': (None if planned is None
                              else max(planned - confirmed, 0.0)),
            'uom_code': _scalar(ds, 'uoms', 'code', row.get('uom_id')),
            'stock_status': row.get('stock_status'),
        }
        scan_targets = _scan_targets(row, work['item']['serial_tracked'])
    else:
        # 非移动类：按 result_profile 查投影注册表；未注册即 fail-closed
        profile = _task_profile(ds, task)
        loader = WORK_PROJECTIONS.get((profile or {}).get('result_profile') or '')
        if loader is None and profile is None \
                and _has_asset_task(ds, str(task_id)):
            # 兼容历史资产任务：无 task_kind 但挂 asset_tasks 事实行
            loader = WORK_PROJECTIONS['asset_result']
        projected = loader(ds, task) if loader else None
        if projected is None:
            # 作业类任务必然有物理事实行；缺行说明数据异常（不是作业任务）
            return {'success': False, 'message': '该任务没有作业明细',
                    'error_code': 'TASK_NOT_WORK_TASK'}, 409
        work, scan_targets = projected

    task_view = {
        'id': task.get('id'),
        'code': task.get('code'),
        'title': task.get('title'),
        'type': task.get('type'),
        'task_kind': task.get('task_kind'),
        'status': task.get('status'),
        'priority': task.get('priority'),
        'due_at': task.get('due_at'),
        'assign_policy': task.get('assign_policy'),
        'executor_assignee': task.get('executor_assignee'),
    }

    can_confirm = (evaluate_code(user, CONFIRM_PERMISSION)
                   and task.get('status') in CONFIRMABLE_STATUSES)
    return {
        'success': True,
        'data': {
            'task': task_view,
            'work': work,
            'execution': execution_profile(ds, task.get('task_kind')),
            'scan_targets': scan_targets,
            'exceptions': {'open': _open_exceptions(ds, str(task_id)),
                           'allowed_types': allowed_exception_types()},
            'capabilities': {'can_confirm': bool(can_confirm),
                             'can_report_exception': bool(can_confirm),
                             'ui_profile': DEFAULT_UI_PROFILE},
        },
    }, 200


@wms_mobile_bp.route('/api/v1/tasks/<task_id>/work', methods=['GET'])
@login_required
def work_detail_route(task_id: str):
    payload, code = work_detail(task_id, user=get_current_user())
    return json_response(payload, code)
