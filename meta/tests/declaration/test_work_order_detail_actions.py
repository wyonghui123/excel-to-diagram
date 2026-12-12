# -*- coding: utf-8 -*-
"""工单详情入口按钮声明契约（P2-g）。

依据: docs/superpowers/specs/2026-10-29-so-wave3/spec.md §10 P2-g

防漂移：`work_order.ui_view_config.detail.actions` 的每条入口都必须与
`action_runtime` 同一声明一致——
  1. `action` 必须是已注册的 `action_ref`（同一字符串，不是近似名）；
  2. `permission` 必须与 `action_runtime.permission` 完全一致；
  3. 弹出层入参只允许前端支持的类型，且不得包含执行器注入的 `work_order_id`；
  4. 显隐条件互斥（服务开票仅 service，完工入库仅 production）。
"""
from pathlib import Path

import pytest
import yaml

from meta.core.yaml_loader import get_yaml_schema_dir

pytestmark = pytest.mark.unit

SCHEMA_DIR = Path(get_yaml_schema_dir())

#: ActionDialog 支持的 input_fields 类型（见 src DetailPage action dialog）
ALLOWED_FIELD_TYPES = {'text', 'textarea', 'date', 'number', 'select'}

#: 执行器从当前记录注入，不由用户填写
INJECTED_FIELDS = {'work_order_id'}

EXPECTED_VISIBILITY = {
    'work_order:invoice_service': "order_type == 'service'",
    'work_order:create_completion_receipt': "order_type == 'production'",
}


@pytest.fixture(scope='module')
def schema():
    with (SCHEMA_DIR / 'work_order.yaml').open(encoding='utf-8') as handle:
        return yaml.safe_load(handle)


def _detail_actions(schema):
    detail = (schema.get('ui_view_config') or {}).get('detail') or {}
    return detail.get('actions') or []


def _runtime(schema):
    return {item['action_ref']: item
            for item in schema.get('action_runtime') or []}


def test_detail_actions_are_declared_once(schema):
    actions = _detail_actions(schema)
    assert actions, 'work_order 详情页必须声明履约入口按钮'
    names = [item.get('action') for item in actions]
    assert all(names), names
    assert len(names) == len(set(names)), '入口按钮重复声明: %s' % names


def test_detail_actions_match_action_runtime(schema):
    runtime = _runtime(schema)
    for entry in _detail_actions(schema):
        action = entry['action']
        assert action in runtime, '入口 %s 未在 action_runtime 声明' % action
        declared = runtime[action]
        assert entry.get('permission') == declared.get('permission'), (
            '入口 %s permission 与 action_runtime 不一致: %r != %r'
            % (action, entry.get('permission'), declared.get('permission')))
        assert entry.get('label'), '入口 %s 缺少 label' % action


def test_detail_action_inputs_are_dialog_friendly(schema):
    for entry in _detail_actions(schema):
        fields = entry.get('input_fields') or []
        for field in fields:
            assert field.get('field'), '%s 存在空字段名' % entry['action']
            assert field.get('type', 'text') in ALLOWED_FIELD_TYPES, (
                '%s 字段 %s 的类型 %s 弹窗不支持'
                % (entry['action'], field.get('field'), field.get('type')))
        names = {field.get('field') for field in fields}
        assert not (names & INJECTED_FIELDS), (
            '%s 不得声明执行器注入字段: %s'
            % (entry['action'], sorted(names & INJECTED_FIELDS)))


def test_detail_action_visibility_is_mutually_exclusive(schema):
    actual = {entry['action']: entry.get('visible_when')
              for entry in _detail_actions(schema)}
    for action, condition in EXPECTED_VISIBILITY.items():
        assert actual.get(action) == condition, (
            '%s 显隐条件必须为 %r，实际 %r'
            % (action, condition, actual.get(action)))
    assert actual['work_order:invoice_service'] != \
        actual['work_order:create_completion_receipt']