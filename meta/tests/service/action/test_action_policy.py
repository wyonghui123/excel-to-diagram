import pytest

pytestmark = pytest.mark.integration

# -*- coding: utf-8 -*-
"""
ActionPolicy 单元测试

测试动作策略引擎的核心逻辑：
1. has_crud_action - CRUD 操作检测
2. should_show_action - 动作显示判断
3. should_show_import/export - 导入导出显示策略
4. should_show_create/edit/delete - CRUD 按钮显示策略
5. get_allowed_actions - 基于 mutability 的动作过滤
6. filter_actions_by_mutability - 动作列表过滤
7. get_default_actions - 默认动作生成
8. create_action_policy - 工厂函数
9. 无 meta_object 时的默认行为
"""

import pytest
from unittest.mock import Mock

from meta.services.action_policy import (
    ActionPolicy,
    ActionDefinition,
    ActionPolicyConfig,
    create_action_policy,
)


def _make_meta_object(actions=None, import_export=None, mutability=None):
    meta = Mock()
    list_config = Mock()
    list_config.actions = actions or []
    meta.list_config = list_config
    meta.import_export = import_export

    if mutability:
        semantics = Mock()
        semantics.mutability = mutability
        meta.semantics = semantics
    else:
        meta.semantics = None

    return meta


class TestActionPolicyInit:

    def test_init_without_meta_object(self):
        policy = ActionPolicy()
        assert policy.meta_object is None
        assert len(policy._existing_actions) == 0
        assert policy._import_export_enabled is False

    def test_init_with_meta_object(self):
        meta = _make_meta_object(
            actions=[{'id': 'create'}, {'id': 'edit'}],
            import_export={'enabled': True},
        )
        policy = ActionPolicy(meta)
        assert 'create' in policy._existing_actions
        assert 'edit' in policy._existing_actions
        assert policy._import_export_enabled is True

    def test_init_with_empty_actions(self):
        meta = _make_meta_object(actions=[])
        policy = ActionPolicy(meta)
        assert len(policy._existing_actions) == 0

    def test_init_with_none_list_config(self):
        meta = Mock()
        meta.list_config = None
        meta.import_export = None
        meta.semantics = None
        policy = ActionPolicy(meta)
        assert len(policy._existing_actions) == 0


class TestHasCrudAction:

    @pytest.mark.parametrize('actions, action_type, expected', [
        ([{'id': 'create'}], 'create', True),
        ([{'id': 'new'}], 'create', True),      # new 视为 create
        ([{'id': 'add'}], 'create', True),      # add 视为 create
        ([{'id': 'edit'}], 'update', True),
        ([{'id': 'modify'}], 'update', True),   # modify 视为 update
        ([{'id': 'delete'}], 'delete', True),
        ([{'id': 'remove'}], 'delete', True),   # remove 视为 delete
        ([{'id': 'edit'}, {'id': 'delete'}], 'create', False),
        ([{'id': 'create'}], 'unknown', False),  # 未知动作类型
        ([{'id': 'Create'}], 'create', True),   # 大小写不敏感
    ])
    def test_has_crud_action(self, actions, action_type, expected):
        policy = ActionPolicy(_make_meta_object(actions=actions))
        assert policy.has_crud_action(action_type) is expected

    def test_no_meta_object(self):
        policy = ActionPolicy()
        assert policy.has_crud_action('create') is False


class TestShouldShowAction:

    def test_show_read_action(self):
        policy = ActionPolicy()
        assert policy.should_show_action('read') is True
        assert policy.should_show_action('view') is True
        assert policy.should_show_action('detail') is True

    def test_show_other_action(self):
        policy = ActionPolicy()
        assert policy.should_show_action('create') is True

    def test_empty_action_id(self):
        policy = ActionPolicy()
        assert policy.should_show_action('') is False

    def test_none_action_id(self):
        policy = ActionPolicy()
        assert policy.should_show_action(None) is False


class TestShouldShowImportExport:

    @pytest.mark.parametrize('actions, import_export, expected', [
        ([{'id': 'create'}], {'enabled': True}, True),
        ([{'id': 'edit'}], {'enabled': True}, False),   # 无 create 动作
        ([{'id': 'create'}], None, False),              # 未启用导入导出
    ])
    def test_should_show_import(self, actions, import_export, expected):
        meta = _make_meta_object(actions=actions, import_export=import_export)
        policy = ActionPolicy(meta)
        assert policy.should_show_import() is expected

    @pytest.mark.parametrize('import_export, expected', [
        ({'enabled': True}, True),
        (None, False),
    ])
    def test_should_show_export(self, import_export, expected):
        meta = _make_meta_object(import_export=import_export)
        policy = ActionPolicy(meta)
        assert policy.should_show_export() is expected


class TestShouldShowCrud:

    @pytest.mark.parametrize('kind, actions, expected', [
        ('create', [{'id': 'create'}], True),
        ('create', [{'id': 'edit'}], False),
        ('edit', [{'id': 'edit'}], True),
        ('edit', [{'id': 'create'}], False),
        ('delete', [{'id': 'delete'}], True),
        ('delete', [{'id': 'create'}], False),
    ])
    def test_should_show_crud(self, kind, actions, expected):
        policy = ActionPolicy(_make_meta_object(actions=actions))
        assert getattr(policy, f'should_show_{kind}')() is expected


class TestGetAllowedActions:

    def test_locked_returns_readonly_actions(self):
        meta = _make_meta_object(
            actions=[{'id': 'create'}, {'id': 'edit'}, {'id': 'delete'}, {'id': 'view'}],
            mutability='locked',
        )
        policy = ActionPolicy(meta)
        allowed = policy.get_allowed_actions()
        assert 'read' in allowed
        assert 'view' in allowed
        assert 'export' in allowed
        assert 'detail' in allowed
        assert 'create' not in allowed
        assert 'edit' not in allowed
        assert 'delete' not in allowed

    @pytest.mark.parametrize('mutability', ['fullEditable', 'extensible', None])
    def test_writable_mutability_returns_all_actions(self, mutability):
        meta = _make_meta_object(
            actions=[{'id': 'create'}, {'id': 'edit'}],
            mutability=mutability,
        )
        policy = ActionPolicy(meta)
        allowed = policy.get_allowed_actions()
        assert 'create' in allowed
        assert 'edit' in allowed


class TestFilterActionsByMutability:

    def test_locked_filters_write_actions(self):
        meta = _make_meta_object(mutability='locked')
        policy = ActionPolicy(meta)
        actions = [
            {'id': 'create'}, {'id': 'edit'}, {'id': 'delete'},
            {'id': 'view'}, {'id': 'export'},
        ]
        filtered = policy.filter_actions_by_mutability(actions)
        filtered_ids = [a['id'] for a in filtered]
        assert 'create' not in filtered_ids
        assert 'edit' not in filtered_ids
        assert 'delete' not in filtered_ids
        assert 'view' in filtered_ids
        assert 'export' in filtered_ids

    @pytest.mark.parametrize('mutability', ['extensible', 'fully_editable', None])
    def test_non_locked_keeps_all(self, mutability):
        meta = _make_meta_object(mutability=mutability)
        policy = ActionPolicy(meta)
        actions = [
            {'id': 'create'}, {'id': 'edit'}, {'id': 'delete'},
        ]
        filtered = policy.filter_actions_by_mutability(actions)
        assert len(filtered) == 3

    def test_locked_filters_new_and_add(self):
        meta = _make_meta_object(mutability='locked')
        policy = ActionPolicy(meta)
        actions = [
            {'id': 'new'}, {'id': 'add'}, {'id': 'modify'},
            {'id': 'remove'}, {'id': 'view'},
        ]
        filtered = policy.filter_actions_by_mutability(actions)
        filtered_ids = [a['id'] for a in filtered]
        assert 'new' not in filtered_ids
        assert 'add' not in filtered_ids
        assert 'modify' not in filtered_ids
        assert 'remove' not in filtered_ids
        assert 'view' in filtered_ids


class TestGetDefaultActions:

    def test_generates_import_and_export(self):
        meta = _make_meta_object(
            actions=[{'id': 'create'}],
            import_export={'enabled': True},
        )
        policy = ActionPolicy(meta)
        actions = policy.get_default_actions()
        action_ids = [a.id for a in actions]
        assert 'import' in action_ids
        assert 'export' in action_ids

    def test_generates_only_export_when_no_create(self):
        meta = _make_meta_object(
            actions=[{'id': 'edit'}],
            import_export={'enabled': True},
        )
        policy = ActionPolicy(meta)
        actions = policy.get_default_actions()
        action_ids = [a.id for a in actions]
        assert 'import' not in action_ids
        assert 'export' in action_ids

    def test_generates_nothing_when_no_import_export(self):
        meta = _make_meta_object(actions=[{'id': 'create'}])
        policy = ActionPolicy(meta)
        actions = policy.get_default_actions()
        assert len(actions) == 0

    def test_action_definitions_have_correct_properties(self):
        meta = _make_meta_object(
            actions=[{'id': 'create'}],
            import_export={'enabled': True},
        )
        policy = ActionPolicy(meta)
        actions = policy.get_default_actions()
        import_action = next(a for a in actions if a.id == 'import')
        assert import_action.label == '导入'
        assert import_action.icon == 'upload'
        assert import_action.type == 'default'


class TestIsReadonly:

    @pytest.mark.parametrize('mutability, expected', [
        ('locked', True),
        ('fully_editable', False),
        ('extensible', False),
        (None, False),
    ])
    def test_is_readonly(self, mutability, expected):
        meta = _make_meta_object(mutability=mutability)
        policy = ActionPolicy(meta)
        assert policy.is_readonly() is expected

    def test_no_meta_object_is_not_readonly(self):
        policy = ActionPolicy()
        assert policy.is_readonly() is False


class TestCreateActionPolicyFactory:

    def test_creates_policy_with_meta_object(self):
        meta = _make_meta_object(actions=[{'id': 'create'}])
        policy = create_action_policy(meta)
        assert isinstance(policy, ActionPolicy)
        assert policy.meta_object is meta

    def test_creates_policy_without_meta_object(self):
        policy = create_action_policy()
        assert isinstance(policy, ActionPolicy)
        assert policy.meta_object is None


class TestActionDefinition:

    def test_default_values(self):
        action = ActionDefinition(id='test')
        assert action.id == 'test'
        assert action.label is None
        assert action.icon is None
        assert action.type == 'default'
        assert action.position is None
        assert action.confirm is None

    def test_custom_values(self):
        action = ActionDefinition(
            id='delete',
            label='删除',
            icon='trash',
            type='danger',
            position='row',
            confirm='确认删除？',
        )
        assert action.id == 'delete'
        assert action.label == '删除'
        assert action.icon == 'trash'
        assert action.type == 'danger'
        assert action.position == 'row'
        assert action.confirm == '确认删除？'


class TestMutabilityWithDictSemantics:

    def test_dict_semantics_mutability(self):
        meta = Mock()
        meta.list_config = None
        meta.import_export = None
        meta.semantics = {'mutability': 'locked'}
        policy = ActionPolicy(meta)
        assert policy._get_mutability() == 'locked'
        assert policy.is_readonly() is True

    def test_dict_semantics_no_mutability(self):
        meta = Mock()
        meta.list_config = None
        meta.import_export = None
        meta.semantics = {'other_key': 'value'}
        policy = ActionPolicy(meta)
        assert policy._get_mutability() is None
        assert policy.is_readonly() is False
