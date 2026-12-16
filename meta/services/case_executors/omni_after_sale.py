# -*- coding: utf-8 -*-
"""全渠道售后 Case 动作登记（O-C1 / G-GEN-3）。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md O-C1 / G-GEN-3

口径:
  · 只登记 v585 种子 `case_types.allowed_action_codes` 中的 omni 动作
    （approve / reject / inspect / request_refund / resolve），使 CaseService
    配置 lint（L12 动作必须已注册）通过；
  · 售后编排由 `OmniAfterSaleService` 直接调用领域服务，CaseService 独占
    case 状态；执行器为无副作用空实现，不写任何事实表。
"""
from __future__ import annotations

from meta.core.case_kernel.executors import (
    CaseActionContext,
    CaseActionDef,
    CaseExecutionResult,
    register_case_executor,
    registered_action_codes,
)

CASE_TYPE_CODE = '*'


class _NoopExecutor:
    """售后动作占位执行器（无副作用，状态迁移由 CaseService 独占）。"""

    def __init__(self, action_code: str):
        self.action_code = action_code

    def validate(self, ctx: CaseActionContext) -> None:
        return None

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        return CaseExecutionResult(result={'delegated': True})


DEFINITIONS = (
    CaseActionDef('approve', '审批通过', 'disposition', 'optional',
                  'OMNI_AFTER_SALE:approve'),
    CaseActionDef('reject', '驳回', 'disposition', 'optional',
                  'OMNI_AFTER_SALE:reject'),
    CaseActionDef('inspect', '验货', 'disposition', 'optional',
                  'OMNI_AFTER_SALE:inspect'),
    CaseActionDef('request_refund', '发起退款', 'disposition', 'optional',
                  'OMNI_AFTER_SALE:request_refund'),
    CaseActionDef('resolve', '解决', 'disposition', 'optional',
                  'OMNI_AFTER_SALE:resolve'),
)


def register_omni_after_sale_executors() -> None:
    """幂等登记 omni 售后动作（通配类型）。"""
    present = set(registered_action_codes(CASE_TYPE_CODE))
    for definition in DEFINITIONS:
        if definition.code in present:
            continue
        register_case_executor(
            _NoopExecutor(definition.code), definition, CASE_TYPE_CODE)


register_omni_after_sale_executors()
