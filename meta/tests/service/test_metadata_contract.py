# -*- coding: utf-8 -*-
"""元数据行为契约检查器（Spec 2026-11-18 FR-001 / FR-P03 / FR-012）"""

import os
from types import SimpleNamespace

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.metadata_contract import (
    ERROR,
    WARNING,
    check_object,
    collect_issues,
)


class _Registry:
    def __init__(self, items=None):
        self._items = items or {}

    def has(self, action_id):
        return action_id in self._items

    def get(self, action_id):
        return self._items[action_id]


def _meta(object_type, permission=None):
    return SimpleNamespace(object_type=object_type,
                           permission_required=permission)


def _obj(object_id='demo', detail_actions=None, list_actions=None,
         columns=None, rules=None, authorization=None):
    return SimpleNamespace(
        id=object_id,
        fields=[],
        rules=rules or [],
        authorization=authorization or {},
        ui_view_config=SimpleNamespace(
            list=SimpleNamespace(actions=list_actions or [],
                                 columns=columns or []),
            detail=SimpleNamespace(actions=detail_actions or [],
                                   facets=[], tabs=[]),
        ),
    )


def test_missing_action_is_error():
    obj = _obj(detail_actions=[{'id': 'submit', 'action': 'demo.submit'}])
    issues = check_object(obj, _Registry())
    assert [item.code for item in issues] == ['C1_ACTION_MISSING']
    assert issues[0].level == ERROR


def test_client_only_entry_is_ignored():
    obj = _obj(list_actions=[{'id': 'create'}, 'export'])
    assert check_object(obj, _Registry()) == []


def test_undeclared_permission_is_error():
    obj = _obj(detail_actions=[{'id': 'x', 'action': 'demo.special',
                                'permission': 'demo:special'}])
    registry = _Registry({'demo.special': _meta('demo')})

    issues = check_object(obj, registry, allowed_permissions={'demo:create'})
    assert [item.code for item in issues] == ['C3_PERMISSION_UNDECLARED']

    assert check_object(obj, registry,
                        allowed_permissions={'demo:special'}) == []


def test_object_type_mismatch_level():
    same_prefix = _obj(detail_actions=[{'id': 'x', 'action': 'demo.x'}])
    issues = check_object(same_prefix,
                          _Registry({'demo.x': _meta('other')}))
    assert issues[0].code == 'C4_OBJECT_TYPE'
    assert issues[0].level == ERROR

    cross = _obj(object_id='demo',
                 detail_actions=[{'id': 'x', 'action': 'other.x'}])
    issues = check_object(cross, _Registry({'other.x': _meta('other')}))
    assert issues[0].code == 'C4_OBJECT_TYPE'
    assert issues[0].level == WARNING


def test_transition_binding_warns_unless_system_managed():
    rule = SimpleNamespace(id='submit_demo', type='state_transition')
    obj = _obj(rules=[rule])
    issues = check_object(obj, _Registry({'demo.submit_demo': _meta('demo')}))
    assert issues == []

    issues = check_object(obj, _Registry())
    assert [item.code for item in issues] == ['C2_TRANSITION_UNBOUND']
    assert issues[0].level == WARNING

    rule.system_managed = True
    assert check_object(obj, _Registry()) == []


def test_sensitive_field_in_list_columns_is_error():
    obj = _obj(columns=[{'field': 'secret_cost'}])
    issues = check_object(obj, _Registry(), sensitive_ids={'secret_cost'})
    assert [item.code for item in issues] == ['C6_SENSITIVE_IN_LIST']
    assert issues[0].level == ERROR


def test_trunk_has_no_contract_errors():
    """主干全量 YAML + 注册表必须 0 error（warning 允许，首轮灰名单）。"""
    errors = [item for item in collect_issues() if item.level == ERROR]
    assert errors == [], errors[:5]
