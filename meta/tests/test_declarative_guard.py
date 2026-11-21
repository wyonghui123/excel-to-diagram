# -*- coding: utf-8 -*-
"""[C5 2026-11-21] 声明式守卫：注册表 / 守卫名 fail-closed / 作用域。

验收对应 TP-11：
  · 声明未实现的守卫名 → 加载期 ERROR（decalration_refs + yaml_loader 硬失败）；
  · R2/R6/R8 已写进三个寄售 BO 的 YAML（不再有专用 Python 分支）；
  · 拦截器按 ``on`` / ``when`` 选作用动作。
"""
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

from meta.core.declaration_schema import ERROR, DeclarationError
from meta.core.declaration_refs import validate_guard_references
from meta.core.guard_registry import (
    GUARDS,
    GuardNotImplemented,
    action_matches,
    resolve,
)


def test_unknown_object_guard_is_load_error():
    issues = validate_guard_references({
        'id': 'demo', 'guards': [{'name': 'no_such_guard'}]})
    assert [item.path for item in issues] == ['guards']
    assert issues[0].level == ERROR


def test_unknown_state_guard_is_load_error():
    issues = validate_guard_references({'id': 'demo', 'states': [{
        'code': 'draft', 'label': '草稿', 'seq': 1,
        'guards': [{'name': 'no_such_guard'}],
    }]})
    assert [item.path for item in issues] == ['states[0].guards']
    assert issues[0].level == ERROR


def test_unknown_guard_hard_fails_load(tmp_path):
    schema = tmp_path / 'demo_guard_bo.yaml'
    schema.write_text(
        'id: demo_guard_bo\n'
        'name: 守卫演示对象\n'
        'table_name: demo_guard_bos\n'
        'fields:\n'
        '  - {id: id, name: ID, type: integer, db_column: id}\n'
        'guards:\n'
        '  - {name: no_such_guard}\n',
        encoding='utf-8')
    from meta.core.yaml_loader import load_yaml_directory
    with pytest.raises(DeclarationError):
        load_yaml_directory(str(tmp_path))


def test_builtin_guards_are_registered():
    for name in ('site_location_mapping', 'consumption_site_consistency',
                 'parent_state_is_draft', 'record_state_is_draft',
                 'consumed_not_exceed_available'):
        assert name in GUARDS
        assert resolve([name])


def test_resolve_unknown_raises():
    with pytest.raises(GuardNotImplemented):
        resolve(['no_such_guard'])


def test_action_scope_on_and_when():
    scoped = {'name': 'parent_state_is_draft',
              'actions': ['crud_create', 'crud_update']}
    assert action_matches(scoped, 'crud_create') is True
    assert action_matches(scoped, 'crud_delete') is False

    when_decl = {'name': 'x',
                 'when': "action in ('add_line', 'update_line')"}
    assert action_matches(when_decl, 'add_line') is True
    assert action_matches(when_decl, 'crud_create') is False


def test_consignment_guards_declared_in_yaml():
    from meta.core.models import registry
    site = registry.get('customer_consignment_site')
    assert site is not None
    assert [item['name'] for item in site.guards] == ['site_location_mapping']

    line = registry.get('customer_consignment_consumption_line')
    assert line is not None
    assert [item['name'] for item in line.guards] == ['parent_state_is_draft']


def test_interceptor_scopes_by_declaration():
    from meta.core.interceptors.declarative_guard_interceptor import (
        DeclarativeGuardInterceptor,
    )
    interceptor = DeclarativeGuardInterceptor()

    def ctx(action):
        return SimpleNamespace(
            meta_object=SimpleNamespace(id='customer_consignment_site'),
            action=action, params={}, old_data={}, data_source=None,
            object_id=None)

    assert interceptor.should_execute(ctx('crud_create')) is True
    assert interceptor.should_execute(ctx('crud_delete')) is False
