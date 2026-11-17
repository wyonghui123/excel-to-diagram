# -*- coding: utf-8 -*-
"""批次三：列表响应内联行级动作可用性测试。

覆盖 ``meta.services.row_action_availability.attach_available_actions``：
- 行级动作收集（toolbar / batch 被过滤）
- 权限 / 对象锁定 / 条件 / 系统内置行（system_record）
- 未声明行级动作、评估异常 → 不写字段（缺失 ≠ 拒绝，前端回退）
"""

import os
import sys
from types import SimpleNamespace

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.services import row_action_availability as raa  # noqa: E402

pytestmark = pytest.mark.unit

ACTIONS = [
    {'id': 'create', 'position': 'toolbar'},
    {'id': 'export', 'position': 'toolbar'},
    {'id': 'batch_delete', 'position': 'batch'},
    {'id': 'edit', 'position': 'row', 'permission': 'demo:edit'},
    {'id': 'delete', 'position': 'row', 'permission': 'demo:delete',
     'condition': "self.status == 'draft'"},
]


def _make_meta(actions=None, mutability=None, table_name='demo_records'):
    list_config = SimpleNamespace(actions=list(ACTIONS if actions is None else actions))
    ui_view_config = SimpleNamespace(list=list_config)
    return SimpleNamespace(
        ui_view_config=ui_view_config,
        list_config=None,
        table_name=table_name,
        semantics={'mutability': mutability} if mutability else {},
    )


class _FakeDataSource:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def find(self, table_name, filters):
        self.calls.append((table_name, filters))
        ids = {str(i) for i in filters.get('id__in', [])}
        return [row for row in self.rows if str(row.get('id')) in ids]


def _permission_checker(denied=()):
    denied = set(denied)
    return lambda code: code not in denied


def _condition_evaluator():
    return lambda condition, record=None: (
        record or {}).get('status') == 'draft'


def _items():
    return [
        {'id': 1, 'status': 'draft'},
        {'id': 2, 'status': 'draft', 'is_system': True},
        {'id': 3, 'status': 'approved'},
    ]


def _attach(items, meta, data_source, records=None, denied=()):
    raa.attach_available_actions(
        meta, items,
        object_type='demo',
        permission_checker=_permission_checker(denied),
        condition_evaluator=_condition_evaluator(),
        data_source=data_source,
        records=records,
    )
    return items


class TestCollectRowActions:

    def test_filters_toolbar_and_batch(self):
        ids = [raa._action_id_of(a) for a in raa.collect_row_actions(_make_meta())]
        assert ids == ['edit', 'delete']

    def test_no_row_actions_returns_empty(self):
        meta = _make_meta(actions=[{'id': 'create', 'position': 'toolbar'}])
        assert raa.collect_row_actions(meta) == []


class TestAttachAvailableActions:

    def test_permission_granted_and_denied(self):
        ds = _FakeDataSource(_items())
        items = _attach(_items(), _make_meta(), ds, denied=('demo:delete',))
        verdicts = items[0]['available_actions']
        assert verdicts['edit'] == {
            'enabled': True, 'reason': '', 'required_permission': 'demo:edit'}
        assert verdicts['delete']['enabled'] is False
        assert verdicts['delete']['reason'] == 'no_permission'
        assert verdicts['delete']['required_permission'] == 'demo:delete'

    def test_locked_object_readonly(self):
        ds = _FakeDataSource(_items())
        items = _attach(_items(), _make_meta(mutability='locked'), ds)
        assert items[0]['available_actions']['edit']['reason'] == 'readonly_object'
        assert items[0]['available_actions']['delete']['reason'] == 'readonly_object'

    def test_system_record_overrides_enabled(self):
        ds = _FakeDataSource(_items())
        items = _attach(_items(), _make_meta(), ds)
        system_verdicts = items[1]['available_actions']
        assert system_verdicts['edit']['enabled'] is False
        assert system_verdicts['edit']['reason'] == 'system_record'
        assert system_verdicts['delete']['enabled'] is False
        assert system_verdicts['delete']['reason'] == 'system_record'
        # 普通行不受影响
        assert items[0]['available_actions']['edit']['enabled'] is True

    def test_system_record_does_not_mask_specific_reason(self):
        ds = _FakeDataSource(_items())
        items = _attach(_items(), _make_meta(), ds, denied=('demo:delete',))
        system_delete = items[1]['available_actions']['delete']
        assert system_delete['enabled'] is False
        assert system_delete['reason'] == 'no_permission'

    def test_precondition_false(self):
        ds = _FakeDataSource(_items())
        items = _attach(_items(), _make_meta(), ds)
        assert items[2]['available_actions']['delete']['reason'] == 'precondition_false'
        assert items[2]['available_actions']['edit']['enabled'] is True

    def test_no_row_actions_writes_nothing(self):
        meta = _make_meta(actions=[{'id': 'create', 'position': 'toolbar'}])
        ds = _FakeDataSource(_items())
        items = _attach(_items(), meta, ds)
        assert all('available_actions' not in item for item in items)
        assert ds.calls == []

    def test_permission_checked_once_per_code(self):
        calls = []

        def _checker(code):
            calls.append(code)
            return code != 'demo:delete'

        raa.attach_available_actions(
            _make_meta(), _items(),
            object_type='demo',
            permission_checker=_checker,
            condition_evaluator=_condition_evaluator(),
            data_source=_FakeDataSource(_items()),
        )
        assert calls.count('demo:edit') == 1
        assert calls.count('demo:delete') == 1

    def test_records_loaded_once_by_in(self):
        ds = _FakeDataSource(_items())
        _attach(_items(), _make_meta(), ds)
        assert len(ds.calls) == 1
        assert ds.calls[0][0] == 'demo_records'
        assert set(ds.calls[0][1]['id__in']) == {1, 2, 3}

    def test_evaluate_exception_writes_nothing(self, monkeypatch):
        def _raise(_meta_obj=None):
            raise RuntimeError('policy engine down')

        monkeypatch.setattr(raa, 'create_action_policy', _raise)
        items = _attach(_items(), _make_meta(), _FakeDataSource(_items()))
        assert all('available_actions' not in item for item in items)

    def test_enum_type_category_system_is_system_record(self):
        assert raa.is_system_record('enum_type', {'category': 'system'}) is True
        assert raa.is_system_record('enum_type', {'category': 'user'}) is False
        assert raa.is_system_record('demo', {'category': 'system'}) is False
        assert raa.is_system_record('demo', {'is_system': 1}) is True
