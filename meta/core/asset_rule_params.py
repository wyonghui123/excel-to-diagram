# -*- coding: utf-8 -*-
"""资产域规则参数 —— 参数码 / 默认值的唯一真源。

迁移（v388）与服务层守卫只从本模块取 code 与 default，禁止再写字面量。
新增参数：在此追加一行 + 在服务层接线，不需要新的参数迁移。
"""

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
)

#: 已废弃参数：v388 建立后确认无消费方，迁移时清理
LEGACY_PARAM_CODES = (
    'asset.release.allow_without_permit',
    'asset.forecast.window_days',
    'asset.forecast.batch_size',
    'asset.alert.silence_minutes',
)


def default_of(code):
    """按参数码取默认值；未注册时抛 KeyError。"""
    for item in PARAMETERS:
        if item[0] == code:
            return item[4]
    raise KeyError(code)
