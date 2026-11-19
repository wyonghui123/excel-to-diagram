# -*- coding: utf-8 -*-
"""迁移适配器协议与数据类（spec §9.3.2 / FR-011 / FR-016）。

设计约束:
  · 适配器只编排既有模块，不实现调度/重试/状态机；
  · 内核只认协议，不出现按 `kind` 的业务分支；
  · `MigrationPlan.plan_hash` 由内核统一计算（见 `kernel.compute_plan_hash`），
    适配器不需要自己维护哈希。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Protocol, runtime_checkable


@dataclass
class MigrationStep:
    """计划中的一步（对象级执行单元，FR-014）。"""

    object: str
    action: str
    depends_on: List[str] = field(default_factory=list)
    reason: str = ''
    destructive: bool = False
    params: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'object': self.object,
            'action': self.action,
            'depends_on': list(self.depends_on or []),
            'reason': self.reason,
            'destructive': bool(self.destructive),
            'params': dict(self.params or {}),
        }


@dataclass
class MigrationPlan:
    """一次迁移计划。`plan_hash` 覆盖 kind + target + steps。"""

    kind: str
    target: str
    steps: List[MigrationStep] = field(default_factory=list)
    plan_hash: str = ''
    artifacts: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = ''

    def step_dicts(self) -> List[Dict[str, Any]]:
        return [s.to_dict() if hasattr(s, 'to_dict') else dict(s)
                for s in (self.steps or [])]

    def to_dict(self) -> Dict[str, Any]:
        return {
            'kind': self.kind,
            'target': self.target,
            'steps': self.step_dicts(),
            'plan_hash': self.plan_hash,
            'artifacts': list(self.artifacts or []),
            'created_at': self.created_at,
        }


@dataclass
class StepResult:
    """单步执行结果。`error_code` 已定义错误码；`skipped` 用 `SKIPPED` 表达。"""

    step: Any
    ok: bool = True
    affected: int = 0
    error_code: str = ''
    message: str = ''

    def to_dict(self) -> Dict[str, Any]:
        step = self.step
        if hasattr(step, 'to_dict'):
            step = step.to_dict()
        return {
            'step': step,
            'ok': bool(self.ok),
            'affected': int(self.affected or 0),
            'error_code': self.error_code or '',
            'message': self.message or '',
        }


#: `by_object[]` 行的统一键（FR-011）；三轨 verify/simulate 同构。
BY_OBJECT_KEYS = ('object', 'total', 'ok', 'failed', 'skipped')


def normalize_by_object(rows) -> List[Dict[str, Any]]:
    """补齐 `by_object[]` 的统一键，保留各轨额外字段（如 valid/pending）。"""
    normalized: List[Dict[str, Any]] = []
    for raw in rows or []:
        row = dict(raw) if isinstance(raw, dict) else {'object': str(raw)}
        for key in BY_OBJECT_KEYS:
            if key not in row:
                row[key] = '' if key == 'object' else 0
            elif key != 'object':
                row[key] = int(row[key] or 0)
        normalized.append(row)
    return normalized


@dataclass
class VerificationReport:
    """统一对账输出（FR-011）。

    三轨 verify/simulate 必须同构: `ok / checked / by_object / mismatches /
    partial`；字段缺省值保证向后兼容（历史适配器可只传 `ok`）。
    """

    ok: bool = True
    checked: int = 0
    by_object: List[Dict[str, Any]] = field(default_factory=list)
    mismatches: List[Any] = field(default_factory=list)
    partial: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            'ok': bool(self.ok),
            'checked': int(self.checked or 0),
            'by_object': normalize_by_object(self.by_object),
            'mismatches': list(self.mismatches or []),
            'partial': bool(self.partial),
        }


@runtime_checkable
class MigrationAdapter(Protocol):
    """迁移适配器（五方法）。`simulate` 仅 Data 轨提供。"""

    kind: str

    def plan(self, ctx, params: dict) -> MigrationPlan:
        """只读生成计划；不得产生任何写入。"""

    def simulate(self, ctx, plan: MigrationPlan) -> VerificationReport:
        """预演（不写业务表）；不支持的轨道 MUST 抛 MODE_NOT_ALLOWED。"""

    def apply(self, ctx, plan: MigrationPlan) -> List[StepResult]:
        """按计划执行。"""

    def verify(self, ctx, plan: MigrationPlan) -> VerificationReport:
        """对账。"""

    def rollback(self, ctx, plan: MigrationPlan) -> List[StepResult]:
        """回滚。"""
