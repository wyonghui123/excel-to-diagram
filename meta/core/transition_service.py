# -*- coding: utf-8 -*-
"""[P3-2b 2026-11-23] 状态迁移执行服务（guard → CAS → effect）。

声明来源：BO YAML 顶层 `transitions:`（由 meta/core/transition_engine.py 解析）。
本模块只做三件事，顺序固定：

  ① guard   —— 校验 (from_state, action) 在声明中存在；对象未声明 transitions 时
               保持 fail-open（允许调用方显式给定 to_state，兼容迁移期）。
  ② CAS     —— `UPDATE ... SET status=to WHERE id=? AND status=from`；
               rowcount=0 视为并发冲突，抛 TransitionConflict（不静默覆盖）。
  ③ effect  —— 按调用方顺序执行副作用（同事务；异常由调用方事务回滚）。

不负责：权限、取号、审计、事件投递 —— 这些属于 Kernel / 领域层。
表名与列名只能来自代码常量，禁止拼接用户输入。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, Optional, Sequence

from meta.core.transition_engine import Transition, find_transition, load_transitions

logger = logging.getLogger(__name__)

CODE_TRANSITION_NOT_ALLOWED = 'E_TRANSITION_NOT_ALLOWED'
CODE_STATE_CONFLICT = 'E_STATE_CONFLICT'
CODE_RECORD_NOT_FOUND = 'E_RECORD_NOT_FOUND'


class TransitionConflict(RuntimeError):
    """迁移被拒：边未声明 / 目标缺失 / CAS 冲突。"""

    def __init__(self, message: str, *, code: str = CODE_TRANSITION_NOT_ALLOWED,
                 action: str = '', from_state: Any = '', to_state: Any = ''):
        super().__init__(message)
        self.code = code
        self.action = action
        self.from_state = '' if from_state is None else str(from_state)
        self.to_state = '' if to_state is None else str(to_state)


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


class TransitionService:
    """按声明执行一次状态迁移（调用方负责事务边界）。"""

    def __init__(self, data_source, object_type: str, table: str,
                 *, status_column: str = 'status',
                 updated_at_column: Optional[str] = 'updated_at',
                 transitions: Optional[Sequence[Transition]] = None):
        self.data_source = data_source
        self.object_type = object_type
        self.table = table
        self.status_column = status_column
        self.updated_at_column = updated_at_column
        self._declared = transitions

    def _transitions(self) -> Sequence[Transition]:
        if self._declared is None:
            self._declared = load_transitions().get(self.object_type) or ()
        return self._declared

    def resolve(self, action: str, from_state: Any) -> Optional[Transition]:
        """返回命中的迁移声明；对象未声明 transitions 时返回 None（fail-open）。"""
        transitions = self._transitions()
        if not transitions:
            return None
        transition = find_transition(self.object_type, from_state, action, transitions)
        if transition is None:
            raise TransitionConflict(
                '{0} 当前状态 {1} 不允许执行 {2}'.format(
                    self.object_type, from_state, action),
                action=action, from_state=from_state)
        return transition

    def apply(self, action: str, record_id: Any, *, from_state: Any,
              to_state: Optional[str] = None,
              extra_sets: Optional[Dict[str, Any]] = None,
              effects: Iterable[Callable[[], Any]] = ()) -> Dict[str, Any]:
        """执行 guard → CAS → effects；返回本次迁移结果（不含业务数据）。

        `extra_sets` 用于状态同一事务内必须一起落库的字段（如 posted_by /
        posted_at）；列名同样只能来自代码常量。
        """
        transition = self.resolve(action, from_state)
        # [P4-0] 目标状态只来自声明；调用方显式传入且与声明不一致时立即拒绝，
        # 避免出现「绕过 transitions 的第二处真源」。
        declared = str(transition.to_state or '') if transition else ''
        if to_state and declared and str(to_state) != declared:
            raise TransitionConflict(
                '动作 {0} 声明目标状态为 {1}，调用方指定 {2}'.format(
                    action, declared, to_state),
                action=action, from_state=from_state, to_state=to_state)
        target = declared or str(to_state or '')
        if not target:
            raise TransitionConflict(
                '动作 {0} 未声明目标状态（transitions 缺失）'.format(action),
                action=action, from_state=from_state)

        sets = ['{0} = ?'.format(self.status_column)]
        params: list = [target]
        if self.updated_at_column:
            sets.append('{0} = ?'.format(self.updated_at_column))
            params.append(_now())
        for column, value in (extra_sets or {}).items():
            sets.append('{0} = ?'.format(column))
            params.append(value)
        params.extend([record_id, from_state])

        cursor = self.data_source.execute(
            'UPDATE {0} SET {1} WHERE id = ? AND {2} = ?'.format(
                self.table, ', '.join(sets), self.status_column),
            params)
        if int(getattr(cursor, 'rowcount', 0) or 0) == 0:
            raise TransitionConflict(
                '{0} 状态已变更，无法执行 {1}（期望 {2} → {3}）'.format(
                    self.object_type, action, from_state, target),
                code=CODE_STATE_CONFLICT, action=action,
                from_state=from_state, to_state=target)

        for effect in effects or ():
            effect()

        # [P3-3] 状态变更统一投递：领域动作绕过 Kernel，按契约直接同事务入 outbox；
        # 无契约（legacy / 应用未声明 events）时零查询跳过。
        from meta.core.bo_status_event import emit_transition_event

        emit_transition_event(self.data_source, self.object_type, self.table,
                              record_id, from_state, target)

        logger.info('[transition] %s.%s id=%s %s -> %s',
                    self.object_type, action, record_id, from_state, target)
        return {
            'object_type': self.object_type,
            'id': record_id,
            'action': action,
            'from_state': '' if from_state is None else str(from_state),
            'to_state': target,
        }


__all__ = [
    'CODE_RECORD_NOT_FOUND', 'CODE_STATE_CONFLICT', 'CODE_TRANSITION_NOT_ALLOWED',
    'TransitionConflict', 'TransitionService',
]
