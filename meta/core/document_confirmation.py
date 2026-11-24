# -*- coding: utf-8 -*-
"""[A 2026-11-24] 单据确认/过账骨架。

服务层各写一套「幂等回放 → 状态闸门 → 预检 → 事务（领域写入 → CAS 状态 → 事务内后置）
→ 提交后副作用」，顺序与语义靠记忆维持。本模块把这条固定顺序收敛为一处，
服务只提供领域钩子：

    outcome = Confirmation(
        ds=self.ds, record_id=adjustment_id, to_status=STATUS_POSTED,
        load=lambda: self._load(adjustment_id),
        replay=lambda row: {...},                  # 已过账 → 幂等回执
        precheck=lambda row: {...},                # 事务外预检，返回值作为 context
        work=lambda row, ctx: self.posting.post(...),
        apply_status=lambda row, context: ...,     # 缺省用 TransitionService CAS
        after_write=lambda row, result: ...,       # 事务内、状态写完之后
        after_commit=lambda row, result: ...,      # 事务提交后（审计/事件）
    ).run()

边界（有意不接管）：视图对象的 `write_anchor`、确认来源分支路由与跨单据编排，
仍由各服务负责（见 spec-bo-generalization-p4 §G-C）。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Mapping, Optional, Sequence

logger = logging.getLogger(__name__)

#: 缺省错误构造：服务可传 `error=` 换成自己的领域异常（保留错误码/字段）。
ErrorFactory = Callable[[str, str], Exception]
_EMPTY = object()


class ConfirmationStateError(Exception):
    """确认动作的状态前提不成立（缺省异常类型）。"""

    def __init__(self, message: str, current: str = '') -> None:
        super().__init__(message)
        self.current = current


@dataclass(frozen=True)
class ConfirmationOutcome:
    """确认结果：`row` 为读取时快照，`work` 为领域钩子返回值。"""

    row: Mapping[str, Any]
    work: Any = None
    replayed: bool = False
    payload: Dict[str, Any] = field(default_factory=dict)


def _text(value: Any) -> str:
    return '' if value is None else str(value)


class Confirmation:
    """按固定顺序执行一次确认；钩子缺省即跳过对应步骤。"""

    def __init__(
        self,
        ds: Any,
        record_id: Any,
        to_status: str,
        load: Callable[[], Mapping[str, Any]],
        *,
        status_field: str = 'status',
        from_status: Optional[Sequence[str]] = None,
        replay: Optional[Callable[[Mapping], Dict[str, Any]]] = None,
        precheck: Optional[Callable[[Mapping], Any]] = None,
        work: Optional[Callable[[Mapping, Any], Any]] = None,
        apply_status: Optional[Callable[[Mapping, Any], None]] = None,
        after_write: Optional[Callable[[Mapping, Any], None]] = None,
        after_commit: Optional[Callable[[Mapping, Any], None]] = None,
        object_type: Optional[str] = None,
        table: Optional[str] = None,
        action: str = 'post',
        extra_sets: Optional[Mapping[str, Any]] = None,
        error: Optional[ErrorFactory] = None,
        conflict_error: Optional[Callable[[Exception, str], Exception]] = None,
    ) -> None:
        self.ds = ds
        self.record_id = record_id
        self.to_status = _text(to_status)
        self.load = load
        self.status_field = status_field
        self.from_status = tuple(from_status) if from_status else None
        self.replay = replay
        self.precheck = precheck
        self.work = work
        self.apply_status = apply_status
        self.after_write = after_write
        self.after_commit = after_commit
        self.object_type = object_type
        self.table = table
        self.action = action
        self.extra_sets = dict(extra_sets or {})
        self.error: ErrorFactory = error or (
            lambda message, current: ConfirmationStateError(message, current))
        self.conflict_error = conflict_error

    # ------------------------------------------------------------------ 主流程
    def run(self) -> ConfirmationOutcome:
        row = self.load()
        current = _text(row.get(self.status_field))

        if current == self.to_status:
            if self.replay is None:
                raise self.error(
                    '单据已是状态 {0}，不能重复确认'.format(self.to_status), current)
            return ConfirmationOutcome(
                row=row, replayed=True, payload=dict(self.replay(row)))

        if self.from_status is not None and current not in self.from_status:
            raise self.error(
                '当前状态 {0} 不允许该动作（只接受 {1}）'.format(
                    current or '空', '/'.join(self.from_status)),
                current)

        context = self.precheck(row) if self.precheck else None
        with self.ds.transaction():
            result = self.work(row, context) if self.work else None
            if self.apply_status is not None:
                self.apply_status(row, context)
            elif self.object_type and self.table:
                self._transition(row, current)
            if self.after_write is not None:
                self.after_write(row, result)

        if self.after_commit is not None:
            self.after_commit(row, result)
        return ConfirmationOutcome(row=row, work=result)

    # -------------------------------------------------------------- 缺省状态写
    def _transition(self, row: Mapping, current: str) -> None:
        """缺省 CAS：TransitionService.apply（guard → from_state 校验 → 更新）。"""
        from meta.core.transition_service import TransitionConflict, TransitionService

        try:
            TransitionService(self.ds, self.object_type, self.table).apply(
                self.action, self.record_id, from_state=current,
                to_state=self.to_status, extra_sets=self.extra_sets)
        except TransitionConflict as error:
            if self.conflict_error is not None:
                raise self.conflict_error(error, current) from error
            raise self.error(str(error), current) from error
