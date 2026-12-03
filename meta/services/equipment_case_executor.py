# -*- coding: utf-8 -*-
"""[P0-6b 2026-11-23] 维保 case 领域动作执行器（报修 / 故障）—— L3 设备归属。

依据: docs/specs/plan-asset-management-p0-implementation-2026-11-22.md §5 P0-6
      docs/specs/spec-platform-l1-governance-2026-12-03/spec.md §FR-003（L1→L3 归位）
分层纪律:
- 本模块由原 `meta/services/case_executors/maintenance.py` 迁入 L3，使
  `equipment_downtime_service`（L3）依赖合法。
- 通过 L0 hook `case_executor.maintenance` 暴露给 L1 `CaseService` 延迟解析，
  L1 不得直接 import 本模块。
- 只登记 `MAINT_NOTIFICATION` / `MAINT_FAILURE` 的动作，满足 case_kernel L12
  「allowed_action_codes 必须已注册」；
- 执行器**不改** cases / case_lines / case_actions 状态，状态由 `CaseService` 独占；
- 所有写库走 `ctx.data_source`，不 commit（与 execute_action 同一事务）；
- 以 `source_case_id` 幂等：同一 case 重复点击返回原工单（验收 T5）。

P0 边界:
- `create_work_order`：真实建维保工单（order_type=maintenance，挂 equipment_id）；
- `record_downtime`：只做追溯记录 —— 平台暂无停机实体（P1 补 equipment_downtime），
  避免为占位建表；
- `scrap`：只做追溯记录，实际报废退役需走资产处置审批，不在 P0 自动执行。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from meta.core.case_kernel.executors import (
    EXECUTION_STATUS_EXECUTED,
    CaseActionContext,
    CaseActionDef,
    CaseExecutionError,
    CaseExecutionResult,
    register_case_executor,
    registered_action_codes,
)
from meta.core.hook_registry import register_hook

CASE_TYPE_NOTIFICATION = 'MAINT_NOTIFICATION'
CASE_TYPE_FAILURE = 'MAINT_FAILURE'
CASE_TYPES = (CASE_TYPE_NOTIFICATION, CASE_TYPE_FAILURE)

CASE_SOURCE_INVALID = 'CASE_SOURCE_INVALID'
CASE_ACTION_FAILED = 'CASE_ACTION_FAILED'

SOURCE_EQUIPMENT = 'equipment'
ORDER_TYPE_MAINTENANCE = 'maintenance'

SEVERITY_VALUES = ('critical', 'high', 'medium', 'low')

HOOK_NAME = 'case_executor.maintenance'


def _now() -> str:
    return datetime.now().isoformat(sep=' ', timespec='seconds')


def _plus_minutes(started: str, minutes: float) -> str:
    """起始时刻 + N 分钟，返回 `YYYY-MM-DD HH:MM:SS`。"""
    base = datetime.strptime(started, '%Y-%m-%d %H:%M:%S')
    return (base + timedelta(minutes=minutes)).strftime('%Y-%m-%d %H:%M:%S')


def _tenant_id(ctx: CaseActionContext) -> int:
    return int((ctx.case or {}).get('tenant_id') or 1)


def _first_row(data_source: Any, sql: str,
               params: list) -> Optional[Dict[str, Any]]:
    rows = data_source.query(sql, params)
    return rows[0] if rows else None


def _load_equipment(ctx: CaseActionContext) -> Optional[Dict[str, Any]]:
    case = ctx.case or {}
    source_id = case.get('source_object_id')
    if source_id in (None, ''):
        return None
    return _first_row(
        ctx.data_source,
        'SELECT * FROM equipment WHERE id = ? AND tenant_id = ?',
        [source_id, _tenant_id(ctx)])


class _MaintExecutorBase:
    """来源必须是既有设备。"""

    action_code = ''

    def validate(self, ctx: CaseActionContext) -> None:
        case = ctx.case or {}
        if str(case.get('source_object_type') or '') != SOURCE_EQUIPMENT:
            raise CaseExecutionError(
                CASE_SOURCE_INVALID,
                '案件来源类型必须为 equipment，实际 {0!r}'.format(
                    case.get('source_object_type')))
        if ctx.data_source is None:
            raise CaseExecutionError(
                CASE_ACTION_FAILED, '{0} 缺少 data_source'.format(self.action_code))
        if _load_equipment(ctx) is None:
            raise CaseExecutionError(
                CASE_SOURCE_INVALID,
                '设备不存在: id={0!r}'.format(case.get('source_object_id')))

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        raise NotImplementedError


class _CreateWorkOrderExecutor(_MaintExecutorBase):
    """故障 / 报修转维修工单；同一 case 幂等复用原工单。"""

    action_code = 'create_work_order'

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        case = ctx.case or {}
        case_id = case.get('id')
        data_source = ctx.data_source
        tenant_id = _tenant_id(ctx)

        existing = _first_row(
            data_source,
            'SELECT * FROM work_orders WHERE tenant_id = ? AND source_case_id = ? '
            'ORDER BY id LIMIT 1',
            [tenant_id, case_id])
        if existing:
            return CaseExecutionResult(
                status=EXECUTION_STATUS_EXECUTED,
                external_ref=str(existing.get('id')),
                result={
                    'work_order_id': existing.get('id'),
                    'work_order_no': existing.get('work_order_no'),
                    'idempotent': True,
                },
                side_effects=(),
            )

        equipment = _load_equipment(ctx)
        now = _now()
        work_order_no = 'WO-{0}-{1}'.format(
            now[0:7].replace('-', ''), ctx.action.get('id'))
        values = {
            'tenant_id': tenant_id,
            'work_order_no': work_order_no,
            'order_type': ORDER_TYPE_MAINTENANCE,
            'status': 'New',
            'equipment_id': equipment.get('id'),
            'source_case_id': case_id,
            'opened_at': now,
            'created_at': now,
            'updated_at': now,
        }
        severity = str(case.get('severity') or '').strip().lower()
        if severity in SEVERITY_VALUES:
            values['severity'] = severity

        work_order_id = int(data_source.insert('work_orders', values))
        return CaseExecutionResult(
            status=EXECUTION_STATUS_EXECUTED,
            external_ref=str(work_order_id),
            result={
                'work_order_id': work_order_id,
                'work_order_no': work_order_no,
                'equipment_id': equipment.get('id'),
            },
            side_effects=(),
        )


class _RecordDowntimeExecutor(_MaintExecutorBase):
    """停机追溯：P1 起写入 `equipment_downtimes`（唯一写入方 = 停机服务）。

    有 `qty`（分钟）时联动关停；无 `qty` 时留一条进行中停机，由看板/人工关停。
    """

    action_code = 'record_downtime'

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        action = ctx.action or {}
        equipment = _load_equipment(ctx)
        minutes = action.get('qty')
        from meta.services.equipment_downtime_service import (
            EquipmentDowntimeService,
            EquipmentRuntimeError,
        )
        service = EquipmentDowntimeService(ctx.data_source)
        started = _now()
        try:
            opened = service.open(
                equipment.get('id'),
                downtime_type='unplanned',
                start_at=started,
                reason_code=action.get('reason_code') or 'EQUIP_FAILURE',
                work_order_id=action.get('work_order_id'),
                source='WORK_ORDER',
                comment=action.get('note') or '维保案件 {0}'.format(
                    (ctx.case or {}).get('id')))
            downtime = opened.get('downtime') or {}
            end_at = None
            if minutes not in (None, ''):
                try:
                    end_at = _plus_minutes(started, float(minutes))
                except (TypeError, ValueError):
                    end_at = None
            if end_at:
                service.close(downtime.get('id'), end_at=end_at)
                downtime = service.find_open(equipment.get('id')) or downtime
        except EquipmentRuntimeError as error:
            raise CaseExecutionError(
                CASE_ACTION_FAILED,
                '停机登记失败（{0}）：{1}'.format(error.code, error)) from error

        result = {
            'recorded': True,
            'equipment_id': equipment.get('id'),
            'downtime_id': downtime.get('id'),
            'downtime_no': downtime.get('downtime_no'),
            'downtime_minutes': minutes,
            'status': 'closed' if downtime.get('end_at') else 'open',
        }
        return CaseExecutionResult(
            status=EXECUTION_STATUS_EXECUTED,
            external_ref=str(downtime.get('downtime_no') or ''),
            result=result,
            side_effects=(),
        )


class _ScrapExecutor(_MaintExecutorBase):
    """报废追溯（P0 不自动改资产状态，退役需走处置审批）。"""

    action_code = 'scrap'

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        equipment = _load_equipment(ctx)
        return CaseExecutionResult(
            status=EXECUTION_STATUS_EXECUTED,
            external_ref='SCRAP-{0}'.format((ctx.action or {}).get('id')),
            result={
                'external_code': 'SCRAP',
                'equipment_id': equipment.get('id'),
                'note': 'P0 只做追溯记录，资产退役需走处置审批',
            },
            side_effects=(),
        )


#: (code, name, action_group, qty_mode, executor)
DEFINITIONS = (
    ('create_work_order', '转维修工单', 'disposition', 'none',
     _CreateWorkOrderExecutor()),
    ('record_downtime', '记录停机', 'other', 'optional',
     _RecordDowntimeExecutor()),
    ('scrap', '报废（追溯）', 'disposition', 'none',
     _ScrapExecutor()),
)


def register_maintenance_executors() -> None:
    """幂等登记维保两个 case 类型的领域动作（按类型判重，避免与 QUALITY 同名动作冲突）。"""
    for case_type_code in CASE_TYPES:
        registered = set(registered_action_codes(case_type_code))
        for code, name, group, qty_mode, executor in DEFINITIONS:
            if code in registered:
                continue
            register_case_executor(
                executor,
                CaseActionDef(code, name, group, qty_mode,
                              '{0}:{1}'.format(case_type_code, code)),
                case_type_code=case_type_code)


register_hook(HOOK_NAME, register_maintenance_executors, replace=True)
register_maintenance_executors()
