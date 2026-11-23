# -*- coding: utf-8 -*-
"""[P4-0 2026-11-23] 统一状态写入入口（spec-bo-generalization-p4 §5 G1）。

替代各服务里手写的 `_apply_status` / `_apply_transition` 包装，固定顺序：

    ① 读当前状态（同一事务）——调用方不再传 from_state
    ② guard（声明中存在 (from, action)）
    ③ CAS（状态 + 时间戳 + extra_fields）
    ④ effects（事件投递由 TransitionService 统一完成）
    ⑤ error_factory 映射为各域既有错误码

目标状态只来自 YAML `transitions:` 声明，调用方不可覆盖（单一事实源）。
`dry_run=True` 只返回执行计划，不落库，供 UI 确认与一致性测试使用。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, Optional

from meta.core.transition_service import (
    CODE_RECORD_NOT_FOUND,
    TransitionConflict,
    TransitionService,
)


def _status_of(data_source, table: str, status_column: str, record_id: Any) -> Any:
    """读当前状态；兼容 DataSource（query）与裸连接（execute）。"""
    sql = 'SELECT {0} FROM {1} WHERE id = ?'.format(status_column, table)
    query = getattr(data_source, 'query', None)
    if callable(query):
        rows = query(sql, [record_id])
        if rows:
            row = rows[0]
            return row.get(status_column) if isinstance(row, dict) else row[0]
    else:
        cursor = data_source.execute(sql, [record_id])
        row = cursor.fetchone()
        if row:
            if isinstance(row, dict):
                return row.get(status_column)
            return row[0]
    raise TransitionConflict(
        '记录不存在: {0}#{1}'.format(table, record_id),
        code=CODE_RECORD_NOT_FOUND)


def apply_state(data_source, object_type: str, table: str, action: str,
                record_id: Any, *,
                extra_fields: Optional[Dict[str, Any]] = None,
                effects: Iterable[Callable[[], Any]] = (),
                error_factory: Optional[Callable[[TransitionConflict], Exception]] = None,
                status_column: str = 'status',
                updated_at_column: Optional[str] = 'updated_at',
                dry_run: bool = False) -> Dict[str, Any]:
    """按声明执行一次状态迁移；返回执行计划 / 迁移结果。"""
    service = TransitionService(
        data_source, object_type, table,
        status_column=status_column, updated_at_column=updated_at_column)

    try:
        from_state = _status_of(data_source, table, status_column, record_id)
        transition = service.resolve(action, from_state)
        if transition is None:
            raise TransitionConflict(
                '{0} 未声明 transitions，无法执行 {1}'.format(object_type, action),
                action=action, from_state=from_state)
        if dry_run:
            return {
                'object_type': object_type,
                'id': record_id,
                'action': action,
                'from_state': '' if from_state is None else str(from_state),
                'to_state': transition.to_state,
                'extra_fields': dict(extra_fields or {}),
                'dry_run': True,
            }
        return service.apply(action, record_id, from_state=from_state,
                             extra_sets=extra_fields, effects=effects)
    except TransitionConflict as exc:
        if error_factory is not None:
            raise error_factory(exc)
        raise


__all__ = ['apply_state']
