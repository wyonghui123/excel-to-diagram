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
                 'consumed_not_exceed_available',
                 'field_non_empty', 'qty_available', 'no_open_downstream'):
        assert name in GUARDS
        assert resolve([name])


def _guard_ctx(payload, declaration, row_id=None, data_source=None):
    from meta.core.guard_registry import GuardContext
    return GuardContext(params=payload, declaration=declaration,
                        row_id=row_id, data_source=data_source)


def test_field_non_empty_guard():
    from meta.core.guard_registry import field_non_empty

    declaration = {'params': {'fields': ['name', 'code']}}
    assert field_non_empty(_guard_ctx(
        {'name': '甲', 'code': 'A'}, declaration)).ok
    blank = field_non_empty(_guard_ctx({'name': '  ', 'code': 'A'}, declaration))
    assert not blank.ok
    assert blank.field_name == 'name'


def test_qty_available_guard():
    from meta.core.guard_registry import qty_available

    declaration = {'params': {'available_field': 'available_qty'}}
    assert qty_available(_guard_ctx(
        {'qty': 5, 'available_qty': 10}, declaration)).ok
    exceeded = qty_available(_guard_ctx(
        {'qty': 11, 'available_qty': 10}, declaration))
    assert not exceeded.ok
    assert exceeded.field_name == 'qty'
    # 可用量缺失时 fail-open，交给领域服务
    assert qty_available(_guard_ctx({'qty': 11}, declaration)).ok


def test_no_open_downstream_guard():
    from meta.core.guard_registry import no_open_downstream

    class _DS:
        def __init__(self, rows):
            self.rows = rows

        def query(self, sql, params):
            return self.rows

    declaration = {'params': {'table': 'downstreams', 'fk_field': 'parent_id'}}
    assert no_open_downstream(_guard_ctx(
        {'id': 7}, declaration, row_id=7, data_source=_DS([]))).ok
    blocked = no_open_downstream(_guard_ctx(
        {'id': 7}, declaration, row_id=7, data_source=_DS([{'1': 1}])))
    assert not blocked.ok
    assert blocked.field_name == 'parent_id'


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


def test_purchase_order_line_guard_scope_excludes_update():
    """R-PO-6：已确认订单仍需允许行状态变更（行取消 → 分配冲销），不得封禁 crud_update。"""
    from meta.core.guard_registry import action_matches
    from meta.core.models import registry

    line = registry.get('purchase_order_line')
    assert line is not None
    declarations = [item for item in line.guards
                    if item.get('name') == 'parent_state_is_draft']
    assert declarations, '采购订单行应声明 parent_state_is_draft'
    item = declarations[0]
    assert action_matches(item, 'crud_create') is True
    assert action_matches(item, 'crud_delete') is True
    assert action_matches(item, 'crud_update') is False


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


# ── [G-D 2026-11-24] state_field_immutability：声明驱动的字段冻结 ──────


def _run_field_guard(old_data, params, declaration_params):
    from meta.core.guard_registry import GuardContext, resolve

    context = GuardContext(
        object_id='purchase_order',
        action='crud_update',
        params=params,
        old_data=old_data,
        declaration={'name': 'state_field_immutability',
                     'params': declaration_params},
    )
    return resolve(['state_field_immutability'])[0](context)


def test_state_field_guard_blocks_immutable_after_draft():
    result = _run_field_guard(
        {'status': 'confirmed', 'currency_id': 1},
        {'currency_id': 2},
        {'immutable_unless': 'draft', 'immutable_fields': ['currency_id']})

    assert result.ok is False
    assert result.field_name == 'currency_id'


def test_state_field_guard_allows_immutable_in_draft():
    result = _run_field_guard(
        {'status': 'draft', 'currency_id': 1},
        {'currency_id': 2},
        {'immutable_unless': 'draft', 'immutable_fields': ['currency_id']})

    assert result.ok is True


def test_state_field_guard_blocks_frozen_fields():
    result = _run_field_guard(
        {'status': 'confirmed', 'exchange_rate': 7.1},
        {'exchange_rate': 7.2},
        {'frozen_when': ['confirmed', 'closed'],
         'frozen_fields': ['exchange_rate']})

    assert result.ok is False
    assert result.field_name == 'exchange_rate'


def test_field_policy_reads_purchase_order_yaml():
    from meta.core import declarative_field_policy

    policy = declarative_field_policy.field_policy('purchase_order')

    assert policy['immutable_unless'] == 'draft'
    assert policy['frozen_when'] == ['confirmed', 'closed', 'cancelled']
    assert 'exchange_rate' in policy['frozen_fields']


def test_purchase_order_yaml_blocks_currency_after_draft():
    from meta.core.declarative_field_policy import field_policy

    result = _run_field_guard(
        {'status': 'submitted', 'currency_id': 1},
        {'currency_id': 2},
        field_policy('purchase_order'))

    assert result.ok is False
    assert result.field_name == 'currency_id'
    assert result.rule == 'PO_FIELD_IMMUTABLE'


def test_purchase_order_yaml_freezes_exchange_rate_after_confirm():
    from meta.core.declarative_field_policy import field_policy

    result = _run_field_guard(
        {'status': 'confirmed', 'exchange_rate': 7.1},
        {'exchange_rate': 7.2},
        field_policy('purchase_order'))

    assert result.ok is False
    assert result.field_name == 'exchange_rate'
    assert result.rule == 'PO_FROZEN_AFTER_CONFIRM'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
