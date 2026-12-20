# -*- coding: utf-8 -*-
"""质量议题动作执行器（P0 占位）。

依据: docs/specs/spec-quality-inspection-p0-2026-11-21.md §6.5、§12

P0 只做质量状态联动：检验单已承载处置后果（放行 / 冻结），议题动作
只做追溯记录，不自动过账退货 / 报废 / 返工。这里注册 no-op 执行器，
满足 case_kernel L12「case_types.allowed_action_codes 必须已注册」。
"""

from __future__ import annotations

from typing import Any

from meta.core.case_kernel.executors import (
    EXECUTION_STATUS_EXECUTED,
    CaseActionContext,
    CaseActionDef,
    CaseExecutionResult,
    CaseExecutionError,
    register_case_executor,
)
from meta.services.quality_decision import FAIL_DISPOSITIONS

CASE_TYPE_CODE = 'QUALITY'

#: P2-3（SS-Q09）：动作码与顺序单源 = quality_decision.FAIL_DISPOSITIONS；
#: 本表仅承载展示名与执行分组，新增/改名处置只改真源常量。
_ACTION_LABELS = {
    'use_as_is': ('让步接收', 'disposition', 'optional'),
    'rework': ('返工', 'disposition', 'optional'),
    'scrap': ('报废', 'disposition', 'optional'),
    'return': ('退货', 'disposition', 'optional'),
    'pending_mrb': ('待 MRB', 'disposition', 'optional'),
}

#: (code, name, action_group, qty_mode) —— 由 FAIL_DISPOSITIONS 派生
QUALITY_ACTIONS = tuple(
    (code,) + _ACTION_LABELS[code] for code in FAIL_DISPOSITIONS
)

class _QualityDispositionExecutor:
    """P0 占位执行器：记录动作，不改库存 / 物料状态。"""

    def __init__(self, action_code: str):
        self.action_code = action_code

    def validate(self, ctx: CaseActionContext) -> None:
        return None

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        return CaseExecutionResult(
            status=EXECUTION_STATUS_EXECUTED,
            result={'quality_action': self.action_code, 'actor': ctx.actor},
            side_effects=(),
        )


def ensure_registered(case_type_code: str = CASE_TYPE_CODE) -> None:
    """幂等注册指定案类型的处置动作执行器（默认 QUALITY）。

    B4：WMS_TASK_EXCEPTION 复用同一组 no-op 处置动作；注册表按类型隔离，
    因此按 case_type_code 分别登记。以注册表实际内容判重（而非模块标志），
    避免测试 `clear_registry()` 后标志已置位导致动作丢失。
    """
    from meta.core.case_kernel.executors import registered_action_codes
    present = set(registered_action_codes(case_type_code))
    for code, name, group, qty_mode in QUALITY_ACTIONS:
        if code in present:
            continue
        try:
            register_case_executor(
                _QualityDispositionExecutor(code),
                CaseActionDef(code, name, group, qty_mode, '*:{0}'.format(code)),
                case_type_code=case_type_code)
        except CaseExecutionError as error:  # 已有注册（重复调用 / 测试重载）
            if 'CASE_EXECUTOR_DUPLICATE' not in str(error):
                raise


def registered_actions(case_type_code: str = CASE_TYPE_CODE) -> Any:
    """已注册动作码（诊断 / 测试用）。"""
    from meta.core.case_kernel.executors import registered_action_codes
    return registered_action_codes(case_type_code)
