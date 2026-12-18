# -*- coding: utf-8 -*-
"""资产域规则词汇表 —— 违规码 / 字典类型码的唯一真源。

服务层抛错、规则 trace、API 错误响应统一引用本模块常量；
新增守卫时先登记再使用，禁止在服务里写裸字符串。

登记口径:
  · ``RULES`` 只收「规则判定」类违规码（state_machine / control_parameter 驱动，
    判定结果需要 trace 留痕）；
  · 入参 / 调度 / 时间格式等前置校验码（如 ``ST_TIME_INVALID``、
    ``SLA_RULE_AMBIGUOUS``）不入 ``RULES``：它们不产生 trace，直接抛错；
  · ``CASE_*`` 错误响应码默认不入 ``RULES``（由 case_service 直接 raise）；
    仅关闭门禁的 5 个码（CASE_CLOSE_OPEN_WORK_ORDER / CASE_EVIDENCE_REQUIRED /
    CASE_CLOSE_CODE_REQUIRED / CASE_TRANSITION_INVALID / CASE_VERIFICATION_REQUIRED）
    参与规则判定，已登记。
"""
from meta.core.asset_rule_params import (
    PARAM_ALLOW_PERMIT_BYPASS,
    PARAM_BUDGET_CONTROL_MODE,
    PARAM_FAILURE_CODE_ENFORCED,
    PARAM_OVER_ISSUE_APPROVAL_REQUIRED,
    PARAM_OVER_ISSUE_TOLERANCE_PCT,
    PARAM_PRODUCTION_CONSUMPTION_OVER_TOLERANCE_PCT,
    PARAM_PRODUCTION_MEASUREMENT_ENFORCED,
    PARAM_PRODUCTION_OVER_TOLERANCE_PCT,
    PARAM_PRODUCTION_UNDER_TOLERANCE_PCT,
    PARAM_RELEASE_MIN_OPERATIONS,
    PARAM_REQUIRE_SPARE_RESERVATION,
    PARAM_TM_APPOINTMENT_CONFLICT_MODE,
    PARAM_TM_CHANGE_REPLAN_MODE,
    PARAM_TM_DISCREPANCY_REASON_REQUIRED,
    PARAM_TM_DISCREPANCY_TOLERANCE_PCT,
    PARAM_TM_DOCK_CAPACITY_MODE,
    PARAM_TM_FREIGHT_AMOUNT_TOLERANCE_PCT,
    PARAM_TM_INCOMPATIBILITY_ENFORCED,
    PARAM_TM_POD_DIFF_TOLERANCE_PCT,
    PARAM_TM_REBID_MAX_ATTEMPTS,
    PARAM_TM_SEAL_REQUIRED,
    PARAM_TM_SHIP_OVER_TOLERANCE_PCT,
    PARAM_WMS_DG_SEGREGATION_MODE,
    PARAM_WMS_LOCATION_CAPACITY_MODE,
    PARAM_WMS_LOCATION_MIXING_MODE,
    PARAM_WMS_MIXING_TRACE_ENABLED,
    PARAM_WMS_STORAGE_CONDITION_MODE,
)
from meta.core.rule_keys import (
    bo_yaml_key,
    control_parameter_key,
    sourcing_key,
    state_machine_key,
)
from meta.core.business_object_names import SHIPMENT

#: 故障码字典类型（enum_types.code / enum_values.parent_code 层级）
FAILURE_CODE_ENUM_TYPE = 'FAILURE_CODE'

# ---- 状态机通用 ----
ST_STATE_INVALID = 'ST_STATE_INVALID'

# ---- G1 释放门禁 ----
WO_RELEASE_MIN_OPERATIONS = 'WO_RELEASE_MIN_OPERATIONS'
WO_RELEASE_EQUIPMENT_RETIRED = 'WO_RELEASE_EQUIPMENT_RETIRED'
# ---- G2 技术完成 ----
WO_TECO_COUNT_POINT_PENDING = 'WO_TECO_COUNT_POINT_PENDING'
# ---- G3 案例关闭 ----
CASE_CLOSE_OPEN_WORK_ORDER = 'CASE_CLOSE_OPEN_WORK_ORDER'
CASE_EVIDENCE_REQUIRED = 'CASE_EVIDENCE_REQUIRED'
CASE_CLOSE_CODE_REQUIRED = 'CASE_CLOSE_CODE_REQUIRED'
# 案件状态迁移 / 效果验证门禁（同时是 case_service 的 CASE_* 错误响应码）
CASE_TRANSITION_INVALID = 'CASE_TRANSITION_INVALID'
CASE_VERIFICATION_REQUIRED = 'CASE_VERIFICATION_REQUIRED'
# ---- G6 领料 ----
WO_ISSUE_NOT_RELEASED = 'WO_ISSUE_NOT_RELEASED'
WO_COMPONENT_NOT_FOUND = 'WO_COMPONENT_NOT_FOUND'
WO_ISSUE_QTY_INVALID = 'WO_ISSUE_QTY_INVALID'
WO_ISSUE_CONFLICT = 'WO_ISSUE_CONFLICT'
WO_OVER_ISSUE_REASON = 'WO_OVER_ISSUE_REASON'
WO_OVER_ISSUE_APPROVAL_REQUIRED = 'WO_OVER_ISSUE_APPROVAL_REQUIRED'
# ---- 故障码 ----
WO_FAILURE_CODE_REQUIRED = 'WO_FAILURE_CODE_REQUIRED'
WO_FAILURE_CODE_INVALID = 'WO_FAILURE_CODE_INVALID'
# ---- 备件预留 ----
WO_RELEASE_SPARE_NOT_RESERVED = 'WO_RELEASE_SPARE_NOT_RESERVED'
# ---- 工作许可 ----
WO_RELEASE_PERMIT_REQUIRED = 'WO_RELEASE_PERMIT_REQUIRED'
WO_PERMIT_TYPE_REQUIRED = 'WO_PERMIT_TYPE_REQUIRED'
WO_PERMIT_STATUS_INVALID = 'WO_PERMIT_STATUS_INVALID'
WO_PERMIT_NOT_FOUND = 'WO_PERMIT_NOT_FOUND'
# ---- 工单预算 ----
WO_OVER_BUDGET = 'WO_OVER_BUDGET'
WO_OVER_BUDGET_APPROVAL_REQUIRED = 'WO_OVER_BUDGET_APPROVAL_REQUIRED'
# ---- G7 关单 / 取消 ----
WO_STATUS_WRITE_FORBIDDEN = 'WO_STATUS_WRITE_FORBIDDEN'
WO_CLOSE_TASK_PENDING = 'WO_CLOSE_TASK_PENDING'
WO_CLOSE_OPERATION_PENDING = 'WO_CLOSE_OPERATION_PENDING'
WO_CLOSE_PERMIT_OPEN = 'WO_CLOSE_PERMIT_OPEN'
WO_CLOSE_MATERIAL_OPEN = 'WO_CLOSE_MATERIAL_OPEN'
WO_CLOSE_RESERVATION_OPEN = 'WO_CLOSE_RESERVATION_OPEN'
#: P2-d（D1 转正）：生产工单完工入库净量不足计划数量
WO_CLOSE_COMPLETION_SHORT = 'WO_CLOSE_COMPLETION_SHORT'
WO_CANCEL_MATERIAL_OPEN = 'WO_CANCEL_MATERIAL_OPEN'
WO_CANCEL_REASON_REQUIRED = 'WO_CANCEL_REASON_REQUIRED'
# ---- G8 成本锁账 ----
WO_ISSUE_COST_FINALIZED = 'WO_ISSUE_COST_FINALIZED'
WO_ISSUE_STATUS_LOCKED = 'WO_ISSUE_STATUS_LOCKED'
# ---- P1-1 生产报工（报工判定类，入 RULES + trace） ----
PRODUCTION_SCRAP_REASON_REQUIRED = 'PRODUCTION_SCRAP_REASON_REQUIRED'
PRODUCTION_SCRAP_REASON_INVALID = 'PRODUCTION_SCRAP_REASON_INVALID'
PRODUCTION_QUEUE_TIME_BELOW_MIN = 'PRODUCTION_QUEUE_TIME_BELOW_MIN'
PRODUCTION_QUEUE_TIME_EXCEEDED = 'PRODUCTION_QUEUE_TIME_EXCEEDED'
PRODUCTION_DISPOSITION_REQUIRED = 'PRODUCTION_DISPOSITION_REQUIRED'
PRODUCTION_REWORK_BATCH_REQUIRED = 'PRODUCTION_REWORK_BATCH_REQUIRED'
PRODUCTION_OUTPUT_ALREADY_REPORTED = 'PRODUCTION_OUTPUT_ALREADY_REPORTED'
PRODUCTION_OVER_TOLERANCE = 'PRODUCTION_OVER_TOLERANCE'
PRODUCTION_UNDER_TOLERANCE = 'PRODUCTION_UNDER_TOLERANCE'
PRODUCTION_CONSUMPTION_OVER_TOLERANCE = (
    'PRODUCTION_CONSUMPTION_OVER_TOLERANCE')
PRODUCTION_MEASUREMENT_REQUIRED = 'PRODUCTION_MEASUREMENT_REQUIRED'
WO_OP_SEQUENCE_VIOLATION = 'WO_OP_SEQUENCE_VIOLATION'

# ---- TM 运输域（2026-11-28 spec-tm-rule-model §3）----
# G1 状态机
TM_APPOINTMENT_STATE_INVALID = 'TM_APPOINTMENT_STATE_INVALID'
TM_HANDOVER_SEQ_INVALID = 'TM_HANDOVER_SEQ_INVALID'
TM_SHIPMENT_STATE_INVALID = 'TM_SHIPMENT_STATE_INVALID'
TM_TRANSFER_STATE_INVALID = 'TM_TRANSFER_STATE_INVALID'
# G2 预约资源
TM_APPOINTMENT_TIME_INVALID = 'TM_APPOINTMENT_TIME_INVALID'
TM_APPOINTMENT_DUPLICATE = 'TM_APPOINTMENT_DUPLICATE'
TM_APPOINTMENT_WINDOW_CONFLICT = 'TM_APPOINTMENT_WINDOW_CONFLICT'
TM_APPOINTMENT_DOC_DUPLICATED = 'TM_APPOINTMENT_DOC_DUPLICATED'
TM_DOCK_CAPACITY_EXCEEDED = 'TM_DOCK_CAPACITY_EXCEEDED'
# G3 装载 / 交接
TM_LOAD_STAGE_INCOMPLETE = 'TM_LOAD_STAGE_INCOMPLETE'
TM_LOAD_SEAL_REQUIRED = 'TM_LOAD_SEAL_REQUIRED'
TM_HANDOVER_DISCREPANCY_INVALID = 'TM_HANDOVER_DISCREPANCY_INVALID'
TM_HANDOVER_DISCREPANCY_TOLERANCE = 'TM_HANDOVER_DISCREPANCY_TOLERANCE'
# G4 组合不相容
TM_LOAD_INCOMPATIBLE = 'TM_LOAD_INCOMPATIBLE'
TM_TEMP_CONTROL_MISMATCH = 'TM_TEMP_CONTROL_MISMATCH'
# G5 寻源 / 配额
TM_CARRIER_NOT_ELIGIBLE = 'TM_CARRIER_NOT_ELIGIBLE'
TM_REBID_THRESHOLD_EXCEEDED = 'TM_REBID_THRESHOLD_EXCEEDED'
TM_QUOTA_SHARE_DEVIATION = 'TM_QUOTA_SHARE_DEVIATION'
# G6 数量 / 金额容差
TM_SHIP_QTY_OVER_TOLERANCE = 'TM_SHIP_QTY_OVER_TOLERANCE'
TM_POD_QTY_DIFF_TOLERANCE = 'TM_POD_QTY_DIFF_TOLERANCE'
TM_FREIGHT_AMOUNT_TOLERANCE = 'TM_FREIGHT_AMOUNT_TOLERANCE'
# G7 变更重算
TM_CHANGE_REPLAN_REQUIRED = 'TM_CHANGE_REPLAN_REQUIRED'
# G8 计费顺序
TM_RATE_SEQUENCE_INVALID = 'TM_RATE_SEQUENCE_INVALID'
TM_MIN_CHARGE_VIOLATED = 'TM_MIN_CHARGE_VIOLATED'
TM_RATE_MISSING = 'TM_RATE_MISSING'
# G9 单证合规
TM_DOC_NOT_PRINTABLE = 'TM_DOC_NOT_PRINTABLE'
# G10 主数据单点校验
TM_CARRIER_PARTY_INVALID = 'TM_CARRIER_PARTY_INVALID'
TM_CARRIER_EXTERNAL_CODE_PRIMARY = 'TM_CARRIER_EXTERNAL_CODE_PRIMARY'
TM_CARRIER_SCAC_DUPLICATE = 'TM_CARRIER_SCAC_DUPLICATE'
TM_CARRIER_MODE_UNSUPPORTED = 'TM_CARRIER_MODE_UNSUPPORTED'
TM_LANE_ENDPOINT_INVALID = 'TM_LANE_ENDPOINT_INVALID'
TM_LANE_MODE_MISMATCH = 'TM_LANE_MODE_MISMATCH'
TM_LANE_DUPLICATE = 'TM_LANE_DUPLICATE'
TM_SERVICE_TRANSIT_INVALID = 'TM_SERVICE_TRANSIT_INVALID'

# ---- WMS 库位 / 容器（2026-11-29 spec-wms-work-execution-impl §15.6）----
#: 库位级混装冲突：复用基础 spec MD-09 既有码，不另造
LOC_MIX_FORBIDDEN = 'LOC_MIX_FORBIDDEN'
#: 库位容量超限（SOT-26 + SOT-27）；与 TM_DOCK_CAPACITY_EXCEEDED 同族不共用
LOC_CAPACITY_EXCEEDED = 'LOC_CAPACITY_EXCEEDED'
#: 容器级混装冲突（mixing_constraint）；与 PACK_SPEC_UOM_MISMATCH 语义不同
PACK_MIXING_VIOLATION = 'PACK_MIXING_VIOLATION'
#: 物料存储条件与目标库位温区不一致（W10，SOT-29 物料温区为权威）
LOC_STORAGE_CONDITION_MISMATCH = 'LOC_STORAGE_CONDITION_MISMATCH'
#: 危险品隔离组冲突（W10 补口）：与混装共用判定原语，但规则码与参数必须
#: 各自绑定，否则 trace 的 rule_key 会指向混装参数，审计聚合串味。
LOC_DG_SEGREGATION_VIOLATION = 'LOC_DG_SEGREGATION_VIOLATION'

#: code -> {rule_key, severity, message}
RULES = {
    WO_RELEASE_MIN_OPERATIONS: {
        'rule_key': control_parameter_key(PARAM_RELEASE_MIN_OPERATIONS),
        'severity': 'block', 'message': '工序数不足，禁止释放'},
    WO_RELEASE_EQUIPMENT_RETIRED: {
        'rule_key': state_machine_key('equipment.lifecycle'),
        'severity': 'block', 'message': '设备已退役/报废，禁止释放'},
    WO_TECO_COUNT_POINT_PENDING: {
        'rule_key': state_machine_key('work_order_operation'),
        'severity': 'block', 'message': '计数点工序未完成，禁止技术完成'},
    CASE_CLOSE_OPEN_WORK_ORDER: {
        'rule_key': state_machine_key('case.close'),
        'severity': 'block', 'message': '存在未关闭的关联工单'},
    CASE_EVIDENCE_REQUIRED: {
        'rule_key': state_machine_key('case.close'),
        'severity': 'block', 'message': '关闭证据不足'},
    CASE_CLOSE_CODE_REQUIRED: {
        'rule_key': state_machine_key('case.close'),
        'severity': 'block', 'message': '关联工单未填写故障码，禁止关闭'},
    WO_ISSUE_NOT_RELEASED: {
        'rule_key': state_machine_key('work_order.release'),
        'severity': 'block', 'message': '工单未释放，禁止领料'},
    WO_COMPONENT_NOT_FOUND: {
        'rule_key': state_machine_key('work_order.release'),
        'severity': 'block', 'message': '组件不属于该工单'},
    WO_ISSUE_QTY_INVALID: {
        'rule_key': state_machine_key('work_order.release'),
        'severity': 'block', 'message': '领料数量必须大于 0'},
    WO_ISSUE_CONFLICT: {
        'rule_key': state_machine_key('work_order.issue'),
        'severity': 'block', 'message': '领料并发冲突，请重试'},
    WO_OVER_ISSUE_REASON: {
        'rule_key': control_parameter_key(PARAM_OVER_ISSUE_TOLERANCE_PCT),
        'severity': 'block', 'message': '超容差领料需填写原因'},
    WO_OVER_ISSUE_APPROVAL_REQUIRED: {
        'rule_key': control_parameter_key(PARAM_OVER_ISSUE_APPROVAL_REQUIRED),
        'severity': 'block', 'message': '超容差领料需审批通过'},
    WO_FAILURE_CODE_REQUIRED: {
        'rule_key': control_parameter_key(PARAM_FAILURE_CODE_ENFORCED),
        'severity': 'block', 'message': '未填写故障码，禁止技术完成'},
    WO_FAILURE_CODE_INVALID: {
        'rule_key': control_parameter_key(PARAM_FAILURE_CODE_ENFORCED),
        'severity': 'block', 'message': '故障码无效或不是叶子节点'},
    WO_RELEASE_SPARE_NOT_RESERVED: {
        'rule_key': control_parameter_key(PARAM_REQUIRE_SPARE_RESERVATION),
        'severity': 'block', 'message': '必填备件未预留，禁止释放'},
    WO_RELEASE_PERMIT_REQUIRED: {
        'rule_key': control_parameter_key(PARAM_ALLOW_PERMIT_BYPASS),
        'severity': 'block', 'message': '缺少有效工作许可，禁止释放'},
    WO_OVER_BUDGET: {
        'rule_key': control_parameter_key(PARAM_BUDGET_CONTROL_MODE),
        'severity': 'warn', 'message': '工单承诺超出预算上限'},
    WO_OVER_BUDGET_APPROVAL_REQUIRED: {
        'rule_key': control_parameter_key(PARAM_BUDGET_CONTROL_MODE),
        'severity': 'block', 'message': '工单承诺超出预算上限，需审批通过'},
    WO_PERMIT_TYPE_REQUIRED: {
        'rule_key': state_machine_key('work_order_permit.record'),
        'severity': 'block', 'message': '许可类型必填'},
    WO_PERMIT_STATUS_INVALID: {
        'rule_key': state_machine_key('work_order_permit.record'),
        'severity': 'block', 'message': '许可状态非法'},
    WO_PERMIT_NOT_FOUND: {
        'rule_key': state_machine_key('work_order_permit.revoke'),
        'severity': 'block', 'message': '工作许可不存在'},
    WO_STATUS_WRITE_FORBIDDEN: {
        'rule_key': state_machine_key('work_order.close'),
        'severity': 'block', 'message': '工单状态必须通过专用命令接口迁移'},
    WO_CLOSE_TASK_PENDING: {
        'rule_key': state_machine_key('work_order.close'),
        'severity': 'block', 'message': '存在未结执行任务，禁止关闭'},
    WO_CLOSE_OPERATION_PENDING: {
        'rule_key': state_machine_key('work_order.close'),
        'severity': 'block', 'message': '存在未结工序，禁止关闭'},
    WO_CLOSE_PERMIT_OPEN: {
        'rule_key': state_machine_key('work_order.close'),
        'severity': 'block', 'message': '工作许可未收口，禁止关闭'},
    WO_CLOSE_MATERIAL_OPEN: {
        'rule_key': state_machine_key('work_order.close'),
        'severity': 'block', 'message': '存在已领未退物料，禁止关闭'},
    WO_CLOSE_RESERVATION_OPEN: {
        'rule_key': state_machine_key('work_order.close'),
        'severity': 'block', 'message': '存在未清库存预留，禁止关闭'},
    WO_CLOSE_COMPLETION_SHORT: {
        'rule_key': state_machine_key('work_order.close'),
        'severity': 'block',
        'message': '生产工单完工入库量不足计划数量，禁止关闭'},
    WO_CANCEL_MATERIAL_OPEN: {
        'rule_key': state_machine_key('work_order.cancel'),
        'severity': 'block', 'message': '存在已领未退物料，禁止取消'},
    WO_CANCEL_REASON_REQUIRED: {
        'rule_key': state_machine_key('work_order.cancel'),
        'severity': 'block', 'message': '取消原因必填'},
    WO_ISSUE_COST_FINALIZED: {
        'rule_key': state_machine_key('work_order.cost'),
        'severity': 'block', 'message': '成本已定稿，禁止领料'},
    WO_ISSUE_STATUS_LOCKED: {
        'rule_key': state_machine_key('work_order.cost'),
        'severity': 'block', 'message': '工单已技术完成/关闭，禁止新增领料'},
    ST_STATE_INVALID: {
        'rule_key': state_machine_key('work_order'),
        'severity': 'block', 'message': '工单状态不允许该迁移'},
    CASE_TRANSITION_INVALID: {
        'rule_key': state_machine_key('case'),
        'severity': 'block', 'message': '案件状态不允许该迁移'},
    CASE_VERIFICATION_REQUIRED: {
        'rule_key': state_machine_key('case.close'),
        'severity': 'block', 'message': '关闭前必须完成效果验证'},
    # ---- P1-1 生产报工 ----
    PRODUCTION_SCRAP_REASON_REQUIRED: {
        'rule_key': state_machine_key('production_task.report'),
        'severity': 'block', 'message': '报废数量 > 0 必须提供报废原因码'},
    PRODUCTION_SCRAP_REASON_INVALID: {
        'rule_key': state_machine_key('production_task.report'),
        'severity': 'block',
        'message': '报废原因码不存在、已停用或不在生产允许范围'},
    PRODUCTION_QUEUE_TIME_BELOW_MIN: {
        'rule_key': state_machine_key('production_task.report'),
        'severity': 'block',
        'message': '工序排队时间小于最小排队时间'},
    PRODUCTION_QUEUE_TIME_EXCEEDED: {
        'rule_key': state_machine_key('production_task.report'),
        'severity': 'block',
        'message': '工序排队时间超过最大排队时间'},
    PRODUCTION_DISPOSITION_REQUIRED: {
        'rule_key': state_machine_key('production_task.report'),
        'severity': 'block', 'message': '有返工/拒收量时必须给出处置方式'},
    PRODUCTION_REWORK_BATCH_REQUIRED: {
        'rule_key': state_machine_key('production_task.report'),
        'severity': 'block', 'message': '处置=返工必须指定回用目标批'},
    PRODUCTION_OUTPUT_ALREADY_REPORTED: {
        'rule_key': state_machine_key('production_task.report'),
        'severity': 'block', 'message': '该产出定义行已报工，不能重复报工'},
    PRODUCTION_OVER_TOLERANCE: {
        'rule_key': control_parameter_key(
            PARAM_PRODUCTION_OVER_TOLERANCE_PCT),
        'severity': 'warn', 'message': '产出超过容差上限'},
    PRODUCTION_UNDER_TOLERANCE: {
        'rule_key': control_parameter_key(
            PARAM_PRODUCTION_UNDER_TOLERANCE_PCT),
        'severity': 'warn', 'message': '产出低于容差下限'},
    PRODUCTION_CONSUMPTION_OVER_TOLERANCE: {
        'rule_key': control_parameter_key(
            PARAM_PRODUCTION_CONSUMPTION_OVER_TOLERANCE_PCT),
        'severity': 'warn', 'message': '倒冲消耗超过容差上限'},
    PRODUCTION_MEASUREMENT_REQUIRED: {
        'rule_key': control_parameter_key(PARAM_PRODUCTION_MEASUREMENT_ENFORCED),
        'severity': 'block', 'message': '工序已绑定检验，报工必须提供采集读数'},
    WO_OP_SEQUENCE_VIOLATION: {
        'rule_key': state_machine_key('work_order_operation.sequence'),
        'severity': 'block', 'message': '前序工序未完成，禁止开工/报工'},
    # ---- TM 运输域 ----
    # G1 状态机
    TM_APPOINTMENT_STATE_INVALID: {
        'rule_key': state_machine_key('transport_appointment'),
        'severity': 'block', 'message': '预约当前状态不允许该动作'},
    TM_HANDOVER_SEQ_INVALID: {
        'rule_key': state_machine_key('transport_handover'),
        'severity': 'block', 'message': '交接序号非法'},
    TM_SHIPMENT_STATE_INVALID: {
        'rule_key': state_machine_key(SHIPMENT),
        'severity': 'block', 'message': '发运单当前状态不允许该动作'},
    TM_TRANSFER_STATE_INVALID: {
        'rule_key': state_machine_key('transfer_shipment'),
        'severity': 'block', 'message': '调拨发运单当前状态不允许该动作'},
    # G2 预约资源
    TM_APPOINTMENT_TIME_INVALID: {
        'rule_key': state_machine_key('transport_appointment'),
        'severity': 'block', 'message': '计划结束早于计划开始'},
    TM_APPOINTMENT_DUPLICATE: {
        'rule_key': state_machine_key('transport_appointment'),
        'severity': 'block', 'message': '预约号已存在'},
    TM_APPOINTMENT_WINDOW_CONFLICT: {
        'rule_key': control_parameter_key(PARAM_TM_APPOINTMENT_CONFLICT_MODE),
        'severity': 'warn', 'message': '同一月台时段重叠预约冲突'},
    TM_APPOINTMENT_DOC_DUPLICATED: {
        'rule_key': control_parameter_key(PARAM_TM_APPOINTMENT_CONFLICT_MODE),
        'severity': 'warn', 'message': '同一单证同类型已存在有效预约'},
    TM_DOCK_CAPACITY_EXCEEDED: {
        'rule_key': control_parameter_key(PARAM_TM_DOCK_CAPACITY_MODE),
        'severity': 'warn', 'message': '月台时段并行预约数超上限'},
    # G3 装载 / 交接
    TM_LOAD_STAGE_INCOMPLETE: {
        'rule_key': state_machine_key('transport_handover'),
        'severity': 'block', 'message': '集货/装车阶段未完成，禁止装车'},
    TM_LOAD_SEAL_REQUIRED: {
        'rule_key': control_parameter_key(PARAM_TM_SEAL_REQUIRED),
        'severity': 'block', 'message': '外协装车必须填写封条号'},
    TM_HANDOVER_DISCREPANCY_INVALID: {
        'rule_key': control_parameter_key(
            PARAM_TM_DISCREPANCY_REASON_REQUIRED),
        'severity': 'block', 'message': '交接差异码不在字典内'},
    TM_HANDOVER_DISCREPANCY_TOLERANCE: {
        'rule_key': control_parameter_key(
            PARAM_TM_DISCREPANCY_TOLERANCE_PCT),
        'severity': 'warn', 'message': '交接差异数量超过容差'},
    # G4 组合不相容
    TM_LOAD_INCOMPATIBLE: {
        'rule_key': control_parameter_key(
            PARAM_TM_INCOMPATIBILITY_ENFORCED),
        'severity': 'block', 'message': '同一载具存在不相容货类'},
    TM_TEMP_CONTROL_MISMATCH: {
        'rule_key': bo_yaml_key(SHIPMENT, 'temp_control_mismatch'),
        'severity': 'block', 'message': '温控要求与载具能力不匹配'},
    # G5 寻源 / 配额
    TM_CARRIER_NOT_ELIGIBLE: {
        'rule_key': sourcing_key('carrier_eligibility'),
        'severity': 'block', 'message': '承运商资质或保险不满足要求'},
    TM_REBID_THRESHOLD_EXCEEDED: {
        'rule_key': control_parameter_key(PARAM_TM_REBID_MAX_ATTEMPTS),
        'severity': 'warn', 'message': '再招标次数超过阈值'},
    TM_QUOTA_SHARE_DEVIATION: {
        'rule_key': sourcing_key('carrier_business_share'),
        'severity': 'warn', 'message': '承运商份额分配偏离目标'},
    # G6 数量 / 金额容差
    TM_SHIP_QTY_OVER_TOLERANCE: {
        'rule_key': control_parameter_key(PARAM_TM_SHIP_OVER_TOLERANCE_PCT),
        'severity': 'block', 'message': '发运量超过剩余可交付量的容差上限'},
    TM_POD_QTY_DIFF_TOLERANCE: {
        'rule_key': control_parameter_key(PARAM_TM_POD_DIFF_TOLERANCE_PCT),
        'severity': 'warn', 'message': '签收数量与发运数量差异超过容差'},
    TM_FREIGHT_AMOUNT_TOLERANCE: {
        'rule_key': control_parameter_key(
            PARAM_TM_FREIGHT_AMOUNT_TOLERANCE_PCT),
        'severity': 'warn', 'message': '运费金额偏离合同费率超过容差'},
    # G7 变更重算
    TM_CHANGE_REPLAN_REQUIRED: {
        'rule_key': control_parameter_key(PARAM_TM_CHANGE_REPLAN_MODE),
        'severity': 'warn', 'message': '单证关键字段已变更，需重跑运输计划'},
    # G8 计费顺序
    TM_RATE_SEQUENCE_INVALID: {
        'rule_key': bo_yaml_key('rate_type', 'sequence'),
        'severity': 'block', 'message': '费率计算顺序非法（附加费先于基价）'},
    TM_MIN_CHARGE_VIOLATED: {
        'rule_key': bo_yaml_key('rate_type', 'lower_limit'),
        'severity': 'warn', 'message': '计算金额低于最低收费'},
    TM_RATE_MISSING: {
        'rule_key': bo_yaml_key('rate_type', 'missing'),
        'severity': 'block', 'message': '无适用费率记录'},
    # G9 单证合规
    TM_DOC_NOT_PRINTABLE: {
        'rule_key': bo_yaml_key(SHIPMENT, 'doc_printable'),
        'severity': 'block', 'message': '单证合规校验未通过，禁止打印'},
    # G10 主数据单点校验
    TM_CARRIER_PARTY_INVALID: {
        'rule_key': bo_yaml_key('carrier', 'party_is_organization'),
        'severity': 'block', 'message': '承运商 party 必须为组织'},
    TM_CARRIER_EXTERNAL_CODE_PRIMARY: {
        'rule_key': bo_yaml_key('carrier', 'external_code_primary'),
        'severity': 'block', 'message': '承运商主标识冲突'},
    TM_CARRIER_SCAC_DUPLICATE: {
        'rule_key': bo_yaml_key('carrier', 'scac_unique'),
        'severity': 'block', 'message': 'SCAC 已存在'},
    TM_CARRIER_MODE_UNSUPPORTED: {
        'rule_key': bo_yaml_key('carrier', 'transport_mode_supported'),
        'severity': 'block', 'message': '承运商未声明该运输方式'},
    TM_LANE_ENDPOINT_INVALID: {
        'rule_key': bo_yaml_key('transport_lane', 'endpoints_valid'),
        'severity': 'block', 'message': '线路端点层级或编码非法'},
    TM_LANE_MODE_MISMATCH: {
        'rule_key': bo_yaml_key('transport_lane', 'service_mode_matches'),
        'severity': 'block', 'message': '线路服务与运输方式不匹配'},
    TM_LANE_DUPLICATE: {
        'rule_key': bo_yaml_key('transport_lane', 'no_duplicate'),
        'severity': 'block', 'message': '运输线路重复'},
    TM_SERVICE_TRANSIT_INVALID: {
        'rule_key': bo_yaml_key('transport_service', 'transit_valid'),
        'severity': 'block', 'message': '时效服务 transit 值非法'},
    # ---- WMS 库位 / 容器 ----
    LOC_MIX_FORBIDDEN: {
        'rule_key': control_parameter_key(PARAM_WMS_LOCATION_MIXING_MODE),
        'severity': 'warn',
        'message': '库位混装约束不允许该物料/批次/组织合位'},
    LOC_CAPACITY_EXCEEDED: {
        'rule_key': control_parameter_key(PARAM_WMS_LOCATION_CAPACITY_MODE),
        'severity': 'warn', 'message': '库位容量超限（HU 数/数量/重量/体积）'},
    PACK_MIXING_VIOLATION: {
        'rule_key': control_parameter_key(PARAM_WMS_MIXING_TRACE_ENABLED),
        'severity': 'warn', 'message': '容器混装约束命中，按维度值拆箱'},
    LOC_STORAGE_CONDITION_MISMATCH: {
        'rule_key': control_parameter_key(PARAM_WMS_STORAGE_CONDITION_MODE),
        'severity': 'warn', 'message': '物料存储条件与目标库位温区不一致'},
    LOC_DG_SEGREGATION_VIOLATION: {
        'rule_key': control_parameter_key(PARAM_WMS_DG_SEGREGATION_MODE),
        'severity': 'warn', 'message': '危险品隔离组冲突，禁止同库位合放'},
}

# ---- 案例服务校验码（错误响应码，非规则判定；仅收口字面量） ----
# 例外：CASE_TRANSITION_INVALID / CASE_VERIFICATION_REQUIRED 及 G3 三个关闭码
# 已登记于上方 RULES，其余仍只作为错误响应码使用。
CASE_NOT_FOUND = 'CASE_NOT_FOUND'
CASE_TYPE_INVALID = 'CASE_TYPE_INVALID'
CASE_TYPE_NOT_FOUND = 'CASE_TYPE_NOT_FOUND'
CASE_TYPE_DISABLED = 'CASE_TYPE_DISABLED'
CASE_QTY_INVALID = 'CASE_QTY_INVALID'
CASE_QTY_EXCEEDED = 'CASE_QTY_EXCEEDED'
CASE_CONFLICT = 'CASE_CONFLICT'
CASE_LINK_INVALID = 'CASE_LINK_INVALID'
CASE_SOURCE_INVALID = 'CASE_SOURCE_INVALID'
CASE_REASON_INVALID = 'CASE_REASON_INVALID'
CASE_LIABILITY_INVALID = 'CASE_LIABILITY_INVALID'
CASE_LIABILITY_REQUIRED = 'CASE_LIABILITY_REQUIRED'
CASE_PARENT_INVALID = 'CASE_PARENT_INVALID'
CASE_DEFECT_INVALID = 'CASE_DEFECT_INVALID'
CASE_NO_REQUIRED = 'CASE_NO_REQUIRED'
CASE_ACTION_NOT_FOUND = 'CASE_ACTION_NOT_FOUND'
CASE_ACTION_NOT_ALLOWED = 'CASE_ACTION_NOT_ALLOWED'
CASE_ACTION_DUPLICATE = 'CASE_ACTION_DUPLICATE'
CASE_ACTION_STATE_INVALID = 'CASE_ACTION_STATE_INVALID'
CASE_APPROVAL_POLICY_MISSING = 'CASE_APPROVAL_POLICY_MISSING'
CASE_APPROVAL_REQUIRED = 'CASE_APPROVAL_REQUIRED'
CASE_LINE_INVALID = 'CASE_LINE_INVALID'
CASE_LINE_REQUIRED = 'CASE_LINE_REQUIRED'
CASE_CLOSE_BLOCKED = 'CASE_CLOSE_BLOCKED'
CASE_EXECUTOR_FAILED = 'CASE_EXECUTOR_FAILED'
CASE_INTERNAL_ERROR = 'CASE_INTERNAL_ERROR'
