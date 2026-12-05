# -*- coding: utf-8 -*-
"""[状态投影 2026-11-27] 领域状态归约函数 + 投影定义注册。

归约算法保留在 Python（不在 YAML 写表达式），投影的表/字段映射集中在此声明。
导入本模块即完成注册；调用方 ``apply_projection`` 前需确保本模块已加载。
"""
from __future__ import annotations

from typing import Any, Sequence

from meta.core.status_projection import register_projection, register_reducer
from meta.core.work_order_status import (
    OPERATION_STATUS_CANCELLED,
    OPERATION_STATUS_COMPLETED,
    OPERATION_STATUS_PENDING,
    OPERATION_STATUS_RUNNING,
)

# ── 工序状态：task 状态集合 → work_order_operations.status ──────────────
_ACTIVE = frozenset({'claimed', 'in_progress', 'blocked', 'waiting_approval'})
_DONE = frozenset({'done', 'skipped'})
_CANCELLED = frozenset({'cancelled', 'dead'})


@register_reducer('operation_status')
def _reduce_operation_status(statuses: Sequence[str]) -> str:
    """D-6 口径：无任务 pending；任一执行中 running；全完成 completed；全取消 cancelled。"""
    values = [str(item or '') for item in statuses]
    if not values:
        return OPERATION_STATUS_PENDING
    if any(value in _ACTIVE for value in values):
        return OPERATION_STATUS_RUNNING
    if all(value in _DONE for value in values) and 'done' in values:
        return OPERATION_STATUS_COMPLETED
    if all(value in _CANCELLED for value in values):
        return OPERATION_STATUS_CANCELLED
    return OPERATION_STATUS_PENDING


# ── 批次质量状态：serial 状态集合 → batches.quality_status ──────────────
@register_reducer('quality_status')
def _reduce_quality_status(statuses: Sequence[str]) -> str:
    """任一 blocked→blocked；否则任一 inspection→inspection；否则 unrestricted。"""
    values = {str(item or 'unrestricted') for item in statuses}
    if 'blocked' in values:
        return 'blocked'
    if 'inspection' in values:
        return 'inspection'
    return 'unrestricted'


# ── 投影定义（表/字段映射） ─────────────────────────────────────────────
register_projection('work_order_operation_status', {
    'parent_table': 'work_order_operations',
    'parent_id_col': 'id',
    'parent_status_col': 'status',
    'child_table': 'tasks',
    'child_status_col': 'status',
    'child_link_col': 'line_refs',
    'link_mode': 'json',
    'reducer': 'operation_status',
    'updated_at_col': 'updated_at',
    # S11：服务任务只带 doc_ref（无 line_refs）时也回写工序状态
    'child_doc_ref_col': 'doc_ref_id',
    'child_doc_ref_type_col': 'doc_ref_type',
    'child_doc_ref_type': 'work_order_operation',
})


# ── 批次质量汇总 guard：批次自身有未完结批次级检验时不覆盖父状态 ──────
_OPEN_INSPECTION_STATUSES = ('pending', 'in_progress')


def _batch_has_open_inspection(conn: Any, batch_id: Any) -> bool:
    """批次存在未完结的批次级检验（serial_id 为空）时，汇总只算不写。"""
    cursor = conn.execute(
        'SELECT 1 FROM inspections WHERE batch_id=? AND serial_id IS NULL '
        'AND status IN (?, ?) LIMIT 1',
        (batch_id,) + _OPEN_INSPECTION_STATUSES)
    return cursor.fetchone() is not None


register_projection('batch_quality_status', {
    'parent_table': 'batches',
    'parent_id_col': 'id',
    'parent_status_col': 'quality_status',
    'child_table': 'serial_numbers',
    'child_status_col': 'quality_status',
    'child_link_col': 'batch_id',
    'link_mode': 'fk',
    'reducer': 'quality_status',
    'guard': _batch_has_open_inspection,
})
