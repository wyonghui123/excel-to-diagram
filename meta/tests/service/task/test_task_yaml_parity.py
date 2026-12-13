# -*- coding: utf-8 -*-
"""P2-A 声明护栏（G-1~G-5）：动作目录 / YAML 迁移边 / 行为表 / 超时常量。

四项都是「两个源必须对齐」的等值测试；任一处漂移即失败，避免再出现
「动作已声明但 YAML 没有边」或「超时默认值两份」的静默分叉。
"""
from pathlib import Path

import pytest
import yaml

import meta
from meta.core.task_assignment import (
    DEFAULT_ASSIGN_POLICY,
    DEFAULT_CLAIM_TIMEOUT_SECONDS,
    ENABLED_POLICIES,
    POLICY_BEHAVIORS,
)
from meta.core.task_state_machine import (
    TASK_ACTION_MAP, TASK_STATES, TRANSITIONS, applicable_actions,
)

pytestmark = pytest.mark.unit


def _yaml_field(field_id):
    """在 task.yaml 里递归找 fields 项（结构可能嵌套在 object 下）。"""
    path = Path(meta.__file__).parent / 'schemas' / 'task.yaml'
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    stack = [data]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if cur.get('id') == field_id:
                return cur
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return None


def test_G1_release动作已上线且与迁移表一致():
    decl = TASK_ACTION_MAP['release']
    assert decl.available is True
    assert decl.permission == 'task.claim'      # 鉴权走声明，不新增权限码
    assert decl.allowed_from == frozenset({'claimed'})
    assert decl.to_state == 'ready'
    assert 'ready' in TRANSITIONS['claimed']    # 迁移边必须在 YAML 声明
    assert any(a.action == 'release' for a in applicable_actions('claimed'))


def test_G2_超时默认值与YAML同值():
    field = _yaml_field('claim_timeout_seconds')
    assert field is not None
    assert int(field['default']) == DEFAULT_CLAIM_TIMEOUT_SECONDS


def test_G3_行为表与开启策略一一对应():
    assert tuple(POLICY_BEHAVIORS) == ENABLED_POLICIES
    assert DEFAULT_ASSIGN_POLICY in POLICY_BEHAVIORS
    for policy, behavior in POLICY_BEHAVIORS.items():
        assert set(behavior) == {'reclaim', 'notify_overdue', 'release'}, policy


def test_G4_claim回收依赖YAML边_direct不回收():
    assert POLICY_BEHAVIORS['claim']['reclaim'] is True
    assert 'ready' in TRANSITIONS['claimed']
    assert POLICY_BEHAVIORS['direct']['reclaim'] is False
    assert POLICY_BEHAVIORS['direct']['notify_overdue'] is True


def test_G5_可用动作目标态均合法():
    for decl in TASK_ACTION_MAP.values():
        if decl.to_state:
            assert decl.to_state in TASK_STATES, decl.action