# -*- coding: utf-8 -*-
"""规则模型 M2：统一谓词求值器与 explain（FR-001 / FR-002）。"""

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core.formula_functions import FormulaFunctionRegistry
from meta.core.models import MetaObject
from meta.core.models_enums import ObjectType
from meta.core.rule_atoms import (
    RuleAtomError,
    edge_consumed,
    exists,
    expression_context,
)
from meta.core.rule_executor import (
    ExpressionEvaluator,
    MetaValidation,
    RuleContext,
    ValidationExecutor,
)
from meta.core.rule_predicate import (
    evaluate,
    evaluate_conditions,
    normalize_operator,
)
from meta.core.tenant_context import tenant_scope
from meta.tests.factories._raw_sql_bridge import insert


def _atom(field, operator, **values):
    condition = {'field_id': field, 'operator': operator}
    condition.update(values)
    return condition


@pytest.mark.parametrize('raw, canonical', [
    ('=', 'eq'), ('==', 'eq'), ('!=', 'ne'), ('<>', 'ne'),
    ('>', 'gt'), ('>=', 'ge'), ('<', 'lt'), ('<=', 'le'),
    ('IN', 'in'), ('not in', 'not_in'), ('is null', 'is_null'),
    ('is not null', 'is_not_null'), ('like', 'like'), ('between', 'between'),
])
def test_operator_aliases(raw, canonical):
    assert normalize_operator(raw) == canonical


@pytest.mark.parametrize('actual, operator, target, expected', [
    (12000, '=', 12000, True),
    (12000, '=', 12001, False),
    ('Draft', '=', 'draft', True),
    ('true', '=', 1, True),
    (10, '!=', 11, True),
    (10, '>', 9, True),
    (10, '>=', 10, True),
    (10, '<', 10, False),
    (10, '<=', 10, True),
    ('2026-01-02', '>', '2026-01-01', True),
    (2, 'in', [1, 2, 3], True),
    (2, 'in', '1,2,3', True),
    (4, 'in', '1,2,3', False),
    (4, 'not_in', '1,2,3', True),
    (5, 'between', [1, 10], True),
    (10, 'between', '1,10', True),
    (11, 'between', [1, 10], False),
    (None, 'is_null', None, True),
    ('', 'is_null', None, True),
    ('null', 'is_null', None, True),
    ('x', 'is_null', None, False),
    ('x', 'is not null', None, True),
    ('PO-202611-000001', 'like', 'PO-%', True),
    ('PO-202611-000001', 'like', 'PO-202611-______', True),
    ('PO-202611-000001', 'like', 'SO-%', False),
])
def test_atom_operators(actual, operator, target, expected):
    record = {'amount': actual, 'code': actual, 'status': actual}
    condition = _atom('amount', operator, value_number=target)

    result = evaluate(record, condition)

    assert result.passed is expected
    assert len(result.explain) == 1
    assert result.explain[0]['op'] == normalize_operator(operator)
    assert result.explain[0]['actual'] == actual
    assert result.explain[0]['passed'] is expected


def test_explain_contains_field_operator_expected_actual():
    result = evaluate(
        {'approval_status': 'pending'},
        _atom('approval_status', 'in', value_text='not_required,approved'))

    assert result.passed is False
    assert result.explain == [{
        'field': 'approval_status',
        'op': 'in',
        'expected': 'not_required,approved',
        'actual': 'pending',
        'passed': False,
    }]


def test_unknown_operator_does_not_match():
    result = evaluate({'amount': 10}, _atom('amount', 'reject', value_number=10))

    assert result.passed is False
    assert result.explain[0]['op'] == 'reject'


def test_conditions_are_and_joined_and_explain_lists_all():
    record = {'amount': 12000, 'status': 'active', 'org_id': 7}
    conditions = [
        _atom('amount', '>=', value_number=10000),
        _atom('status', '=', value_text='frozen'),
    ]

    result = evaluate_conditions(record, conditions)

    assert result.passed is False
    assert [item['field'] for item in result.explain] == ['amount', 'status']
    assert [item['passed'] for item in result.explain] == [True, False]


def test_nested_and_or_not():
    record = {'amount': 12000, 'status': 'active'}
    node = {
        'logic': 'and',
        'children': [
            _atom('amount', '>=', value_number=10000),
            {'logic': 'or', 'children': [
                _atom('status', '=', value_text='frozen'),
                _atom('status', 'is null', value_text=''),
            ]},
        ],
    }

    result = evaluate(record, node)

    assert result.passed is False
    assert len(result.explain) == 3


def test_not_inverts_subtree():
    node = {'logic': 'not', 'children': [_atom('status', '=', value_text='frozen')]}

    assert evaluate({'status': 'active'}, node).passed is True
    assert evaluate({'status': 'frozen'}, node).passed is False


def test_empty_condition_list_passes():
    assert evaluate_conditions({'amount': 1}, []).passed is True


# ----------------------------------------------------------------------
# R4：规则谓词白名单原子 exists() / edge_consumed()
# spec-rule-model-business-consolidation §4.2
# ----------------------------------------------------------------------

_ATOM_DDL = (
    "CREATE TABLE items ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " tenant_id INTEGER NOT NULL DEFAULT 1,"
    " code TEXT, name TEXT,"
    " consignment_enabled INTEGER NOT NULL DEFAULT 0,"
    " status TEXT)",
    "CREATE TABLE doc_flow_edges ("
    " id TEXT PRIMARY KEY,"
    " source_bo TEXT, source_id TEXT, source_item TEXT DEFAULT '',"
    " target_bo TEXT, target_id TEXT, target_item TEXT DEFAULT '',"
    " rule_id TEXT, quantity REAL DEFAULT 0,"
    " quantity_sign TEXT DEFAULT 'normal',"
    " status TEXT DEFAULT 'active', pool TEXT, derived_at TEXT)",
    "CREATE VIEW v_doc_flow_consumed_qty AS"
    " SELECT source_bo, source_id, source_item, pool,"
    " SUM(CASE WHEN status='active' AND quantity_sign='normal'"
    "          THEN quantity ELSE 0 END)"
    " - SUM(CASE WHEN status='active' AND quantity_sign='red'"
    "          THEN quantity ELSE 0 END) AS consumed_qty"
    " FROM doc_flow_edges"
    " GROUP BY source_bo, source_id, source_item, pool",
)


@pytest.fixture()
def atom_ds(tmp_path):
    from meta.tests import test_db_support as _tds
    adapter = _tds.new_compat_conn()
    for ddl in _ATOM_DDL:
        adapter.execute(ddl)
    yield adapter
    adapter.close()


def _atom_context(ds):
    meta_object = MetaObject(
        id='item', name='item', table_name='items',
        object_type=ObjectType.ENTITY)
    return RuleContext(meta_object, {}, data_source=ds)


def _insert_item(ds, item_id, tenant_id, code, consignment_enabled=0):
    insert(ds, 'items', id=item_id, tenant_id=tenant_id, code=code,
           consignment_enabled=consignment_enabled, status='active')


def _insert_edge(ds, edge_id, source_id, quantity, pool='purchasing',
                 quantity_sign='normal', status='active'):
    insert(ds, 'doc_flow_edges', id=edge_id,
           source_bo='purchase_order_schedule', source_id=source_id,
           source_item='', target_bo='vendor_invoice_line',
           target_id='t-' + edge_id, target_item='', rule_id='r1',
           quantity=quantity, quantity_sign=quantity_sign, status=status,
           pool=pool)


def test_exists_hit_and_miss(atom_ds):
    _insert_item(atom_ds, 1, 1, 'A', consignment_enabled=1)
    context = _atom_context(atom_ds)

    assert ExpressionEvaluator.evaluate(
        "exists('item', {'code': 'A'})", context) is True
    assert ExpressionEvaluator.evaluate(
        "exists('item', {'code': 'B'})", context) is False
    # 表名写法（spec 示例 exists('items', ...)）同样经注册表白名单
    assert ExpressionEvaluator.evaluate(
        "exists('items', consignment_enabled=1)", context) is True


def test_exists_rejects_unregistered_object(atom_ds):
    with pytest.raises(RuleAtomError, match='未在元模型注册'):
        exists('not_registered_bo', {'id': 1})

    assert ExpressionEvaluator.evaluate(
        "exists('not_registered_bo', {'id': 1})",
        _atom_context(atom_ds)) is None


def test_exists_rejects_system_table(atom_ds):
    with pytest.raises(RuleAtomError, match='系统表'):
        exists('audit_log', {})


def test_exists_tenant_isolation(atom_ds):
    _insert_item(atom_ds, 1, 2, 'ONLY-ORG2')
    context = _atom_context(atom_ds)

    with tenant_scope(1):
        assert ExpressionEvaluator.evaluate(
            "exists('item', {'code': 'ONLY-ORG2'})", context) is False
    with tenant_scope(2):
        assert ExpressionEvaluator.evaluate(
            "exists('item', {'code': 'ONLY-ORG2'})", context) is True


def test_exists_null_value_does_not_match(atom_ds):
    _insert_item(atom_ds, 1, 1, None)

    assert ExpressionEvaluator.evaluate(
        "exists('item', {'code': None})", _atom_context(atom_ds)) is False


def test_edge_consumed_quantity_and_missing_record(atom_ds):
    _insert_edge(atom_ds, 'e1', '101', 5)
    _insert_edge(atom_ds, 'e2', '101', 2, quantity_sign='red')
    context = _atom_context(atom_ds)

    assert ExpressionEvaluator.evaluate(
        "edge_consumed('purchase_order_schedule', 'id', '101', 'purchasing')"
        " == 3", context) is True
    assert ExpressionEvaluator.evaluate(
        "edge_consumed('purchase_order_schedule', 'id', '999', 'purchasing')"
        " == 0", context) is True


def test_edge_consumed_none_key_returns_zero(atom_ds):
    with expression_context(_atom_context(atom_ds)):
        assert edge_consumed(
            'purchase_order_schedule', 'id', None, 'purchasing') == 0


def test_edge_consumed_rejects_illegal_pool_and_source(atom_ds):
    context = _atom_context(atom_ds)

    with pytest.raises(RuleAtomError, match='未登记到 source_bo'):
        with expression_context(context):
            edge_consumed(
                'purchase_order_schedule', 'id', '101', 'sales_contract')
    with pytest.raises(RuleAtomError, match='未登记 POOLS_BY_SOURCE_BO'):
        edge_consumed('unknown_bo', 'id', '101', 'purchasing')

    # 表达式路径：配置错误被求值器吸收为 null
    assert ExpressionEvaluator.evaluate(
        "edge_consumed('receipt_line', 'id', '1', 'billing')",
        context) is None


def test_unknown_atom_keeps_forbidden_function_behavior(atom_ds):
    assert FormulaFunctionRegistry.get('no_such_atom') is None
    assert ExpressionEvaluator.evaluate(
        "no_such_atom(1)", _atom_context(atom_ds)) is None


def test_atoms_combine_with_and_or_not(atom_ds):
    _insert_item(atom_ds, 1, 1, 'A', consignment_enabled=1)
    _insert_edge(atom_ds, 'e1', '101', 4)
    context = _atom_context(atom_ds)

    assert ExpressionEvaluator.evaluate(
        "exists('item', {'code': 'A'}) and"
        " edge_consumed('purchase_order_schedule', 'id', '101', 'purchasing')"
        " > 0", context) is True
    assert ExpressionEvaluator.evaluate(
        "exists('item', {'code': 'B'}) or"
        " edge_consumed('purchase_order_schedule', 'id', '101', 'purchasing')"
        " == 4", context) is True
    assert ExpressionEvaluator.evaluate(
        "not exists('item', {'code': 'B'})", context) is True


def test_validation_result_carries_atom_explain(atom_ds):
    _insert_item(atom_ds, 1, 1, 'A')
    rule = MetaValidation(
        id='r-atom-explain', name='r-atom-explain',
        action="exists('item', {'code': 'A'})")

    result = ValidationExecutor().execute(rule, _atom_context(atom_ds))

    assert result.success is True
    assert result.data['atoms'] == [{
        'atom': 'exists',
        'object_id': 'item',
        'args': {'where': {'code': 'A'}},
        'result': True,
    }]