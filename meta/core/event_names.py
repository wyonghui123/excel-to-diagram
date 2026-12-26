"""[平台通用件 M1-02] 事件名词表：事件名唯一词表 + 格式校验。

依据: docs/specs/spec-platform-common-capabilities-2026-11-16.md §6.5.3（D-PC-03）
约定:
- 事件名只允许 `snake_case`（应用自定义事件）与 `域.snake_case`（平台保留事件，
  如 `bo.status_changed`）；长度 ≤ 64。
- 应用自定义事件名的存在性由启动期 `EventContractRegistry.validate()` 保证
  （发布方必须在 app.yaml `events.publish` 声明）；本模块只拦截**拼写/格式类**
  错误，避免静默丢事件。
- 平台保留事件必须登记在 `ALL_EVENTS`，新增保留事件先改本文件。
"""

from __future__ import annotations

import re
from typing import Optional

#: 事件名格式：`snake_case` 或 `domain.snake_case`
EVENT_NAME_PATTERN = re.compile(r'^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)?$')

MAX_EVENT_NAME_LENGTH = 64

# ── 平台保留事件 ──────────────────────────────────────────────────────────────

#: 单据状态变更（D3；由 BoStatusInterceptor 专属处理，携带 from→to）
BO_STATUS_CHANGED = 'bo.status_changed'

#: 仓内已知的应用自定义事件（示例/存量；新应用事件无需登记，声明在 app.yaml 即可）
OUTBOUND_COMPLETED = 'outbound_completed'

#: [T13a 2026-11-19] 交付在途超期（发布方 = 平台，见
#: `meta/core/delivery/transit.py`；两段式，兼容 EVENT_NAME_PATTERN）
DELIVERY_TRANSIT_OVERDUE = 'delivery.transit_overdue'

#: [T13b 2026-11-19] 在途日结不平（transit 段余额 ≠ 在途派生量）
DELIVERY_TRANSIT_MISMATCH = 'delivery.transit_mismatch'

#: [S7 2026-11-21] 跨实例受理异常（disputed / rejected；spec §12.19）
COLLAB_INBOUND_EXCEPTION = 'collab.inbound_exception'

#: [MDM-P1 2026-11-22] 出站校验不通过（payload 带 business_state=disputed；
#: spec-master-data-governance §4.5 FR-5 / AC-MDM-15）
MDM_OUTBOUND_VALIDATION_FAILED = 'mdm.outbound_validation_failed'

# ── [K2 2026-11-20] 平台级 Case 内核事件（spec-platform-case §7）─────────────
#: Case 创建成功
CASE_OPENED = 'case.opened'
#: 阶段推进
CASE_STAGE_CHANGED = 'case.stage_changed'
#: 处置动作提出
CASE_ACTION_PROPOSED = 'case.action_proposed'
#: 审批通过 / 免审
CASE_ACTION_APPROVED = 'case.action_approved'
#: 处置动作执行完成
CASE_ACTION_EXECUTED = 'case.action_executed'
#: Case 进入 resolved
CASE_RESOLVED = 'case.resolved'
#: Case 进入 closed
CASE_CLOSED = 'case.closed'
#: Case 进入 cancelled
CASE_CANCELLED = 'case.cancelled'
#: Case 重开
CASE_REOPENED = 'case.reopened'
#: Case / 动作超期（扫描器发布）
CASE_OVERDUE = 'case.overdue'
#: [B6-T3 2026-12-15] 服务台 CSAT 邀请（SLA 扫描作业发布）
CASE_CSAT_INVITED = 'case.csat_invited'

# ── [P0-8a 2026-11-23] 平台级资产设备事件（spec-asset-procurement-lifecycle）──
#: 设备台账卡创建
ASSET_REGISTERED = 'asset.registered'
#: 设备安装（新使用期开始）
ASSET_INSTALLED = 'asset.installed'
#: 设备拆卸（使用期结束）
ASSET_DISMANTLED = 'asset.dismantled'
#: 设备投运
ASSET_IN_SERVICE = 'asset.in_service'
#: 设备资本化
ASSET_CAPITALIZED = 'asset.capitalized'
#: 资本化冲销
ASSET_CAPITALIZATION_REVERSED = 'asset.capitalization_reversed'
#: 设备退役/报废
ASSET_RETIRED = 'asset.retired'

# ── [P0-8b 2026-11-23] 平台级领料出库事件（spec-asset-p0-8b §2.3）──────────
#: 领料出库单执行出库（库存事务 + 序列 + 分配回写落账后）
INVENTORY_ISSUED = 'inventory.issued'
#: 领料出库单红冲（红字单 + REVERSAL 事务 + 序列回库）
INVENTORY_ISSUE_REVERSED = 'inventory.issue_reversed'

# ── [P0-5 2026-12-06] 外部用工账号事件（spec-hcm §15.1）────────────────────
#: 外部人员账号开通（WorkerAccountProvisioned）
EXTERNAL_WORKER_ACCOUNT_PROVISIONED = 'external_worker.account_provisioned'
#: 外部人员离场（ExternalWorkerOffboarded）
EXTERNAL_WORKER_OFFBOARDED = 'external_worker.offboarded'
#: 外部人员账号停用（WorkerAccountSuspended）
EXTERNAL_WORKER_ACCOUNT_SUSPENDED = 'external_worker.account_suspended'
#: 工时审批通过（TimesheetApproved）
TIMESHEET_APPROVED = 'external_worker.timesheet_approved'
#: 外部用工结算单审批通过（ExternalInvoiceApproved）
EXTERNAL_INVOICE_APPROVED = 'external_worker.invoice_approved'

# ── [P0-1 2026-12-06] 人员证件到期事件（spec-hcm §5.1 / §7.2）───────────────
#: 证件临近到期（90/60/30 天阈值，状态仍为 active）
PERSON_IDENTIFICATION_EXPIRING = 'person.identification_expiring'
#: 证件已过期（status 置 expired）
PERSON_IDENTIFICATION_EXPIRED = 'person.identification_expired'
#: 人员重复合并完成（MergePerson）
PERSON_MERGED = 'person.merged'

# ── [P1-1 2026-12-06] 分类复核 / 外派完结事件（spec-hcm §5.3–§5.4）───────────
#: 外部用工分类复核待办已生成（ClassificationReviewDue）
EXTERNAL_WORKER_CLASSIFICATION_REVIEW_DUE = (
    'external_worker.classification_review_due')
#: 全球外派完结、回国计划已执行（GlobalAssignmentCompleted）
GLOBAL_ASSIGNMENT_COMPLETED = 'global_assignment.completed'

# ── [P1-2 2026-12-06] 流程四态 / 人员旅程 / 编制校验事件（spec-hcm §5.6 / §3.5 / C7）──
#: 业务流程实例创建
PROCESS_INSTANCE_CREATED = 'process_instance.created'
#: 业务流程实例状态变更（四态 approved_waiting / processing / failed / reactivated）
PROCESS_INSTANCE_STATE_CHANGED = 'process_instance.state_changed'
#: 人员旅程创建
JOURNEY_CREATED = 'journey.created'
#: 人员旅程完成
JOURNEY_COMPLETED = 'journey.completed'
#: 旅程任务完成
JOURNEY_TASK_COMPLETED = 'journey.task_completed'
#: 编制校验阻断（block 强度下超编；校验服务只读，仅发事件不落上下文表）
HEADCOUNT_CHECK_BLOCKED = 'headcount.check_blocked'

# ── [P2 2026-12-07] 内部机会 / Gig 承接事件（spec-hcm §10 / §13）──
#: 内部机会创建（草稿）
INTERNAL_OPPORTUNITY_CREATED = 'internal_opportunity.created'
#: 内部机会发布
INTERNAL_OPPORTUNITY_PUBLISHED = 'internal_opportunity.published'
#: 内部机会关闭
INTERNAL_OPPORTUNITY_CLOSED = 'internal_opportunity.closed'
#: Gig 承接生效
GIG_ASSIGNMENT_ASSIGNED = 'gig_assignment.assigned'
#: Gig 承接完成
GIG_ASSIGNMENT_COMPLETED = 'gig_assignment.completed'
#: Gig 承接取消
GIG_ASSIGNMENT_CANCELLED = 'gig_assignment.cancelled'

# ── [M2 2026-12-08] 入转调离生命周期事件（spec-hcm-core-master-data §7）──
#: 员工入职（雇佣 + 主职 + 试用期落账后）
EMPLOYEE_HIRED = 'employee.hired'
#: 员工调动（同法人 / 跨法人 / 借调统一事件）
EMPLOYEE_TRANSFERRED = 'employee.transferred'
#: 员工离职（雇佣结束）
EMPLOYEE_TERMINATED = 'employee.terminated'
#: 试用期结论确认（passed / extended / failed）
EMPLOYEE_PROBATION_CONFIRMED = 'employee.probation_confirmed'
#: 任职创建
ASSIGNMENT_CREATED = 'assignment.created'
#: 任职结束
ASSIGNMENT_ENDED = 'assignment.ended'
#: 雇佣结束
EMPLOYMENT_ENDED = 'employment.ended'

# ── [M3-3b 2026-12-09] HCM 合规子域事件（spec-hcm-compliance-subdomain §6）──
#: 背景调查结论完成（completed）
COMPLIANCE_BACKGROUND_CHECK_COMPLETED = 'compliance.background_check_completed'
#: 职业健康检查完成（头 + 危害因素行落账后）
COMPLIANCE_HEALTH_EXAM_COMPLETED = 'compliance.health_exam_completed'
#: 安全作业许可签发
COMPLIANCE_PERMIT_ISSUED = 'compliance.permit_issued'
#: 安全作业许可撤销
COMPLIANCE_PERMIT_REVOKED = 'compliance.permit_revoked'
#: 安全作业许可到期（scan_expiring 只读返回，事件由订阅方按扫描结果触发）
COMPLIANCE_PERMIT_EXPIRED = 'compliance.permit_expired'

# ── [HCM 自助门户 2026-12-09] 员工自助申请事件（spec-hcm-employee-self-service-portal §5.5）──
#: 自助申请提交（目录项 requires_approval=true 时附带审批任务号）
SERVICE_REQUEST_SUBMITTED = 'service.request_submitted'
#: 自助申请审批通过（履约前）
SERVICE_REQUEST_APPROVED = 'service.request_approved'
#: 自助申请审批驳回
SERVICE_REQUEST_REJECTED = 'service.request_rejected'
#: 自助申请履约完成（人员表已落账）
SERVICE_REQUEST_COMPLETED = 'service.request_completed'
#: 自助申请撤销（仅 draft / submitted）
SERVICE_REQUEST_CANCELLED = 'service.request_cancelled'

# ── [HCM 考勤与假勤 2026-12-10] 考勤 / 假勤 / 加班事件（spec-hcm-attendance-leave §11）──
#: 打卡记录落账（含离线补卡）
ATTENDANCE_PUNCH_RECORDED = 'attendance.punch_recorded'
#: 排班发布
ATTENDANCE_SCHEDULE_PUBLISHED = 'attendance.schedule_published'
#: 日结果派生完成（含重算）
ATTENDANCE_DAILY_RESULT_CALCULATED = 'attendance.daily_result_calculated'
#: 考勤周期关账
ATTENDANCE_PERIOD_CLOSED = 'attendance.period_closed'
#: 薪资输入批次导出
ATTENDANCE_PAYROLL_EXPORTED = 'attendance.payroll_exported'
#: 请假申请审批通过（假勤余额扣减触发点）
ABSENCE_REQUEST_APPROVED = 'absence.request_approved'
#: 请假申请取消（已通过的回补余额）
ABSENCE_REQUEST_CANCELLED = 'absence.request_cancelled'
#: 假勤余额发放
ABSENCE_BALANCE_GRANTED = 'absence.balance_granted'
#: 加班申请审批通过（认定记录生成触发点）
OVERTIME_REQUEST_APPROVED = 'overtime.request_approved'
#: 加班认定记录确认
OVERTIME_RECORD_CONFIRMED = 'overtime.record_confirmed'
#: 调休额度入账
COMP_TIME_EARNED = 'comp_time.earned'

# ── [PTOM S1 2026-12-26] 平台统一告警事件（spec-platform-task-case-workflow-model
#    §15.4.1 / §16.3.1；发布方 = meta.services.alert_event_service）─────────────
#: 告警新建（report 首次落库，status=open）
ALERT_TRIGGERED = 'alert.triggered'
#: 告警重开（终态命中 trigger 走 alert_reopen）
ALERT_REOPENED = 'alert.reopened'
#: 告警聚合（命中 open/acknowledged 只增 occurrences）
ALERT_AGGREGATED = 'alert.aggregated'
#: 告警自动/人工解决（event_action=resolve 或 transition alert_resolve）
ALERT_RESOLVED = 'alert.resolved'
#: 告警确认（event_action=acknowledge 或 transition alert_acknowledge）
ALERT_ACKNOWLEDGED = 'alert.acknowledged'

#: 全部已知事件名（平台保留 + 仓内现存），用于 lint / 文档 / 可观测
ALL_EVENTS = frozenset({
    BO_STATUS_CHANGED,
    OUTBOUND_COMPLETED,
    DELIVERY_TRANSIT_OVERDUE,
    DELIVERY_TRANSIT_MISMATCH,
    COLLAB_INBOUND_EXCEPTION,
    MDM_OUTBOUND_VALIDATION_FAILED,
    CASE_OPENED,
    CASE_STAGE_CHANGED,
    CASE_ACTION_PROPOSED,
    CASE_ACTION_APPROVED,
    CASE_ACTION_EXECUTED,
    CASE_RESOLVED,
    CASE_CLOSED,
    CASE_CANCELLED,
    CASE_REOPENED,
    CASE_OVERDUE,
    CASE_CSAT_INVITED,
    ASSET_REGISTERED,
    ASSET_INSTALLED,
    ASSET_DISMANTLED,
    ASSET_IN_SERVICE,
    ASSET_CAPITALIZED,
    ASSET_CAPITALIZATION_REVERSED,
    ASSET_RETIRED,
    INVENTORY_ISSUED,
    INVENTORY_ISSUE_REVERSED,
    EXTERNAL_WORKER_ACCOUNT_PROVISIONED,
    EXTERNAL_WORKER_OFFBOARDED,
    EXTERNAL_WORKER_ACCOUNT_SUSPENDED,
    TIMESHEET_APPROVED,
    EXTERNAL_INVOICE_APPROVED,
    PERSON_IDENTIFICATION_EXPIRING,
    PERSON_IDENTIFICATION_EXPIRED,
    PERSON_MERGED,
    EXTERNAL_WORKER_CLASSIFICATION_REVIEW_DUE,
    GLOBAL_ASSIGNMENT_COMPLETED,
    PROCESS_INSTANCE_CREATED,
    PROCESS_INSTANCE_STATE_CHANGED,
    JOURNEY_CREATED,
    JOURNEY_COMPLETED,
    JOURNEY_TASK_COMPLETED,
    HEADCOUNT_CHECK_BLOCKED,
    INTERNAL_OPPORTUNITY_CREATED,
    INTERNAL_OPPORTUNITY_PUBLISHED,
    INTERNAL_OPPORTUNITY_CLOSED,
    GIG_ASSIGNMENT_ASSIGNED,
    GIG_ASSIGNMENT_COMPLETED,
    GIG_ASSIGNMENT_CANCELLED,
    EMPLOYEE_HIRED,
    EMPLOYEE_TRANSFERRED,
    EMPLOYEE_TERMINATED,
    EMPLOYEE_PROBATION_CONFIRMED,
    ASSIGNMENT_CREATED,
    ASSIGNMENT_ENDED,
    EMPLOYMENT_ENDED,
    COMPLIANCE_BACKGROUND_CHECK_COMPLETED,
    COMPLIANCE_HEALTH_EXAM_COMPLETED,
    COMPLIANCE_PERMIT_ISSUED,
    COMPLIANCE_PERMIT_REVOKED,
    COMPLIANCE_PERMIT_EXPIRED,
    SERVICE_REQUEST_SUBMITTED,
    SERVICE_REQUEST_APPROVED,
    SERVICE_REQUEST_REJECTED,
    SERVICE_REQUEST_COMPLETED,
    SERVICE_REQUEST_CANCELLED,
    ATTENDANCE_PUNCH_RECORDED,
    ATTENDANCE_SCHEDULE_PUBLISHED,
    ATTENDANCE_DAILY_RESULT_CALCULATED,
    ATTENDANCE_PERIOD_CLOSED,
    ATTENDANCE_PAYROLL_EXPORTED,
    ABSENCE_REQUEST_APPROVED,
    ABSENCE_REQUEST_CANCELLED,
    ABSENCE_BALANCE_GRANTED,
    OVERTIME_REQUEST_APPROVED,
    OVERTIME_RECORD_CONFIRMED,
    COMP_TIME_EARNED,
    ALERT_TRIGGERED,
    ALERT_REOPENED,
    ALERT_AGGREGATED,
    ALERT_RESOLVED,
    ALERT_ACKNOWLEDGED,
})


class EventNameError(ValueError):
    """事件名非法（空 / 超长 / 不符合命名格式）。"""


def validate_event_name(name: Optional[str]) -> str:
    """校验事件名格式并返回原值；非法时抛 EventNameError。"""
    if not name or not isinstance(name, str):
        raise EventNameError('event_name 不能为空')
    if len(name) > MAX_EVENT_NAME_LENGTH:
        raise EventNameError(
            'event_name 超长（%d > %d）: %s'
            % (len(name), MAX_EVENT_NAME_LENGTH, name))
    if not EVENT_NAME_PATTERN.match(name):
        raise EventNameError(
            "event_name 不符合命名规范（期望 snake_case 或 domain.snake_case）: %r"
            % (name,))
    return name


def is_known_event(name: str) -> bool:
    """是否为平台保留 / 仓内已登记事件。"""
    return name in ALL_EVENTS
