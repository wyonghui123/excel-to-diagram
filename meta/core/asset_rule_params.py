# -*- coding: utf-8 -*-
"""资产域规则参数 —— 参数码 / 默认值的唯一真源。

迁移（v388 起）与服务层守卫只从本模块取 code 与 default，禁止再写字面量。
新增参数：在此追加一行 + 服务层用 ``typed_default`` 接线 + 配一条播种迁移
（否则只吃代码默认值，用户无法在配置界面调整）。
"""

#: 规则档位取值域：所有 ``*_mode`` 参数共用，服务层禁止再写字面量。
MODE_VALUES = ('off', 'warn', 'block')

PARAM_RELEASE_MIN_OPERATIONS = 'asset.release.min_operations'
PARAM_ALLOW_PERMIT_BYPASS = 'asset.release.allow_permit_bypass'
PARAM_REQUIRE_SPARE_RESERVATION = 'asset.release.require_spare_reservation'
PARAM_OVER_ISSUE_TOLERANCE_PCT = 'asset.issue.over_issue_tolerance_pct'
PARAM_OVER_ISSUE_APPROVAL_REQUIRED = 'asset.issue.over_issue_approval_required'
PARAM_FAILURE_CODE_ENFORCED = 'asset.work_order.failure_code_enforced'
PARAM_CLOSE_EVIDENCE_MIN = 'asset.case.close_evidence_min'
PARAM_BUDGET_CONTROL_MODE = 'asset.budget.control_mode'
PARAM_BUDGET_OVERRUN_TOLERANCE_PCT = 'asset.budget.overrun_tolerance_pct'
PARAM_STRICT_SCHEMA = 'asset.strict_schema'
# ---- 生产作业层（2026-11-28 spec §4）----
PARAM_PRODUCTION_TOLERANCE_MODE = 'asset.production.tolerance_mode'
PARAM_PRODUCTION_OVER_TOLERANCE_PCT = 'asset.production.over_tolerance_pct'
PARAM_PRODUCTION_UNDER_TOLERANCE_PCT = 'asset.production.under_tolerance_pct'
PARAM_PRODUCTION_CONSUMPTION_OVER_TOLERANCE_PCT = (
    'asset.production.consumption_over_tolerance_pct')
PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT = 'asset.production.sequence_enforcement'
PARAM_PRODUCTION_MEASUREMENT_ENFORCED = 'asset.production.measurement_enforced'

# ---- 运输域（2026-11-28 spec-tm-rule-model §4）----
# P0 播种 7 个（P1/P2 消费）
PARAM_TM_APPOINTMENT_CONFLICT_MODE = 'asset.transport.appointment_conflict_mode'
PARAM_TM_APPOINTMENT_WINDOW_MINUTES = 'asset.transport.appointment_window_minutes'
PARAM_TM_SEAL_REQUIRED = 'asset.transport.seal_required'
PARAM_TM_DISCREPANCY_REASON_REQUIRED = (
    'asset.transport.discrepancy_reason_required')
PARAM_TM_DOCK_CAPACITY_MODE = 'asset.transport.dock_capacity_mode'
PARAM_TM_DOCK_CAPACITY_PER_SLOT = 'asset.transport.dock_capacity_per_slot'
PARAM_TM_SHIP_OVER_TOLERANCE_PCT = 'asset.transport.ship_over_tolerance_pct'
# P3 预留 8 个（随数据模型扩展再播种，避免死参数）
PARAM_TM_DISCREPANCY_TOLERANCE_PCT = (
    'asset.transport.discrepancy_tolerance_pct')
PARAM_TM_POD_DIFF_TOLERANCE_PCT = 'asset.transport.pod_diff_tolerance_pct'
PARAM_TM_FREIGHT_AMOUNT_TOLERANCE_PCT = (
    'asset.transport.freight_amount_tolerance_pct')
PARAM_TM_FREIGHT_AMOUNT_TOLERANCE_ABS = (
    'asset.transport.freight_amount_tolerance_abs')
PARAM_TM_REBID_MAX_ATTEMPTS = 'asset.transport.rebid_max_attempts'
PARAM_TM_REBID_AUTO_FALLBACK = 'asset.transport.rebid_auto_fallback'
PARAM_TM_INCOMPATIBILITY_ENFORCED = 'asset.transport.incompatibility_enforced'
PARAM_TM_CHANGE_REPLAN_MODE = 'asset.transport.change_replan_mode'

# ---- WMS 主数据 / 容器（2026-11-29 spec-wms-work-execution-impl §15.6）----
PARAM_WMS_HU_MAX_NESTING_DEPTH = 'asset.wms.hu_max_nesting_depth'
PARAM_WMS_LOCATION_CAPACITY_MODE = 'asset.wms.location_capacity_mode'
PARAM_WMS_LOCATION_MIXING_MODE = 'asset.wms.location_mixing_mode'
PARAM_WMS_MIXING_TRACE_ENABLED = 'asset.wms.mixing_trace_enabled'
PARAM_WMS_DG_SEGREGATION_MODE = 'asset.wms.dg_segregation_mode'
PARAM_WMS_STORAGE_CONDITION_MODE = 'asset.wms.storage_condition_mode'

# ---- 序列号域（2026-12-01 spec-serial-domain §5.3 / M1）----
PARAM_SERIAL_BLANK_ISSUE_MODE = 'asset.serial.blank_issue_mode'
PARAM_SERIAL_STRICT_LOCATION = 'asset.serial.strict_location'
PARAM_SERIAL_ALLOW_ISSUED_OUTBOUND = 'asset.serial.allow_issued_outbound'
PARAM_SERIAL_RETURN_VALIDATE_MODE = 'asset.serial.return_validate_mode'

#: 支持维度分档的参数（2026-11-28 M3-1 接线）：按工单组织 org_id 解析；
#: 备件预留另支持 item_group_id。其余参数只读全局值，传 dims 也不会误命中。
#:   asset.release.min_operations / allow_permit_bypass / require_spare_reservation
#:   asset.work_order.failure_code_enforced
#:   asset.budget.control_mode / overrun_tolerance_pct

#: (code, name, domain, value_type, default_value, description)
PARAMETERS = (
    (PARAM_RELEASE_MIN_OPERATIONS, '工单释放最少工序数', 'procurement', 'int',
     '1', 'G1：释放前工序数下限；0 表示不校验'),
    (PARAM_ALLOW_PERMIT_BYPASS, '无许可放行开关', 'procurement', 'bool',
     'false', 'G4：true 允许无有效许可强制释放，需填写旁路原因'),
    (PARAM_REQUIRE_SPARE_RESERVATION, '释放前备件预留校验', 'demand', 'string',
     'off', 'G4：off/warn/block 三档；block 时必填备件须已预留'),
    (PARAM_OVER_ISSUE_TOLERANCE_PCT, '超领容差%', 'tolerance', 'decimal',
     '0', 'G6：净领料超需求量百分比超过该值时需填原因'),
    (PARAM_OVER_ISSUE_APPROVAL_REQUIRED, '超领需审批', 'tolerance', 'bool',
     'false', 'G6：true 时超容差领料需审批任务通过后才入账'),
    (PARAM_FAILURE_CODE_ENFORCED, '技术完成必须填故障码', 'platform', 'bool',
     'false', '故障码字典 FAILURE_CODE 的强制开关'),
    (PARAM_CLOSE_EVIDENCE_MIN, '关闭最少证据数', 'platform', 'int',
     '1', 'G3：case 关闭要求的最小证据数'),
    (PARAM_BUDGET_CONTROL_MODE, '工单预算控制模式', 'tolerance', 'string',
     'off', 'off/warn/block；block 时超预算需审批覆盖'),
    (PARAM_BUDGET_OVERRUN_TOLERANCE_PCT, '预算超支容差%', 'tolerance', 'decimal',
     '0', '工单累计成本超过预算该百分比后触发告警 / 阻断'),
    (PARAM_STRICT_SCHEMA, '资产域严格 schema 校验', 'platform', 'bool',
     'false', 'true 时 doctor 将字典 / 表漂移视为阻断问题'),
    (PARAM_PRODUCTION_TOLERANCE_MODE, '报工产出容差模式', 'tolerance', 'string',
     'off', 'off/warn/block；warn 落 override 轨迹，block 直接拒绝报工'),
    (PARAM_PRODUCTION_OVER_TOLERANCE_PCT, '报工超产容差%', 'tolerance', 'decimal',
     '0', '累计良品数超应产出量该百分比时按容差模式处理'),
    (PARAM_PRODUCTION_UNDER_TOLERANCE_PCT, '报工欠产容差%', 'tolerance', 'decimal',
     '0', '工序终报时累计良品数低于应产出量该百分比时按容差模式处理'),
    (PARAM_PRODUCTION_CONSUMPTION_OVER_TOLERANCE_PCT, '倒冲超耗容差%',
     'tolerance', 'decimal', '0', '倒冲消耗超 qty_required 该百分比时按容差模式处理'),
    (PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT, '工序顺序守卫', 'platform', 'bool',
     'false', 'true 时前序工序未完成禁止开工当前工序'),
    (PARAM_PRODUCTION_MEASUREMENT_ENFORCED, '工艺参数采集强制', 'platform', 'bool',
     'true', 'true 时工艺参数必填项缺失禁止报工'),
    (PARAM_TM_APPOINTMENT_CONFLICT_MODE, '预约时段冲突模式', 'tolerance', 'string',
     'off', 'off/warn/block；同月台时段重叠或同单证重复预约的处理档位'),
    (PARAM_TM_APPOINTMENT_WINDOW_MINUTES, '预约冲突判定窗口(分钟)', 'tolerance', 'int',
     '0', '冲突判定在预约时段前后各放宽的分钟数，避免相邻预约误判'),
    (PARAM_TM_SEAL_REQUIRED, '外协装车强制封条', 'platform', 'bool',
     'true', 'true 时外协装车（carrier_ownership=external）必须填写封条号'),
    (PARAM_TM_DISCREPANCY_REASON_REQUIRED, '交接差异码强制', 'platform', 'bool',
     'true', 'true 时交接差异码必须是字典内的合法值'),
    (PARAM_TM_DOCK_CAPACITY_MODE, '月台并行容量模式', 'tolerance', 'string',
     'off', 'off/warn/block；时段内并行预约数超过上限时的处理档位'),
    (PARAM_TM_DOCK_CAPACITY_PER_SLOT, '月台时段并行预约上限', 'tolerance', 'int',
     '0', '同一月台同一时段允许的并行预约数上限；0 表示不限制'),
    (PARAM_TM_SHIP_OVER_TOLERANCE_PCT, '发运超发容差%', 'tolerance', 'decimal',
     '0', '发运量超剩余可交付量的容差百分比；0 表示硬拦（维持现状）'),
    (PARAM_TM_DISCREPANCY_TOLERANCE_PCT, '交接差异容差%', 'tolerance', 'decimal',
     '0', '交接差异数量占计划量百分比上限；依赖 discrepancy_qty 列（P3）'),
    (PARAM_TM_POD_DIFF_TOLERANCE_PCT, '签收差异容差%', 'tolerance', 'decimal',
     '0', '签收数量与发运数量差异百分比上限；依赖 received_qty 列（P3）'),
    (PARAM_TM_FREIGHT_AMOUNT_TOLERANCE_PCT, '运费金额容差%', 'tolerance', 'decimal',
     '0', '运费单金额偏离合同费率的百分比上限；依赖 freight_order（P3）'),
    (PARAM_TM_FREIGHT_AMOUNT_TOLERANCE_ABS, '运费金额容差(绝对值)', 'tolerance',
     'decimal', '0', '运费金额偏离的绝对额上限，与百分比容差任一超限即触发（P3）'),
    (PARAM_TM_REBID_MAX_ATTEMPTS, '再招标最多次数', 'platform', 'int',
     '0', '再招标次数上限；0 表示不限制（P3）'),
    (PARAM_TM_REBID_AUTO_FALLBACK, '再招标自动降级', 'platform', 'bool',
     'false', 'true 时超阈值自动改投次优承运商（P3）'),
    (PARAM_TM_INCOMPATIBILITY_ENFORCED, '装载不相容强制校验', 'platform', 'bool',
     'false', 'true 时同一载具存在不相容货类对即拦截装车（P3）'),
    (PARAM_TM_CHANGE_REPLAN_MODE, '变更重算模式', 'platform', 'string',
     'off', 'off/warn/block；单证关键字段变更后未重跑计划时的处理档位（P3）'),
    (PARAM_WMS_HU_MAX_NESTING_DEPTH, '容器嵌套深度上限', 'platform', 'int',
     '8', 'HU 祖先链最大层数（含直接父级）；超出拒绝写入（W3 守卫）'),
    (PARAM_WMS_LOCATION_CAPACITY_MODE, '库位容量校验模式', 'tolerance', 'string',
     'off', 'off/warn/block；上限取 location_class.max_*，占用按 SOT-27 派生'),
    (PARAM_WMS_LOCATION_MIXING_MODE, '库位混装校验模式', 'tolerance', 'string',
     'off', 'off/warn/block；库位级 allow_mixed_* 约束的处理档位'),
    (PARAM_WMS_MIXING_TRACE_ENABLED, '混装判定写轨迹', 'platform', 'bool',
     'false', 'true 时混装命中写 rule_traces（只记约束，不记产出 HU）'),
    (PARAM_WMS_DG_SEGREGATION_MODE, '危险品隔离组校验模式', 'tolerance', 'string',
     'off', 'off/warn/block；同库位不同 segregation_group 混放的判定档位'),
    (PARAM_WMS_STORAGE_CONDITION_MODE, '库位温区校验模式', 'tolerance', 'string',
     'off', 'off/warn/block；物料温区与目标库位 class 温区不一致的判定档位'),
    (PARAM_SERIAL_BLANK_ISSUE_MODE, '零号发运门禁模式', 'tolerance', 'string',
     'block', 'off/warn/block；序列化物料发运行未录足序列号时的处理档位'),
    (PARAM_SERIAL_STRICT_LOCATION, '发运序列库位强校验', 'platform', 'bool',
     'false', 'true 时序列号库位与出库库位不一致直接拒绝'),
    (PARAM_SERIAL_ALLOW_ISSUED_OUTBOUND, '已领用序列号允许发运', 'platform', 'bool',
     'false', 'true 时 issued 状态序列号可再次发运（默认仅 in_stores 可发）'),
    (PARAM_SERIAL_RETURN_VALIDATE_MODE, '退货序列校验模式', 'tolerance', 'string',
     'warn', 'off/warn/block；按原发运序列校验销售退货，命中/未命中均写 trace'),
)

#: 已废弃参数：v388 建立后确认无消费方，迁移时清理
LEGACY_PARAM_CODES = (
    'asset.release.allow_without_permit',
    'asset.forecast.window_days',
    'asset.forecast.batch_size',
    'asset.alert.silence_minutes',
)


def _entry(code):
    """按参数码取 PARAMETERS 行；未注册抛 KeyError。"""
    for item in PARAMETERS:
        if item[0] == code:
            return item
    raise KeyError(code)


def default_of(code):
    """按参数码取默认值字符串；未注册时抛 KeyError。"""
    return _entry(code)[4]


_TRUE_VALUES = ('true', '1', 'yes', 'on')
_FALSE_VALUES = ('false', '0', 'no', 'off')


def typed_default(code):
    """按 value_type 把 default_value 转成代码可直接使用的类型。

    未知参数码抛 KeyError；未知 value_type / 非法布尔字面量直接抛错，
    不静默回退（配置错误必须暴露）。
    """
    item = _entry(code)
    value_type, raw = item[3], str(item[4]).strip()
    if value_type == 'int':
        return int(raw)
    if value_type == 'decimal':
        return float(raw)
    if value_type == 'bool':
        lowered = raw.lower()
        if lowered in _TRUE_VALUES:
            return True
        if lowered in _FALSE_VALUES:
            return False
        raise ValueError('%s 的默认值不是合法布尔: %r' % (code, raw))
    if value_type == 'string':
        return raw
    raise ValueError('%s 的 value_type 未知: %r' % (code, value_type))
