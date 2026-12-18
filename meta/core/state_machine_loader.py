# -*- coding: utf-8 -*-
"""状态机声明加载（Rule Convergence M2 / FR-004 / EX-01 单源收口）。

唯一真源 = 顶层 ``transitions``（动作级 from + action → to）与 ``states`` 目录
（code / category / seq，仅标签与分类）。统一经
``meta.core.transition_engine.build_state_graph`` 构建；未声明 transitions 的
遗留对象在迁移期由 ``rules[state_transition]`` 只读兜底（同一构建器内处理）。

本模块只负责「把声明解析成有序状态图」，不执行副作用、不写库。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

_cache: Dict[Tuple[str, str], Optional['StateMachine']] = {}


@dataclass(frozen=True)
class StateMachine:
    """解析后的状态图（只读，兼容历史调用方）。"""

    object_type: str
    state_field: str
    states: Tuple[str, ...]
    transitions: Dict[str, Tuple[str, ...]]
    terminal: Tuple[str, ...]
    rules: Tuple[Any, ...]

    def allowed(self, from_state: Any) -> Tuple[str, ...]:
        """返回当前状态允许的目标状态（未知状态返回空元组）。"""
        return self.transitions.get(str(from_state), ())

    def can_transition(self, from_state: Any, to_state: Any) -> bool:
        return str(to_state) in self.allowed(from_state)


def get_state_machine(object_type: str,
                      state_field: str = 'status') -> Optional[StateMachine]:
    """读取对象的状态机声明（统一状态图）；未声明返回 None（调用方 fail-open）。"""
    key = (object_type, state_field)
    if key in _cache:
        return _cache[key]

    from meta.core.transition_engine import TransitionError, build_state_graph

    try:
        graph = build_state_graph(object_type, state_field)
    except TransitionError:
        graph = build_state_graph(object_type, state_field, use_cache=False)
    if graph is None:
        _cache[key] = None
        return None

    machine = StateMachine(
        object_type=object_type,
        state_field=graph.state_field,
        states=graph.states,
        transitions=graph.transitions,
        terminal=graph.terminal,
        rules=graph.rules,
    )
    _cache[key] = machine
    return machine


def reload() -> None:
    """清空进程内缓存（测试 / 热加载用）。"""
    _cache.clear()
    from meta.core import declaration_loader
    from meta.core.transition_engine import clear_state_graph_cache
    declaration_loader.clear_cache()
    clear_state_graph_cache()
