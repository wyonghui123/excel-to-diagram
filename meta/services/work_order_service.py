# -*- coding: utf-8 -*-
"""服务工单 / SLA 服务 —— B6：工单创建、SLA 覆盖命中、业务日历计时与事件结算。

批次 4a 增补：`order_type=production` 分支（需求追溯 + 组件展开）。
  · service 路径行为不变（R-ST-0..R-ST-8 全部收窄为 service 专属）。
  · production 走 `source_demand_type` + `source_demand_id`（计划行 / 订单行），
    禁 `asset_ref` / `coverage_id` / `schedule_kind='service'`；
    不匹配 SLA、不生成里程碑、不写 service_events（只写 change_events 一条）。
  · `expand_components()` 按 `item_structures(usage='production')` 展开组件，
    幂等重建 `work_order_components`（先 DELETE 再 INSERT）。
  · 物料与数量由需求来源**自动推导**（计划行 → 订单行 item_id + promised_qty，
    未承诺时回退订单行 qty；订单行 → 自身 item_id / qty），payload 显式值优先；
    推导不出时记 `no_structure(missing_item_or_qty)`，不阻断建单。

依据: docs/superpowers/specs/2026-10-29-so-wave3/spec.md
      §10.5 对象模型 / §10.6 状态机与 SLA 规则 / §10.7 接线 / §10.10 B6 验收

口径:
  · 工单唯一挂载点 = `schedule_id`，且计划行必须 `schedule_kind='service'`（R-ST-0）。
  · SLA 规则命中：同一工单**恰好 1 条**规则才生成里程碑；0 / 多条返回
    `SLA_RULE_AMBIGUOUS` + trace，并写 `service_events(event_type='sla_trace')`（R-ST-2）。
  · `due_at` 一律按业务日历推进（`calendars` 周模式 + `calendar_days` 例外日），
    每日 09:00–17:00 共 480 业务分钟；**禁自然日**（R-ST-3）。
  · 挂起 → 里程碑 Paused；恢复 → 累加 `paused_total_minutes` 并顺延 `due_at`（R-ST-4）。
  · 里程碑只由 `service_events` 推进；工单状态不直写里程碑（R-ST-5）。
  · `resolve` 事件 → 解决里程碑 Met（超期则 Breached）→ 服务计划行 completed
    → `service_status` 重算；**绝不写** `fulfillment_status`（R-ST-7 / INV-1）。
  · 事务边界由调用方控制（与 ShipmentService 同构，本服务不自行开事务）。

覆写 `_load_*` / `_insert` 即可注入测试数据。
"""

import json
import logging
from datetime import datetime, time
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional
from uuid import uuid4

from meta.core.aggregate_projection import register as register_projection
from meta.core.metadata_resolver import MetadataResolver
from meta.core.asset_rule_codes import (
    FAILURE_CODE_ENUM_TYPE,
    RULES,
    WO_COMPONENT_NOT_FOUND,
    WO_FAILURE_CODE_INVALID,
    WO_FAILURE_CODE_REQUIRED,
    WO_ISSUE_COST_FINALIZED,
    WO_ISSUE_NOT_RELEASED,
    WO_ISSUE_QTY_INVALID,
    WO_ISSUE_STATUS_LOCKED,
    WO_OVER_BUDGET,
    WO_OVER_BUDGET_APPROVAL_REQUIRED,
    WO_OVER_ISSUE_APPROVAL_REQUIRED,
    WO_OVER_ISSUE_REASON,
    WO_PERMIT_NOT_FOUND,
    WO_PERMIT_STATUS_INVALID,
    WO_PERMIT_TYPE_REQUIRED,
    WO_RELEASE_EQUIPMENT_RETIRED,
    WO_RELEASE_MIN_OPERATIONS,
    WO_RELEASE_PERMIT_REQUIRED,
    WO_RELEASE_SPARE_NOT_RESERVED,
    WO_TECO_COUNT_POINT_PENDING,
)
from meta.core.asset_rule_params import (
    PARAM_ALLOW_PERMIT_BYPASS,
    PARAM_BUDGET_CONTROL_MODE,
    PARAM_BUDGET_OVERRUN_TOLERANCE_PCT,
    PARAM_FAILURE_CODE_ENFORCED,
    PARAM_OVER_ISSUE_APPROVAL_REQUIRED,
    PARAM_OVER_ISSUE_TOLERANCE_PCT,
    PARAM_RELEASE_MIN_OPERATIONS,
    PARAM_REQUIRE_SPARE_RESERVATION,
    typed_default,
)
from meta.core.coercion import as_float, now_str, now_str as _now  # noqa: F401  (_now 供同包模块再导出)
from meta.core.tenant_sql_guard import (
    tenant_scoped_execute, tenant_scoped_query,
)
from meta.core.change_event_emitter import ChangeEventEmitter
from meta.core.hook_registry import get_hook
from meta.core.child_task import ensure_task
from meta.core.upsert_children import upsert_children
from meta.core.parameter_reader import read_parameter
from meta.core.state_action import apply_state
from meta.core.rule_keys import approval_key, control_parameter_key
from meta.core.rule_trace import trace_rule
from meta.core.work_calendar import (
    Window,
    WorkCalendarError,
    advance_business_minutes,
)
from meta.core.work_order_status import (
    OPERATION_STATUS_CANCELLED,
    OPERATION_STATUS_COMPLETED,
    WORK_ORDER_STATUS_CANCELLED,
    WORK_ORDER_STATUS_CLOSED,
    WORK_ORDER_STATUS_IN_PROGRESS,
    WORK_ORDER_STATUS_NEW,
    WORK_ORDER_STATUS_RESOLVED,
    WORK_ORDER_STATUS_WAITING,
)
from meta.core.execution_modes import EXECUTION_MODES
from meta.services import project_task_guard
from meta.services.work_order_dims import dims_for_work_order
from meta.core.guard_support import is_empty as _blank

logger = logging.getLogger(__name__)

WORK_ORDER_TABLE = 'work_orders'
OPERATION_TABLE = 'work_order_operations'
COMPONENT_TABLE = 'work_order_components'
COVERAGE_TABLE = 'sla_coverages'
COVERAGE_RULE_TABLE = 'sla_coverage_rules'
MILESTONE_TABLE = 'sla_milestones'
EVENT_TABLE = 'service_events'
SCHEDULE_TABLE = 'sales_order_schedules'
ORDER_LINE_TABLE = 'sales_order_lines'
SALES_ORDER_TABLE = 'sales_orders'
STRUCTURE_TABLE = 'item_structures'
STRUCTURE_LINE_TABLE = 'item_structure_lines'
CALENDAR_TABLE = 'calendars'
CALENDAR_DAY_TABLE = 'calendar_days'
CHANGE_EVENT_TABLE = 'change_events'
RESERVATION_TABLE = MetadataResolver.table_name('inventory_reservation', 'inventory_reservations')
ITEM_TABLE = MetadataResolver.table_name('item', 'items')

#: 备件预留校验（G4）：组件级 soft 预留的唯一事实源
SPARE_DEMAND_TYPE = 'work_order_component'
SPARE_ACTIVE_STATUSES = ('open', 'partially_fulfilled')
SPARE_STATUS_OFF = 'off'
SPARE_STATUS_WARN = 'warn'
SPARE_STATUS_BLOCK = 'block'
SPARE_STATUS_SHORT = 'SHORT'
SPARE_SHORTAGE_EVENT = 'wo.material_shortage'

#: B1（v513）：组件领/退料事实化——库存来源类型 + 移动类型码 + 投影名
#  · 手工领料事实 source_doc_type 固定为 work_order_component，避免与委外发料行
#    （inventory_issue）的 source_line_id 数值互串；
#  · 退料以 RETURN_FROM_WO（direction='in'）表达「负数 ISSUE」，净领料 = ISSUE − RETURN。
WOC_ISSUE_DOC_TYPE = 'work_order_component'
TXN_ISSUE_TO_WO = 'ISSUE_TO_WO'
TXN_RETURN_FROM_WO = 'RETURN_FROM_WO'
TXN_ISSUE_TO_SUBCONTRACTOR = 'ISSUE_TO_SUBCONTRACTOR'
ISSUE_PROJECTION = 'work_order_component_issue_qty'

#: 工作许可（G5 / 批次 4）
PERMIT_TABLE = MetadataResolver.table_name('work_order_permit', 'work_order_permits')
PERMIT_SEQUENCE_CODE = 'PT'
PERMIT_SEQUENCE_PATTERN = 'PT-{DATE:yyyymm}-{SEQ:6}'
PERMIT_STATUS_DRAFT = 'draft'
PERMIT_STATUS_REQUESTED = 'requested'
PERMIT_STATUS_APPROVED = 'approved'
PERMIT_STATUS_ISSUED = 'issued'
PERMIT_STATUS_RETURNED = 'returned'
PERMIT_STATUS_CLOSED = 'closed'
PERMIT_STATUS_CANCELLED = 'cancelled'
PERMIT_STATUSES = (
    PERMIT_STATUS_DRAFT, PERMIT_STATUS_REQUESTED, PERMIT_STATUS_APPROVED,
    PERMIT_STATUS_ISSUED, PERMIT_STATUS_RETURNED, PERMIT_STATUS_CLOSED,
    PERMIT_STATUS_CANCELLED,
)
PERMIT_BYPASS_EVENT = 'permit_bypassed'
PERMIT_REASON_MISSING = 'missing'
PERMIT_REASON_NOT_ISSUED = 'not_issued'
PERMIT_REASON_EXPIRED = 'expired'

#: G6 超领审批（批次 5 / v392）：审批策略码 + 审批人角色 + 任务状态口径
#  · 策略 WO_OVER_ISSUE 由 approval_policies 维护（v392 播种），审批人角色 planner；
#  · tasks.status = 'done' 即审批通过（reject 由 decision_effect 置 'failed'）。
OVER_ISSUE_POLICY_CODE = 'WO_OVER_ISSUE'
OVER_ISSUE_APPROVER_ROLE = 'planner'
OVER_ISSUE_APPROVED_TASK_STATUSES = ('done',)
TASK_TABLE = MetadataResolver.table_name('task', 'tasks')

#: 批次 6 预算守卫（v393）：工单预算优先，缺失时回退项目预算（仅总额上限）
#  · 控制参数 asset.budget.control_mode = off|warn|block（默认 off）；
#  · 承诺口径 = 最新 work_order_cost.total_actual_amount（无行按 0）+ 本次 qty × unit_cost。
BUDGET_POLICY_CODE = 'WO_OVER_BUDGET'
BUDGET_APPROVER_ROLE = 'planner'
BUDGET_MODE_OFF = 'off'
BUDGET_MODE_WARN = 'warn'
BUDGET_MODE_BLOCK = 'block'
BUDGET_WARN_EVENT = 'wo.budget_warn'
BUDGET_TASK_COLUMN = 'budget_override_task_id'
COST_TABLE = MetadataResolver.table_name('work_order_cost', 'work_order_cost')
PROJECT_TABLE = MetadataResolver.table_name('project', 'projects')

SCHEDULE_KIND_SERVICE = 'service'

ORDER_TYPE_SERVICE = 'service'
# 售后变体（维修 / 安装 / 保养）按 service 路径复用：同挂 service 计划行、同走 SLA
# （P2 G9；R-ST-* 对这四个值一致生效）
ORDER_TYPE_SERVICE_LIKE = ('service', 'repair', 'install', 'maintenance')
ORDER_TYPE_PRODUCTION = 'production'

SOURCE_DEMAND_SCHEDULE = 'sales_order_schedule'
SOURCE_DEMAND_LINE = 'sales_order_line'
SOURCE_DEMAND_PROJECT_TASK = 'project_task'
#: MTS 手工备货：无上游单据，产出物料 + 计划数量由用户直接给定
SOURCE_DEMAND_MANUAL = 'manual'
#: 返工来源（R-OS-13）：source_demand_id 指向原工单，禁止订单 / 计划行引用
SOURCE_DEMAND_REWORK = 'rework'
SOURCE_DEMAND_TYPES = (SOURCE_DEMAND_SCHEDULE, SOURCE_DEMAND_LINE,
                       SOURCE_DEMAND_PROJECT_TASK, SOURCE_DEMAND_REWORK)
SOURCE_DEMAND_ALL = SOURCE_DEMAND_TYPES + (SOURCE_DEMAND_MANUAL,)

STRUCTURE_USAGE_PRODUCTION = 'production'
STRUCTURE_STATUS_ACTIVE = 'active'

MILESTONE_FIRST_RESPONSE = 'first_response'
MILESTONE_RESOLUTION = 'resolution'
MILESTONE_TYPES = (MILESTONE_FIRST_RESPONSE, MILESTONE_RESOLUTION)

#: 状态值唯一真源 = meta/core/work_order_status.py（拦截器 / API 共用同一份）
STATUS_NEW = WORK_ORDER_STATUS_NEW
STATUS_IN_PROGRESS = WORK_ORDER_STATUS_IN_PROGRESS
STATUS_WAITING = WORK_ORDER_STATUS_WAITING
STATUS_RESOLVED = WORK_ORDER_STATUS_RESOLVED
STATUS_CLOSED = WORK_ORDER_STATUS_CLOSED
STATUS_CANCELLED = WORK_ORDER_STATUS_CANCELLED
STATUS_SETTLED = (STATUS_RESOLVED, STATUS_CLOSED)
#: 技术完成起禁止新增领料（退料不受限）
ISSUE_LOCKED_STATUSES = (STATUS_RESOLVED, STATUS_CLOSED, STATUS_CANCELLED)

MILESTONE_PENDING = 'Pending'
MILESTONE_RUNNING = 'Running'
MILESTONE_PAUSED = 'Paused'
MILESTONE_WARNED = 'Warned'
MILESTONE_MET = 'Met'
MILESTONE_BREACHED = 'Breached'
MILESTONE_OPEN = (MILESTONE_PENDING, MILESTONE_RUNNING, MILESTONE_WARNED)
MILESTONE_PAUSABLE = (MILESTONE_RUNNING, MILESTONE_WARNED)

#: 业务日窗口：09:00–17:00，共 480 业务分钟（R-ST-3 口径）
BUSINESS_START_HOUR = 9
BUSINESS_END_HOUR = 17
BUSINESS_DAY_MINUTES = 480

#: 无日历时默认标准周：周一至周五工作，周六周日休息
DEFAULT_DAY_MASK = (True, True, True, True, True, False, False)

SERVICE_STATUS_NONE = 'none'
SERVICE_STATUS_PLANNED = 'planned'
SERVICE_STATUS_PARTIAL = 'partial'
SERVICE_STATUS_COMPLETED = 'completed'
SERVICE_STATUS_CANCELLED = 'cancelled'

SLA_RULE_AMBIGUOUS = 'SLA_RULE_AMBIGUOUS'

#: G1 / G6 参数码（唯一真源：meta/core/asset_rule_params.py）
CONTROL_PARAM_RELEASE_MIN_OPERATIONS = PARAM_RELEASE_MIN_OPERATIONS
CONTROL_PARAM_OVER_ISSUE_TOLERANCE = PARAM_OVER_ISSUE_TOLERANCE_PCT
CONTROL_PARAM_OVER_ISSUE_APPROVAL_REQUIRED = PARAM_OVER_ISSUE_APPROVAL_REQUIRED
DEFAULT_OVER_ISSUE_TOLERANCE_PCT = typed_default(PARAM_OVER_ISSUE_TOLERANCE_PCT)
#: 批次 6 预算参数码
CONTROL_PARAM_BUDGET_CONTROL_MODE = PARAM_BUDGET_CONTROL_MODE
CONTROL_PARAM_BUDGET_OVERRUN_TOLERANCE = PARAM_BUDGET_OVERRUN_TOLERANCE_PCT
DEFAULT_BUDGET_CONTROL_MODE = typed_default(PARAM_BUDGET_CONTROL_MODE)

#: G15 G5：工单发布后项目归属锁定
STATUS_RELEASED = project_task_guard.LOCKED_STATUSES[0]
PROJECT_TASK_COLUMN = 'project_task_id'
ITEM_COLUMN = 'item_id'
PLANNED_QTY_COLUMN = 'planned_qty'
#: P4 G-13a：外包执行模式（v492 迁移新增列；旧库缺列时 fail-open）
EXECUTION_MODE_COLUMN = 'execution_mode'
OUTSOURCED_PARTY_COLUMN = 'outsourced_party_id'


class WorkOrderError(ValueError):
    """服务工单守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule
        self.details = details or {}


def _fmt(value: datetime) -> str:
    return value.strftime('%Y-%m-%d %H:%M:%S')


def _parse_dt(value: Any) -> datetime:
    """接受 datetime / 'YYYY-MM-DD HH:MM:SS' / ISO 的时分秒或纯日期。"""
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace('T', ' ')
    if len(text) >= 19:
        text = text[:19]
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise WorkOrderError('时间格式非法：%s' % value, rule='ST_TIME_INVALID')


def _int_minutes(value: Any, default: int = 0) -> int:
    if _blank(value):
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        raise WorkOrderError('分钟数必须是数字：%s' % value,
                             rule='SLA_MINUTES_INVALID')


def _as_int(value: Any, default: int) -> int:
    """宽松转 int：控制参数取不到或格式异常时回退默认值。"""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any, default: bool = False) -> bool:
    """宽松转 bool：兼容 1/0、true/false、yes/no、on/off。"""
    if value is None or value == '':
        return default
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on')
    return bool(value)


def _round4(value: float) -> float:
    """ROUND_HALF_UP 保留 4 位小数（组件需求量口径）。"""
    return float(Decimal(str(value)).quantize(Decimal('0.0001'),
                                              rounding=ROUND_HALF_UP))


class WorkOrderService:
    """服务工单创建、SLA 覆盖命中、业务日历计时与事件结算。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 创建

    def create_work_order(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """按 order_type 分流：service 族（SLA 路径）/ production（需求追溯 + 组件展开）。"""
        payload = dict(payload or {})
        order_type = payload.get('order_type') or ORDER_TYPE_SERVICE
        if order_type == ORDER_TYPE_PRODUCTION:
            return self._create_production(payload)
        if order_type not in ORDER_TYPE_SERVICE_LIKE:
            raise WorkOrderError(
                '工单类型 %s 尚未启用（支持 service / repair / install / '
                'maintenance / production）' % order_type,
                field_name='order_type', rule='ST_ORDER_TYPE_UNSUPPORTED')
        return self._create_service(payload)

    # ------------------------------------------------- G15 项目任务执行守卫

    def validate_project_scope(self, payload: Dict[str, Any],
                               existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """G1-G5 的统一判定入口（创建与更新路径共用）。

        · 只校验 payload 中显式出现的项目 / 任务字段；更新时缺省字段回落旧值。
        · 返回归一化后的 {project_id, project_task_id}，供写入口径使用。
        """
        data = dict(payload or {})
        old = dict(existing or {})
        assignment = project_task_guard.resolve_assignment(
            self.ds, data, old=old or None)
        result = project_task_guard.check_assignment(
            self.ds, assignment, old=old or None)
        if not result.ok:
            raise WorkOrderError(
                result.message, field_name=result.field_name, rule=result.rule,
                details=result.details)
        return {'project_id': assignment.project_id or None,
                PROJECT_TASK_COLUMN: assignment.project_task_id or None}

    def _create_service(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """创建服务工单并生成 SLA 里程碑；返回 `{'id', 'work_order_no', 'status', 'sla'}`。"""
        schedule = self._require_service_schedule(payload.get('schedule_id'))

        order_id = payload.get('order_id')
        if not _blank(order_id) and str(order_id) != str(schedule.get('order_id')):
            raise WorkOrderError('工单来源订单与计划行不一致',
                                 field_name='order_id', rule='ST_SCHEDULE_INVALID')
        order_id = order_id if not _blank(order_id) else schedule.get('order_id')

        order_line_id = payload.get('order_line_id')
        if not _blank(order_line_id) and str(order_line_id) != str(schedule.get('line_id')):
            raise WorkOrderError('工单订单行与计划行反查结果不一致',
                                 field_name='order_line_id',
                                 rule='ST_SCHEDULE_INVALID')
        order_line_id = order_line_id if not _blank(order_line_id) \
            else schedule.get('line_id')

        severity = payload.get('severity')
        if _blank(severity):
            raise WorkOrderError('工单必须填写严重度（SLA 条件列）',
                                 field_name='severity',
                                 rule='SLA_SEVERITY_REQUIRED')

        # P4 G-13a：执行模式 + 外包供应商约束（v492 迁移新增列，旧库缺列时 fail-open）
        execution_mode = payload.get('execution_mode') or 'internal'
        if execution_mode not in EXECUTION_MODES:
            raise WorkOrderError('执行模式非法: %s' % execution_mode,
                                 field_name='execution_mode',
                                 rule='ST_EXECUTION_MODE_INVALID')
        outsourced_party_id = payload.get('outsourced_party_id')
        if execution_mode == 'supplier' and _blank(outsourced_party_id):
            raise WorkOrderError('供应商整单外包必须填写外包供应商',
                                 field_name='outsourced_party_id',
                                 rule='ST_OUTSOURCED_PARTY_REQUIRED')

        opened_at = payload.get('opened_at') or now_str()
        _parse_dt(opened_at)  # 格式校验（非法直接拒绝）
        scope = self.validate_project_scope(payload)

        work_order_no = payload.get('work_order_no') or self._allocate_work_order_no(
            payload, opened_at)
        now = now_str()
        row = {
            'work_order_no': work_order_no,
            'order_type': payload.get('order_type') or 'service',
            'schedule_id': schedule.get('id'),
            EXECUTION_MODE_COLUMN: execution_mode,  # P4 G-13a
            OUTSOURCED_PARTY_COLUMN: None if _blank(outsourced_party_id) else int(outsourced_party_id),
            'order_id': order_id,
            'order_line_id': order_line_id,
            'customer_account_id': payload.get('customer_account_id'),
            'project_id': scope.get('project_id'),
            PROJECT_TASK_COLUMN: scope.get(PROJECT_TASK_COLUMN),
            'severity': severity,
            'channel': payload.get('channel'),
            'status': STATUS_NEW,  # 状态只能由命令迁移，创建期忽略 payload.status
            'coverage_id': None,
            'asset_ref': payload.get('asset_ref'),
            'source_demand_type': None,
            'source_demand_id': None,
            'opened_at': opened_at,
            'first_response_at': payload.get('first_response_at'),
            'resolved_at': payload.get('resolved_at'),
            'closed_at': payload.get('closed_at'),
            'created_at': now,
            'updated_at': now,
        }
        work_order_id = self._insert(WORK_ORDER_TABLE, row)

        self._append_event(work_order_id, 'create', opened_at,
                           payload.get('actor'),
                           {'severity': severity,
                            'channel': payload.get('channel')})
        self._append_change_event(work_order_id, 'state_changed',
                                  {'status': (None, row['status'])})

        match = self.match_coverage({
            'severity': severity,
            'channel': payload.get('channel'),
            'org_id': payload.get('org_id'),
            'customer_account_id': payload.get('customer_account_id'),
            'opened_at': opened_at,
        })

        milestones: List[Dict[str, Any]] = []
        if match.get('coverage') and match.get('rule'):
            coverage = match['coverage']
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET coverage_id = ?, updated_at = ? WHERE id = ?'
                % WORK_ORDER_TABLE, [coverage.get('id'), now, work_order_id])
            milestones = self._create_milestones(
                work_order_id, match['rule'], coverage.get('calendar_id'),
                opened_at, row.get('project_id'))
            sla = {
                'code': None,
                'reason': None,
                'trace': match.get('trace'),
                'coverage_id': coverage.get('id'),
                'milestones': milestones,
                'candidates': match.get('candidates'),
            }
        else:
            # R-ST-2：0 / 多条都不生成里程碑，写 trace 供详情页提示
            self._append_event(
                work_order_id, 'sla_trace', opened_at, payload.get('actor'),
                {'code': match.get('code'),
                 'reason': match.get('reason'),
                 'trace': match.get('trace'),
                 'candidates': match.get('candidates')})
            sla = {
                'code': match.get('code'),
                'reason': match.get('reason'),
                'trace': match.get('trace'),
                'coverage_id': None,
                'milestones': [],
                'candidates': match.get('candidates'),
            }

        return {
            'id': work_order_id,
            'work_order_no': work_order_no,
            'status': row['status'],
            'schedule_id': schedule.get('id'),
            'sla': sla,
        }

    # -------------------------------------------------------- 生产工单（批次 4a）

    def validate_production_create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """通用 BO CRUD 建单前置校验（与 create_work_order 同口径）。

        返回归一化的可写字段，供拦截器回填 context.params：
        order_id / order_line_id / customer_account_id / project_id /
        project_task_id / schedule_id / item_id / planned_qty。
        拒绝时抛 WorkOrderError（field_name / rule 供前端定位）。
        """
        return self._prepare_production(dict(payload or {}))

    def _prepare_production(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """校验生产工单入参并推导冗余字段；来源路径与 manual 共用。"""
        demand_type = payload.get('source_demand_type')
        if _blank(demand_type) or str(demand_type) not in SOURCE_DEMAND_ALL:
            raise WorkOrderError(
                '生产工单必须提供有效需求来源（source_demand_type / source_demand_id）',
                field_name='source_demand_type', rule='ST_SOURCE_DEMAND_REQUIRED')
        demand_type = str(demand_type)

        if not _blank(payload.get('asset_ref')):
            raise WorkOrderError('生产工单不允许填写资产引用',
                                 field_name='asset_ref',
                                 rule='ST_ASSET_NOT_ALLOWED')
        if not _blank(payload.get('coverage_id')):
            raise WorkOrderError('生产工单不允许绑定 SLA 覆盖',
                                 field_name='coverage_id',
                                 rule='ST_SLA_NOT_ALLOWED')

        if demand_type == SOURCE_DEMAND_MANUAL:
            return self._prepare_manual(payload)
        if demand_type == SOURCE_DEMAND_REWORK:
            return self._prepare_rework(payload)

        demand_id = payload.get('source_demand_id')
        if _blank(demand_id):
            raise WorkOrderError(
                '生产工单必须提供需求来源主键（source_demand_type / source_demand_id）',
                field_name='source_demand_id', rule='ST_SOURCE_DEMAND_REQUIRED')

        demand = self._resolve_demand(demand_type, demand_id)

        # AC-09：需求来源派生 + G1-G5 统一判定（SSOT: project_task_guard）
        source = dict(demand or {})
        source.update({'demand_type': demand_type, 'demand_id': demand_id})
        if str(demand_type) == SOURCE_DEMAND_PROJECT_TASK \
                and _blank(source.get('project_task_id')):
            source['project_task_id'] = demand_id
        assignment = project_task_guard.resolve_assignment(
            self.ds, payload, source=source)
        result = project_task_guard.check_assignment(
            self.ds, assignment, source=source)
        if not result.ok:
            raise WorkOrderError(result.message, field_name=result.field_name,
                                 rule=result.rule, details=result.details)
        project_id = assignment.project_id or None
        task_id = assignment.project_task_id or None

        schedule_id = payload.get('schedule_id')
        if not _blank(schedule_id):
            self._reject_service_schedule(schedule_id)

        order_line_id = payload.get('order_line_id')
        if not _blank(order_line_id) \
                and str(order_line_id) != str(demand.get('order_line_id')):
            raise WorkOrderError('订单行与需求来源反查结果不一致',
                                 field_name='order_line_id',
                                 rule='ST_SOURCE_DEMAND_INVALID')
        order_line_id = order_line_id if not _blank(order_line_id) \
            else demand.get('order_line_id')

        # 组件展开的物料与数量：payload 显式优先，缺省由需求来源自动推导（T4.2）
        item_id = payload.get(ITEM_COLUMN)
        if _blank(item_id):
            item_id = demand.get('item_id')
        qty = payload.get(PLANNED_QTY_COLUMN)
        if _blank(qty):
            qty = payload.get('qty')
        if _blank(qty):
            qty = demand.get('qty')

        customer_account_id = payload.get('customer_account_id')
        if _blank(customer_account_id):
            customer_account_id = demand.get('customer_account_id')

        return {
            'demand_type': demand_type,
            'demand_id': demand_id,
            'order_id': demand.get('order_id'),
            'order_line_id': order_line_id,
            'customer_account_id': customer_account_id,
            'project_id': project_id,
            'project_task_id': task_id,
            'schedule_id': None if _blank(schedule_id) else schedule_id,
            ITEM_COLUMN: item_id,
            PLANNED_QTY_COLUMN: qty,
        }

    def _prepare_manual(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """MTS 手工备货：禁止任何上游引用，物料 + 计划数量必填。"""
        for field, label in (('source_demand_id', '需求来源 ID'),
                             ('order_id', '来源订单'),
                             ('order_line_id', '订单行'),
                             ('schedule_id', '服务计划行')):
            if not _blank(payload.get(field)):
                raise WorkOrderError(
                    '手工备货工单不能填写%s' % label,
                    field_name=field, rule='ST_SOURCE_DEMAND_INVALID')
        item_id = payload.get(ITEM_COLUMN)
        if _blank(item_id):
            raise WorkOrderError('手工备货工单必须指定产出物料',
                                 field_name=ITEM_COLUMN,
                                 rule='ST_ITEM_REQUIRED')
        qty = payload.get(PLANNED_QTY_COLUMN)
        if _blank(qty):
            qty = payload.get('qty')
        if _blank(qty):
            raise WorkOrderError('手工备货工单必须填写计划数量',
                                 field_name=PLANNED_QTY_COLUMN,
                                 rule='ST_QTY_REQUIRED')
        qty_num = as_float(qty)
        if qty_num is None or qty_num <= 0:
            raise WorkOrderError('计划数量必须大于 0',
                                 field_name=PLANNED_QTY_COLUMN,
                                 rule='ST_QTY_INVALID')
        scope = self.validate_project_scope({
            'project_id': payload.get('project_id'),
            PROJECT_TASK_COLUMN: payload.get(PROJECT_TASK_COLUMN)})
        return {
            'demand_type': SOURCE_DEMAND_MANUAL,
            'demand_id': None,
            'order_id': None,
            'order_line_id': None,
            'customer_account_id': payload.get('customer_account_id'),
            'project_id': scope.get('project_id'),
            'project_task_id': scope.get(PROJECT_TASK_COLUMN),
            'schedule_id': None,
            ITEM_COLUMN: item_id,
            PLANNED_QTY_COLUMN: qty_num,
        }

    #: 返工链最大追溯深度（防脏数据死循环，超限按成环处理）
    REWORK_CHAIN_LIMIT = 50

    def _prepare_rework(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """返工来源（R-OS-13）：指向原工单，禁订单 / 计划行引用，禁止自引用或成环。"""
        for field, label in (('order_id', '来源订单'),
                             ('order_line_id', '订单行'),
                             ('schedule_id', '服务计划行')):
            if not _blank(payload.get(field)):
                raise WorkOrderError(
                    '返工工单不能填写%s' % label,
                    field_name=field, rule='ST_SOURCE_DEMAND_INVALID')
        demand_id = payload.get('source_demand_id')
        if _blank(demand_id):
            raise WorkOrderError(
                '返工工单必须指定原工单（source_demand_id）',
                field_name='source_demand_id',
                rule='ST_SOURCE_DEMAND_REQUIRED')
        source = self._load_rework_source(demand_id)
        self._assert_rework_acyclic(demand_id, payload.get('id'))

        project_id = payload.get('project_id')
        if _blank(project_id):
            project_id = source.get('project_id')
        task_id = payload.get(PROJECT_TASK_COLUMN)
        if _blank(task_id):
            task_id = source.get(PROJECT_TASK_COLUMN)
        scope = self.validate_project_scope({
            'project_id': project_id, PROJECT_TASK_COLUMN: task_id})

        item_id = payload.get(ITEM_COLUMN)
        if _blank(item_id):
            item_id = source.get('item_id')
        if _blank(item_id):
            raise WorkOrderError('返工工单必须指定产出物料',
                                 field_name=ITEM_COLUMN,
                                 rule='ST_ITEM_REQUIRED')
        qty = payload.get(PLANNED_QTY_COLUMN)
        if _blank(qty):
            qty = payload.get('qty')
        if _blank(qty):
            qty = source.get('planned_qty')
        qty_num = as_float(qty)
        if qty_num is None or qty_num <= 0:
            raise WorkOrderError('计划数量必须大于 0',
                                 field_name=PLANNED_QTY_COLUMN,
                                 rule='ST_QTY_INVALID')

        customer_account_id = payload.get('customer_account_id')
        if _blank(customer_account_id):
            customer_account_id = source.get('customer_account_id')

        return {
            'demand_type': SOURCE_DEMAND_REWORK,
            'demand_id': demand_id,
            'order_id': None,
            'order_line_id': None,
            'customer_account_id': customer_account_id,
            'project_id': scope.get('project_id'),
            'project_task_id': scope.get(PROJECT_TASK_COLUMN),
            'schedule_id': None,
            ITEM_COLUMN: item_id,
            PLANNED_QTY_COLUMN: qty_num,
        }

    def _load_rework_source(self, demand_id: Any) -> Dict[str, Any]:
        row = self.ds.find_by_id('work_orders', demand_id)
        if not row:
            raise WorkOrderError(
                '返工来源工单不存在',
                field_name='source_demand_id',
                rule='ST_SOURCE_DEMAND_INVALID',
                details={'source_demand_id': demand_id})
        return row

    def _assert_rework_acyclic(self, demand_id: Any,
                               self_id: Any = None) -> None:
        """沿返工链向上追溯：自引用或成环抛 OS_REWORK_CYCLE。"""
        if not _blank(self_id) and str(self_id) == str(demand_id):
            raise WorkOrderError(
                '返工工单不能指向自身',
                field_name='source_demand_id', rule='OS_REWORK_CYCLE',
                details={'source_demand_id': demand_id,
                         'work_order_id': self_id})
        visited = {str(demand_id)}
        cursor = demand_id
        for _ in range(self.REWORK_CHAIN_LIMIT):
            row = self.ds.find_by_id('work_orders', cursor)
            if not row or str(row.get('source_demand_type') or '') \
                    != SOURCE_DEMAND_REWORK:
                return
            nxt = row.get('source_demand_id')
            if _blank(nxt):
                return
            if str(nxt) in visited:
                raise WorkOrderError(
                    '返工来源链路成环',
                    field_name='source_demand_id', rule='OS_REWORK_CYCLE',
                    details={'source_demand_id': demand_id, 'cycle_at': nxt})
            visited.add(str(nxt))
            cursor = nxt
        raise WorkOrderError(
            '返工来源链路超过最大追溯深度',
            field_name='source_demand_id', rule='OS_REWORK_CYCLE',
            details={'source_demand_id': demand_id,
                     'limit': self.REWORK_CHAIN_LIMIT})

    def _create_production(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """创建生产工单：需求追溯 + 可选组件展开；不匹配 SLA、不写 service_events。"""
        prepared = self._prepare_production(payload)

        opened_at = payload.get('opened_at') or now_str()
        _parse_dt(opened_at)  # 格式校验（非法直接拒绝）

        work_order_no = payload.get('work_order_no') or self._allocate_work_order_no(
            payload, opened_at)
        now = now_str()
        row = {
            'work_order_no': work_order_no,
            'order_type': ORDER_TYPE_PRODUCTION,
            'schedule_id': prepared['schedule_id'],
            'order_id': prepared['order_id'],
            'order_line_id': prepared['order_line_id'],
            'customer_account_id': prepared['customer_account_id'],
            'project_id': prepared['project_id'],
            PROJECT_TASK_COLUMN: prepared['project_task_id'],
            ITEM_COLUMN: prepared[ITEM_COLUMN],
            PLANNED_QTY_COLUMN: prepared[PLANNED_QTY_COLUMN],
            'severity': payload.get('severity'),
            'channel': payload.get('channel'),
            'status': STATUS_NEW,  # 状态只能由命令迁移，创建期忽略 payload.status
            'coverage_id': None,
            'asset_ref': None,
            'source_demand_type': prepared['demand_type'],
            'source_demand_id': prepared['demand_id'],
            'opened_at': opened_at,
            'first_response_at': payload.get('first_response_at'),
            'resolved_at': None,
            'closed_at': None,
            'created_at': now,
            'updated_at': now,
        }
        work_order_id = self._insert(WORK_ORDER_TABLE, row)

        # 生产工单无 SLA：只写 change_events 一条 state_change（P-3）
        self._append_change_event(work_order_id, 'state_changed',
                                  {'status': (None, row['status'])})

        expansion = self._maybe_expand_components(
            work_order_id, prepared[ITEM_COLUMN], prepared[PLANNED_QTY_COLUMN])
        return {
            'id': work_order_id,
            'work_order_no': work_order_no,
            'status': row['status'],
            'order_type': ORDER_TYPE_PRODUCTION,
            'schedule_id': row['schedule_id'],
            'order_id': row['order_id'],
            'order_line_id': row['order_line_id'],
            'source_demand_type': row['source_demand_type'],
            'source_demand_id': row['source_demand_id'],
            ITEM_COLUMN: prepared[ITEM_COLUMN],
            PLANNED_QTY_COLUMN: prepared[PLANNED_QTY_COLUMN],
            'qty': prepared[PLANNED_QTY_COLUMN],
            'component_expansion': expansion,
            'sla': None,
        }

    def _maybe_expand_components(self, work_order_id: int, item_id: Any,
                                 qty: Any) -> Dict[str, Any]:
        """由需求来源推导 item_id / qty 后自动展开组件；无结构不阻断建单。"""
        if _blank(item_id) or _blank(qty):
            return {'code': 'no_structure', 'count': 0, 'structure_id': None,
                    'reason': 'missing_item_or_qty'}
        result = self.expand_components(work_order_id, item_id, qty)
        return {'code': result.get('code'),
                'count': len(result.get('components') or []),
                'structure_id': result.get('structure_id')}

    def expand_components(self, work_order_id: Any, item_id: Any, qty: Any,
                          as_of: Any = None) -> Dict[str, Any]:
        """按 active `item_structures(usage='production')` 展开组件（幂等重建）。

        口径:
          · 结构选择：alternative_no ASC, revision DESC, id DESC 取第一条；
            valid_from / valid_to 以业务日为界（NULL = 不限）。
          · qty_required = (qty_per × qty + fixed_qty) × (1 + scrap_rate)，ROUND_HALF_UP 4 位。
          · optional 行取 default_qty（缺省 min_qty），并按 min_qty / max_qty 夹紧。
          · 按 `structure_line_id` 差异更新（保留组件主键与已领料数据）；无结构返回
            no_structure 且不动既有行。
        """
        if _blank(work_order_id) or _blank(item_id):
            raise WorkOrderError('组件展开需工单与物料', field_name='item_id',
                                 rule='ST_COMPONENT_INPUT_INVALID')
        quantity = as_float(qty)
        if quantity is None:
            raise WorkOrderError('工单数量必须是数字：%s' % qty,
                                 rule='ST_COMPONENT_INPUT_INVALID')
        day = str(as_of or now_str())[:10]

        try:
            structures = tenant_scoped_query(
                self.ds,
                "SELECT id, item_id, usage, alternative_no, revision, base_qty, "
                "status, valid_from, valid_to FROM %s "
                "WHERE item_id = ? AND usage = ? AND status = ? "
                "AND (valid_from IS NULL OR substr(valid_from, 1, 10) <= ?) "
                "AND (valid_to IS NULL OR substr(valid_to, 1, 10) >= ?) "
                "ORDER BY alternative_no ASC, revision DESC, id DESC LIMIT 1"
                % STRUCTURE_TABLE,
                [item_id, STRUCTURE_USAGE_PRODUCTION, STRUCTURE_STATUS_ACTIVE,
                 day, day])
        except Exception as e:  # 结构表未就绪 → 视为无结构（不阻断建单）
            logger.warning('[work_order] 读取 production 结构失败: %s', e)
            structures = []

        if not structures:
            return {'code': 'no_structure', 'structure_id': None, 'components': []}

        structure_id = structures[0].get('id')
        try:
            lines = tenant_scoped_query(
                self.ds,
                "SELECT id, structure_id, line_no, component_item_id, qty_per, "
                "fixed_qty, scrap_rate, optional_flag, default_qty, min_qty, max_qty "
                "FROM %s WHERE structure_id = ? "
                "AND (valid_from IS NULL OR substr(valid_from, 1, 10) <= ?) "
                "AND (valid_to IS NULL OR substr(valid_to, 1, 10) >= ?) "
                "ORDER BY line_no, id" % STRUCTURE_LINE_TABLE,
                [structure_id, day, day])
        except Exception as e:  # 结构行表未就绪 → 视为无组件
            logger.warning('[work_order] 读取 production 结构行失败: %s', e)
            lines = []

        # 重展开保留逐组件任务归属（structure_line_id 稳定键），无值时继承工单头任务
        assignments = self._component_task_assignments(work_order_id)
        header_task_id = self._work_order_task_id(work_order_id)
        can_store_task = PROJECT_TASK_COLUMN in project_task_guard.table_columns(
            self.ds, COMPONENT_TABLE)

        now = now_str()
        created: List[Dict[str, Any]] = []
        rows: List[Dict[str, Any]] = []
        for line in lines:
            qty_required = self._component_qty_required(line, quantity)
            row = {
                'work_order_id': work_order_id,
                'structure_id': structure_id,
                'structure_line_id': line.get('id'),
                'component_item_id': line.get('component_item_id'),
                'line_no': line.get('line_no'),
                'qty_per': line.get('qty_per'),
                'fixed_qty': line.get('fixed_qty'),
                'scrap_rate': line.get('scrap_rate'),
                'qty_required': qty_required,
                'optional_flag': 1 if bool(line.get('optional_flag')) else 0,
                'created_at': now,
                'updated_at': now,
            }
            if can_store_task:
                task_id = assignments.get(
                    project_task_guard.to_int(line.get('id'))) or header_task_id
                row[PROJECT_TASK_COLUMN] = task_id
            rows.append(row)
            created.append({
                'structure_line_id': line.get('id'),
                'component_item_id': line.get('component_item_id'),
                'line_no': line.get('line_no'),
                'qty_required': qty_required,
            })

        # 差异更新：保留既有组件主键与已累积的领料/退料数据，只同步结构变化
        upsert_children(self.ds, COMPONENT_TABLE,
                        parent_field='work_order_id', parent_id=work_order_id,
                        key_field='structure_line_id', rows=rows)

        try:
            get_hook('inventory.reservation')(self.ds) \
                .sync_work_order_components(work_order_id)
        except Exception as error:  # 预留失败不得阻断工单展开
            logger.warning('[work_order] 组件预留同步跳过: %s', error)

        return {'code': 'expanded', 'structure_id': structure_id,
                'components': created}

    # ------------------------------------------- G6 领料入账与超领容差

    def record_component_issue(self, work_order_id: Any, component_id: Any,
                               qty: Any, *, unit_cost: Any = None,
                               deviation_reason: Any = None,
                               actor: Any = None, org_id: Any = None,
                               location_id: Any = None, batch_id: Any = None,
                               stock_status: Any = None,
                               transaction_date: Any = None,
                               event_key: Any = None) -> Dict[str, Any]:
        """G6 / I15-I17：工单组件领料入账（B1 起强制落库存事务）。

        · 未释放工单不能领料（released_at 为空即视为未释放）；
        · 累计净领料（qty_issued − qty_returned）不得超过
          ``qty_required × (1 + asset.issue.over_issue_tolerance_pct%)``；
        · 超出容差必须填写 ``deviation_reason``，并记 change_event 供审批追溯；
        · B1（v513）：同一调用内先落 `ISSUE_TO_WO` 库存事务
          （`source_doc_type='work_order_component'`，`source_line_id=component.id`），
          `qty_issued` 只由数量投影 `work_order_component_issue_qty` 写入；
          过账开关关闭 / 校验失败一律抛错，禁止静默跳过（spec §10.1 I-1/I-2）。
        """
        self._require_work_order(work_order_id)
        trace_id = uuid4().hex
        cost_rule_key = RULES[WO_ISSUE_COST_FINALIZED]['rule_key']
        try:
            head = tenant_scoped_query(
                self.ds,
                'SELECT released_at, status, cost_finalized_at, project_id, '
                'order_id, order_line_id FROM %s '
                'WHERE id = ?' % WORK_ORDER_TABLE, [work_order_id])
        except Exception as error:  # noqa: BLE001 - 旧库缺列时放行，避免全量阻断
            logger.warning('[work_order] 读取 released_at 失败: %s', error)
            head = []
        if head and not _blank(head[0].get('cost_finalized_at')):
            self._trace(trace_id, cost_rule_key, 'block',
                        object_type='work_order_component',
                        object_id=component_id,
                        violation_code=WO_ISSUE_COST_FINALIZED,
                        message='成本已定稿')
            raise WorkOrderError('成本已定稿，禁止领料',
                                 field_name='cost_finalized_at',
                                 rule=WO_ISSUE_COST_FINALIZED,
                                 details={'trace_id': trace_id})
        head_status = str(head[0].get('status')) if head else ''
        if head_status in ISSUE_LOCKED_STATUSES:
            self._trace(trace_id, cost_rule_key, 'block',
                        object_type='work_order_component',
                        object_id=component_id,
                        violation_code=WO_ISSUE_STATUS_LOCKED,
                        message='工单已技术完成/关闭，禁止新增领料')
            raise WorkOrderError('工单已技术完成/关闭，禁止新增领料（退料不受限）',
                                 field_name='status',
                                 rule=WO_ISSUE_STATUS_LOCKED,
                                 details={'trace_id': trace_id,
                                          'status': head_status})
        if head and _blank(head[0].get('released_at')):
            self._trace(trace_id, RULES[WO_ISSUE_NOT_RELEASED]['rule_key'],
                        'block',
                        object_type='work_order_component',
                        object_id=component_id,
                        violation_code=WO_ISSUE_NOT_RELEASED,
                        message='工单未释放')
            raise WorkOrderError('工单未释放，不能领料',
                                 field_name='released_at',
                                 rule=WO_ISSUE_NOT_RELEASED,
                                 details={'trace_id': trace_id})

        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id = ? AND work_order_id = ?'
            % COMPONENT_TABLE, [component_id, work_order_id])
        if not rows:
            self._trace(trace_id, RULES[WO_COMPONENT_NOT_FOUND]['rule_key'],
                        'block',
                        object_type='work_order_component',
                        object_id=component_id,
                        violation_code=WO_COMPONENT_NOT_FOUND,
                        message='工单组件不存在')
            raise WorkOrderError('工单组件不存在或不属于该工单',
                                 field_name='component_id',
                                 rule=WO_COMPONENT_NOT_FOUND,
                                 details={'trace_id': trace_id})
        component = rows[0]

        quantity = as_float(qty)
        if quantity is None or quantity <= 0:
            self._trace(trace_id, RULES[WO_ISSUE_QTY_INVALID]['rule_key'],
                        'block',
                        object_type='work_order_component',
                        object_id=component_id,
                        violation_code=WO_ISSUE_QTY_INVALID,
                        inputs={'qty': qty},
                        message='领料数量非法')
            raise WorkOrderError('领料数量必须大于 0', field_name='qty',
                                 rule=WO_ISSUE_QTY_INVALID,
                                 details={'trace_id': trace_id})

        required = as_float(component.get('qty_required')) or 0.0
        issued = as_float(component.get('qty_issued')) or 0.0
        returned = as_float(component.get('qty_returned')) or 0.0
        tolerance = as_float(self._rule_parameter(
            CONTROL_PARAM_OVER_ISSUE_TOLERANCE,
            DEFAULT_OVER_ISSUE_TOLERANCE_PCT)) or 0.0
        cap = required * (1 + tolerance / 100.0)
        projected_issued = issued + quantity
        net_after = projected_issued - returned
        over = required > 0 and net_after > cap + 1e-9
        reason = str(deviation_reason or '').strip()
        if over and not reason:
            self._trace(trace_id, RULES[WO_OVER_ISSUE_REASON]['rule_key'],
                        'block',
                        object_type='work_order_component',
                        object_id=component_id,
                        violation_code=WO_OVER_ISSUE_REASON,
                        parameter_code=PARAM_OVER_ISSUE_TOLERANCE_PCT,
                        parameter_value=tolerance,
                        inputs={'qty_required': required, 'qty_issued': issued,
                                'qty': quantity, 'cap': cap},
                        message='超容差领料未填原因')
            raise WorkOrderError(
                '领料超出容差（需求 {0:g}，已领 {1:g}，本次 {2:g}，上限 {3:g}），'
                '必须填写超领原因'.format(required, issued, quantity, cap),
                field_name='deviation_reason', rule=WO_OVER_ISSUE_REASON,
                details={'qty_required': required, 'qty_issued': issued,
                         'qty': quantity, 'tolerance_pct': tolerance,
                         'cap': cap, 'trace_id': trace_id})

        if over:
            self._assert_over_issue_approved(
                work_order_id, component, required, quantity, cap, net_after,
                actor, trace_id=trace_id)

        effective_cost = as_float(unit_cost)
        if effective_cost is None:
            effective_cost = as_float(component.get('issue_unit_cost')) or 0.0
        dims = self._dims_for_work_order(head[0]) if head else None
        self._assert_budget(work_order_id, quantity * effective_cost, actor,
                            trace_id=trace_id, dims=dims)

        cost = as_float(unit_cost)
        updates: Dict[str, Any] = {'updated_at': now_str()}
        if reason:
            updates['deviation_reason'] = reason
        if cost is not None:
            updates['issue_unit_cost'] = cost
            updates['issue_cost_amount'] = _round4(
                (as_float(component.get('issue_cost_amount')) or 0.0)
                + cost * quantity)

        # B1（v513）：先过账（守卫内解析组织/库位/批次/单位），再更新成本，
        # 最后由投影覆盖写 qty_issued；任一步失败由同一事务边界回滚（§10.6-3）。
        entries = [{
            'transaction_type': TXN_ISSUE_TO_WO,
            'org_id': self._resolve_issue_org(org_id, work_order_id, head),
            'location_id': location_id,
            'item_id': component.get('component_item_id'),
            'uom_id': self._component_uom(component.get('component_item_id')),
            'qty': quantity,
            'batch_id': batch_id,
            'stock_status': stock_status or 'unrestricted',
            'stock_segment_type': 'owned',
            'source_line_id': component_id,
        }]
        source = {
            'source_doc_type': WOC_ISSUE_DOC_TYPE,
            'source_doc_id': work_order_id,
            'source_event_key': str(event_key or 'wo-issue:%s:%s'
                                    % (component_id, uuid4().hex)),
            'transaction_date': transaction_date,
            'created_by': actor,
        }
        with self.ds.transaction():
            self._post_component_entries(entries, source)
            self.ds.update(COMPONENT_TABLE, component_id, updates)
            new_issued = self._refresh_issue_qty(component_id)

        if over:
            self._append_change_event(work_order_id, 'work_order.over_issue', {
                'component_id': (None, component_id),
                'qty_issued': (issued, new_issued),
                'deviation_reason': (None, reason),
            })

        self._trace(trace_id, RULES[WO_OVER_ISSUE_REASON]['rule_key'], 'allow',
                    object_type='work_order_component', object_id=component_id,
                    parameter_code=PARAM_OVER_ISSUE_TOLERANCE_PCT,
                    parameter_value=tolerance,
                    inputs={'qty_required': required, 'qty': quantity,
                            'cap': cap, 'net_after': net_after,
                            'over_tolerance': over},
                    actor=actor)
        return {'component_id': component_id, 'qty_required': required,
                'qty_issued': new_issued, 'tolerance_pct': tolerance,
                'over_tolerance': over, 'approval_required': over,
                'deviation_reason': reason or None}

    # ------------------------------------------------------------------
    # B1（v513）：退料与库存过账辅助
    # ------------------------------------------------------------------
    def record_component_return(self, work_order_id: Any, component_id: Any,
                                qty: Any, *, unit_cost: Any = None,
                                actor: Any = None, org_id: Any = None,
                                location_id: Any = None, batch_id: Any = None,
                                stock_status: Any = None,
                                transaction_date: Any = None,
                                event_key: Any = None) -> Dict[str, Any]:
        """B1：工单组件退料，落 `RETURN_FROM_WO`（direction='in'）冲减净领料。

        · 不受「技术完成/关闭禁止领料」限制（退料始终允许），但仍须已释放；
        · 退料数量 ≤ 净领料（`qty_issued − qty_returned`）；
        · 成本按组件 `issue_unit_cost` 回冲 `issue_cost_amount`（不小于 0）。
        """
        self._require_work_order(work_order_id)
        trace_id = uuid4().hex
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id = ? AND work_order_id = ?'
            % COMPONENT_TABLE, [component_id, work_order_id])
        if not rows:
            self._trace(trace_id, RULES[WO_COMPONENT_NOT_FOUND]['rule_key'],
                        'block',
                        object_type='work_order_component',
                        object_id=component_id,
                        violation_code=WO_COMPONENT_NOT_FOUND,
                        message='工单组件不存在')
            raise WorkOrderError('工单组件不存在或不属于该工单',
                                 field_name='component_id',
                                 rule=WO_COMPONENT_NOT_FOUND,
                                 details={'trace_id': trace_id})
        component = rows[0]
        try:
            head = tenant_scoped_query(
                self.ds,
                'SELECT released_at, project_id, order_id, order_line_id '
                'FROM %s WHERE id = ?' % WORK_ORDER_TABLE, [work_order_id])
        except Exception as error:  # noqa: BLE001 - 旧库缺列时放行
            logger.warning('[work_order] 读取 released_at 失败: %s', error)
            head = []
        if head and _blank(head[0].get('released_at')):
            self._trace(trace_id, RULES[WO_ISSUE_NOT_RELEASED]['rule_key'],
                        'block',
                        object_type='work_order_component',
                        object_id=component_id,
                        violation_code=WO_ISSUE_NOT_RELEASED,
                        message='工单未释放')
            raise WorkOrderError('工单未释放，不能退料',
                                 field_name='released_at',
                                 rule=WO_ISSUE_NOT_RELEASED,
                                 details={'trace_id': trace_id})

        quantity = as_float(qty)
        if quantity is None or quantity <= 0:
            self._trace(trace_id, RULES[WO_ISSUE_QTY_INVALID]['rule_key'],
                        'block',
                        object_type='work_order_component',
                        object_id=component_id,
                        violation_code=WO_ISSUE_QTY_INVALID,
                        inputs={'qty': qty},
                        message='退料数量非法')
            raise WorkOrderError('退料数量必须大于 0', field_name='qty',
                                 rule=WO_ISSUE_QTY_INVALID,
                                 details={'trace_id': trace_id})

        issued = as_float(component.get('qty_issued')) or 0.0
        returned = as_float(component.get('qty_returned')) or 0.0
        net_issued = issued - returned
        if quantity > net_issued + 1e-9:
            self._trace(trace_id, RULES[WO_ISSUE_QTY_INVALID]['rule_key'],
                        'block',
                        object_type='work_order_component',
                        object_id=component_id,
                        violation_code=WO_ISSUE_QTY_INVALID,
                        inputs={'qty_issued': issued, 'qty_returned': returned,
                                'qty': quantity},
                        message='退料超过净领料')
            raise WorkOrderError(
                '退料数量超过净领料（净领料 {0:g}，本次 {1:g}）'
                .format(max(net_issued, 0.0), quantity),
                field_name='qty', rule=WO_ISSUE_QTY_INVALID,
                details={'qty_issued': issued, 'qty_returned': returned,
                         'net_issued': net_issued, 'qty': quantity,
                         'trace_id': trace_id})

        cost = as_float(unit_cost)
        if cost is None:
            cost = as_float(component.get('issue_unit_cost')) or 0.0
        amount = _round4(max(
            (as_float(component.get('issue_cost_amount')) or 0.0)
            - cost * quantity, 0.0))
        entries = [{
            'transaction_type': TXN_RETURN_FROM_WO,
            'org_id': self._resolve_issue_org(org_id, work_order_id, head),
            'location_id': location_id,
            'item_id': component.get('component_item_id'),
            'uom_id': self._component_uom(component.get('component_item_id')),
            'qty': quantity,
            'batch_id': batch_id,
            'stock_status': stock_status or 'unrestricted',
            'stock_segment_type': 'owned',
            'source_line_id': component_id,
        }]
        source = {
            'source_doc_type': WOC_ISSUE_DOC_TYPE,
            'source_doc_id': work_order_id,
            'source_event_key': str(event_key or 'wo-return:%s:%s'
                                    % (component_id, uuid4().hex)),
            'transaction_date': transaction_date,
            'created_by': actor,
        }
        with self.ds.transaction():
            self._post_component_entries(entries, source)
            self.ds.update(COMPONENT_TABLE, component_id,
                           {'issue_cost_amount': amount, 'updated_at': now_str()})
            new_issued = self._refresh_issue_qty(component_id)

        self._append_change_event(work_order_id, 'work_order.component_return', {
            'component_id': (None, component_id),
            'qty': (None, quantity),
            'qty_issued': (issued, new_issued),
        })
        return {'component_id': component_id, 'qty': quantity,
                'qty_issued': new_issued, 'issue_cost_amount': amount,
                'trace_id': trace_id}

    def _post_component_entries(self, entries: List[Dict[str, Any]],
                                source: Dict[str, Any]) -> Dict[str, Any]:
        """B1 领/退料过账；过账开关关闭必须抛错，禁止静默跳过（I-2）。"""
        from meta.services.inventory_posting_service import \
            InventoryPostingService
        result = InventoryPostingService(self.ds).post_entries(entries, source)
        if result.get('skipped'):
            raise WorkOrderError(
                '库存过账开关未开启（inventory.posting_enabled≠1），'
                '工单领/退料禁止入账', field_name='qty',
                rule='INV_POSTING_DISABLED',
                details={'source_doc_type': source.get('source_doc_type'),
                         'source_event_key': source.get('source_event_key')})
        return result

    def _refresh_issue_qty(self, component_id: Any) -> float:
        """按事实流覆盖写 `qty_issued` 并回读（投影失败即抛错回滚）。"""
        from meta.core.aggregate_projection import apply as apply_projection
        applied = apply_projection(self.ds, ISSUE_PROJECTION, [component_id])
        values = applied.get(component_id) \
            or applied.get(str(component_id)) or {}
        if 'qty_issued' in values:
            return float(values['qty_issued'])
        rows = tenant_scoped_query(
            self.ds,
            'SELECT qty_issued FROM %s WHERE id = ?' % COMPONENT_TABLE,
            [component_id])
        return as_float(rows[0].get('qty_issued')) if rows else 0.0

    def _resolve_issue_org(self, org_id: Any, work_order_id: Any,
                           head: Any = None) -> Any:
        """领/退料组织：显式优先；否则按工单 project→SO→行库位→单一组织推导。"""
        if not _blank(org_id):
            return org_id
        work_order = dict(head[0]) if head else {}
        work_order['id'] = work_order_id
        resolved = get_hook('inventory.reservation')(
            self.ds).resolve_work_order_org(work_order)
        # 解析失败返回 0 ⇒ 归 None，由库存守卫报 INV_ORG_REQUIRED（不猜组织）
        return resolved or None

    def _component_uom(self, item_id: Any) -> Any:
        """组件物料基本单位（过账必备）；物料表缺列时返回 None 由守卫报错。"""
        if _blank(item_id):
            return None
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT base_uom FROM items WHERE id = ?', [item_id])
        except Exception as error:  # noqa: BLE001 - 精简夹具缺列
            logger.warning('[work_order] 读取物料基本单位失败: %s', error)
            return None
        return rows[0].get('base_uom') if rows else None

    # ------------------------------------------------------------------
    # G6 超领审批（批次 5）：参数开启时，超容差领料须先走 WO_OVER_ISSUE 审批
    # ------------------------------------------------------------------
    def _assert_over_issue_approved(self, work_order_id: Any,
                                    component: Dict[str, Any],
                                    required: float, quantity: float,
                                    cap: float, net_after: float,
                                    actor: Any = None,
                                    trace_id: Any = None) -> None:
        component_id = component.get('id')
        rule_key = approval_key(OVER_ISSUE_POLICY_CODE)
        enabled = _as_bool(self._rule_parameter(
            CONTROL_PARAM_OVER_ISSUE_APPROVAL_REQUIRED, False), False)
        if not enabled:
            self._trace(trace_id, rule_key, 'skip',
                        object_type='work_order_component',
                        object_id=component_id,
                        parameter_code=PARAM_OVER_ISSUE_APPROVAL_REQUIRED,
                        parameter_value=enabled,
                        message='超领审批未启用')
            return
        if self._task_status(component.get('over_issue_task_id')) in \
                OVER_ISSUE_APPROVED_TASK_STATUSES:
            self._trace(trace_id, rule_key, 'allow',
                        object_type='work_order_component',
                        object_id=component_id,
                        parameter_code=PARAM_OVER_ISSUE_APPROVAL_REQUIRED,
                        parameter_value=enabled,
                        inputs={'task_id': component.get('over_issue_task_id')},
                        message='超领审批已通过')
            return
        task_id = str(component.get('over_issue_task_id') or '').strip()
        if not task_id or self._task_status(task_id) is None:
            task_id = self._ensure_over_issue_task(
                work_order_id, component, actor) or task_id
        self._trace(trace_id, rule_key, 'block',
                    object_type='work_order_component',
                    object_id=component_id,
                    violation_code=WO_OVER_ISSUE_APPROVAL_REQUIRED,
                    parameter_code=PARAM_OVER_ISSUE_APPROVAL_REQUIRED,
                    parameter_value=enabled,
                    inputs={'task_id': task_id or None,
                            'qty_required': required, 'qty': quantity,
                            'cap': cap, 'requested_net': net_after},
                    message='超领审批未通过')
        raise WorkOrderError(
            '超容差领料需审批通过（审批任务 {0}）'.format(task_id or '未创建'),
            field_name='over_issue_task_id',
            rule=WO_OVER_ISSUE_APPROVAL_REQUIRED,
            details={'task_id': task_id or None,
                     'policy': OVER_ISSUE_POLICY_CODE,
                     'qty_required': required, 'qty': quantity,
                     'cap': cap, 'requested_net': net_after,
                     'trace_id': trace_id})

    def _task_status(self, task_id: Any) -> Optional[str]:
        """读取审批任务状态；任务表缺失 / 任务不存在返回 None。"""
        if _blank(task_id):
            return None
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT status FROM %s WHERE id = ?' % TASK_TABLE,
                [str(task_id)])
        except Exception as error:  # noqa: BLE001 - 旧库缺表时按未审批处理
            logger.warning('[work_order] 读取审批任务失败: %s', error)
            return None
        if not rows:
            return None
        return str(rows[0].get('status') or '').strip() or None

    def _ensure_over_issue_task(self, work_order_id: Any,
                                component: Dict[str, Any],
                                actor: Any = None) -> Optional[str]:
        """创建 WO_OVER_ISSUE 审批任务并回写组件 `over_issue_task_id`。"""
        component_id = component.get('id')
        from meta.services.document_approval_gate import create_approval_task
        task_id = create_approval_task(
            self.ds, 'work_order_component', component_id,
            self._over_issue_snapshot(), str(actor or 'system'))
        if not task_id:
            task_id = self._latest_over_issue_task_id(component_id)
        if task_id:
            self.ds.update(COMPONENT_TABLE, component_id,
                           {'over_issue_task_id': str(task_id)})
        return str(task_id) if task_id else None

    def _latest_over_issue_task_id(self, component_id: Any) -> Optional[str]:
        # CAP-35：审批重提取最新（factory=None 只复用，任务创建含策略快照/
        # 候选池/SLA，由 ApprovalTaskService 负责；state_filter=() 即任意状态）。
        try:
            task_id, _ = ensure_task(
                self.ds,
                key={'type': 'approval',
                     'doc_ref_type': 'work_order_component',
                     'doc_ref_id': str(component_id)},
                state_filter=(),
                reuse='latest',
            )
        except Exception as error:  # noqa: BLE001
            logger.warning('[work_order] 查询超领审批任务失败: %s', error)
            return None
        return task_id or None

    @staticmethod
    def _over_issue_snapshot() -> Dict[str, Any]:
        """WO_OVER_ISSUE 策略快照（审批人角色 planner，单阶段会签任一）。"""
        return {
            'schema_version': '1.0',
            'object_type': 'work_order_component',
            'trigger_action': 'over_issue',
            'policy_code': OVER_ISSUE_POLICY_CODE,
            'policy_name': '工单超领审批',
            'task_type': 'approval',
            'amount': 0.0,
            'steps': [{
                'step_no': 1, 'stage_no': 1, 'action_type': 'approve',
                'approver_type': 'role',
                'approver_ref': OVER_ISSUE_APPROVER_ROLE,
                'approve_mode': 'any',
            }],
        }

    # ------------------------------------------------------------------
    # 批次 6 预算守卫（v393）：工单预算优先，项目预算只作总额上限
    # ------------------------------------------------------------------
    def _assert_budget(self, work_order_id: Any, amount: float,
                       actor: Any = None, trace_id: Any = None,
                       dims: Optional[Dict[str, Any]] = None) -> None:
        """承诺口径 = 最新 work_order_cost.total_actual_amount + 本次金额。"""
        rule_key = control_parameter_key(PARAM_BUDGET_CONTROL_MODE)
        mode = str(self._rule_parameter_with_dims(
            CONTROL_PARAM_BUDGET_CONTROL_MODE,
            DEFAULT_BUDGET_CONTROL_MODE, dims) or '').strip().lower()
        if amount <= 0:
            self._trace(trace_id, rule_key, 'skip', object_id=work_order_id,
                        parameter_code=PARAM_BUDGET_CONTROL_MODE,
                        parameter_value=mode, message='本次承诺金额为 0')
            return
        if mode not in (BUDGET_MODE_WARN, BUDGET_MODE_BLOCK):
            self._trace(trace_id, rule_key, 'skip', object_id=work_order_id,
                        parameter_code=PARAM_BUDGET_CONTROL_MODE,
                        parameter_value=mode, message='预算门禁未启用')
            return
        default_tolerance = typed_default(PARAM_BUDGET_OVERRUN_TOLERANCE_PCT)
        tolerance = as_float(self._rule_parameter_with_dims(
            CONTROL_PARAM_BUDGET_OVERRUN_TOLERANCE, default_tolerance,
            dims)) or default_tolerance
        limit_info = self._budget_limit(work_order_id, amount)
        if limit_info is None:
            self._trace(trace_id, rule_key, 'skip', object_id=work_order_id,
                        parameter_code=PARAM_BUDGET_CONTROL_MODE,
                        parameter_value=mode,
                        message='未配置工单 / 项目预算')
            return
        limit, committed, scope, head = limit_info
        cap = limit * (1 + tolerance / 100.0)
        if committed <= cap + 1e-9:
            self._trace(trace_id, rule_key, 'allow', object_id=work_order_id,
                        parameter_code=PARAM_BUDGET_CONTROL_MODE,
                        parameter_value=mode,
                        inputs={'scope': scope, 'budget_limit': limit,
                                'committed': committed, 'cap': cap,
                                'amount': amount},
                        message='承诺未超预算')
            return

        details = {'scope': scope, 'budget_limit': round(limit, 4),
                   'committed': round(committed, 4),
                   'tolerance_pct': tolerance, 'cap': round(cap, 4),
                   'amount': round(amount, 4)}
        if mode == BUDGET_MODE_WARN:
            self._trace(trace_id, rule_key, 'override', object_id=work_order_id,
                        violation_code=WO_OVER_BUDGET,
                        parameter_code=PARAM_BUDGET_CONTROL_MODE,
                        parameter_value=mode, inputs=details,
                        message='承诺超预算，仅告警')
            self._append_event(work_order_id, BUDGET_WARN_EVENT, now_str(), actor,
                               dict({'rule': WO_OVER_BUDGET}, **details))
            return

        task_id = str(head.get(BUDGET_TASK_COLUMN) or '').strip()
        if self._task_status(task_id) in OVER_ISSUE_APPROVED_TASK_STATUSES:
            self._trace(trace_id, rule_key, 'allow', object_id=work_order_id,
                        parameter_code=PARAM_BUDGET_CONTROL_MODE,
                        parameter_value=mode,
                        inputs={'task_id': task_id, **details},
                        message='超预算审批已通过')
            return
        if not task_id or self._task_status(task_id) is None:
            task_id = self._ensure_budget_task(work_order_id, actor) or task_id
        self._trace(trace_id, rule_key, 'block', object_id=work_order_id,
                    violation_code=WO_OVER_BUDGET_APPROVAL_REQUIRED,
                    parameter_code=PARAM_BUDGET_CONTROL_MODE,
                    parameter_value=mode,
                    inputs={'task_id': task_id or None, **details},
                    message='承诺超预算且审批未通过')
        raise WorkOrderError(
            '工单承诺超出预算上限（预算 {0:g}，承诺 {1:g}，容差 {2:g}%），'
            '需审批通过'.format(limit, committed, tolerance),
            field_name=BUDGET_TASK_COLUMN,
            rule=WO_OVER_BUDGET_APPROVAL_REQUIRED,
            details=dict({'task_id': task_id or None,
                          'policy': BUDGET_POLICY_CODE,
                          'trace_id': trace_id}, **details))

    def _budget_limit(self, work_order_id: Any, amount: float):
        """返回 (上限, 承诺, 口径, 工单行)；缺预算 / 缺列返回 None（跳过）。"""
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT project_id, budget_amount, %s FROM %s WHERE id = ?'
                % (BUDGET_TASK_COLUMN, WORK_ORDER_TABLE), [work_order_id])
        except Exception as error:  # noqa: BLE001 - 旧库缺列时不阻断
            logger.warning('[work_order] 读取工单预算失败，跳过校验: %s', error)
            return None
        if not rows:
            return None
        head = rows[0]
        own = self._latest_cost_total(work_order_id)
        own_budget = as_float(head.get('budget_amount'))
        if own_budget is not None and own_budget > 0:
            return own_budget, own + amount, 'work_order', head

        project_id = head.get('project_id')
        if _blank(project_id):
            return None
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT budget_amount FROM %s WHERE id = ?' % PROJECT_TABLE,
                [project_id])
        except Exception as error:  # noqa: BLE001
            logger.warning('[work_order] 读取项目预算失败，跳过校验: %s', error)
            return None
        project_budget = as_float(rows[0].get('budget_amount')) if rows else None
        if project_budget is None or project_budget <= 0:
            return None
        committed = (self._project_committed(project_id, work_order_id)
                     + own + amount)
        return project_budget, committed, 'project', head

    def _latest_cost_total(self, work_order_id: Any) -> float:
        """最新成本行 total_actual_amount；表缺失 / 无行按 0。"""
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT total_actual_amount FROM %s WHERE work_order_id = ? '
                'ORDER BY as_of DESC, id DESC LIMIT 1' % COST_TABLE,
                [work_order_id])
        except Exception as error:  # noqa: BLE001 - 成本表未启用时按 0
            logger.warning('[work_order] 读取成本合计失败，按 0 处理: %s', error)
            return 0.0
        return (as_float(rows[0].get('total_actual_amount')) or 0.0) if rows else 0.0

    def _project_committed(self, project_id: Any,
                           exclude_work_order_id: Any) -> float:
        """项目内其它工单的最新成本合计（每单取 MAX(id) 行）。"""
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT c.total_actual_amount FROM %s c '
                'JOIN (SELECT work_order_id AS wid, MAX(id) AS mid FROM %s '
                '      GROUP BY work_order_id) x '
                '  ON x.wid = c.work_order_id AND x.mid = c.id '
                'WHERE c.work_order_id IN (SELECT id FROM %s '
                '      WHERE project_id = ? AND id <> ?)'
                % (COST_TABLE, COST_TABLE, WORK_ORDER_TABLE),
                [project_id, exclude_work_order_id])
        except Exception as error:  # noqa: BLE001
            logger.warning('[work_order] 读取项目内其它工单成本失败: %s', error)
            return 0.0
        return sum((as_float(row.get('total_actual_amount')) or 0.0) for row in rows)

    def _ensure_budget_task(self, work_order_id: Any,
                            actor: Any = None) -> Optional[str]:
        """创建 WO_OVER_BUDGET 审批任务并回写 `budget_override_task_id`。"""
        from meta.services.document_approval_gate import create_approval_task
        task_id = create_approval_task(
            self.ds, 'work_order', work_order_id,
            self._budget_snapshot(), str(actor or 'system'))
        if not task_id:
            task_id = self._latest_budget_task_id(work_order_id)
        if task_id:
            self.ds.update(WORK_ORDER_TABLE, work_order_id,
                           {BUDGET_TASK_COLUMN: str(task_id)})
        return str(task_id) if task_id else None

    def _latest_budget_task_id(self, work_order_id: Any) -> Optional[str]:
        # CAP-35：同超领审批——只复用最新任务（含已终态），不在此处建任务。
        try:
            task_id, _ = ensure_task(
                self.ds,
                key={'type': 'approval',
                     'doc_ref_type': 'work_order',
                     'doc_ref_id': str(work_order_id)},
                state_filter=(),
                reuse='latest',
            )
        except Exception as error:  # noqa: BLE001
            logger.warning('[work_order] 查询超预算审批任务失败: %s', error)
            return None
        return task_id or None

    @staticmethod
    def _budget_snapshot() -> Dict[str, Any]:
        """WO_OVER_BUDGET 策略快照（审批人角色 planner，单阶段会签任一）。"""
        return {
            'schema_version': '1.0',
            'object_type': 'work_order',
            'trigger_action': 'over_budget',
            'policy_code': BUDGET_POLICY_CODE,
            'policy_name': '工单超预算审批',
            'task_type': 'approval',
            'amount': 0.0,
            'steps': [{
                'step_no': 1, 'stage_no': 1, 'action_type': 'approve',
                'approver_type': 'role',
                'approver_ref': BUDGET_APPROVER_ROLE,
                'approve_mode': 'any',
            }],
        }

    @staticmethod
    def _component_qty_required(line: Dict[str, Any],
                                quantity: float) -> float:
        scrap = as_float(line.get('scrap_rate')) or 0.0
        if bool(line.get('optional_flag')):
            base = as_float(line.get('default_qty'))
            if base is None:
                base = as_float(line.get('min_qty')) or 0.0
            minimum = as_float(line.get('min_qty'))
            maximum = as_float(line.get('max_qty'))
            value = base
            if minimum is not None:
                value = max(value, minimum)
            if maximum is not None:
                value = min(value, maximum)
            value = value * (1 + scrap)
        else:
            value = ((as_float(line.get('qty_per')) or 0.0) * quantity
                     + (as_float(line.get('fixed_qty')) or 0.0)) * (1 + scrap)
        return _round4(value)

    def _component_task_assignments(self,
                                    work_order_id: Any) -> Dict[int, int]:
        """重展开前的逐组件任务归属；`structure_line_id` 为稳定键。"""
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT structure_line_id, project_task_id FROM %s '
                'WHERE work_order_id = ?' % COMPONENT_TABLE, [work_order_id])
        except Exception:  # 旧库/测试库缺列 → 无归属可保留
            return {}
        assignments = {}
        for row in rows:
            line_id = project_task_guard.to_int(row.get('structure_line_id'))
            task_id = project_task_guard.to_int(row.get('project_task_id'))
            if line_id > 0 and task_id > 0:
                assignments[line_id] = task_id
        return assignments

    def _work_order_task_id(self, work_order_id: Any) -> int:
        """工单头任务，作为组件任务段的默认归属。"""
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT project_task_id FROM %s WHERE id = ?'
                % WORK_ORDER_TABLE, [work_order_id])
        except Exception:  # 旧库缺列 → 无默认任务段
            return 0
        return project_task_guard.to_int(rows[0].get('project_task_id')) \
            if rows else 0

    def _resolve_demand(self, demand_type: str,
                        demand_id: Any) -> Dict[str, Any]:
        """回查需求来源，冗余 order_id / order_line_id / customer_account_id / item_id / qty。"""
        if demand_type == SOURCE_DEMAND_PROJECT_TASK:
            # 计划层只产需求：项目任务不提供单据 / 物料 / 数量，仅锚定 project_id
            rows = tenant_scoped_query(
                self.ds,
                'SELECT id, project_id FROM project_tasks WHERE id = ?', [demand_id])
            if not rows:
                raise WorkOrderError('需求来源项目任务不存在',
                                     field_name='source_demand_id',
                                     rule='ST_SOURCE_DEMAND_INVALID')
            return {
                'order_id': None,
                'order_line_id': None,
                'customer_account_id': None,
                'item_id': None,
                'qty': None,
                'project_id': rows[0].get('project_id'),
            }

        if demand_type == SOURCE_DEMAND_SCHEDULE:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT id, order_id, line_id, schedule_kind, promised_qty '
                'FROM %s WHERE id = ?' % SCHEDULE_TABLE, [demand_id])
            if not rows:
                raise WorkOrderError('需求来源计划行不存在',
                                     field_name='source_demand_id',
                                     rule='ST_SOURCE_DEMAND_INVALID')
            schedule = rows[0]
            # P-2：生产工单禁止追溯服务计划行
            if str(schedule.get('schedule_kind')) == SCHEDULE_KIND_SERVICE:
                raise WorkOrderError('生产工单不能追溯到服务计划行',
                                     field_name='source_demand_id',
                                     rule='ST_SCHEDULE_INVALID')
            line_info = self._line_item_qty(schedule.get('line_id'))
            qty = schedule.get('promised_qty')
            if _blank(qty):
                qty = line_info.get('qty')  # 未承诺数量时回退订单行数量
            return {
                'order_id': schedule.get('order_id'),
                'order_line_id': schedule.get('line_id'),
                'customer_account_id': self._order_customer(
                    schedule.get('order_id')),
                'item_id': line_info.get('item_id'),
                'qty': qty,
            }

        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, order_id, item_id, qty FROM %s WHERE id = ?'
            % ORDER_LINE_TABLE, [demand_id])
        if not rows:
            raise WorkOrderError('需求来源订单行不存在',
                                 field_name='source_demand_id',
                                 rule='ST_SOURCE_DEMAND_INVALID')
        line = rows[0]
        return {
            'order_id': line.get('order_id'),
            'order_line_id': line.get('id'),
            'customer_account_id': self._order_customer(line.get('order_id')),
            'item_id': line.get('item_id'),
            'qty': line.get('qty'),
        }

    def _line_item_qty(self, line_id: Any) -> Dict[str, Any]:
        """从订单行取 item_id / qty（列缺失或行不存在时 fail-open 返回空）。"""
        if _blank(line_id):
            return {'item_id': None, 'qty': None}
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT id, item_id, qty FROM %s WHERE id = ?' % ORDER_LINE_TABLE,
                [line_id])
        except Exception as e:
            logger.warning('[work_order] 读取订单行物料失败: %s', e)
            return {'item_id': None, 'qty': None}
        if not rows:
            return {'item_id': None, 'qty': None}
        return {'item_id': rows[0].get('item_id'), 'qty': rows[0].get('qty')}

    def _order_customer(self, order_id: Any) -> Any:
        """从销售订单头取客户；主表 / 列缺失时 fail-open 返回 None。"""
        if _blank(order_id):
            return None
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT customer_account_id FROM %s WHERE id = ?'
                % SALES_ORDER_TABLE, [order_id])
        except Exception as e:
            logger.warning('[work_order] 读取订单客户失败: %s', e)
            return None
        return rows[0].get('customer_account_id') if rows else None

    def _reject_service_schedule(self, schedule_id: Any) -> None:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, schedule_kind FROM %s WHERE id = ?' % SCHEDULE_TABLE,
            [schedule_id])
        if not rows:
            raise WorkOrderError('计划行不存在', field_name='schedule_id',
                                 rule='ST_SCHEDULE_INVALID')
        if str(rows[0].get('schedule_kind')) == SCHEDULE_KIND_SERVICE:
            raise WorkOrderError('生产工单不能挂载服务计划行',
                                 field_name='schedule_id',
                                 rule='ST_SCHEDULE_INVALID')

    # -------------------------------------------------------------- 覆盖命中

    def match_coverage(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """R-ST-1 / R-ST-2：命中恰好 1 条规则才可用，否则返回 `SLA_RULE_AMBIGUOUS`。"""
        payload = dict(payload or {})
        severity = payload.get('severity')
        channel = payload.get('channel')
        day = str(payload.get('opened_at') or now_str())[:10]

        try:
            coverages = tenant_scoped_query(
                self.ds,
                'SELECT id, name, org_id, calendar_id, start_date, end_date, active '
                'FROM %s' % COVERAGE_TABLE)
        except Exception as e:  # 表未就绪 → 视为未命中（fail-open）
            logger.warning('[work_order] 读取 SLA 覆盖失败: %s', e)
            coverages = []

        candidates: List[Dict[str, Any]] = []
        for coverage in coverages:
            if not self._coverage_applies(coverage, payload.get('org_id'), day):
                continue
            rules = self._load_rules(coverage.get('id'))
            for rule in rules:
                if self._rule_matches(rule, severity, channel):
                    candidates.append({'coverage': coverage, 'rule': rule})

        if len(candidates) == 1:
            return {
                'code': None,
                'reason': None,
                'trace': '命中 1 条 SLA 规则（覆盖 %s）' % candidates[0]['coverage'].get('id'),
                'candidates': [{'coverage_id': candidates[0]['coverage'].get('id'),
                                'rule_id': candidates[0]['rule'].get('id')}],
                'coverage': candidates[0]['coverage'],
                'rule': candidates[0]['rule'],
            }

        if not candidates:
            return {
                'code': SLA_RULE_AMBIGUOUS,
                'reason': 'no_rule',
                'trace': '未命中 SLA 规则（严重度 %s / 渠道 %s）' % (severity, channel),
                'candidates': [],
                'coverage': None,
                'rule': None,
            }

        return {
            'code': SLA_RULE_AMBIGUOUS,
            'reason': 'multiple_rules',
            'trace': '命中 %d 条 SLA 规则（需恰好 1 条）' % len(candidates),
            'candidates': [{'coverage_id': c['coverage'].get('id'),
                            'rule_id': c['rule'].get('id')}
                           for c in candidates],
            'coverage': None,
            'rule': None,
        }

    # -------------------------------------------------------------- 业务日历

    def compute_due_at(self, start_at: Any, minutes: Any,
                       calendar_id: Any = None) -> str:
        """R-ST-3：从 start_at 起按业务日历推进 minutes 个业务分钟，返回 'YYYY-MM-DD HH:MM:SS'。"""
        remaining = float(_int_minutes(minutes))
        cursor = _parse_dt(start_at)
        if remaining <= 0:
            return _fmt(cursor)

        # 工作日判定（周末掩码 + 日历例外日）留在本服务，内核只做推进
        mask = self._calendar_mask(calendar_id)

        def windows_for_day(day):
            if not self._is_workday(day, calendar_id, mask):
                return []
            return [Window(
                start=datetime.combine(day, time(BUSINESS_START_HOUR, 0)),
                end=datetime.combine(day, time(BUSINESS_END_HOUR, 0)))]

        try:
            due = advance_business_minutes(cursor, remaining, windows_for_day)
        except WorkCalendarError:
            raise WorkOrderError('业务日历推进超出上限', rule='ST_CALENDAR_LOOP')
        return _fmt(due)

    # -------------------------------------------------------------- 规则门禁

    def _rule_parameter(self, code: str, default: Any) -> Any:
        """读取控制参数（无维度）；缺表 / 未定义 / 取值异常时回退默认值。"""
        return self._rule_parameter_with_dims(code, default, {})

    def _rule_parameter_with_dims(self, code: str, default: Any,
                                  dims: Dict[str, Any]) -> Any:
        """按 org / item_group 等维度解析参数；配置不可用时回退默认值。"""
        return read_parameter(self.ds, code, default, dims=dims or {})

    def _dims_for_work_order(self, work_order: Optional[Dict[str, Any]],
                             item_group_id: Any = None) -> Dict[str, Any]:
        """委派 ``work_order_dims.dims_for_work_order``（组织解析链唯一实现）。"""
        return dims_for_work_order(self.ds, work_order, item_group_id)

    def _release_operation_count(self, work_order_id: Any) -> int:
        rows = tenant_scoped_query(
            self.ds,
            "SELECT COUNT(*) AS cnt FROM %s WHERE work_order_id = ? "
            "AND status <> ?" % OPERATION_TABLE,
            [work_order_id, OPERATION_STATUS_CANCELLED])
        return _as_int(rows[0].get('cnt') if rows else 0, 0)

    def _assert_release_ready(self, work_order: Dict[str, Any],
                              trace_id: Any = None) -> None:
        """G1：释放前工序数必须达标（阈值 asset.release.min_operations）。"""
        default_min_ops = typed_default(PARAM_RELEASE_MIN_OPERATIONS)
        min_ops = _as_int(self._rule_parameter_with_dims(
            CONTROL_PARAM_RELEASE_MIN_OPERATIONS, default_min_ops,
            self._dims_for_work_order(work_order)), default_min_ops)
        count = self._release_operation_count(work_order.get('id'))
        rule_key = control_parameter_key(PARAM_RELEASE_MIN_OPERATIONS)
        if min_ops > 0 and count < min_ops:
            self._trace(trace_id, rule_key, 'block',
                        object_id=work_order.get('id'),
                        violation_code=WO_RELEASE_MIN_OPERATIONS,
                        parameter_code=PARAM_RELEASE_MIN_OPERATIONS,
                        parameter_value=min_ops,
                        inputs={'operation_count': count},
                        message='工序数不足')
            raise WorkOrderError(
                '工序数不足，禁止释放：至少 %d 道，当前 %d 道' % (min_ops, count),
                field_name='operations', rule=WO_RELEASE_MIN_OPERATIONS,
                details={'min_operations': min_ops, 'operation_count': count,
                         'trace_id': trace_id})
        # G1：设备已退役 / 报废时禁止释放
        equipment_id = work_order.get('equipment_id')
        if _blank(equipment_id):
            self._trace(trace_id, rule_key, 'allow',
                        object_id=work_order.get('id'),
                        parameter_code=PARAM_RELEASE_MIN_OPERATIONS,
                        parameter_value=min_ops,
                        inputs={'operation_count': count})
            return
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT lifecycle_status FROM equipment WHERE id = ?',
                [equipment_id])
        except Exception as error:  # noqa: BLE001 - 旧库缺表时放行
            logger.warning('[work_order] 读取设备状态失败: %s', error)
            self._trace(trace_id, rule_key, 'skip',
                        object_id=work_order.get('id'),
                        parameter_code=PARAM_RELEASE_MIN_OPERATIONS,
                        parameter_value=min_ops,
                        message='设备表不可用')
            return
        if not rows:
            self._trace(trace_id, rule_key, 'allow',
                        object_id=work_order.get('id'),
                        parameter_code=PARAM_RELEASE_MIN_OPERATIONS,
                        parameter_value=min_ops,
                        inputs={'operation_count': count})
            return
        lifecycle = str(rows[0].get('lifecycle_status') or '').strip().upper()
        if lifecycle in ('RETIRED', 'SCRAPPED'):
            self._trace(trace_id, RULES[WO_RELEASE_EQUIPMENT_RETIRED]['rule_key'],
                        'block',
                        object_id=equipment_id,
                        violation_code=WO_RELEASE_EQUIPMENT_RETIRED,
                        inputs={'lifecycle_status': lifecycle},
                        message='设备已退役 / 报废')
            raise WorkOrderError(
                '设备已退役 / 报废，禁止释放工单',
                field_name='equipment_id', rule=WO_RELEASE_EQUIPMENT_RETIRED,
                details={'equipment_id': equipment_id,
                         'lifecycle_status': lifecycle,
                         'trace_id': trace_id})
        self._trace(trace_id, rule_key, 'allow',
                    object_id=work_order.get('id'),
                    parameter_code=PARAM_RELEASE_MIN_OPERATIONS,
                    parameter_value=min_ops,
                    inputs={'operation_count': count,
                            'lifecycle_status': lifecycle})

    def _assert_teco_ready(self, work_order: Dict[str, Any],
                           override_reason: Any = None,
                           trace_id: Any = None) -> bool:
        """G2：技术完成前所有 count point 工序必须已确认（completed/cancelled）。

        I18：count point 未全确认时，必须填写 ``teco_override_reason`` 才能强制完成。
        返回是否走了强制完成。
        """
        rule_key = RULES[WO_TECO_COUNT_POINT_PENDING]['rule_key']
        rows = tenant_scoped_query(
            self.ds,
            "SELECT seq, operation_name, status FROM %s "
            "WHERE work_order_id = ? AND count_point = 1 "
            "AND status NOT IN (?, ?) ORDER BY seq"
            % OPERATION_TABLE,
            [work_order.get('id'), OPERATION_STATUS_COMPLETED,
             OPERATION_STATUS_CANCELLED])
        if not rows:
            self._trace(trace_id, rule_key, 'skip',
                        object_id=work_order.get('id'),
                        message='无待确认 count point 工序')
            return False
        reason = str(override_reason or '').strip()
        if reason:
            self._trace(trace_id, rule_key, 'override',
                        object_id=work_order.get('id'),
                        violation_code=WO_TECO_COUNT_POINT_PENDING,
                        inputs={'pending_count': len(rows)},
                        message='强制技术完成')
            return True
        pending = '、'.join(
            '%s %s(%s)' % (row.get('seq'), row.get('operation_name'),
                           row.get('status')) for row in rows[:5])
        self._trace(trace_id, rule_key, 'block',
                    object_id=work_order.get('id'),
                    violation_code=WO_TECO_COUNT_POINT_PENDING,
                    inputs={'pending_count': len(rows)},
                    message='存在未确认的 count point 工序')
        raise WorkOrderError(
            '存在未确认的 count point 工序，禁止技术完成：%s' % pending,
            field_name='operations', rule=WO_TECO_COUNT_POINT_PENDING,
            details={'pending': [{'seq': row.get('seq'),
                                  'operation': row.get('operation_name'),
                                  'status': row.get('status')} for row in rows],
                     'override_required_field': 'teco_override_reason',
                     'trace_id': trace_id})

    def _assert_failure_code(self, work_order: Dict[str, Any],
                             trace_id: Any = None) -> None:
        """故障码门禁：参数开启时要求填写 FAILURE_CODE 字典的叶子节点。

        字典未配置（enum_types 无 FAILURE_CODE）时放行，避免配置缺失阻断作业。
        """
        rule_key = control_parameter_key(PARAM_FAILURE_CODE_ENFORCED)
        object_id = work_order.get('id')
        enforced = _as_bool(self._rule_parameter_with_dims(
            PARAM_FAILURE_CODE_ENFORCED,
            typed_default(PARAM_FAILURE_CODE_ENFORCED),
            self._dims_for_work_order(work_order)))
        if not enforced:
            self._trace(trace_id, rule_key, 'skip', object_id=object_id,
                        parameter_code=PARAM_FAILURE_CODE_ENFORCED,
                        parameter_value=enforced,
                        message='故障码门禁未启用')
            return
        code = str(work_order.get('failure_code') or '').strip()
        if not code:
            self._trace(trace_id, rule_key, 'block', object_id=object_id,
                        violation_code=WO_FAILURE_CODE_REQUIRED,
                        parameter_code=PARAM_FAILURE_CODE_ENFORCED,
                        parameter_value=enforced,
                        message='未填写故障码')
            raise WorkOrderError(
                '未填写故障码，禁止技术完成',
                field_name='failure_code', rule=WO_FAILURE_CODE_REQUIRED,
                details={'enum_type': FAILURE_CODE_ENUM_TYPE,
                         'trace_id': trace_id})
        try:
            type_rows = self.ds.query(
                'SELECT id FROM enum_types WHERE id = ?',
                [FAILURE_CODE_ENUM_TYPE])
            if not type_rows:
                logger.warning('故障码字典 FAILURE_CODE 未配置，跳过校验')
                self._trace(trace_id, rule_key, 'skip', object_id=object_id,
                            parameter_code=PARAM_FAILURE_CODE_ENFORCED,
                            parameter_value=enforced,
                            message='故障码字典未配置')
                return
            type_id = type_rows[0].get('id')
            rows = self.ds.query(
                'SELECT is_active FROM enum_values '
                'WHERE enum_type_id = ? AND code = ?', [type_id, code])
            children = self.ds.query(
                'SELECT COUNT(*) AS total FROM enum_values '
                'WHERE enum_type_id = ? AND parent_code = ?', [type_id, code])
        except Exception as error:  # noqa: BLE001
            logger.warning('故障码字典校验失败，已放行: %s', error)
            self._trace(trace_id, rule_key, 'skip', object_id=object_id,
                        parameter_code=PARAM_FAILURE_CODE_ENFORCED,
                        parameter_value=enforced,
                        message='字典校验异常，已放行')
            return
        if not rows or not _as_bool(rows[0].get('is_active'), True):
            reason = 'unknown' if not rows else 'inactive'
            self._trace(trace_id, rule_key, 'block', object_id=object_id,
                        violation_code=WO_FAILURE_CODE_INVALID,
                        parameter_code=PARAM_FAILURE_CODE_ENFORCED,
                        parameter_value=enforced,
                        inputs={'failure_code': code, 'reason': reason},
                        message='故障码不存在或已停用')
            raise WorkOrderError(
                '故障码不存在或已停用：%s' % code, field_name='failure_code',
                rule=WO_FAILURE_CODE_INVALID,
                details={'failure_code': code, 'reason': reason,
                         'trace_id': trace_id})
        if int(children[0].get('total') or 0) > 0:
            self._trace(trace_id, rule_key, 'block', object_id=object_id,
                        violation_code=WO_FAILURE_CODE_INVALID,
                        parameter_code=PARAM_FAILURE_CODE_ENFORCED,
                        parameter_value=enforced,
                        inputs={'failure_code': code, 'reason': 'not_leaf'},
                        message='故障码不是叶子节点')
            raise WorkOrderError(
                '故障码不是叶子节点：%s' % code, field_name='failure_code',
                rule=WO_FAILURE_CODE_INVALID,
                details={'failure_code': code, 'reason': 'not_leaf',
                         'trace_id': trace_id})
        self._trace(trace_id, rule_key, 'allow', object_id=object_id,
                    parameter_code=PARAM_FAILURE_CODE_ENFORCED,
                    parameter_value=enforced,
                    inputs={'failure_code': code})

    # -------------------------------------------------------------- 备件预留

    def _item_group_map(self, item_ids: List[int]) -> Dict[int, Any]:
        """组件物料 → item_group_id（参数维度用）；物料表不可用时返回空表。"""
        if not item_ids:
            return {}
        placeholders = ', '.join('?' * len(item_ids))
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT id, item_group_id FROM %s WHERE id IN (%s)'
                % (ITEM_TABLE, placeholders), list(item_ids))
        except Exception as error:  # noqa: BLE001 旧库缺列时维度留空
            logger.warning('[work_order] 读取物料分组失败: %s', error)
            return {}
        return {_as_int(row.get('id'), 0): row.get('item_group_id')
                for row in rows if _as_int(row.get('id'), 0) > 0}

    def _spare_shortages(self, work_order: Dict[str, Any]
                         ) -> Optional[List[Dict[str, Any]]]:
        """必填组件（optional_flag=0 且 qty_required>0）的备件缺口清单。

        覆盖量只取工单组件级 soft 预留：`demand_object_type='work_order_component'`
        + 活跃状态，按 demand_object_id 聚合 Σ(qty_reserved - qty_fulfilled)。
        表结构不可用（旧库 / 单测子集）时返回 None，调用方按跳过处理。
        """
        try:
            components = tenant_scoped_query(
                self.ds,
                'SELECT id, component_item_id, qty_required, optional_flag '
                'FROM %s WHERE work_order_id = ?' % COMPONENT_TABLE,
                [work_order.get('id')])
        except Exception as error:  # noqa: BLE001 无组件表视为无需求
            logger.warning('[work_order] 读取工单组件失败: %s', error)
            return None
        components = [c for c in components
                      if not _as_bool(c.get('optional_flag'), False)
                      and as_float(c.get('qty_required')) > 0]
        if not components:
            return []

        component_ids = [_as_int(c.get('id'), 0) for c in components]
        component_ids = [cid for cid in component_ids if cid > 0]
        if not component_ids:
            return []
        placeholders = ', '.join('?' * len(component_ids))
        try:
            reservations = tenant_scoped_query(
                self.ds,
                'SELECT demand_object_id, qty_reserved, qty_fulfilled, org_id '
                'FROM %s WHERE demand_object_type = ? '
                'AND demand_object_id IN (%s) AND status IN (%s)'
                % (RESERVATION_TABLE, placeholders,
                   ', '.join('?' * len(SPARE_ACTIVE_STATUSES))),
                [SPARE_DEMAND_TYPE] + component_ids
                + list(SPARE_ACTIVE_STATUSES))
        except Exception as error:  # noqa: BLE001 预留表不可用时不误阻断
            logger.warning('[work_order] 备件预留查询失败，跳过校验: %s', error)
            return None
        coverage: Dict[int, float] = {}
        org_ids: Dict[int, Any] = {}
        for row in reservations:
            cid = _as_int(row.get('demand_object_id'), 0)
            covered = as_float(row.get('qty_reserved')) - as_float(row.get('qty_fulfilled'))
            coverage[cid] = coverage.get(cid, 0.0) + max(covered, 0.0)
            if _blank(org_ids.get(cid)) and not _blank(row.get('org_id')):
                org_ids[cid] = row.get('org_id')

        fallback_org = None
        if any(_blank(org_ids.get(cid)) for cid in component_ids):
            try:
                fallback_org = get_hook('inventory.reservation')(
                    self.ds).resolve_work_order_org(work_order)
            except Exception as error:  # noqa: BLE001 组织解析失败留空维度
                logger.warning('[work_order] 备件预留组织解析失败: %s', error)
        item_groups = self._item_group_map(
            [_as_int(c.get('component_item_id'), 0) for c in components])

        shortages: List[Dict[str, Any]] = []
        for component in components:
            cid = _as_int(component.get('id'), 0)
            required = _round4(as_float(component.get('qty_required')))
            covered = _round4(coverage.get(cid, 0.0))
            gap = _round4(required - covered)
            if gap <= 0:
                continue
            item_id = _as_int(component.get('component_item_id'), 0)
            dims = {'org_id': org_ids.get(cid) or fallback_org or None,
                    'item_group_id': item_groups.get(item_id)}
            default_spare_mode = typed_default(PARAM_REQUIRE_SPARE_RESERVATION)
            mode = str(self._rule_parameter_with_dims(
                PARAM_REQUIRE_SPARE_RESERVATION, default_spare_mode, dims)
                or default_spare_mode).strip().lower()
            if mode not in (SPARE_STATUS_WARN, SPARE_STATUS_BLOCK):
                continue
            shortages.append({'component_id': cid, 'item_id': item_id,
                              'qty_required': required,
                              'qty_reserved': covered, 'mode': mode})
        return shortages

    def _assert_spare_reserved(self, work_order: Dict[str, Any], occurred: Any,
                               actor: Any = None,
                               trace_id: Any = None) -> Optional[str]:
        """G4：按 asset.release.require_spare_reservation 三档校验备件预留。

        off 跳过；warn 写 `wo.material_shortage` 并返回 'SHORT'；block 抛
        `WO_RELEASE_SPARE_NOT_RESERVED`（details.shortages 带缺口清单）。
        """
        rule_key = control_parameter_key(PARAM_REQUIRE_SPARE_RESERVATION)
        object_id = work_order.get('id')
        shortages = self._spare_shortages(work_order)
        if shortages is None:
            self._trace(trace_id, rule_key, 'skip', object_id=object_id,
                        parameter_code=PARAM_REQUIRE_SPARE_RESERVATION,
                        message='组件 / 预留数据不可用')
            return None
        if not shortages:
            self._trace(trace_id, rule_key, 'allow', object_id=object_id,
                        parameter_code=PARAM_REQUIRE_SPARE_RESERVATION,
                        message='必填备件均已预留')
            return None
        blocking = [row for row in shortages
                    if row.get('mode') == SPARE_STATUS_BLOCK]
        detail_rows = [
            {key: row.get(key) for key in
             ('component_id', 'item_id', 'qty_required', 'qty_reserved')}
            for row in (blocking or shortages)]
        if blocking:
            self._trace(trace_id, rule_key, 'block', object_id=object_id,
                        violation_code=WO_RELEASE_SPARE_NOT_RESERVED,
                        parameter_code=PARAM_REQUIRE_SPARE_RESERVATION,
                        inputs={'shortages': detail_rows},
                        message='必填备件未预留')
            raise WorkOrderError(
                '必填备件未预留，禁止释放工单：%d 项缺口' % len(blocking),
                field_name='components', rule=WO_RELEASE_SPARE_NOT_RESERVED,
                details={'shortages': detail_rows, 'trace_id': trace_id})
        self._trace(trace_id, rule_key, 'override', object_id=object_id,
                    violation_code=WO_RELEASE_SPARE_NOT_RESERVED,
                    parameter_code=PARAM_REQUIRE_SPARE_RESERVATION,
                    inputs={'shortages': detail_rows},
                    message='备件缺口仅告警，继续释放')
        self._append_event(work_order.get('id'), SPARE_SHORTAGE_EVENT, occurred,
                           actor, {'shortages': detail_rows})
        return SPARE_STATUS_SHORT

    # -------------------------------------------------------------- 工作许可

    def _load_permits(self, work_order_id: Any) -> Optional[List[Dict[str, Any]]]:
        """工单下的全部许可；许可表不可用时返回 None（跳过门禁）。"""
        try:
            return tenant_scoped_query(
                self.ds,
                'SELECT id, permit_no, permit_type, status, valid_from, '
                'valid_to, issued_by, issued_at, returned_by, returned_at '
                'FROM %s WHERE work_order_id = ? ORDER BY id' % PERMIT_TABLE,
                [work_order_id])
        except Exception as error:  # noqa: BLE001 旧库缺表时不误阻断
            logger.warning('[work_order] 读取工作许可失败，跳过校验: %s', error)
            return None

    def record_permit(self, work_order_id: Any, payload: Dict[str, Any],
                      occurred: Any = None) -> Dict[str, Any]:
        """登记许可；缺省状态即签发（issued），编号由平台 PT 序列生成。"""
        work_order = self._require_work_order(work_order_id)
        trace_id = uuid4().hex
        data = dict(payload or {})
        permit_type = str(data.get('permit_type') or '').strip()
        if not permit_type:
            self._trace(trace_id, RULES[WO_PERMIT_TYPE_REQUIRED]['rule_key'],
                        'block', object_type='work_order_permit',
                        object_id=work_order.get('id'),
                        violation_code=WO_PERMIT_TYPE_REQUIRED,
                        message='许可类型必填')
            raise WorkOrderError('许可类型必填', field_name='permit_type',
                                 rule=WO_PERMIT_TYPE_REQUIRED,
                                 details={'trace_id': trace_id})
        status = str(data.get('status') or PERMIT_STATUS_ISSUED).strip()
        if status not in PERMIT_STATUSES:
            self._trace(trace_id, RULES[WO_PERMIT_STATUS_INVALID]['rule_key'],
                        'block', object_type='work_order_permit',
                        object_id=work_order.get('id'),
                        violation_code=WO_PERMIT_STATUS_INVALID,
                        inputs={'status': status},
                        message='许可状态非法')
            raise WorkOrderError('许可状态非法：%s' % status,
                                 field_name='status',
                                 rule=WO_PERMIT_STATUS_INVALID,
                                 details={'trace_id': trace_id,
                                          'status': status})
        permit_no = str(data.get('permit_no') or '').strip()
        if not permit_no:
            permit_no = get_hook('inventory.sequence')(
                self.ds, PERMIT_SEQUENCE_CODE,
                default_pattern=PERMIT_SEQUENCE_PATTERN)
        occurred_at = _fmt(occurred) if isinstance(occurred, datetime) \
            else (str(occurred) if occurred else now_str())
        issued_at = data.get('issued_at') or (
            occurred_at if status == PERMIT_STATUS_ISSUED else None)
        permit_id = self.ds.insert(PERMIT_TABLE, {
            'work_order_id': work_order.get('id'),
            'permit_no': permit_no,
            'permit_type': permit_type,
            'status': status,
            'valid_from': data.get('valid_from'),
            'valid_to': data.get('valid_to'),
            'issued_by': data.get('issued_by') or 'system',
            'issued_at': issued_at,
            'isolation_ref': data.get('isolation_ref'),
        })
        return {'id': permit_id, 'permit_no': permit_no,
                'permit_type': permit_type, 'status': status}

    def revoke_permit(self, permit_id: Any, occurred: Any = None,
                      actor: Any = None) -> Dict[str, Any]:
        """作废许可（cancelled）；已签发许可被作废后不再满足释放门禁。"""
        trace_id = uuid4().hex
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, work_order_id, permit_no, status FROM %s WHERE id = ?'
            % PERMIT_TABLE, [permit_id])
        if not rows:
            self._trace(trace_id, RULES[WO_PERMIT_NOT_FOUND]['rule_key'],
                        'block', object_type='work_order_permit',
                        object_id=permit_id,
                        violation_code=WO_PERMIT_NOT_FOUND,
                        message='工作许可不存在')
            raise WorkOrderError('工作许可不存在', field_name='permit_id',
                                 rule=WO_PERMIT_NOT_FOUND,
                                 details={'trace_id': trace_id})
        permit = rows[0]
        occurred_at = _fmt(occurred) if isinstance(occurred, datetime) \
            else (str(occurred) if occurred else now_str())
        self.ds.update(PERMIT_TABLE, permit.get('id'), {
            'status': PERMIT_STATUS_CANCELLED,
            'returned_by': actor or 'system',
            'returned_at': occurred_at,
        })
        return {'id': permit.get('id'), 'permit_no': permit.get('permit_no'),
                'status': PERMIT_STATUS_CANCELLED}

    @staticmethod
    def _permit_block_reason(permits: List[Dict[str, Any]],
                             now_text: str) -> Optional[str]:
        """缺少许可的原因；全部有效时返回 None。"""
        if not permits:
            return PERMIT_REASON_MISSING
        issued = [row for row in permits
                  if str(row.get('status') or '').strip() == PERMIT_STATUS_ISSUED]
        if not issued:
            return PERMIT_REASON_NOT_ISSUED
        for row in issued:
            valid_from = str(row.get('valid_from') or '').strip()
            valid_to = str(row.get('valid_to') or '').strip()
            if valid_from and valid_to and valid_from <= now_text <= valid_to:
                return None
        return PERMIT_REASON_EXPIRED

    def _assert_release_permits(self, work_order: Dict[str, Any], occurred: Any,
                                actor: Any = None,
                                override_reason: Any = None,
                                trace_id: Any = None) -> Optional[str]:
        """G5：`is_permit_required=1` 时要求存在有效期内已签发的许可。

        旁路需 `asset.release.allow_permit_bypass=true` **且**
        `release_override_reason` 非空；旁路写 `permit_bypassed` 事件并返回原因，
        供调用方回写 `work_orders.release_override_reason`。
        """
        rule_key = control_parameter_key(PARAM_ALLOW_PERMIT_BYPASS)
        object_id = work_order.get('id')
        if not _as_bool(work_order.get('is_permit_required'), False):
            self._trace(trace_id, rule_key, 'skip', object_id=object_id,
                        parameter_code=PARAM_ALLOW_PERMIT_BYPASS,
                        message='工单未要求工作许可')
            return None
        permits = self._load_permits(work_order.get('id'))
        if permits is None:
            self._trace(trace_id, rule_key, 'skip', object_id=object_id,
                        parameter_code=PARAM_ALLOW_PERMIT_BYPASS,
                        message='许可表不可用')
            return None
        now_text = _fmt(occurred) if isinstance(occurred, datetime) \
            else str(occurred or now_str())
        reason = self._permit_block_reason(permits, now_text)
        if reason is None:
            self._trace(trace_id, rule_key, 'allow', object_id=object_id,
                        parameter_code=PARAM_ALLOW_PERMIT_BYPASS,
                        message='存在有效工作许可')
            return None
        bypass = _as_bool(self._rule_parameter_with_dims(
            PARAM_ALLOW_PERMIT_BYPASS,
            typed_default(PARAM_ALLOW_PERMIT_BYPASS),
            self._dims_for_work_order(work_order)),
            typed_default(PARAM_ALLOW_PERMIT_BYPASS))
        override = '' if _blank(override_reason) else str(override_reason).strip()
        if bypass and override:
            self._trace(trace_id, rule_key, 'override', object_id=object_id,
                        violation_code=WO_RELEASE_PERMIT_REQUIRED,
                        parameter_code=PARAM_ALLOW_PERMIT_BYPASS,
                        parameter_value=bypass,
                        inputs={'reason': reason, 'override_reason': override},
                        message='许可旁路放行')
            self._append_event(work_order.get('id'), PERMIT_BYPASS_EVENT,
                               occurred, actor,
                               {'reason': reason, 'override_reason': override})
            return override
        self._trace(trace_id, rule_key, 'block', object_id=object_id,
                    violation_code=WO_RELEASE_PERMIT_REQUIRED,
                    parameter_code=PARAM_ALLOW_PERMIT_BYPASS,
                    parameter_value=bypass,
                    inputs={'reason': reason},
                    message='缺少有效工作许可')
        raise WorkOrderError(
            '缺少有效工作许可（%s），禁止释放工单' % reason,
            field_name='is_permit_required', rule=WO_RELEASE_PERMIT_REQUIRED,
            details={'reason': reason, 'permit_required': True,
                     'trace_id': trace_id})

    # -------------------------------------------------------------- 开始作业

    def start_work_order(self, work_order_id: Any, now: Any = None,
                         actor: Any = None, created_by: Any = None,
                         executor_type: str = 'human',
                         release_override_reason: Any = None) -> Dict[str, Any]:
        """G13：New → In Progress；project_task 来源的工单同步创建执行 tasks。

        §8.2 硬规则 1：只有 `source_demand_type='project_task'` 的工单在开工时
        桥接 tasks；其它来源（计划行 / 订单行）保持原开工语义，不生成 tasks。
        事务边界由调用方控制（本方法不自开事务）。
        """
        occurred = now or now_str()
        trace_id = uuid4().hex
        work_order = self._require_work_order(work_order_id)
        if str(work_order.get('status')) != STATUS_NEW:
            raise WorkOrderError(
                '仅新建工单可开始作业（当前 %s）' % work_order.get('status'),
                field_name='status', rule='ST_STATE_INVALID')

        task_ids: List[str] = []
        if str(work_order.get('source_demand_type')) == SOURCE_DEMAND_PROJECT_TASK:
            from meta.services.work_order_execution_service import (
                create_operation_tasks,
            )
            task_ids = create_operation_tasks(
                self.ds, work_order.get('id'),
                created_by=created_by or 'system',
                executor_type=executor_type)

        self._assert_release_ready(work_order, trace_id=trace_id)
        material_status = self._assert_spare_reserved(
            work_order, occurred, actor, trace_id=trace_id)
        bypass_reason = self._assert_release_permits(
            work_order, occurred, actor, release_override_reason,
            trace_id=trace_id)
        extra_sets: Dict[str, Any] = {'released_at': occurred}
        if bypass_reason:
            extra_sets['release_override_reason'] = bypass_reason
        self._apply_transition('accept', work_order, occurred=occurred,
                               extra_sets=extra_sets)
        self._append_event(work_order.get('id'), 'start', occurred, actor, {})
        self._append_change_event(work_order.get('id'), 'state_changed',
                                  {'status': (STATUS_NEW, STATUS_IN_PROGRESS)})
        result = {'id': work_order.get('id'), 'status': STATUS_IN_PROGRESS,
                  'task_ids': task_ids}
        if material_status:
            result['material_status'] = material_status
        return result

    # -------------------------------------------------------------- 暂停/恢复

    def pause(self, work_order_id: Any, now: Any = None,
              actor: Any = None, note: Any = None) -> Dict[str, Any]:
        """R-ST-4：处理中 → Waiting，里程碑 Paused（记录 hold 事件作为暂停起点）。"""
        occurred = now or now_str()
        work_order = self._require_work_order(work_order_id)
        if str(work_order.get('status')) != STATUS_IN_PROGRESS:
            raise WorkOrderError(
                '仅处理中的工单可挂起（当前 %s）' % work_order.get('status'),
                field_name='status', rule='ST_STATE_INVALID')

        self._apply_transition('hold', work_order, occurred=occurred)
        self._append_event(work_order.get('id'), 'hold', occurred, actor,
                           {'note': note})

        paused = []
        for milestone in self._load_milestones(work_order.get('id')):
            if str(milestone.get('state')) not in MILESTONE_PAUSABLE:
                continue
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET state = ?, updated_at = ? WHERE id = ?'
                % MILESTONE_TABLE, [MILESTONE_PAUSED, occurred, milestone.get('id')])
            paused.append(milestone.get('id'))

        self._append_change_event(work_order.get('id'), 'state_changed',
                                  {'status': (STATUS_IN_PROGRESS, STATUS_WAITING)})
        return {'id': work_order.get('id'), 'status': STATUS_WAITING,
                'paused_milestones': paused}

    def resume(self, work_order_id: Any, now: Any = None,
               actor: Any = None, note: Any = None) -> Dict[str, Any]:
        """R-ST-4：Waiting → 处理中，累加 paused_total_minutes 并顺延 due_at / warn_at。"""
        occurred = now or now_str()
        work_order = self._require_work_order(work_order_id)
        if str(work_order.get('status')) != STATUS_WAITING:
            raise WorkOrderError(
                '仅等待中的工单可恢复（当前 %s）' % work_order.get('status'),
                field_name='status', rule='ST_STATE_INVALID')

        paused_minutes = self._hold_elapsed_minutes(work_order.get('id'), occurred)
        calendar_id = self._work_order_calendar_id(work_order)
        shifted = []
        for milestone in self._load_milestones(work_order.get('id')):
            if str(milestone.get('state')) != MILESTONE_PAUSED:
                continue
            total = int(milestone.get('paused_total_minutes') or 0) + paused_minutes
            due_at = milestone.get('due_at')
            warn_at = milestone.get('warn_at')
            if paused_minutes > 0 and not _blank(due_at):
                due_at = self.compute_due_at(due_at, paused_minutes, calendar_id)
            if paused_minutes > 0 and not _blank(warn_at):
                warn_at = self.compute_due_at(warn_at, paused_minutes, calendar_id)
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET state = ?, paused_total_minutes = ?, due_at = ?, '
                'warn_at = ?, updated_at = ? WHERE id = ?' % MILESTONE_TABLE,
                [MILESTONE_RUNNING, total, due_at, warn_at, occurred,
                 milestone.get('id')])
            shifted.append({'id': milestone.get('id'),
                            'milestone_type': milestone.get('milestone_type'),
                            'due_at': due_at, 'warn_at': warn_at,
                            'paused_total_minutes': total})

        self._apply_transition('resume', work_order, occurred=occurred)
        self._append_event(work_order.get('id'), 'resume', occurred, actor,
                           {'note': note, 'paused_minutes': paused_minutes})
        self._append_change_event(work_order.get('id'), 'state_changed',
                                  {'status': (STATUS_WAITING, STATUS_IN_PROGRESS)})
        return {'id': work_order.get('id'), 'status': STATUS_IN_PROGRESS,
                'paused_minutes': paused_minutes, 'milestones': shifted}

    # -------------------------------------------------------------- 结算

    def resolve_event(self, work_order_id: Any, occurred_at: Any = None,
                      actor: Any = None, payload: Any = None,
                      note: Any = None, override_reason: Any = None) -> Dict[str, Any]:
        """R-ST-6 / R-ST-7：resolve 事件结算 SLA 并回写计划行，**不写 fulfillment_status**。"""
        occurred = occurred_at or now_str()
        trace_id = uuid4().hex
        work_order = self._require_work_order(work_order_id)
        status = str(work_order.get('status'))

        if status in STATUS_SETTLED:
            return {'id': work_order.get('id'), 'status': status,
                    'resolved_at': work_order.get('resolved_at'),
                    'schedule_id': work_order.get('schedule_id'),
                    'schedule_status': 'completed',
                    'milestone_state': None,
                    'already_resolved': True}
        if status == STATUS_CANCELLED:
            raise WorkOrderError('已取消的工单不能解决',
                                 field_name='status', rule='ST_STATE_INVALID')

        overridden = self._assert_teco_ready(work_order, override_reason,
                                             trace_id=trace_id)
        self._assert_failure_code(work_order, trace_id=trace_id)
        extra_sets: Dict[str, Any] = {'resolved_at': occurred,
                                      'technically_completed_at': occurred}
        if overridden:
            extra_sets['teco_override_reason'] = str(override_reason).strip()
        self._append_event(work_order.get('id'), 'resolve', occurred, actor,
                           payload, note)
        self._apply_transition('resolve', work_order, occurred=occurred,
                               extra_sets=extra_sets)
        # [WO-CLOSURE] Resolved 等价 TECO：释放未发料预留，避免完工后长期占压库存。
        self._release_reservations(work_order.get('id'), reason='技术完成释放未发料预留')
        if overridden:
            self._append_change_event(work_order.get('id'), 'teco_overridden',
                                      {'teco_override_reason':
                                       (work_order.get('teco_override_reason'),
                                        extra_sets['teco_override_reason'])})

        milestone_state = None
        for milestone in self._load_milestones(work_order.get('id')):
            if str(milestone.get('milestone_type')) != MILESTONE_RESOLUTION:
                continue
            milestone_state = self._settle_milestone(milestone, occurred)

        schedule_id = work_order.get('schedule_id')
        schedule_status = None
        if not _blank(schedule_id):
            # [P3/§15.5-§15.6] 工单 resolve 不再无条件解锁开票：
            # 仅当来源配置要求客户签字验收（acceptance_source=customer_signoff）时，
            # 必须 accepted_qty ≥ promised_qty 才置 completed；否则保留当前状态。
            from meta.services.service_acceptance_facts import (
                requires_customer_signoff)
            schedule = {}
            accepted = promised = 0.0
            signoff = False
            try:
                schedule_rows = list(tenant_scoped_query(
                    self.ds,
                    'SELECT id, status, accepted_qty, promised_qty FROM %s '
                    'WHERE id = ?' % SCHEDULE_TABLE, [schedule_id]) or [])
                schedule = schedule_rows[0] if schedule_rows else {}
                accepted = as_float(schedule.get('accepted_qty'))
                promised = as_float(schedule.get('promised_qty'))
                signoff = requires_customer_signoff(self.ds, schedule_id)
            except Exception:  # noqa: BLE001 —— 旧库缺 P3 列/表时退回原行为
                signoff = False
            if signoff and promised > 0 and accepted < promised - 1e-4:
                schedule_status = schedule.get('status')
            else:
                tenant_scoped_execute(
                    self.ds,
                    "UPDATE %s SET status = 'completed', updated_at = ? WHERE id = ?"
                    % SCHEDULE_TABLE, [occurred, schedule_id])
                schedule_status = 'completed'

        self._append_change_event(work_order.get('id'), 'state_changed',
                                  {'status': (status, STATUS_RESOLVED)})
        return {'id': work_order.get('id'), 'status': STATUS_RESOLVED,
                'resolved_at': occurred, 'schedule_id': schedule_id,
                'schedule_status': schedule_status,
                'milestone_state': milestone_state,
                'already_resolved': False}

    def recompute_milestones(self, work_order_id: Any,
                             now: Any = None) -> List[Dict[str, Any]]:
        """R-ST-6：按当前时间推进未结里程碑 → Warned / Breached（巡检任务入口）。"""
        now_dt = _parse_dt(now or now_str())
        changed: List[Dict[str, Any]] = []
        for milestone in self._load_milestones(work_order_id):
            if str(milestone.get('state')) not in MILESTONE_OPEN:
                continue
            due_at = milestone.get('due_at')
            warn_at = milestone.get('warn_at')
            if not _blank(due_at) and now_dt >= _parse_dt(due_at):
                tenant_scoped_execute(
                    self.ds,
                    'UPDATE %s SET state = ?, breached_at = ?, completed_at = ?, '
                    'updated_at = ? WHERE id = ?' % MILESTONE_TABLE,
                    [MILESTONE_BREACHED, _fmt(now_dt), _fmt(now_dt),
                     _fmt(now_dt), milestone.get('id')])
                changed.append({'id': milestone.get('id'),
                                'milestone_type': milestone.get('milestone_type'),
                                'state': MILESTONE_BREACHED, 'at': _fmt(now_dt)})
            elif not _blank(warn_at) and now_dt >= _parse_dt(warn_at) \
                    and str(milestone.get('state')) != MILESTONE_WARNED:
                tenant_scoped_execute(
                    self.ds,
                    'UPDATE %s SET state = ?, warned_at = ?, updated_at = ? WHERE id = ?'
                    % MILESTONE_TABLE,
                    [MILESTONE_WARNED, _fmt(now_dt), _fmt(now_dt),
                     milestone.get('id')])
                changed.append({'id': milestone.get('id'),
                                'milestone_type': milestone.get('milestone_type'),
                                'state': MILESTONE_WARNED, 'at': _fmt(now_dt)})
        return changed

    def derive_service_status(self, order_id: Any) -> str:
        """§10.7：订单行级 service_status 派生（与 fulfillment_status 完全正交）。"""
        if _blank(order_id):
            return SERVICE_STATUS_NONE
        try:
            rows = tenant_scoped_query(
                self.ds,
                "SELECT status FROM %s WHERE order_id = ? AND schedule_kind = 'service'"
                % SCHEDULE_TABLE, [order_id])
        except Exception as e:
            logger.warning('[work_order] 派生 service_status 失败: %s', e)
            return SERVICE_STATUS_NONE
        statuses = [str(row.get('status')) for row in rows]
        if not statuses:
            return SERVICE_STATUS_NONE
        if all(s == 'cancelled' for s in statuses):
            return SERVICE_STATUS_CANCELLED
        if all(s == 'completed' for s in statuses):
            return SERVICE_STATUS_COMPLETED
        if any(s == 'completed' for s in statuses):
            return SERVICE_STATUS_PARTIAL
        return SERVICE_STATUS_PLANNED

    # -------------------------------------------------------------- 内部

    def _create_milestones(self, work_order_id: int, rule: Dict[str, Any],
                           calendar_id: Any,
                           started_at: Any,
                           project_id: Any = None) -> List[Dict[str, Any]]:
        now = now_str()
        pairs = (
            (MILESTONE_FIRST_RESPONSE,
             rule.get('first_response_minutes'),
             rule.get('first_response_warn_minutes')),
            (MILESTONE_RESOLUTION,
             rule.get('resolution_minutes'),
             rule.get('resolution_warn_minutes')),
        )
        created = []
        for milestone_type, minutes, warn_minutes in pairs:
            total = _int_minutes(minutes)
            due_at = self.compute_due_at(started_at, total, calendar_id)
            warn_at = None
            if not _blank(warn_minutes):
                warn_at = self.compute_due_at(
                    started_at, max(0, total - _int_minutes(warn_minutes)),
                    calendar_id)
            self._insert(MILESTONE_TABLE, {
                'work_order_id': work_order_id,
                # [SSC 2026-12-18] 统一契约主体（迁移未落地时 _insert 自动剔除）
                'subject_type': 'work_order',
                'subject_id': str(work_order_id),
                'agreement_level': 'SLA',
                'project_id': project_id,
                'milestone_type': milestone_type,
                'state': MILESTONE_RUNNING,
                'due_at': due_at,
                'warn_at': warn_at,
                'started_at': _fmt(_parse_dt(started_at)),
                'paused_total_minutes': 0,
                'completed_at': None,
                'warned_at': None,
                'breached_at': None,
                'created_at': now,
                'updated_at': now,
            })
            created.append({'milestone_type': milestone_type,
                            'state': MILESTONE_RUNNING,
                            'due_at': due_at, 'warn_at': warn_at})
        return created

    def _settle_milestone(self, milestone: Dict[str, Any],
                          occurred: Any) -> str:
        """R-ST-6：到期前解决 → Met；超过 due_at → Breached。"""
        occurred_at = _fmt(_parse_dt(occurred))
        due_at = milestone.get('due_at')
        if _blank(due_at) or _parse_dt(occurred) <= _parse_dt(due_at):
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET state = ?, completed_at = ?, updated_at = ? WHERE id = ?'
                % MILESTONE_TABLE,
                [MILESTONE_MET, occurred_at, occurred_at, milestone.get('id')])
            return MILESTONE_MET
        tenant_scoped_execute(
            self.ds,
            'UPDATE %s SET state = ?, completed_at = ?, breached_at = ?, '
            'updated_at = ? WHERE id = ?' % MILESTONE_TABLE,
            [MILESTONE_BREACHED, occurred_at, occurred_at, occurred_at,
             milestone.get('id')])
        return MILESTONE_BREACHED

    def _hold_elapsed_minutes(self, work_order_id: Any, now: Any) -> int:
        try:
            rows = tenant_scoped_query(
                self.ds,
                "SELECT occurred_at FROM %s WHERE work_order_id = ? "
                "AND event_type = 'hold' ORDER BY occurred_at DESC, id DESC LIMIT 1"
                % EVENT_TABLE, [work_order_id])
        except Exception:  # 表未就绪 → 不计暂停时长
            rows = []
        if not rows:
            return 0
        delta = (_parse_dt(now) - _parse_dt(rows[0].get('occurred_at')))
        return max(0, int(delta.total_seconds() // 60))

    def _calendar_mask(self, calendar_id: Any) -> tuple:
        if _blank(calendar_id):
            return DEFAULT_DAY_MASK
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT day_mask_mon, day_mask_tue, day_mask_wed, '
                'day_mask_thu, day_mask_fri, day_mask_sat, day_mask_sun '
                'FROM %s WHERE id = ?' % CALENDAR_TABLE, [calendar_id])
        except Exception as e:
            logger.warning('[work_order] 读取日历 %s 失败: %s', calendar_id, e)
            return DEFAULT_DAY_MASK
        if not rows:
            return DEFAULT_DAY_MASK
        row = rows[0]
        return tuple(bool(row.get(key)) for key in (
            'day_mask_mon', 'day_mask_tue', 'day_mask_wed', 'day_mask_thu',
            'day_mask_fri', 'day_mask_sat', 'day_mask_sun'))

    def _is_workday(self, day, calendar_id: Any, mask: tuple) -> bool:
        if not _blank(calendar_id):
            try:
                rows = tenant_scoped_query(
                    self.ds,
                    "SELECT day_type FROM %s WHERE calendar_id = ? "
                    "AND substr(date, 1, 10) = ?" % CALENDAR_DAY_TABLE,
                    [calendar_id, day.strftime('%Y-%m-%d')])
            except Exception:  # 例外日表未就绪 → 回落标准周
                rows = []
            if rows:
                day_type = str(rows[0].get('day_type'))
                if day_type == 'holiday':
                    return False
                if day_type == 'workday':
                    return True
        return bool(mask[day.weekday()])

    def _coverage_applies(self, coverage: Dict[str, Any], org_id: Any,
                          day: str) -> bool:
        active = coverage.get('active')
        if active in (0, '0', False, 'false', 'False'):
            return False
        start = coverage.get('start_date')
        if not _blank(start) and day < str(start)[:10]:
            return False
        end = coverage.get('end_date')
        if not _blank(end) and day > str(end)[:10]:
            return False
        cov_org = coverage.get('org_id')
        if not _blank(cov_org):
            if _blank(org_id) or str(cov_org) != str(org_id):
                return False
        return True

    def _load_rules(self, coverage_id: Any) -> List[Dict[str, Any]]:
        try:
            return tenant_scoped_query(
                self.ds,
                'SELECT id, coverage_id, severity, channel, '
                'first_response_minutes, first_response_warn_minutes, '
                'resolution_minutes, resolution_warn_minutes, seq '
                'FROM %s WHERE coverage_id = ? ORDER BY seq, id'
                % COVERAGE_RULE_TABLE, [coverage_id])
        except Exception as e:
            logger.warning('[work_order] 读取覆盖 %s 的规则失败: %s', coverage_id, e)
            return []

    @staticmethod
    def _rule_matches(rule: Dict[str, Any], severity: Any, channel: Any) -> bool:
        if str(rule.get('severity')) != str(severity):
            return False
        rule_channel = rule.get('channel')
        if _blank(rule_channel):
            return True
        if _blank(channel):
            return False
        return str(rule_channel) == str(channel)

    def _work_order_calendar_id(self, work_order: Dict[str, Any]) -> Any:
        coverage_id = work_order.get('coverage_id')
        if _blank(coverage_id):
            return None
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT calendar_id FROM %s WHERE id = ?' % COVERAGE_TABLE,
                [coverage_id])
        except Exception:
            return None
        return rows[0].get('calendar_id') if rows else None

    def _require_work_order(self, work_order_id: Any) -> Dict[str, Any]:
        if _blank(work_order_id):
            raise WorkOrderError('工单 ID 不能为空', field_name='id',
                                 rule='ST_NOT_FOUND')
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id = ?' % WORK_ORDER_TABLE,
            [work_order_id])
        if not rows:
            raise WorkOrderError('工单不存在', field_name='id',
                                 rule='ST_NOT_FOUND')
        return rows[0]

    def _apply_transition(self, action: str, work_order: Dict[str, Any], *,
                          occurred: Any,
                          extra_sets: Optional[Dict[str, Any]] = None) -> None:
        """[P4-0] 工单状态写入统一走 apply_state（读状态 → guard → CAS）。

        `updated_at` 沿用调用方 `occurred`（事件时间与状态同批次一致），
        冲突映射既有 ST_STATE_INVALID。
        """
        changes = {'updated_at': occurred}
        changes.update(extra_sets or {})
        apply_state(
            self.ds, 'work_order', WORK_ORDER_TABLE, action,
            work_order.get('id'),
            extra_fields=changes, updated_at_column=None,
            error_factory=lambda error: WorkOrderError(
                '工单状态已被并发修改，请刷新后重试', field_name='status',
                rule='ST_STATE_INVALID'))

    def _release_reservations(self, work_order_id: Any,
                              reason: str = '') -> int:
        """释放该工单组件级未发料预留（复用库存预留公开入口）。"""
        from meta.core.inventory_constants import WO_SOURCE_TYPE
        return get_hook('inventory.reservation')(self.ds).release_by_source(
            WO_SOURCE_TYPE, work_order_id, reason=reason)

    def _require_service_schedule(self, schedule_id: Any) -> Dict[str, Any]:
        if _blank(schedule_id):
            raise WorkOrderError('工单必须挂载服务计划行（R-ST-0）',
                                 field_name='schedule_id',
                                 rule='ST_SCHEDULE_INVALID')
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, order_id, line_id, schedule_kind, promised_date, status '
            'FROM %s WHERE id = ?' % SCHEDULE_TABLE, [schedule_id])
        if not rows:
            raise WorkOrderError('服务计划行不存在', field_name='schedule_id',
                                 rule='ST_SCHEDULE_INVALID')
        schedule = rows[0]
        if str(schedule.get('schedule_kind')) != SCHEDULE_KIND_SERVICE:
            raise WorkOrderError(
                '工单只能挂载 schedule_kind=service 的计划行（R-ST-0）',
                field_name='schedule_id', rule='ST_SCHEDULE_INVALID')
        return schedule

    def _load_milestones(self, work_order_id: Any) -> List[Dict[str, Any]]:
        return tenant_scoped_query(
            self.ds,
            'SELECT id, work_order_id, milestone_type, state, due_at, warn_at, '
            'started_at, paused_total_minutes, completed_at, warned_at, '
            'breached_at FROM %s WHERE work_order_id = ? ORDER BY id'
            % MILESTONE_TABLE, [work_order_id])

    def _allocate_work_order_no(self, payload: Dict[str, Any], opened_at: Any) -> str:
        """取号：声明 numbering 走门面，否则回落旧格式（WO-yyyyMM-NNNN）。"""
        from meta.services.document_number_service import DocumentNumberService

        number, _via_facade = DocumentNumberService(self.ds).allocate_or_fallback(
            'work_order',
            {'work_order_no': payload.get('work_order_no'),
             'opened_at': opened_at,
             'created_at': opened_at},
            self._next_work_order_no)
        return number

    def _next_work_order_no(self) -> str:
        """旧格式回落（门面未声明取号规则时使用）。"""
        prefix = 'WO-%s-' % datetime.now().strftime('%Y%m')
        rows = tenant_scoped_query(
            self.ds,
            'SELECT work_order_no FROM %s WHERE work_order_no LIKE ? '
            'ORDER BY id DESC LIMIT 1' % WORK_ORDER_TABLE, [prefix + '%'])
        seq = 1
        if rows:
            tail = str(rows[0].get('work_order_no')).rsplit('-', 1)[-1]
            try:
                seq = int(tail) + 1
            except ValueError:
                seq = 1
        return '%s%04d' % (prefix, seq)

    def _insert(self, table: str, row: Dict[str, Any]) -> int:
        columns = list(row.keys())
        # 旧库（列迁移尚未落地）不写新增列，保持建单可用
        if table in (WORK_ORDER_TABLE, COMPONENT_TABLE, MILESTONE_TABLE, EVENT_TABLE):
            guarded = []
            if table in (WORK_ORDER_TABLE, COMPONENT_TABLE):
                guarded.append(PROJECT_TASK_COLUMN)
            if table == WORK_ORDER_TABLE:
                guarded += [ITEM_COLUMN, PLANNED_QTY_COLUMN,
                            EXECUTION_MODE_COLUMN, OUTSOURCED_PARTY_COLUMN]
            if table == MILESTONE_TABLE:
                guarded += ['subject_type', 'subject_id', 'agreement_level']
            if table == EVENT_TABLE:
                guarded += ['subject_type', 'subject_id', 'idempotency_key']
            missing = [column for column in guarded if column in columns]
            if missing:
                available = project_task_guard.table_columns(self.ds, table)
                for column in missing:
                    if column not in available:
                        columns.remove(column)
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            table, ', '.join(columns), ', '.join('?' * len(columns)))
        cursor = tenant_scoped_execute(self.ds, sql, [row[c] for c in columns])
        return int(getattr(cursor, 'lastrowid', 0) or 0)

    def _trace(self, trace_id: Any, rule_key: str, decision: str,
               **kwargs: Any) -> None:
        """写规则判定轨迹（fail-open；委托 meta/core/rule_trace.py）。"""
        trace_rule(self.ds, trace_id=trace_id, rule_key=rule_key,
                   decision=decision, **kwargs)

    def _append_event(self, work_order_id: Any, event_type: str,
                      occurred_at: Any, actor: Any = None,
                      payload: Any = None, note: Any = None) -> int:
        stored = payload
        if isinstance(payload, (dict, list)):
            stored = json.dumps(payload, ensure_ascii=False)
        return self._insert(EVENT_TABLE, {
            'work_order_id': work_order_id,
            'subject_type': 'work_order',
            'subject_id': str(work_order_id),
            'event_type': event_type,
            'occurred_at': _fmt(_parse_dt(occurred_at)),
            'actor': actor,
            'payload': stored,
            'note': note,
            'created_at': now_str(),
        })

    def _append_change_event(self, work_order_id: Any, event_type: str,
                             changes: Dict[str, Any]) -> None:
        """§10.7：复用 change_events（object_type='work_order'），失败 fail-open。

        P1-a 统一发布入口：不再直插 change_events，改由
        ChangeNotificationService.publish_event 落库 + 派发订阅；
        请求装配与 fail-open 口径由 ChangeEventEmitter 统一承担。
        """
        ChangeEventEmitter(self.ds, 'work_order', logger_=logger).emit(
            work_order_id, event_type, changes)


# ---------------------------------------------------------------------------
# B1 数量投影注册（v510）：qty_issued 唯一写入口 = 事实流覆盖写
#   opening（期初快照）
#   + ISSUE_TO_WO（out +/in −，in 即红冲）
#   − RETURN_FROM_WO（in +/out −，out 即退料红冲）
#   + ISSUE_TO_SUBCONTRACTOR（经 inventory_issue_lines.component_id 归组）
# 红冲分录按 reversal_of_transaction_id 归到原分录的类型/来源与来源行，
# 方向取分录行自身 direction（红冲行方向与原始相反），从而自动正负相消。
# ---------------------------------------------------------------------------
def component_issue_qty_stream(ds, parent_ids
                               ) -> Dict[Any, Dict[str, float]]:
    """组件领料数量流：期初 + 手工领/退料 + 委外发料三段事实。"""
    ids = [int(value) for value in parent_ids]
    if not ids:
        return {}
    marks = ','.join('?' * len(ids))
    result = {pid: {'qty_issued': 0.0} for pid in ids}
    rows = tenant_scoped_query(
        ds,
        'SELECT id AS pid, COALESCE(qty_issued_opening, 0) AS qty '
        'FROM %s WHERE id IN (%s)' % (COMPONENT_TABLE, marks), ids)
    for row in rows:
        pid = int(row['pid'])
        if pid in result:
            result[pid]['qty_issued'] = as_float(row.get('qty')) or 0.0

    # 手工领料 / 退料：source_doc_type='work_order_component'（红冲行取原单来源）
    rows = tenant_scoped_query(
        ds,
        'SELECT t.source_line_id AS pid, '
        'COALESCE(SUM(CASE '
        "WHEN ty.code = '{issue}' AND t.direction = 'out' THEN t.qty "
        "WHEN ty.code = '{issue}' AND t.direction = 'in' THEN -t.qty "
        "WHEN ty.code = '{back}' AND t.direction = 'in' THEN -t.qty "
        "WHEN ty.code = '{back}' AND t.direction = 'out' THEN t.qty "
        'ELSE 0 END), 0) AS qty '
        'FROM inventory_transactions t '
        'LEFT JOIN inventory_transactions o '
        'ON o.id = t.reversal_of_transaction_id '
        'JOIN inventory_transaction_types ty '
        'ON ty.id = COALESCE(o.transaction_type_id, t.transaction_type_id) '
        'WHERE t.source_line_id IN ({marks}) '
        "AND COALESCE(o.source_doc_type, t.source_doc_type) = ? "
        'GROUP BY t.source_line_id'
        .format(issue=TXN_ISSUE_TO_WO, back=TXN_RETURN_FROM_WO,
                marks=marks),
        ids + [WOC_ISSUE_DOC_TYPE])
    for row in rows:
        pid = int(row['pid'])
        if pid in result:
            result[pid]['qty_issued'] += as_float(row.get('qty')) or 0.0

    # 委外发料：source_line_id = inventory_issue_lines.id → component_id 归组
    rows = tenant_scoped_query(
        ds,
        'SELECT il.component_id AS pid, '
        "COALESCE(SUM(CASE WHEN t.direction = 'out' THEN t.qty "
        'ELSE -t.qty END), 0) AS qty '
        'FROM inventory_transactions t '
        'LEFT JOIN inventory_transactions o '
        'ON o.id = t.reversal_of_transaction_id '
        'JOIN inventory_transaction_types ty '
        'ON ty.id = COALESCE(o.transaction_type_id, t.transaction_type_id) '
        'JOIN inventory_issue_lines il ON CAST(il.id AS TEXT) = CAST(t.source_line_id AS TEXT) '
        'WHERE il.component_id IN ({marks}) '
        "AND ty.code = '{issue}' "
        "AND COALESCE(o.source_doc_type, t.source_doc_type) = ? "
        'GROUP BY il.component_id'
        .format(issue=TXN_ISSUE_TO_SUBCONTRACTOR, marks=marks), ids + ['inventory_issue'])
    for row in rows:
        pid = int(row['pid'])
        if pid in result:
            result[pid]['qty_issued'] += as_float(row.get('qty')) or 0.0
    return result


register_projection(ISSUE_PROJECTION, {
    'table': COMPONENT_TABLE,
    'pk': 'id',
    'columns': ['qty_issued'],
    'stream': 'meta.services.work_order_service.component_issue_qty_stream',
    'updated_at': 'updated_at',
})
