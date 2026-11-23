# -*- coding: utf-8 -*-
"""[P3-2 2026-11-23] 状态迁移声明引擎（读取 / 索引 / 校验）。

YAML 顶层 `transitions:` 声明「当前状态 from 上执行 action → 进入 to」：

    transitions:
      - action: submit
        from: [draft]
        to: submitted
        permission: sales_quotation:submit

边界：本模块只解析与校验声明，**不访问 DB、不推进状态**。
状态推进与副作用由 TransitionService 在 P3-2b 接入（见 spec-action-kernel-p3 §5）。

与既有 `rules[].type=state_transition` 的分工：
  · `rules` = 字段级「允许的 to 集合」，写库时兜底校验（state_machine_guard）；
  · `transitions` = 动作级「from + action → to」，回答"哪个动作能推到哪个状态"。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import yaml

logger = logging.getLogger(__name__)

#: 与 action_runtime_loader 同源（meta/schemas）
SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'

#: 单条迁移允许的键；写错键在加载期报错而非静默忽略
ALLOWED_KEYS = frozenset({
    'id', 'action', 'from', 'to', 'permission', 'guards', 'effects',
    'description', 'idempotent',
})


class TransitionError(ValueError):
    """迁移声明非法（缺键 / 重复边 / 未知键 / 状态不在枚举内）。"""


@dataclass(frozen=True)
class Transition:
    """一条「from + action → to」迁移声明。"""

    object_type: str
    action: str
    from_states: Tuple[str, ...]
    to_state: str
    permission: Optional[str] = None
    guards: Tuple[str, ...] = ()
    effects: Tuple[str, ...] = ()
    source: str = ''

    def matches(self, from_state: Any, action: str) -> bool:
        return action == self.action and str(from_state) in self.from_states


def _as_tuple(value: Any) -> Tuple[str, ...]:
    if value is None or value == '':
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value if item not in (None, ''))
    return (str(value),)


def _parse_item(object_id: str, where: str, item: Any) -> Transition:
    if not isinstance(item, dict):
        raise TransitionError('{0}: transitions 项必须是映射'.format(where))

    unknown = set(item) - ALLOWED_KEYS
    if unknown:
        raise TransitionError('{0}: 未知键 {1}'.format(where, ', '.join(sorted(unknown))))

    action = str(item.get('action') or '')
    to_state = str(item.get('to') or '')
    from_states = _as_tuple(item.get('from'))
    if not action or not to_state:
        raise TransitionError('{0}: 缺少 action / to'.format(where))
    if not from_states:
        raise TransitionError('{0}: from 不能为空（无源状态的动作不属于迁移）'.format(where))

    return Transition(
        object_type=object_id,
        action=action,
        from_states=from_states,
        to_state=to_state,
        permission=str(item['permission']) if item.get('permission') else None,
        guards=_as_tuple(item.get('guards')),
        effects=_as_tuple(item.get('effects')),
        source=where,
    )


def load_transitions(schema_dir: Optional[Path] = None) -> Dict[str, List[Transition]]:
    """按文件升序加载全部 `transitions:` 声明，返回 {object_id: [Transition]}。

    同一对象内 (from, action) 重复 → TransitionError（隐式后覆盖前是事故源头）。
    """
    base = Path(schema_dir) if schema_dir else SCHEMA_DIR
    result: Dict[str, List[Transition]] = {}

    for path in sorted(base.glob('*.yaml'), key=lambda p: p.name):
        try:
            text = path.read_text(encoding='utf-8')
        except OSError:
            continue
        if 'transitions:' not in text:
            continue
        data = yaml.safe_load(text) or {}
        if not isinstance(data, dict):
            continue
        object_id = data.get('id')
        items = data.get('transitions') or []
        if not object_id or not isinstance(items, list):
            continue

        transitions: List[Transition] = []
        seen: Dict[Tuple[str, str], str] = {}
        for index, item in enumerate(items):
            transition = _parse_item(str(object_id), '{0}[{1}]'.format(path.name, index), item)
            for from_state in transition.from_states:
                key = (from_state, transition.action)
                if key in seen:
                    raise TransitionError(
                        '动作 {0} 在状态 {1} 上重复声明（{2} 与 {3}）'.format(
                            transition.action, from_state, seen[key], transition.source))
                seen[key] = transition.source
            transitions.append(transition)
        if transitions:
            result[str(object_id)] = transitions

    return result


def build_index(object_id: str,
                transitions: Sequence[Transition]) -> Dict[Tuple[str, str], Transition]:
    """(from_state, action) → Transition 索引。"""
    index: Dict[Tuple[str, str], Transition] = {}
    for transition in transitions:
        for from_state in transition.from_states:
            index.setdefault((from_state, transition.action), transition)
    return index


def find_transition(object_id: str, from_state: Any, action: str,
                    transitions: Optional[Sequence[Transition]] = None,
                    schema_dir: Optional[Path] = None) -> Optional[Transition]:
    """查询单个边；未声明返回 None（调用方决定是拒绝还是放行）。"""
    if transitions is None:
        transitions = load_transitions(schema_dir).get(object_id, [])
    return build_index(object_id, transitions).get((str(from_state), action))


def validate_schema(object_id: str, transitions: Sequence[Transition],
                    status_values: Optional[Iterable[str]] = None) -> List[str]:
    """校验迁移与状态枚举的一致性；返回问题列表（空 = 通过）。"""
    problems: List[str] = []
    allowed = set(str(value) for value in status_values) if status_values else None
    for transition in transitions:
        if transition.action.strip() == '':
            problems.append('{0}: action 为空'.format(transition.source))
        if allowed is not None:
            for state in list(transition.from_states) + [transition.to_state]:
                if state not in allowed:
                    problems.append('{0}: 状态 {1} 不在枚举内'.format(
                        transition.source, state))
    return problems
