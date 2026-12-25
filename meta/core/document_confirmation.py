# -*- coding: utf-8 -*-
"""[A 2026-11-24][DTBO-11 2026-12-25] 单据确认骨架（已降级为委托门面）。

原 5 段顺序（幂等回放 → 状态闸门 → 预检 → 事务（领域写入 → CAS 状态 → 事务内后置）
→ 提交后副作用）已迁入 `DocumentLifecycleService.run_confirmation`，
本模块仅保留构造签名与返回结构，内部转调统一管线，不再持有任何步骤顺序实现。

    outcome = Confirmation(
        ds=self.ds, record_id=adjustment_id, to_status=STATUS_POSTED,
        load=lambda: self._load(adjustment_id),
        replay=lambda row: {...},                  # 已过账 → 幂等回执
        precheck=lambda row: {...},                # 事务外预检，返回值作为 context
        work=lambda row, ctx: self.posting.post_entries(...),
        apply_status=lambda row, context: ...,     # 缺省用 TransitionService CAS
        after_write=lambda row, result: ...,       # 事务内、状态写完之后
        after_commit=lambda row, result: ...,      # 事务提交后（审计/事件）
    ).run()

调用方白名单（只减不增）登记在 `meta/config/domain_tx_bo_governance.yaml`
`confirmation.legacy_services`；禁止新增调用方，新单据直接使用
`DocumentLifecycleService` + `LifecycleHooks`。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Mapping, Optional, Sequence

from meta.core.coercion import as_text
from meta.core.document_lifecycle import (
    ConfirmationOutcome,
    ConfirmationSpec,
    ConfirmationStateError,
    DocumentLifecycleService,
)

#: 缺省错误构造：服务可传 `error=` 换成自己的领域异常（保留错误码/字段）。
ErrorFactory = Callable[[str, str], Exception]


class Confirmation:
    """按固定顺序执行一次确认（委托 `DocumentLifecycleService` 单源管线）。"""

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
        self.to_status = as_text(to_status)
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

    def spec(self) -> ConfirmationSpec:
        return ConfirmationSpec(
            record_id=self.record_id,
            to_status=self.to_status,
            load=self.load,
            status_field=self.status_field,
            from_status=self.from_status,
            replay=self.replay,
            precheck=self.precheck,
            work=self.work,
            apply_status=self.apply_status,
            after_write=self.after_write,
            after_commit=self.after_commit,
            object_type=self.object_type,
            table=self.table,
            action=self.action,
            extra_sets=self.extra_sets,
            error=self.error,
            conflict_error=self.conflict_error,
        )

    def run(self) -> ConfirmationOutcome:
        return DocumentLifecycleService(self.ds).run_confirmation(self.spec())


__all__ = [
    'Confirmation',
    'ConfirmationOutcome',
    'ConfirmationStateError',
    'ErrorFactory',
]
