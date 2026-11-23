# -*- coding: utf-8 -*-
"""[P4-0 2026-11-23] 统一状态写入入口（spec-bo-generalization-p4 §5 G1）。

替代各服务里手写的 `_apply_status` / `_apply_transition` 包装，固定顺序：

    ① 读当前状态（同一事务）——调用方不再传 from_state
    ② guard（声明中存在 (from, action)）
    ③ 声明式门控 gate + 状态原因码（[P4-2] T1/T2）
    ④ CAS（状态 + 时间戳 + extra_fields）
    ⑤ effects（按声明顺序执行；event 由 TransitionService 统一投递）
    ⑥ error_factory 映射为各域既有错误码

目标状态只来自 YAML `transitions:` 声明，调用方不可覆盖（单一事实源）。
`dry_run=True` 只返回执行计划，不落库、不执行 effects，供 UI 确认与一致性测试使用。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Iterable, Mapping, Optional

from meta.core import effects_loader
from meta.core.transition_service import (
    CODE_RECORD_NOT_FOUND,
    TransitionConflict,
    TransitionService,
)

logger = logging.getLogger(__name__)

#: 门控不满足（声明式条件拒绝本次迁移）
CODE_GATE_FAILED = 'E_TRANSITION_GATE_FAILED'
#: 声明了 reason_required 但未给出原因码
CODE_REASON_REQUIRED = 'E_REASON_REQUIRED'
#: 原因码不在声明的 reason_codes 取值域内
CODE_REASON_INVALID = 'E_REASON_INVALID'
#: effect 声明为 enforced 但平台没有对应执行器
CODE_EFFECT_NOT_IMPLEMENTED = 'E_EFFECT_NOT_IMPLEMENTED'


def _fetch_row(data_source, table: str, columns: Iterable[str],
               record_id: Any) -> Dict[str, Any]:
    """在同一事务内读取所需列；记录不存在抛 CODE_RECORD_NOT_FOUND。"""
    selected = list(dict.fromkeys(columns))
    sql = 'SELECT {0} FROM {1} WHERE id = ?'.format(', '.join(selected), table)
    row: Optional[Mapping[str, Any]] = None
    query = getattr(data_source, 'query', None)
    if callable(query):
        rows = query(sql, [record_id])
        if rows:
            row = rows[0]
    else:
        cursor = data_source.execute(sql, [record_id])
        fetched = cursor.fetchone()
        if fetched:
            names = [item[0] for item in (cursor.description or [])]
            row = dict(zip(names, fetched)) if names else None
    if row is None:
        raise TransitionConflict(
            '记录不存在: {0}#{1}'.format(table, record_id),
            code=CODE_RECORD_NOT_FOUND)
    if isinstance(row, Mapping):
        return dict(row)
    return dict(zip(selected, row))


def _gate_failure(gate, row: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """返回第一个不满足的门控条件；全部满足返回 None。"""
    for condition in gate or ():
        field = condition['field']
        op = condition['op']
        value = condition['value']
        actual = row.get(field)
        if op == 'eq' and actual != value:
            return condition
        if op == 'ne' and actual == value:
            return condition
        if op == 'in' and actual not in (value or ()):
            return condition
        if op == 'not_in' and actual in (value or ()):
            return condition
        if op == 'is_null' and actual not in (None, ''):
            return condition
        if op == 'not_null' and actual in (None, ''):
            return condition
    return None


def _resolve_effects(transition, effect_handlers: Optional[Mapping[str, Callable]],
                     extra_effects: Iterable[Callable[[], Any]]) -> list:
    """按声明顺序解析 effect 执行器；enforced 却缺执行器时拒绝（防静默失效）。"""
    scheduled = list(extra_effects or ())
    for name in transition.effects if transition else ():
        if name == 'event':
            # 由 TransitionService 统一写入 outbox，无需额外执行器
            continue
        handler = (effect_handlers or {}).get(name)
        if handler is not None:
            scheduled.append(handler)
        elif effects_loader.is_enforced(name):
            raise TransitionConflict(
                'effect {0} 声明为 enforced 但缺少执行器'.format(name),
                code=CODE_EFFECT_NOT_IMPLEMENTED)
        else:
            logger.debug('[apply_state] effect %s 仅声明未实现，跳过执行', name)
    return scheduled


def apply_state(data_source, object_type: str, table: str, action: str,
                record_id: Any, *,
                extra_fields: Optional[Dict[str, Any]] = None,
                effects: Iterable[Callable[[], Any]] = (),
                effect_handlers: Optional[Mapping[str, Callable]] = None,
                reason_code: Optional[str] = None,
                error_factory: Optional[Callable[[TransitionConflict], Exception]] = None,
                status_column: str = 'status',
                updated_at_column: Optional[str] = 'updated_at',
                dry_run: bool = False) -> Dict[str, Any]:
    """按声明执行一次状态迁移；返回执行计划 / 迁移结果。"""
    service = TransitionService(
        data_source, object_type, table,
        status_column=status_column, updated_at_column=updated_at_column)

    try:
        # 先读当前状态，再按 action + 状态解析声明
        row = _fetch_row(data_source, table, [status_column], record_id)
        from_state = row.get(status_column)
        transition = service.resolve(action, from_state)
        if transition is None:
            raise TransitionConflict(
                '{0} 未声明 transitions，无法执行 {1}'.format(object_type, action),
                action=action, from_state=from_state)

        # [P4-2 T2] 声明式门控：条件字段需再读一次（同事务，开销可忽略）
        if transition.gate:
            gate_fields = [condition['field'] for condition in transition.gate]
            row = _fetch_row(data_source, table,
                             [status_column] + gate_fields, record_id)
            failed = _gate_failure(transition.gate, row)
            if failed is not None:
                raise TransitionConflict(
                    '门控未满足: {0} {1} {2!r}（实际 {3!r}）'.format(
                        failed['field'], failed['op'], failed['value'],
                        row.get(failed['field'])),
                    action=action, from_state=from_state,
                    code=CODE_GATE_FAILED)

        # [P4-2 T1] 状态原因码：声明了原因必须给出且落在取值域内
        if transition.reason_required:
            if reason_code in (None, ''):
                raise TransitionConflict(
                    '动作 {0} 需要状态原因码'.format(action),
                    code=CODE_REASON_REQUIRED, action=action,
                    from_state=from_state)
            if transition.reason_codes and str(reason_code) not in transition.reason_codes:
                raise TransitionConflict(
                    '原因码 {0!r} 不在声明取值域内'.format(reason_code),
                    code=CODE_REASON_INVALID, action=action,
                    from_state=from_state)

        # [P4-2 T7] dry_run 只返回计划：不 CAS、不执行 effects、不投递事件
        if dry_run:
            return {
                'object_type': object_type,
                'id': record_id,
                'action': action,
                'from_state': '' if from_state is None else str(from_state),
                'to_state': transition.to_state,
                'extra_fields': dict(extra_fields or {}),
                'effects': list(transition.effects),
                'reason_code': reason_code,
                'dry_run': True,
            }

        scheduled = _resolve_effects(transition, effect_handlers, effects)
        return service.apply(action, record_id, from_state=from_state,
                             extra_sets=extra_fields, effects=scheduled)
    except TransitionConflict as exc:
        if error_factory is not None:
            raise error_factory(exc)
        raise


__all__ = [
    'CODE_EFFECT_NOT_IMPLEMENTED', 'CODE_GATE_FAILED',
    'CODE_REASON_INVALID', 'CODE_REASON_REQUIRED', 'apply_state',
]
