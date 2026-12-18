# -*- coding: utf-8 -*-
"""规则中心核心合并测试（动作矩阵 / attrs 表达式 / 目录来源 / 链前置条件 / 聚合方式 / 命中策略）。

覆盖:
  · M1 `rule_type × action` 封闭矩阵与加载期校验（R-A1）
  · attrs 表达式与输入采集（FR-007 / FR-008）
  · 规则中心只读目录来源：状态目录 + 编号序列（D4b）
  · chain 执行器消费 preconditions（T5 / Spec §4.5）
  · M6b 判定聚合方式 combine_mode
  · M5 / FR-006 命中策略、排序契约与 unique 重叠检查
"""

import dataclasses
import os
import sys
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, ROOT)

from meta.core import registry, rule_keys
from meta.core.models import (
    MetaDefaultRule,
    MetaField,
    MetaObject,
    MetaRule,
    MetaStateTransition,
    RuleTrigger,
)
from meta.core.models_enums import FieldType, ObjectType, RuleType
from meta.core.rule_action_matrix import (
    APPROVAL_RULE_TYPE,
    RULE_ACTION_MATRIX,
    RULE_ACTIONS,
    allowed_actions,
    validate_action,
)
from meta.core.rule_chain import ImplicitRuleChainExecutor, RuleChainContext
from meta.core.rule_combine_mode import (
    COMBINE_MODES,
    DEFAULT_COMBINE_MODE,
    normalize_combine_mode,
    validate_combine_mode,
)
from meta.core.rule_declaration_validator import (
    validate_combine_modes,
    validate_hit_policies,
    validate_rule_actions,
)
from meta.core.rule_executor import (
    ExpressionEvaluator,
    RuleContext,
    RuleEngine,
)
from meta.core.rule_hit_policy import (
    DEFAULT_HIT_POLICY,
    HIT_POLICIES,
    ORDER_BY,
    normalize_hit_policy,
    order_by_sql,
    select,
    sort_key,
    sort_rules,
    validate_hit_policy,
)
from meta.core.yaml_loader import (
    get_yaml_schema_dir,
    parse_rule,
    register_from_directory,
)
from meta.services import rule_catalog_service as catalog
from meta.tests.factories._raw_sql_bridge import insert


# ══════════════════════════════════════════════════════════════════════
# M1 `rule_type × action` 封闭矩阵（R-A1）
# ══════════════════════════════════════════════════════════════════════

def _declaration(rule_type, disposition=''):
    return SimpleNamespace(id='R-TEST', rule_type=rule_type,
                           disposition=disposition)


def test_action_vocabulary_is_closed_as_seven_words():
    assert RULE_ACTIONS == (
        'block', 'warn_ack', 'hold', 'route', 'notify', 'default', 'lock')


def test_matrix_covers_every_rule_type():
    assert set(RULE_ACTION_MATRIX) == {
        item.value for item in RuleType} | {APPROVAL_RULE_TYPE}


def test_derivation_allows_no_disposition_action():
    # derivation 是计算而非处置：矩阵全为 —。
    assert allowed_actions(RuleType.DERIVATION) == frozenset()


@pytest.mark.parametrize('rule_type, action', [
    (RuleType.VALIDATION, 'block'),
    (RuleType.VALIDATION, 'warn_ack'),
    (RuleType.VALIDATION, 'hold'),
    (RuleType.CONSTRAINT, 'hold'),
    (RuleType.STATE_TRANSITION, 'route'),
    (RuleType.PERMISSION, 'lock'),
    (RuleType.DEFAULT, 'default'),
    (RuleType.COMPUTATION, 'default'),
    (RuleType.TRIGGER, 'notify'),
    (APPROVAL_RULE_TYPE, 'route'),
])
def test_legal_combinations_pass(rule_type, action):
    assert validate_action(rule_type, action) is None


@pytest.mark.parametrize('rule_type, action', [
    (RuleType.VALIDATION, 'lock'),
    (RuleType.CONSTRAINT, 'warn_ack'),
    (RuleType.PERMISSION, 'route'),
    (RuleType.DEFAULT, 'block'),
    (RuleType.COMPUTATION, 'warn_ack'),
    (RuleType.DERIVATION, 'hold'),
    (RuleType.TRIGGER, 'block'),
    (APPROVAL_RULE_TYPE, 'default'),
    ('not_a_rule_type', 'block'),
])
def test_illegal_combinations_rejected(rule_type, action):
    reason = validate_action(rule_type, action)
    assert reason and action in reason


def test_unknown_action_word_rejected():
    reason = validate_action(RuleType.VALIDATION, 'reject')
    assert reason and 'reject' in reason


def test_undeclared_action_is_allowed():
    assert validate_action(RuleType.VALIDATION, '') is None


def test_rule_action_error_carries_rule_key():
    meta_object = SimpleNamespace(
        id='sales_order',
        rules=[_declaration(RuleType.VALIDATION, 'lock')],
    )

    errors = validate_rule_actions([meta_object])

    assert len(errors) == 1
    assert errors[0].code == 'RULE_ACTION_INVALID'
    assert errors[0].object_type == 'sales_order'
    assert 'bo_yaml:sales_order.R-TEST' in errors[0].message


def test_registry_has_no_illegal_rule_actions():
    if not registry.all():
        register_from_directory(get_yaml_schema_dir())
    assert validate_rule_actions() == []


def test_parse_rule_reads_disposition():
    rule = parse_rule({
        'id': 'R-VAL-1',
        'name': '金额必须为正',
        'type': 'validation',
        'condition': 'amount > 0',
        'disposition': 'block',
    })

    assert rule.disposition == 'block'
    assert rule.action == ''


# ══════════════════════════════════════════════════════════════════════
# attrs 表达式与输入采集（FR-007 / FR-008）
# ══════════════════════════════════════════════════════════════════════

DDL = [
    "CREATE TABLE attribute_definitions ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER DEFAULT 0,"
    " code TEXT, name TEXT, data_type TEXT, usage_class TEXT DEFAULT 'descriptive',"
    " status TEXT DEFAULT 'active', revision INTEGER DEFAULT 1)",
    "CREATE TABLE item_attribute_values ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER, attribute_id INTEGER,"
    " attr_code TEXT, org_id INTEGER, value_text TEXT, value_number REAL,"
    " value_boolean INTEGER, value_date TEXT, value_datetime TEXT)",
]


@pytest.fixture()
def ds(tmp_path):
    from meta.tests import test_db_support as _tds

    adapter = _tds.new_compat_conn()
    for ddl in DDL:
        adapter.execute(ddl)
    yield adapter
    adapter.close()


def _definition(ds, code, *, status='active', revision=1):
    return insert(ds, 'attribute_definitions', tenant_id=0, code=code,
                  name=code, data_type='string', usage_class='descriptive',
                  status=status, revision=revision).lastrowid


def _item_value(ds, item_id, attribute_id, code, value):
    return insert(ds, 'item_attribute_values', item_id=item_id,
                  attribute_id=attribute_id, attr_code=code, org_id=None,
                  value_text=value, value_number=None,
                  value_boolean=None, value_date=None,
                  value_datetime=None).lastrowid


def _object(object_id, fields=()):
    obj = MetaObject(id=object_id, name=object_id, table_name='t_' + object_id,
                     object_type=ObjectType.ENTITY)
    obj.fields = list(fields)
    return obj


def _context(ds, object_id='item', data=None, fields=()):
    return RuleContext(_object(object_id, fields), dict(data or {}),
                       data_source=ds)


class TestRootAttrs:
    def test_reads_value_and_records_access(self, ds):
        definition_id = _definition(ds, 'color', revision=3)
        _item_value(ds, 100, definition_id, 'color', 'red')
        context = _context(ds, data={'id': 100})

        assert ExpressionEvaluator.evaluate("attrs.color == 'red'", context) is True

        inputs = context.inputs_snapshot()
        assert inputs['attrs'] == [{
            'path': 'attrs.color',
            'code': 'color',
            'value': 'red',
            'source': 'value',
            'status': 'active',
            'definition_id': definition_id,
            'definition_version': 3,
            'reason': None,
        }]

    def test_missing_attribute_is_none_and_recorded(self, ds):
        context = _context(ds, data={'id': 100})
        assert ExpressionEvaluator.evaluate('attrs.unknown is None', context) is True

        record = context.inputs_snapshot()['attrs'][0]
        assert record['code'] == 'unknown'
        assert record['value'] is None
        assert record['source'] == 'missing'
        assert record['reason'] == 'attribute_missing'

    def test_inactive_attribute_records_reason(self, ds):
        definition_id = _definition(ds, 'legacy', status='inactive')
        _item_value(ds, 100, definition_id, 'legacy', 'old')
        context = _context(ds, data={'id': 100})

        assert ExpressionEvaluator.evaluate('attrs.legacy is None', context) is True
        record = context.inputs_snapshot()['attrs'][0]
        assert record['reason'] == 'attribute_inactive'
        assert record['status'] == 'inactive'

    def test_unreferenced_attribute_not_recorded(self, ds):
        definition_id = _definition(ds, 'color')
        _item_value(ds, 100, definition_id, 'color', 'red')
        context = _context(ds, data={'id': 100})

        assert ExpressionEvaluator.evaluate('1 + 1', context) == 2
        assert context.inputs_snapshot()['attrs'] == []
        assert context.inputs_snapshot()['fields'] == []

    def test_subscript_access(self, ds):
        definition_id = _definition(ds, 'color')
        _item_value(ds, 100, definition_id, 'color', 'blue')
        context = _context(ds, data={'id': 100})

        assert ExpressionEvaluator.evaluate("attrs['color'] == 'blue'", context) is True


class TestItemAttrs:
    def test_item_namespace_reads_item_values(self, ds):
        definition_id = _definition(ds, 'brand', revision=2)
        _item_value(ds, 200, definition_id, 'brand', 'ACME')
        context = _context(ds, object_id='sales_order',
                           data={'id': 1, 'item_id': 200})

        assert ExpressionEvaluator.evaluate(
            "item.attrs.brand == 'ACME'", context) is True

        record = context.inputs_snapshot()['attrs'][0]
        assert record['path'] == 'item.attrs.brand'
        assert record['value'] == 'ACME'
        assert record['definition_version'] == 2

    def test_item_missing_still_returns_none(self, ds):
        context = _context(ds, object_id='sales_order', data={'id': 1})
        assert ExpressionEvaluator.evaluate(
            'item.attrs.brand is None', context) is True
        assert context.inputs_snapshot()['attrs'][0]['path'] == 'item.attrs.brand'


class TestFieldInputs:
    def test_only_accessed_fields_recorded(self, ds):
        context = _context(ds, object_id='sales_order',
                           data={'order_type': 'ZOR', 'unused': 'x'})
        assert ExpressionEvaluator.evaluate(
            "order_type == 'ZOR'", context) is True

        fields = context.inputs_snapshot()['fields']
        assert [item['path'] for item in fields] == ['order_type']
        assert fields[0]['value'] == 'ZOR'
        assert fields[0]['source'] == 'data'

    def test_fields_and_attrs_share_one_snapshot(self, ds):
        definition_id = _definition(ds, 'color')
        _item_value(ds, 100, definition_id, 'color', 'red')
        context = _context(ds, data={'id': 100, 'order_type': 'ZOR'})

        assert ExpressionEvaluator.evaluate(
            "order_type == 'ZOR' and attrs.color == 'red'", context) is True

        inputs = context.inputs_snapshot()
        assert [item['path'] for item in inputs['fields']] == ['order_type']
        assert [item['path'] for item in inputs['attrs']] == ['attrs.color']


class TestDefaultRuleIntegration:
    def test_default_rule_log_carries_attr_inputs(self, ds):
        definition_id = _definition(ds, 'color')
        _item_value(ds, 100, definition_id, 'color', 'red')

        obj = _object('item', [MetaField(
            id='result', name='结果', field_type=FieldType.STRING,
            db_column='result')])
        obj.rules = [MetaDefaultRule(
            id='d1', name='d1', target_fields=['result'],
            condition="attrs.color == 'red'",
            source_type='constant', source_value='APPLIED',
        )]
        context = RuleContext(obj, {'id': 100, 'result': ''},
                              data_source=ds)

        logs = RuleEngine().default_by_priority(obj, context)

        assert context.data['result'] == 'APPLIED'
        assert logs[0].inputs['attrs'][0]['path'] == 'attrs.color'
        assert logs[0].inputs['attrs'][0]['value'] == 'red'
        assert logs[0].to_dict()['inputs']['attrs'][0]['code'] == 'color'


# ══════════════════════════════════════════════════════════════════════
# 规则中心只读目录来源：状态目录 + 编号序列（D4b）
# ══════════════════════════════════════════════════════════════════════

def _adapter(tmp_path):
    from meta.tests import test_db_support as _tds

    return _tds.new_compat_conn()


def test_bo_yaml_emits_state_catalog_rows():
    items = catalog._bo_yaml_descriptors()
    rows = [item for item in items
            if item['rule_type'] == 'state_machine'
            and item['scope_bo'] == 'sales_contract']

    assert {row['detail']['code'] for row in rows} == {
        'draft', 'active', 'closed', 'terminated'}
    for row in rows:
        assert row['source'] == 'bo_yaml'
        assert row['source_tags'] == ['state_machine']
        assert row['configurable'] is False
        assert row['rule_key'].startswith('bo_yaml:sales_contract.state.')
        assert rule_keys.split_key(row['rule_key'])[0] == 'bo_yaml'


def test_numbering_descriptors_from_sequences(monkeypatch, tmp_path):
    adapter = _adapter(tmp_path)
    adapter.execute(
        'CREATE TABLE number_sequences (id INTEGER PRIMARY KEY AUTOINCREMENT,'
        ' code TEXT, name TEXT, pattern TEXT, scope_fields TEXT, date_field TEXT,'
        ' start_value INTEGER, on_exhaust TEXT, status TEXT)')
    adapter.execute(
        'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY AUTOINCREMENT,'
        ' code TEXT, name TEXT, scope_bo TEXT, level TEXT, number_sequence_id INTEGER)')
    insert(adapter, 'number_sequences', id=1, code='CT', name='合同编号',
           pattern='CT-{DATE:yyyymm}-{SEQ:5}', scope_fields='org_id',
           date_field='sign_date', start_value=1, on_exhaust='error',
           status='active')
    insert(adapter, 'type_definitions', code='CT', name='销售合同',
           scope_bo='sales_contract', level='header', number_sequence_id=1)
    monkeypatch.setattr(catalog, '_meta_db', lambda: adapter)
    try:
        items = catalog._numbering_descriptors()
    finally:
        adapter.disconnect()

    assert len(items) == 1
    item = items[0]
    assert item['rule_key'] == rule_keys.numbering_key('CT')
    assert item['source'] == 'numbering'
    assert item['rule_type'] == 'numbering'
    assert item['scope_bo'] == 'sales_contract'
    assert item['configurable'] is False
    assert item['detail']['pattern'] == 'CT-{DATE:yyyymm}-{SEQ:5}'
    assert item['detail']['document_types'][0]['code'] == 'CT'
    assert item['factors']['usage_count'] == 1


def test_numbering_degrades_when_table_missing(monkeypatch, tmp_path):
    adapter = _adapter(tmp_path)
    monkeypatch.setattr(catalog, '_meta_db', lambda: adapter)
    try:
        with pytest.raises(catalog.RuleCatalogError):
            catalog._numbering_descriptors()
    finally:
        adapter.disconnect()


# ══════════════════════════════════════════════════════════════════════
# chain 执行器消费 preconditions（T5 / Spec §4.5）
# ══════════════════════════════════════════════════════════════════════

LINE_RULE_MSG = "该物料被未完成的销售订单行引用，请先处理订单后再停用"


class _FakeCursor:
    def __init__(self, count):
        self._count = count

    def fetchone(self):
        return (self._count,)


class _FakeDataSource:
    """记录 SQL 调用并返回固定行数，替代真实 data_source。"""

    def __init__(self, count=0):
        self.count = count
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return _FakeCursor(self.count)


def _make_obj(deletion_policy=None):
    fields = [
        MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id"),
        MetaField(id="status", name="状态", field_type=FieldType.STRING, db_column="status"),
    ]
    obj = MetaObject(id="item", name="物料", table_name="items", fields=fields)
    obj.deletion_policy = deletion_policy
    return obj


def _make_policy():
    return {
        'restrict_on': [{
            'table': 'sales_order_lines',
            'foreign_key': 'item_id',
            'condition': "status NOT IN ('closed', 'cancelled')",
            'message': LINE_RULE_MSG,
        }]
    }


def _deactivate_rule(preconditions=None):
    return MetaStateTransition(
        id="deactivate_item",
        name="停用物料",
        state_field="status",
        from_states=["active"],
        to_state="inactive",
        preconditions=preconditions if preconditions is not None else ["reference_restrict"],
    )


def _run(obj, rule, data, original_data, data_source):
    obj.rules = [rule]
    executor = ImplicitRuleChainExecutor(obj)
    node = executor.graph.nodes[rule.id]
    ctx = RuleChainContext(
        data=dict(data),
        original_data=dict(original_data),
        data_source=data_source,
    )
    return executor._execute_state_transition(node, ctx), ctx


class TestDeclaredPrecondition:

    def test_blocked_when_referenced(self):
        ds = _FakeDataSource(count=1)
        result, ctx = _run(
            _make_obj(_make_policy()), _deactivate_rule(),
            {"id": 7, "status": "inactive"}, {"id": 7, "status": "active"}, ds)

        assert result["success"] is False
        assert result["message"] == LINE_RULE_MSG
        assert result["changes"] == []
        assert "state_change" not in result
        assert result["validation"].success is False
        assert result["validation"].severity == "error"
        # 状态未被改写：无变更记录，输入值保持原样
        assert ctx.changed_fields == set()
        assert ctx.data == {"id": 7, "status": "inactive"}
        # 查询确实走了声明层的表/外键/条件，并绑定 record_id
        assert len(ds.calls) == 1
        sql, params = ds.calls[0]
        assert "sales_order_lines" in sql
        assert "item_id" in sql
        assert "status NOT IN ('closed', 'cancelled')" in sql
        assert params == [7]

    def test_written_when_no_reference(self):
        ds = _FakeDataSource(count=0)
        result, ctx = _run(
            _make_obj(_make_policy()), _deactivate_rule(),
            {"id": 7, "status": "inactive"}, {"id": 7, "status": "active"}, ds)

        assert result["success"] is True
        # chain 侧 `data` 即用户期望态（已等于 to_state），故无 diff；
        # 「状态推进已发生」的可观测信号是 state_change 存在。
        assert "state_change" in result
        assert result["state_change"].new_state == "inactive"
        assert result["changes"] == []
        assert ctx.data["status"] == "inactive"
        assert len(ds.calls) == 1


class TestPreconditionSkipped:

    def test_not_declared_does_not_query(self):
        ds = _FakeDataSource(count=99)
        result, ctx = _run(
            _make_obj(_make_policy()), _deactivate_rule(preconditions=[]),
            {"id": 7, "status": "inactive"}, {"id": 7, "status": "active"}, ds)

        assert result["success"] is True
        assert "state_change" in result
        assert ds.calls == []

    def test_missing_record_id_allows(self):
        ds = _FakeDataSource(count=99)
        result, ctx = _run(
            _make_obj(_make_policy()), _deactivate_rule(),
            {"status": "inactive"}, {"status": "active"}, ds)

        assert result["success"] is True
        assert "state_change" in result
        assert ds.calls == []

    def test_none_data_source_allows(self):
        result, ctx = _run(
            _make_obj(_make_policy()), _deactivate_rule(),
            {"id": 7, "status": "inactive"}, {"id": 7, "status": "active"}, None)

        assert result["success"] is True
        assert "state_change" in result
        assert ctx.data["status"] == "inactive"


class TestExecutePropagation:

    def test_violation_surfaces_as_chain_error(self):
        ds = _FakeDataSource(count=2)
        obj = _make_obj(_make_policy())
        rule = _deactivate_rule()
        obj.rules = [rule]
        executor = ImplicitRuleChainExecutor(obj)

        result = executor.execute(
            data={"id": 9, "status": "inactive"},
            original_data={"id": 9, "status": "active"},
            trigger=RuleTrigger.BEFORE_UPDATE,
            data_source=ds,
        )

        assert result.success is False
        assert LINE_RULE_MSG in result.errors
        assert result.state_changes == []
        assert result.changes == []
        assert any(v.success is False and v.rule_id == rule.id
                   for v in result.validations)
        # 状态未被链改写
        assert result.data["status"] == "inactive"


# ══════════════════════════════════════════════════════════════════════
# M6b 判定聚合方式 combine_mode
# ══════════════════════════════════════════════════════════════════════

def test_combine_mode_contract_constants():
    assert COMBINE_MODES == ('any', 'all')
    assert DEFAULT_COMBINE_MODE == 'all'


def test_meta_rule_declares_combine_mode():
    assert 'combine_mode' in {f.name for f in dataclasses.fields(MetaRule)}


@pytest.mark.parametrize('value', ['', None, '   '])
def test_undeclared_combine_mode_defaults_to_all(value):
    assert normalize_combine_mode(value) == 'all'
    assert validate_combine_mode(value) is None


@pytest.mark.parametrize('value', ['any', 'ALL', ' all '])
def test_declared_combine_mode_normalized(value):
    assert validate_combine_mode(value) is None
    assert normalize_combine_mode(value) in COMBINE_MODES


def test_unknown_combine_mode_rejected():
    reason = validate_combine_mode('first')
    assert reason is not None and 'first' in reason


def test_parse_rule_reads_combine_mode():
    rule = parse_rule({
        'id': 'R1', 'name': 'R1', 'type': 'constraint',
        'combine_mode': 'ANY', 'condition': 'deviation_qty > 0',
    })
    assert rule.combine_mode == 'any'


def test_parse_rule_defaults_combine_mode_to_empty():
    rule = parse_rule({
        'id': 'R1', 'name': 'R1', 'type': 'constraint',
        'condition': 'deviation_qty > 0',
    })
    assert rule.combine_mode == ''


def _cm_rule(rule_id, combine_mode=''):
    return type('Rule', (), {
        'id': rule_id,
        'combine_mode': combine_mode,
    })()


def _cm_object(rules):
    return type('MetaObject', (), {'id': 'inventory_count_line', 'rules': rules})()


def test_invalid_declared_combine_mode_reported():
    errors = validate_combine_modes([_cm_object([_cm_rule('R1', 'first')])])
    assert [error.code for error in errors] == ['RULE_COMBINE_MODE_INVALID']
    assert 'R1' in errors[0].message


def test_undeclared_combine_mode_is_default_not_error():
    assert validate_combine_modes([_cm_object([_cm_rule('R1')])]) == []


def test_legal_combine_modes_pass():
    assert validate_combine_modes([
        _cm_object([_cm_rule('R1', 'any'), _cm_rule('R2', 'all')]),
    ]) == []


# ══════════════════════════════════════════════════════════════════════
# M5 / FR-006 命中策略、排序契约与 unique 重叠检查
# ══════════════════════════════════════════════════════════════════════

def test_hit_policy_contract_constants():
    assert HIT_POLICIES == ('first', 'all', 'unique')
    assert DEFAULT_HIT_POLICY == 'first'
    assert ORDER_BY == ('priority DESC', 'effective_from DESC', 'id DESC')


def test_meta_rule_declares_hit_policy():
    assert 'hit_policy' in {f.name for f in dataclasses.fields(MetaRule)}


def test_meta_rule_declares_governance_fields():
    names = {f.name for f in dataclasses.fields(MetaRule)}
    assert {'version', 'effective_from', 'priority'} <= names


@pytest.mark.parametrize('value', ['', None, '   '])
def test_undeclared_hit_policy_defaults_to_first(value):
    assert normalize_hit_policy(value) == 'first'
    assert validate_hit_policy(value) is None


@pytest.mark.parametrize('value', ['first', 'ALL', ' unique '])
def test_declared_hit_policy_normalized(value):
    assert validate_hit_policy(value) is None
    assert normalize_hit_policy(value) in HIT_POLICIES


def test_unknown_hit_policy_rejected():
    reason = validate_hit_policy('priority_first')
    assert reason is not None and 'priority_first' in reason


def test_order_by_sql_renders_shared_constant():
    assert order_by_sql() == 'priority DESC, effective_from DESC, id DESC'
    assert order_by_sql('p') == (
        'p.priority DESC, p.effective_from DESC, p.id DESC')


def test_sort_rules_priority_desc_then_effective_then_id():
    rules = [
        {'id': 1, 'priority': 100, 'effective_from': '2026-01-01'},
        {'id': 3, 'priority': 200, 'effective_from': '2026-01-01'},
        {'id': 4, 'priority': 200, 'effective_from': '2026-06-01'},
        {'id': 5, 'priority': 200, 'effective_from': '2026-06-01'},
        {'id': 2, 'priority': 200},
    ]
    assert [rule['id'] for rule in sort_rules(rules)] == [5, 4, 3, 2, 1]


def test_sort_key_blank_effective_from_is_earliest():
    blank = sort_key({'id': 1, 'priority': 10})
    dated = sort_key(
        {'id': 1, 'priority': 10, 'effective_from': '2020-01-01'})
    assert blank[1] < dated[1]


def test_select_first_returns_single_hit():
    hits = [1, 2, 3]
    assert select(hits) == [1]
    assert select(hits, 'first') == [1]


def test_select_all_returns_every_hit():
    assert select([1, 2, 3], 'all') == [1, 2, 3]


def test_select_unique_is_model_time_only():
    with pytest.raises(ValueError):
        select([1], 'unique')


def _hp_rule(rule_id, hit_policy='', condition='amount > 100',
             rule_type='validation'):
    return type('Rule', (), {
        'id': rule_id,
        'hit_policy': hit_policy,
        'condition': condition,
        'rule_type': rule_type,
    })()


def _hp_object(rules):
    return type('MetaObject', (), {'id': 'purchase_order', 'rules': rules})()


def test_invalid_declared_hit_policy_reported():
    errors = validate_hit_policies([_hp_object([_hp_rule('R1', 'priority_first')])])
    assert [error.code for error in errors] == ['RULE_HIT_POLICY_INVALID']
    assert 'R1' in errors[0].message


def test_undeclared_hit_policy_is_default_not_error():
    assert validate_hit_policies([_hp_object([_hp_rule('R1')])]) == []


def test_unique_overlap_detected_by_normalized_condition():
    errors = validate_hit_policies([_hp_object([
        _hp_rule('R1', 'unique'),
        _hp_rule('R2', 'unique', condition=' amount >  100 '),
    ])])
    assert [error.code for error in errors] == ['RULE_OVERLAP']
    assert 'R1' in errors[0].message and 'R2' in errors[0].message


def test_unique_different_rule_type_or_condition_not_overlap():
    errors = validate_hit_policies([_hp_object([
        _hp_rule('R1', 'unique'),
        _hp_rule('R2', 'unique', condition='amount <= 100'),
        _hp_rule('R3', 'unique', rule_type='state_transition'),
    ])])
    assert errors == []