# -*- coding: utf-8 -*-
"""规则化收敛 M1/M2/M3 等价性与解释接口测试。

M1：等价性回归 + 静态守卫（Spec v1.3 FR-007 / FR-008 / FR-009 / FR-013）。
M2：状态机 / 审批注册表 / 单据流 / 加载期校验等价性回归
    （Spec v1.3 FR-004 / FR-005 / FR-006 / FR-012）。
M3：覆盖 FR-002 / FR-003 / FR-010 / FR-011：
  1. 六张层级映射运行时值与旧常量逐项相等；
  2. 层级深度由 profile 决定，授权链只认 scope_anchor；
  3. `dimension_levels` 声明完整；
  4. 组织边界候选推导 + 豁免理由校验；
  5. RuleProvider DB 门面委托；
  6. 统一 explain 四场景信封与只读性。

断言的是「迁移后读取结果与迁移前常量逐项相等」，不是新行为。
"""

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from meta.core import (
    approval_meta_loader,
    hierarchy_loader,
    state_machine_loader,
    system_field_loader,
)
from meta.core.models import registry
from meta.core.models_enums import RuleType
from meta.core.org_scope_validator import (
    candidate_org_scope_bos,
    load_exemptions,
    required_org_scope_bos,
)
from meta.core.rule_declaration_validator import (
    validate_approval,
    validate_doc_flow_rules,
    validate_numbering,
    validate_state_machines,
)
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.migrations.v214__doc_flow_shipment_issue_rule import RULE as V214_RULE
from meta.migrations.v215__doc_flow_stage2_rules import RULES as V215_RULES
from meta.migrations.v222__doc_flow_return_shipment_rule import (
    RETURN_RULE as V222_RULE,
)
from meta.services.document_approval_service import DocumentApprovalResolver
from meta.services.document_number_service import (
    DocumentNumberError,
    DocumentNumberService,
    _read_numbering,
    get_numbering_map,
)
from meta.services.field_policy_engine import FieldPolicyEngine

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

EXPECTED_NUMBERING = {
    'sales_order': {
        'no_field': 'order_no',
        'date_field': 'order_date',
        'type_table': 'type_definitions',
    },
    'purchase_order': {
        'no_field': 'order_no',
        'date_field': 'order_date',
        'type_table': 'type_definitions',
    },
    'receipt': {
        'no_field': 'receipt_no',
        'date_field': 'receipt_date',
        'type_table': 'type_definitions',
    },
    'transfer_order': {
        'no_field': 'transfer_order_no',
        'date_field': 'transfer_date',
        'type_table': 'type_definitions',
    },
    'transfer_shipment': {
        'no_field': 'shipment_no',
        'date_field': 'ship_date',
        'scope_bo': 'transfer_shipment',
        'fallback_sequence_code': 'TRS',
    },
}


# ---------------------------------------------------------------- 编号声明

def test_numbering_declarations_equal_legacy():
    mapping = get_numbering_map()
    for object_type, expected in EXPECTED_NUMBERING.items():
        assert object_type in mapping, '缺少 numbering 声明: %s' % object_type
        for key, value in expected.items():
            assert mapping[object_type].get(key) == value, (
                '%s.%s 期望 %r 实际 %r'
                % (object_type, key, value, mapping[object_type].get(key)))


def test_unknown_object_has_no_numbering():
    assert _read_numbering('__no_such_object__') is None


def test_external_number_unknown_object_keeps_error_rule():
    service = DocumentNumberService(object())
    with pytest.raises(DocumentNumberError) as exc_info:
        service.validate_external_number('__no_such_object__', 'X-0001')
    assert exc_info.value.rule == 'NUMBER_SEQUENCE_UNSUPPORTED'


# ---------------------------------------------------------------- 系统字段

EXPECTED_SYSTEM_FIELDS = {
    'id', '_id', 'tenant_id', 'created_at', 'updated_at',
    'created_by', 'updated_by', 'created_date', 'updated_date',
    'created_user', 'updated_user', 'is_system', 'system_flag', 'readonly',
}


def test_system_fields_declaration_equal_legacy():
    actual = system_field_loader.get_system_fields()
    assert set(actual) == EXPECTED_SYSTEM_FIELDS


def test_field_policy_engine_uses_declaration():
    engine = FieldPolicyEngine()
    assert engine._is_system_field('created_at') is True
    assert engine._is_system_field('readonly') is True
    assert engine._is_system_field('order_no') is False
    assert engine._is_system_field('amount') is False


# ---------------------------------------------------------------- 层级映射

EXPECTED_TABLE_MAP = {
    'product': 'products',
    'version': 'versions',
    'domain': 'domains',
    'sub_domain': 'sub_domains',
    'service_module': 'service_modules',
    'business_object': 'business_objects',
}

EXPECTED_DISPLAY_FIELD_MAP = {
    'product': 'name',
    'version': 'name',
    'domain': 'domain_name',
    'sub_domain': 'sub_domain_name',
    'service_module': 'name',
    'business_object': 'name',
}

EXPECTED_CODE_FIELD_MAP = {obj: 'code' for obj in EXPECTED_TABLE_MAP}

EXPECTED_PARENT_INFO_MAP = {
    'version': ('product', 'products', 'product_id', 'name'),
    'domain': ('version', 'versions', 'version_id', 'name'),
    'sub_domain': ('domain', 'domains', 'domain_id', 'name'),
    'service_module': ('sub_domain', 'sub_domains', 'sub_domain_id', 'name'),
    'business_object': ('service_module', 'service_modules',
                        'service_module_id', 'name'),
}


def test_table_map_equal_legacy():
    assert hierarchy_loader.get_table_map() == EXPECTED_TABLE_MAP


def test_display_field_map_equal_legacy():
    assert hierarchy_loader.get_display_field_map() == EXPECTED_DISPLAY_FIELD_MAP


def test_code_field_map_equal_legacy():
    assert hierarchy_loader.get_code_field_map() == EXPECTED_CODE_FIELD_MAP


def test_parent_info_map_equal_legacy():
    assert hierarchy_loader.get_parent_info_map() == EXPECTED_PARENT_INFO_MAP


def test_scope_chain_keeps_four_levels():
    """TBD-4：sub_domain 仍是授权叶子，service_module 不升第 5 锚点。"""
    assert hierarchy_loader.get_scope_chain() == [
        'product', 'version', 'domain', 'sub_domain']


# ---------------------------------------------------------------- 静态守卫

def test_static_guard_has_no_hardcoded_mapping():
    script = os.path.join(PROJECT_ROOT, 'scripts', 'check_rule_convergence.py')
    result = subprocess.run(
        [sys.executable, script],
        capture_output=True, text=True, cwd=PROJECT_ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


EXPECTED_SCHEDULE_STATES = ('planned', 'confirmed', 'completed', 'cancelled')
EXPECTED_SCHEDULE_TRANSITIONS = {
    'planned': ('confirmed', 'cancelled'),
    'confirmed': ('completed', 'cancelled'),
    'completed': (),
    'cancelled': (),
}
EXPECTED_SCHEDULE_TERMINAL = ('completed', 'cancelled')

EXPECTED_SERIAL_STATES = (
    'defined', 'in_stores', 'in_transit', 'issued',
    'shipped', 'consumed', 'returned', 'scrapped')
EXPECTED_SERIAL_TRANSITIONS = {
    'defined': ('in_stores', 'scrapped'),
    'in_stores': ('issued', 'in_transit', 'shipped', 'scrapped'),
    'in_transit': ('in_stores', 'shipped', 'scrapped'),
    'issued': ('shipped', 'consumed', 'returned', 'scrapped'),
    'shipped': ('in_stores', 'returned', 'scrapped'),
    'consumed': ('scrapped',),
    'returned': ('in_stores', 'scrapped'),
    'scrapped': (),
}
EXPECTED_SERIAL_TERMINAL = ('scrapped',)

EXPECTED_APPROVAL_TABLES = {
    'purchase_order': 'purchase_orders',
    'transfer_order': 'transfer_orders',
    'requisition': 'requisitions',
    'service_request': 'service_requests',
}


def _ensure_registry():
    if not registry.all():
        register_from_directory(get_yaml_schema_dir())


def _field(field_id):
    return SimpleNamespace(id=field_id, db_column=field_id)


def _state(code, category=''):
    return SimpleNamespace(code=code, category=category)


def _rule(from_states, to_state, state_field='status'):
    return SimpleNamespace(
        rule_type=RuleType.STATE_TRANSITION,
        state_field=state_field,
        from_states=from_states,
        to_state=to_state,
    )


# ---------------------------------------------------------------- 状态机

def test_schedule_machine_is_service_owned():
    """p2 B9.1：单据行禁止 YAML 状态机；R-SCH-9 状态图由守卫服务内联校验。"""
    assert state_machine_loader.get_state_machine('sales_order_schedule') is None
    from meta.services.sales_order_guard_service import (
        SCHEDULE_STATES, SCHEDULE_TERMINAL, SCHEDULE_TRANSITIONS)
    assert SCHEDULE_STATES == EXPECTED_SCHEDULE_STATES
    assert SCHEDULE_TERMINAL == EXPECTED_SCHEDULE_TERMINAL
    for source, targets in EXPECTED_SCHEDULE_TRANSITIONS.items():
        assert tuple(SCHEDULE_TRANSITIONS.get(source, ())) == targets


def test_schedule_terminal_cannot_move():
    from meta.services.sales_order_guard_service import (
        SCHEDULE_TERMINAL, SCHEDULE_TRANSITIONS)
    assert 'confirmed' in SCHEDULE_TRANSITIONS.get('planned', ())
    assert 'completed' in SCHEDULE_TRANSITIONS.get('confirmed', ())
    assert 'cancelled' in SCHEDULE_TRANSITIONS.get('planned', ())
    assert 'planned' not in SCHEDULE_TERMINAL
    assert 'planned' not in SCHEDULE_TRANSITIONS.get('completed', ())


def test_serial_machine_matches_legacy():
    machine = state_machine_loader.get_state_machine(
        'serial_number', 'usage_status')
    assert machine is not None, 'serial_number 未声明 usage_status 状态机'
    assert machine.states == EXPECTED_SERIAL_STATES
    assert machine.transitions == EXPECTED_SERIAL_TRANSITIONS
    assert machine.terminal == EXPECTED_SERIAL_TERMINAL


def test_serial_states_equal_service_constant():
    from meta.services.serial_number_service import USAGE_STATUSES

    machine = state_machine_loader.get_state_machine(
        'serial_number', 'usage_status')
    assert tuple(USAGE_STATUSES) == machine.states


def test_state_machines_are_hidden_and_not_triggered():
    """声明只作读取真源：hidden 保证 /state_transitions 输出不变，enabled=False 不接引擎。"""
    _ensure_registry()
    for object_id in ('serial_number',):
        meta_object = registry.get(object_id)
        rules = [
            rule for rule in (meta_object.rules or [])
            if rule.rule_type == RuleType.STATE_TRANSITION
        ]
        assert rules, '%s 缺少 state_transition 声明' % object_id
        for rule in rules:
            assert rule.enabled is False
            assert rule.ui_hints is not None and rule.ui_hints.hidden is True


# ---------------------------------------------------------------- 审批

def test_approval_meta_matches_legacy():
    for object_type, table in EXPECTED_APPROVAL_TABLES.items():
        meta = approval_meta_loader.get_approval_meta(object_type)
        assert meta['table'] == table

    purchase = approval_meta_loader.get_approval_meta('purchase_order')
    assert purchase['amount_fields'] == (
        'gross_amount', 'net_amount', 'total_amount', 'amount')

    for object_type in ('transfer_order', 'requisition', 'service_request'):
        assert approval_meta_loader.get_approval_meta(
            object_type)['amount_fields'] == ()


def test_approval_amount_priority():
    fields = approval_meta_loader.get_approval_meta(
        'purchase_order')['amount_fields']
    assert DocumentApprovalResolver._amount_of(
        {'gross_amount': 10.0, 'net_amount': 20.0}, fields) == 10.0
    assert DocumentApprovalResolver._amount_of(
        {'net_amount': 20.0, 'total_amount': 30.0}, fields) == 20.0
    assert DocumentApprovalResolver._amount_of(
        {'total_amount': 30.0, 'amount': 40.0}, fields) == 30.0
    assert DocumentApprovalResolver._amount_of({'amount': 40.0}, fields) == 40.0
    assert DocumentApprovalResolver._amount_of({}, fields) == 0.0


def test_unknown_object_has_no_approval_table():
    assert approval_meta_loader.get_approval_meta(
        '__no_such_object__')['table'] == ''


# ---------------------------------------------------------------- 加载期校验

def test_declarations_of_migrated_objects_are_clean():
    _ensure_registry()
    state_objects = [
        registry.get(object_id)
        for object_id in ('sales_order_schedule', 'serial_number')]
    approval_objects = [
        registry.get(object_id) for object_id in (
            'purchase_order', 'transfer_order', 'requisition',
            'service_request')]
    numbering_objects = [
        registry.get(object_id) for object_id in (
            'sales_order', 'purchase_order', 'receipt', 'transfer_order',
            'transfer_shipment')]

    errors = validate_state_machines(state_objects)
    errors.extend(validate_approval(approval_objects))
    errors.extend(validate_numbering(numbering_objects))
    assert errors == [], '\n'.join(str(item) for item in errors)


def test_state_machine_validator_negative():
    objects = [
        SimpleNamespace(
            id='undeclared', fields=[_field('status')],
            rules=[_rule(['planned'], 'done')],
            states=[_state('planned', 'initial')]),
        SimpleNamespace(
            id='terminal_out', fields=[_field('status')],
            rules=[_rule(['done'], 'planned')],
            states=[_state('planned', 'initial'), _state('done', 'terminal')]),
        SimpleNamespace(
            id='orphan', fields=[_field('status')],
            rules=[_rule(['planned'], 'confirmed')],
            states=[_state('planned', 'initial'), _state('confirmed'),
                    _state('lonely')]),
        SimpleNamespace(
            id='field_missing', fields=[_field('other')],
            rules=[_rule(['planned'], 'confirmed')],
            states=[_state('planned', 'initial'), _state('confirmed')]),
    ]
    codes = {item.code for item in validate_state_machines(objects)}
    assert 'STATE_UNDECLARED' in codes
    assert 'STATE_TERMINAL_OUTGOING' in codes
    assert 'STATE_ORPHAN' in codes
    assert 'STATE_FIELD_MISSING' in codes


def test_approval_validator_negative():
    objects = [
        SimpleNamespace(
            id='bad_table', table_name='bad_tables',
            fields=[_field('gross_amount')],
            approval={'table': 'unknown_table',
                      'amount_fields': ['gross_amount']}),
        SimpleNamespace(
            id='bad_amount', table_name='bad_amounts', fields=[_field('id')],
            approval={'table': 'bad_amounts',
                      'amount_fields': ['gross_amount']}),
    ]
    codes = {item.code for item in validate_approval(objects)}
    assert 'APPROVAL_TABLE_UNKNOWN' in codes
    assert 'APPROVAL_AMOUNT_FIELD_MISSING' in codes


def test_numbering_validator_negative():
    objects = [
        SimpleNamespace(
            id='bad_numbering', fields=[_field('id')],
            numbering={'no_field': 'missing_no', 'date_field': 'missing_date'}),
    ]
    codes = {item.code for item in validate_numbering(objects)}
    assert codes == {'NUMBERING_FIELD_MISSING'}


# ---------------------------------------------------------------- 单据流

def test_doc_flow_baseline_unchanged():
    assert V214_RULE['rule_id'] == 'shipment_line_to_issue_txn'
    assert len(V215_RULES) == 6
    assert V222_RULE['rule_id'] == 'shipment_line_to_return_in_txn'

    _ensure_registry()
    rules = [dict(V214_RULE), dict(V222_RULE)] + [dict(item) for item in V215_RULES]
    errors = validate_doc_flow_rules(rules)
    assert errors == [], '\n'.join(str(item) for item in errors)


def test_doc_flow_validator_negative():
    _ensure_registry()
    rules = [{
        'rule_id': 'bad_rule',
        'source_bo': '__no_such_source__',
        'target_bo': '__no_such_target__',
        'source_qty_field': 'qty',
    }]
    codes = {item.code for item in validate_doc_flow_rules(rules)}
    assert 'DOC_FLOW_SOURCE_UNKNOWN' in codes

    duplicated = [
        {'rule_id': 'dup', 'source_bo': 'shipment_line', 'target_bo': 'inventory_transaction', 'source_qty_field': 'quantity'},
        {'rule_id': 'dup', 'source_bo': 'shipment_line', 'target_bo': 'inventory_transaction', 'source_qty_field': 'quantity'},
    ]
    codes = {item.code for item in validate_doc_flow_rules(duplicated)}
    assert 'DOC_FLOW_DUPLICATE' in codes


# ---------------------------------------------------------------- 静态守卫

def test_static_guard_passes():
    result = subprocess.run(
        [sys.executable,
         os.path.join(PROJECT_ROOT, 'scripts', 'check_rule_convergence.py')],
        cwd=PROJECT_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout


def _load_registry():
    if not registry.all():
        registry.reload(get_yaml_schema_dir())
    return registry


# ---------------------------------------------------------------------------
# FR-002：映射等价性
# ---------------------------------------------------------------------------

def test_table_parent_display_code_equivalent():
    expected_tables = {
        'product': 'products',
        'version': 'versions',
        'domain': 'domains',
        'sub_domain': 'sub_domains',
        'service_module': 'service_modules',
        'business_object': 'business_objects',
    }
    expected_parent_fk = {
        'version': 'product_id',
        'domain': 'version_id',
        'sub_domain': 'domain_id',
        'service_module': 'sub_domain_id',
        'business_object': 'service_module_id',
    }
    expected_display = {
        'product': 'name',
        'version': 'name',
        'domain': 'domain_name',
        'sub_domain': 'sub_domain_name',
        'service_module': 'name',
        'business_object': 'name',
    }

    assert hierarchy_loader.get_table_map() == expected_tables
    assert {
        obj: info[2] for obj, info in hierarchy_loader.get_parent_info_map().items()
    } == expected_parent_fk
    assert hierarchy_loader.get_display_field_map() == expected_display
    assert hierarchy_loader.get_code_field_map() == {
        obj: 'code' for obj in expected_tables
    }


def test_child_type_map_default_profile():
    assert hierarchy_loader.get_child_type_map('default') == {
        'product': ['version'],
        'version': ['domain'],
        'domain': ['sub_domain'],
        'sub_domain': [],
    }


def test_child_type_map_full_profile():
    full = hierarchy_loader.get_child_type_map('full', include_extra=True)
    assert full == {
        'product': ['version'],
        'version': ['domain'],
        'domain': ['sub_domain'],
        'sub_domain': ['service_module'],
        'service_module': ['business_object'],
        'business_object': [],
        'org': ['org'],
    }
    assert 'relationship' not in full


def test_scope_chain_is_four_layers():
    assert hierarchy_loader.get_scope_chain() == [
        'product', 'version', 'domain', 'sub_domain',
    ]


def test_dimension_levels_declared():
    levels = hierarchy_loader.get_dimension_levels()
    assert [lv.object for lv in levels] == [
        'product', 'version', 'domain', 'sub_domain',
        'service_module', 'business_object', 'relationship',
    ]
    for lv in levels:
        assert lv.level_type in ('entity', 'association')
        if lv.level_type == 'entity':
            assert lv.owner_field == 'owner_id'
        else:
            assert lv.owner_field is None
    assert [lv.level for lv in levels] == list(range(7))
    assert [lv.parent_level for lv in levels] == [None, 0, 1, 2, 3, 4, 5]
    assert [lv.scope_anchor for lv in levels] == [
        True, True, True, True, False, False, False,
    ]


def test_child_type_is_derived_not_literal():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
    targets = [
        'meta/services/permission_dimension_engine.py',
        'meta/services/management_dimension_engine.py',
        'meta/services/condition_permission_service.py',
    ]
    for relative_path in targets:
        with open(os.path.join(root, relative_path), 'r', encoding='utf-8') as handle:
            text = handle.read()
        assert 'CHILD_TYPE_MAP = {' not in text, relative_path


def test_value_help_hierarchy_dims_derived():
    expected = {'version', 'domain', 'sub_domain', 'service_module', 'business_object'}
    derived = {
        lv.object for lv in hierarchy_loader.get_dimension_levels()
        if lv.level > 0 and lv.level_type == 'entity'
    }
    assert derived == expected

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
    with open(os.path.join(root, 'meta/core/value_help_providers.py'),
              'r', encoding='utf-8') as handle:
        text = handle.read()
    assert "'version', 'domain', 'sub_domain', 'service_module', 'business_object'" not in text


def test_unknown_dimension_profile_raises():
    assert hierarchy_loader.get_dimension_profiles() == {'default': 4, 'full': 6}
    with pytest.raises(ValueError):
        hierarchy_loader.get_dimension_profile_depth('nope')
    with pytest.raises(ValueError):
        hierarchy_loader.get_child_type_map('nope')


# ---------------------------------------------------------------------------
# FR-003：组织边界推导
# ---------------------------------------------------------------------------

def test_org_scope_candidates_are_derived():
    registry_obj = _load_registry()
    candidates = candidate_org_scope_bos(registry_obj)
    required = required_org_scope_bos(registry_obj)
    assert required
    assert required.issubset(candidates)
    # [D14-15 回收] 锁定推导数量，禁止用 >= 放宽掩盖集合漂移
    # 2026-12-27：新增绩效评估引擎 + 供应商品类授权对象 41 个后 144 → 185
    assert len(required) == 185
    import meta.core.org_scope_validator as validator_module
    assert not hasattr(validator_module, 'REQUIRED_ORG_SCOPE_BOS')


def test_org_scope_exemptions_have_reason():
    exemptions = load_exemptions()
    assert exemptions
    assert all(reason.strip() for reason in exemptions.values())


# ---------------------------------------------------------------------------
# FR-010：Provider facade
# ---------------------------------------------------------------------------

def test_rule_provider_doc_flow_facade(monkeypatch):
    sentinel = {'rule_id': 'R-TEST', 'enabled': True}
    import meta.core.doc_flow_rule_store as store
    monkeypatch.setattr(store, 'get_rule', lambda data_source, rule_id: sentinel)

    from meta.core.rule_provider import get_doc_flow_rule
    assert get_doc_flow_rule(object(), 'R-TEST') is sentinel


# ---------------------------------------------------------------------------
# FR-011：统一 explain
# ---------------------------------------------------------------------------

EXPECTED_KEYS = {
    'ok', 'scenario', 'decision', 'rule_id', 'source', 'reason',
    'factors', 'elapsed_ms',
}


def test_explain_state_transition_allowed():
    from meta.core.rule_explainer import explain

    result = explain(
        'serial_number', 'state_transition', state_field='usage_status',
        from_state='in_stores', to_state='issued',
    )
    assert set(result) == EXPECTED_KEYS
    assert result['ok'] is True
    assert result['decision'] == 'allowed'
    assert result['rule_id'] == 'serial_to_issued'
    assert result['source'] == 'yaml'


def test_explain_state_transition_rejected():
    from meta.core.rule_explainer import explain

    result = explain(
        'serial_number', 'state_transition', state_field='usage_status',
        from_state='defined', to_state='issued',
    )
    assert result['decision'] == 'rejected'
    assert result['reason'] == 'transition_undeclared'
    assert result['factors']['allowed_to_states'] == ['in_stores', 'scrapped']


def test_explain_state_transition_is_read_only():
    from meta.core.rule_explainer import explain

    class _NoExecuteDataSource:
        def execute(self, *args, **kwargs):  # pragma: no cover - 只读断言
            raise AssertionError('explain 不应访问数据库')

        def query(self, *args, **kwargs):  # pragma: no cover
            raise AssertionError('explain 不应访问数据库')

    result = explain(
        'serial_number', 'state_transition', state_field='usage_status',
        from_state='defined', to_state='in_stores',
        data_source=_NoExecuteDataSource(),
    )
    assert result['decision'] == 'allowed'


def test_explain_default_envelope(monkeypatch):
    import meta.core.action_executor as action_executor
    import meta.core.rule_executor as rule_executor

    class _StubExecutor:
        def __init__(self, ds, engine):
            pass

        def dry_run_defaults(self, meta_obj, data, original_data=None):
            return {
                'success': True,
                'logs': [{
                    'rule_id': 'R-DEF-1',
                    'hit': True,
                    'value': 'X',
                    'target_field': 'code',
                    'skip_reason': None,
                }],
                'auto_filled_fields': {'code': 'X'},
            }

    monkeypatch.setattr(action_executor, 'ActionExecutor', _StubExecutor)
    monkeypatch.setattr(rule_executor, 'RuleEngine', lambda ds: object())

    from meta.core.rule_explainer import explain
    result = explain('item', 'default', data={})
    # default 场景额外回传 detail（命中规则明细），其余场景无此键
    assert set(result) == EXPECTED_KEYS | {'detail'}
    assert result['decision'] == 'applied'
    assert result['rule_id'] == 'R-DEF-1'


def test_explain_permission_envelope(monkeypatch):
    import meta.core.permission_explainer as permission_explainer

    class _StubExplainer:
        def explain(self, user_id, object_type, action_id):
            return {
                'granted': False,
                'steps': [{'step': 3, 'name': 'data_scope', 'passed': False}],
            }

    monkeypatch.setattr(
        permission_explainer, 'get_permission_explainer', lambda: _StubExplainer())

    from meta.core.rule_explainer import explain
    result = explain('item', 'permission', user_id=7, action_id='read')
    assert set(result) == EXPECTED_KEYS
    assert result['decision'] == 'denied'
    assert result['reason'] == 'step_3:data_scope'
    assert result['source'] == 'db'


def test_explain_approval_envelope(monkeypatch):
    # rule_explainer 通过 hook 注册表解析审批解析器（跨层回调），
    # 因此测试需替换 hook 实现而非 document_approval_service 模块属性。
    from meta.core import hook_registry

    class _StubResolver:
        def __init__(self, data_source):
            pass

        def resolve(self, object_type, record_id):
            return {
                'required': True,
                'policy_code': 'AP-001',
                'amount': 1000,
                'steps': [{'level': 1}],
            }

    monkeypatch.setitem(
        hook_registry._HOOKS, 'document_approval.service', _StubResolver)

    from meta.core.rule_explainer import explain
    result = explain('purchase_order', 'approval', record_id=1)
    assert set(result) == EXPECTED_KEYS
    assert result['decision'] == 'matched'
    assert result['rule_id'] == 'AP-001'
    assert result['factors']['amount'] == 1000


def test_explain_invalid_input():
    from meta.core.rule_explainer import explain

    with pytest.raises(ValueError):
        explain('item', 'unknown_scenario')
    with pytest.raises(ValueError):
        explain('not_registered_object', 'state_transition',
                from_state='a', to_state='b')
    with pytest.raises(ValueError):
        explain('item', 'permission')


def test_explain_result_is_json_serializable():
    from meta.core.rule_explainer import explain

    result = explain(
        'sales_order_schedule', 'state_transition',
        from_state='planned', to_state='cancelled',
    )
    assert json.dumps(result, ensure_ascii=False)