# -*- coding: utf-8 -*-
"""P1-E：履约节点动作「注册事实在 YAML，代码只留实现表」

依据: docs/specs/spec-fulfillment-orchestration-p1-2026-12-12.md §8（P1-E）/ §9

覆盖:
  1. 9 个节点动作逐条在 `fulfillment_order_line.yaml` 声明，无一漏迁
  2. 声明的 handler 解析结果与 `HANDLERS[action_id]` 是同一函数
     （代码里不再有第二份 description / object_type 元数据）
  3. `BUSINESS_ACTION_IDS` 清单已删除且不得回潮（属性 + 源码文本双检）
  4. 注册链只依赖声明：`register_fulfillment_actions()` 后 registry 含 9 个动作，
     `workflow_store._assert_actions_registered` 因此不再依赖代码清单
"""

import inspect

import pytest

from meta.core.action_runtime_loader import load_declarations, resolve_handler
from meta.core.bo_action_registry import BoActionRegistry
from meta.services import fulfillment_action_registrations as reg

pytestmark = pytest.mark.unit

NODE_ACTIONS = (
    'shipment.pick', 'shipment.ship', 'shipment.deliver', 'shipment.reverse',
    'work_order.produce', 'work_order.dispatch', 'work_order.install',
    'work_order.confirm', 'work_order.close',
)


def _declared():
    """本 BO 声明文件里的 action_runtime（`source` 形如 `<file>[<index>]`）。"""
    return {item.action_ref: item for item in load_declarations()
            if item.source.split('[', 1)[0] == reg.DECLARATION_FILE}


def test_node_actions_match_implementation_table():
    assert set(NODE_ACTIONS) == set(reg.HANDLERS)


def test_every_node_action_declared_in_yaml():
    declared = _declared()
    assert set(NODE_ACTIONS) <= set(declared)
    for action_id in NODE_ACTIONS:
        assert declared[action_id].handler_ref, action_id


def test_declared_handler_is_the_implementation():
    declared = _declared()
    for action_id in NODE_ACTIONS:
        assert resolve_handler(
            declared[action_id].handler_ref) is reg.HANDLERS[action_id]


def test_yaml_handlers_all_have_implementations():
    """反向不要求（HANDLERS 可有未声明项），但声明的 handler 必须落在实现表内。"""
    implementations = set(reg.HANDLERS.values())
    for action_id, item in _declared().items():
        if not item.handler_ref:
            continue  # service 型声明（reject / hold / release_hold）
        assert resolve_handler(item.handler_ref) in implementations, action_id


def test_business_action_ids_removed():
    assert not hasattr(reg, 'BUSINESS_ACTION_IDS')
    assert 'BUSINESS_ACTION_IDS' not in inspect.getsource(reg)


def test_registration_comes_from_declarations():
    registry = BoActionRegistry()
    reg.register_fulfillment_actions(registry)
    for action_id in NODE_ACTIONS:
        assert registry.has(action_id)
        assert registry.get(action_id).handler is reg.HANDLERS[action_id]