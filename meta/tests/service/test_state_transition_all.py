# -*- coding: utf-8 -*-
"""「状态迁移执行」合并测试：apply_state 统一入口 + side_effects 执行器。

合并来源：
  · test_state_action.py（apply_state 统一状态写入入口，spec-p4 §5 G1/G2）
  · test_state_side_effects.py（状态转换 side_effects 执行器，P1-1 C4-a）
"""

import os
import sys
from datetime import datetime

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, PROJECT_ROOT)

from meta.core import bo_status_event
from meta.core.bo_error import BoDomainError
from meta.core.concurrency_policy import ConcurrencyPolicy
from meta.core.event_outbox import EventContractRegistry
from meta.core.models import (
    MetaField, MetaObject, MetaStateTransition, StateTransitionSideEffect, FieldType,
)
from meta.core.rule_chain import ImplicitRuleChainExecutor, RuleChainContext
from meta.core.rule_executor import RuleContext, StateTransitionExecutor
from meta.core.state_action import apply_state
from meta.core.state_side_effects import (
    SideEffectDeclarationError,
    apply_state_side_effects,
    evaluate_side_effect_value,
    validate_schema_dir_side_effects,
    validate_side_effects,
)
from meta.core.transition_engine import Transition
from meta.core.transition_service import (
    CODE_RECORD_NOT_FOUND,
    TransitionConflict,
    TransitionService,
)
from meta.tests.shared import transition_event_fixtures as fixtures


# ===========================================================================
# 来源：test_state_action.py
# ===========================================================================

BO_ID = 'demo'
TABLE = fixtures.DEMO_TABLE
TRANSITIONS = (Transition(object_type=BO_ID, action='submit',
                          from_states=('draft',), to_state='submitted'),)


@pytest.fixture()
def ds(monkeypatch):
    # 测试库没有 YAML 注册表：放行表名 + 空契约（不投递事件）
    monkeypatch.setattr('meta.core.table_name_validator.validate_table_name',
                        lambda name: name)
    monkeypatch.setattr(bo_status_event, '_contract_registry',
                        EventContractRegistry)
    monkeypatch.setattr('meta.core.transition_service.load_transitions',
                        lambda: {BO_ID: TRANSITIONS})
    data_source = fixtures.new_connection()
    yield data_source
    data_source.close()


def test_apply_state_updates_status_and_extra_fields(ds):
    result = apply_state(ds, BO_ID, TABLE, 'submit', 1,
                         extra_fields={'code': 'D2'})

    assert result['to_state'] == 'submitted'
    assert fixtures.status_of(ds) == 'submitted'
    assert fixtures.code_of(ds) == 'D2'
    assert fixtures.updated_at_of(ds)


def test_dry_run_returns_plan_without_writing(ds):
    plan = apply_state(ds, BO_ID, TABLE, 'submit', 1, dry_run=True,
                       extra_fields={'code': 'D3'})

    assert plan['dry_run'] is True
    assert plan['from_state'] == 'draft'
    assert plan['to_state'] == 'submitted'
    assert plan['extra_fields'] == {'code': 'D3'}
    assert fixtures.status_of(ds) == 'draft'
    assert fixtures.code_of(ds) == 'D1'
    assert fixtures.outbox_count(ds) == 0


def test_undeclared_action_rejected_and_record_unchanged(ds):
    with pytest.raises(TransitionConflict):
        apply_state(ds, BO_ID, TABLE, 'approve', 1)

    assert fixtures.status_of(ds) == 'draft'
    assert fixtures.code_of(ds) == 'D1'


def test_missing_record_raises_record_not_found(ds):
    with pytest.raises(TransitionConflict) as excinfo:
        apply_state(ds, BO_ID, TABLE, 'submit', 999)

    assert excinfo.value.code == CODE_RECORD_NOT_FOUND


def test_error_factory_maps_conflict_to_domain_error(ds):
    def _factory(exc):
        return BoDomainError(str(exc), code='E_DEMO_CONFLICT', rule='DEMO_RULE')

    with pytest.raises(BoDomainError) as excinfo:
        apply_state(ds, BO_ID, TABLE, 'approve', 1, error_factory=_factory)

    assert excinfo.value.code == 'E_DEMO_CONFLICT'
    assert excinfo.value.rule == 'DEMO_RULE'
    assert excinfo.value.to_dict()['code'] == 'E_DEMO_CONFLICT'
    assert fixtures.status_of(ds) == 'draft'


def test_explicit_to_state_conflicting_with_declaration_rejected(ds):
    service = TransitionService(ds, BO_ID, TABLE, transitions=TRANSITIONS)

    with pytest.raises(TransitionConflict):
        service.apply('submit', 1, from_state='draft', to_state='closed')

    assert fixtures.status_of(ds) == 'draft'


# ---------------------------------------------------------------- P4-2 T1/T2/T7

def _transitions_with(**overrides):
    kwargs = dict(object_type=BO_ID, action='submit',
                  from_states=('draft',), to_state='submitted')
    kwargs.update(overrides)
    return (Transition(**kwargs),)


def test_gate_satisfied_allows_transition(ds, monkeypatch):
    monkeypatch.setattr(
        'meta.core.transition_service.load_transitions',
        lambda: {BO_ID: _transitions_with(
            gate=({'field': 'code', 'op': 'eq', 'value': 'D1'},))})

    result = apply_state(ds, BO_ID, TABLE, 'submit', 1)

    assert result['to_state'] == 'submitted'
    assert fixtures.status_of(ds) == 'submitted'


def test_gate_unsatisfied_rejects_with_code_and_keeps_record(ds, monkeypatch):
    monkeypatch.setattr(
        'meta.core.transition_service.load_transitions',
        lambda: {BO_ID: _transitions_with(
            gate=({'field': 'code', 'op': 'eq', 'value': 'D9'},))})

    with pytest.raises(TransitionConflict) as excinfo:
        apply_state(ds, BO_ID, TABLE, 'submit', 1)

    assert excinfo.value.code == 'E_TRANSITION_GATE_FAILED'
    assert fixtures.status_of(ds) == 'draft'


def test_reason_required_must_be_provided(ds, monkeypatch):
    monkeypatch.setattr(
        'meta.core.transition_service.load_transitions',
        lambda: {BO_ID: _transitions_with(
            reason_required=True, reason_codes=('PRICE', 'STOCK'))})

    with pytest.raises(TransitionConflict) as excinfo:
        apply_state(ds, BO_ID, TABLE, 'submit', 1)

    assert excinfo.value.code == 'E_REASON_REQUIRED'
    assert fixtures.status_of(ds) == 'draft'


def test_reason_code_must_be_in_declared_domain(ds, monkeypatch):
    monkeypatch.setattr(
        'meta.core.transition_service.load_transitions',
        lambda: {BO_ID: _transitions_with(
            reason_required=True, reason_codes=('PRICE', 'STOCK'))})

    with pytest.raises(TransitionConflict) as excinfo:
        apply_state(ds, BO_ID, TABLE, 'submit', 1, reason_code='OTHER')

    assert excinfo.value.code == 'E_REASON_INVALID'


def test_valid_reason_code_passes_and_plan_reports_it(ds, monkeypatch):
    monkeypatch.setattr(
        'meta.core.transition_service.load_transitions',
        lambda: {BO_ID: _transitions_with(
            reason_required=True, reason_codes=('PRICE', 'STOCK'))})

    plan = apply_state(ds, BO_ID, TABLE, 'submit', 1,
                       reason_code='PRICE', dry_run=True)
    assert plan['reason_code'] == 'PRICE'

    result = apply_state(ds, BO_ID, TABLE, 'submit', 1, reason_code='PRICE')
    assert result['to_state'] == 'submitted'


def test_enforced_effect_without_executor_is_rejected(ds, monkeypatch):
    monkeypatch.setattr(
        'meta.core.transition_service.load_transitions',
        lambda: {BO_ID: _transitions_with(effects=('audit',))})
    monkeypatch.setattr('meta.core.state_action.effects_loader.is_enforced',
                        lambda name: name == 'audit')

    with pytest.raises(TransitionConflict) as excinfo:
        apply_state(ds, BO_ID, TABLE, 'submit', 1)

    assert excinfo.value.code == 'E_EFFECT_NOT_IMPLEMENTED'
    assert fixtures.status_of(ds) == 'draft'


def test_declared_effect_executor_runs_after_transition(ds, monkeypatch):
    monkeypatch.setattr(
        'meta.core.transition_service.load_transitions',
        lambda: {BO_ID: _transitions_with(effects=('audit',))})
    calls = []

    result = apply_state(ds, BO_ID, TABLE, 'submit', 1,
                         effect_handlers={'audit': lambda: calls.append('audit')})

    assert result['to_state'] == 'submitted'
    assert calls == ['audit']
    assert fixtures.status_of(ds) == 'submitted'


# ---------------------------------------------------------------- P4-3 T3
# validations（拒绝型）/ determinations（派生型）分离。

PRICED_TABLE = fixtures.PRICED_TABLE


@pytest.fixture()
def priced_ds(monkeypatch):
    monkeypatch.setattr('meta.core.table_name_validator.validate_table_name',
                        lambda name: name)
    monkeypatch.setattr(bo_status_event, '_contract_registry',
                        EventContractRegistry)
    connection = fixtures.new_priced_connection()
    yield connection
    connection.close()


def _priced_transition(**kwargs):
    return (Transition(object_type=BO_ID, action='post',
                       from_states=('draft',), to_state='posted', **kwargs),)


def test_determinations_are_computed_and_written(priced_ds):
    transitions = _priced_transition(determinations=(
        {'field': 'amount', 'op': 'mul', 'inputs': ('qty', 'price')},))

    result = apply_state(priced_ds, BO_ID, PRICED_TABLE, 'post', 1,
                         transitions=transitions)

    assert result['to_state'] == 'posted'
    assert fixtures.amount_of(priced_ds) == pytest.approx(7.0)


def test_dry_run_reports_determinations_without_writing(priced_ds):
    transitions = _priced_transition(determinations=(
        {'field': 'amount', 'op': 'mul', 'inputs': ('qty', 'price')},))

    plan = apply_state(priced_ds, BO_ID, PRICED_TABLE, 'post', 1,
                       transitions=transitions, dry_run=True)

    assert plan['determinations'] == pytest.approx({'amount': 7.0})
    assert fixtures.amount_of(priced_ds) is None


def test_validation_failure_rejects_without_writing(priced_ds):
    transitions = _priced_transition(validations=(
        {'field': 'qty', 'op': 'gte', 'value': 10},))

    with pytest.raises(TransitionConflict) as excinfo:
        apply_state(priced_ds, BO_ID, PRICED_TABLE, 'post', 1,
                    transitions=transitions)

    assert excinfo.value.code == 'E_VALIDATION_FAILED'
    assert fixtures.priced_status_of(priced_ds) == 'draft'


def test_validation_passes_when_condition_holds(priced_ds):
    transitions = _priced_transition(validations=(
        {'field': 'qty', 'op': 'gte', 'value': 1},))

    result = apply_state(priced_ds, BO_ID, PRICED_TABLE, 'post', 1,
                         transitions=transitions)

    assert result['to_state'] == 'posted'


def test_determination_with_non_numeric_input_is_rejected(priced_ds):
    transitions = _priced_transition(determinations=(
        {'field': 'amount', 'op': 'mul', 'inputs': ('qty', 'status')},))

    with pytest.raises(TransitionConflict) as excinfo:
        apply_state(priced_ds, BO_ID, PRICED_TABLE, 'post', 1,
                    transitions=transitions)

    assert excinfo.value.code == 'E_DETERMINATION_FAILED'


# ---------------------------------------------------------------- P4-5a T4
VERSIONED_TABLE = fixtures.VERSIONED_TABLE


@pytest.fixture()
def versioned_ds(monkeypatch):
    """带 version 列的内存库；并发策略固定为 optimistic。"""
    monkeypatch.setattr('meta.core.table_name_validator.validate_table_name',
                        lambda name: name)
    monkeypatch.setattr(bo_status_event, '_contract_registry',
                        EventContractRegistry)
    monkeypatch.setattr('meta.core.transition_service.load_transitions',
                        lambda: {BO_ID: TRANSITIONS})
    monkeypatch.setattr(
        'meta.core.concurrency_policy.get_policy',
        lambda object_type: ConcurrencyPolicy(
            object_type=object_type, field='version'))
    connection = fixtures.new_versioned_connection()
    yield connection
    connection.close()


def test_version_is_incremented_without_expected_value(versioned_ds):
    result = apply_state(versioned_ds, BO_ID, VERSIONED_TABLE, 'submit', 1)

    assert result['to_state'] == 'submitted'
    assert 'new_version' not in result
    assert fixtures.version_of(versioned_ds) == 4


def test_expected_version_passes_and_reports_new_version(versioned_ds):
    result = apply_state(versioned_ds, BO_ID, VERSIONED_TABLE, 'submit', 1,
                         expected_version=3)

    assert result['new_version'] == 4
    assert fixtures.version_of(versioned_ds) == 4


def test_stale_expected_version_is_rejected(versioned_ds):
    with pytest.raises(TransitionConflict) as excinfo:
        apply_state(versioned_ds, BO_ID, VERSIONED_TABLE, 'submit', 1,
                    expected_version=2)

    assert excinfo.value.code == 'E_VERSION_CONFLICT'
    assert fixtures.versioned_status_of(versioned_ds) == 'draft'
    assert fixtures.version_of(versioned_ds) == 3


def test_required_version_missing_is_rejected(versioned_ds, monkeypatch):
    monkeypatch.setattr(
        'meta.core.concurrency_policy.get_policy',
        lambda object_type: ConcurrencyPolicy(
            object_type=object_type, field='version', required=True))

    with pytest.raises(TransitionConflict) as excinfo:
        apply_state(versioned_ds, BO_ID, VERSIONED_TABLE, 'submit', 1)

    assert excinfo.value.code == 'E_VERSION_REQUIRED'
    assert fixtures.versioned_status_of(versioned_ds) == 'draft'


def test_dry_run_skips_version_check(versioned_ds):
    plan = apply_state(versioned_ds, BO_ID, VERSIONED_TABLE, 'submit', 1,
                       expected_version=1, dry_run=True)

    assert plan['dry_run'] is True
    assert fixtures.versioned_status_of(versioned_ds) == 'draft'
    assert fixtures.version_of(versioned_ds) == 3


# ===========================================================================
# 来源：test_state_side_effects.py
#
# 覆盖点：
# - 声明解析白名单：NOW() / <field> +/- 数字 / 字面量；非法表达式抛错
# - flat 执行器（StateTransitionExecutor）与状态字段同批写入
# - chain 执行器（ImplicitRuleChainExecutor）与 flat 共用同一实现
# - 对象不存在的 target 字段跳过（不写坏 SQL）
# - reload 前置校验：schema 目录内非法声明立即失败
# ===========================================================================

def _make_obj(with_delivered_at=True):
    fields = [
        MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id"),
        MetaField(id="status", name="状态", field_type=FieldType.STRING, db_column="status"),
        MetaField(id="retry_count", name="重试次数", field_type=FieldType.INTEGER,
                  db_column="retry_count"),
    ]
    if with_delivered_at:
        fields.append(MetaField(id="delivered_at", name="投递时间",
                                field_type=FieldType.DATETIME, db_column="delivered_at"))
    return MetaObject(id="se_events", name="事件（副作用测试）", table_name="se_events",
                      fields=fields)


def _deliver_rule(side_effects=None):
    return MetaStateTransition(
        id="deliver_event",
        name="投递成功",
        state_field="status",
        from_states=["processing"],
        to_state="delivered",
        side_effects=side_effects if side_effects is not None else [
            StateTransitionSideEffect(type="set_field", target="delivered_at", value="NOW()"),
        ],
    )


# ---- 表达式白名单 ----

class TestSideEffectExpressions:

    def test_now_expression_returns_datetime(self):
        value = evaluate_side_effect_value("NOW()", lambda field: None)
        assert isinstance(value, datetime)

    def test_arithmetic_uses_current_value(self):
        assert evaluate_side_effect_value("retry_count + 1",
                                          lambda field: 2) == 3
        assert evaluate_side_effect_value("retry_count - 1",
                                          lambda field: 2) == 1

    def test_arithmetic_none_treated_as_zero(self):
        assert evaluate_side_effect_value("retry_count + 1",
                                          lambda field: None) == 1

    def test_empty_string_is_literal(self):
        assert evaluate_side_effect_value("", lambda field: None) == ""

    def test_plain_text_is_literal(self):
        assert evaluate_side_effect_value("已完成", lambda field: None) == "已完成"

    def test_negative_number_literal(self):
        assert evaluate_side_effect_value("-5", lambda field: None) == -5

    def test_non_string_value_passthrough(self):
        assert evaluate_side_effect_value(5, lambda field: None) == 5
        assert evaluate_side_effect_value(None, lambda field: None) is None

    def test_call_expression_rejected(self):
        with pytest.raises(SideEffectDeclarationError):
            evaluate_side_effect_value("os.system('rm')", lambda field: None)

    def test_arithmetic_between_fields_rejected(self):
        with pytest.raises(SideEffectDeclarationError):
            evaluate_side_effect_value("retry_count + other", lambda field: None)

    def test_unsupported_type_rejected(self):
        with pytest.raises(SideEffectDeclarationError):
            validate_side_effects([{"type": "send_email", "target": "x", "value": "a"}])

    def test_missing_target_rejected(self):
        with pytest.raises(SideEffectDeclarationError):
            validate_side_effects([{"type": "set_field", "value": "NOW()"}])

    def test_non_numeric_base_raises(self):
        with pytest.raises(SideEffectDeclarationError):
            evaluate_side_effect_value("retry_count + 1", lambda field: "abc")


# ---- flat 执行器 ----

class TestFlatExecutorSideEffects:

    def test_delivered_at_written_in_same_batch(self):
        obj = _make_obj()
        ctx = RuleContext(obj, {"id": 1, "status": "delivered"},
                          {"id": 1, "status": "processing"})
        result = StateTransitionExecutor().execute(_deliver_rule(), ctx)

        assert result.success is True, result.message
        assert ctx.data["status"] == "delivered"
        assert isinstance(ctx.data["delivered_at"], datetime)
        assert "delivered_at" in ctx.changed_fields

    def test_retry_count_incremented(self):
        obj = _make_obj()
        rule = MetaStateTransition(
            id="retry_event", name="重试", state_field="status",
            from_states=["failed"], to_state="pending",
            side_effects=[StateTransitionSideEffect(
                type="set_field", target="retry_count", value="retry_count + 1")],
        )
        ctx = RuleContext(obj, {"id": 1, "status": "pending", "retry_count": 2},
                          {"id": 1, "status": "failed", "retry_count": 2})
        result = StateTransitionExecutor().execute(rule, ctx)

        assert result.success is True, result.message
        assert ctx.data["retry_count"] == 3

    def test_unknown_target_skipped(self):
        obj = _make_obj(with_delivered_at=False)
        ctx = RuleContext(obj, {"id": 1, "status": "delivered"},
                          {"id": 1, "status": "processing"})
        result = StateTransitionExecutor().execute(_deliver_rule(), ctx)

        assert result.success is True, result.message
        assert "delivered_at" not in ctx.data

    def test_no_side_effects_keeps_behavior(self):
        obj = _make_obj()
        ctx = RuleContext(obj, {"id": 1, "status": "delivered"},
                          {"id": 1, "status": "processing"})
        result = StateTransitionExecutor().execute(_deliver_rule(side_effects=[]), ctx)

        assert result.success is True
        assert "delivered_at" not in ctx.data


# ---- chain 执行器（与 flat 共用实现）----

class TestChainExecutorSideEffects:

    def _execute(self, obj, rule, data, original_data):
        obj.rules = [rule]
        executor = ImplicitRuleChainExecutor(obj)
        node = executor.graph.nodes[rule.id]
        ctx = RuleChainContext(data=dict(data), original_data=dict(original_data))
        return executor._execute_state_transition(node, ctx), ctx

    def test_delivered_at_written_and_recorded(self):
        obj = _make_obj()
        result, ctx = self._execute(
            obj, _deliver_rule(),
            {"id": 1, "status": "delivered"}, {"id": 1, "status": "processing"})

        assert result["success"] is True
        assert isinstance(ctx.data["delivered_at"], datetime)
        assert "delivered_at" in ctx.changed_fields
        changed = {c.field_id for c in result["changes"]}
        assert "delivered_at" in changed


# ---- chain 执行器：状态进入时间 ----

class TestChainExecutorStateEnteredAt:

    def _make_obj(self, with_entered_at=True):
        fields = [
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id"),
            MetaField(id="status", name="状态", field_type=FieldType.STRING, db_column="status"),
        ]
        if with_entered_at:
            fields.append(MetaField(id="status_entered_at", name="状态进入时间",
                                    field_type=FieldType.DATETIME, db_column="status_entered_at"))
        return MetaObject(id="st_events", name="事件（进入时间测试）", table_name="st_events",
                          fields=fields)

    def _execute(self, obj, data, original_data):
        rule = MetaStateTransition(
            id="start_event", name="开始", state_field="status",
            from_states=["draft"], to_state="processing")
        obj.rules = [rule]
        executor = ImplicitRuleChainExecutor(obj)
        node = executor.graph.nodes[rule.id]
        ctx = RuleChainContext(data=dict(data), original_data=dict(original_data))
        return executor._execute_state_transition(node, ctx), ctx

    def test_written_when_field_declared(self):
        result, ctx = self._execute(
            self._make_obj(), {"id": 1, "status": "processing"}, {"id": 1, "status": "draft"})

        assert result["success"] is True
        assert isinstance(ctx.data["status_entered_at"], datetime)

    def test_skipped_when_field_not_declared(self):
        result, ctx = self._execute(
            self._make_obj(with_entered_at=False),
            {"id": 1, "status": "processing"}, {"id": 1, "status": "draft"})

        assert result["success"] is True
        assert "status_entered_at" not in ctx.data


# ---- reload 前置校验 ----

class TestReloadValidation:

    def test_valid_schema_passes(self, tmp_path):
        (tmp_path / "ok.yaml").write_text(
            "id: evt\nname: 事件\ntable_name: evt\n"
            "rules:\n"
            "  - id: deliver_event\n    type: state_transition\n"
            "    state_field: status\n    to_state: delivered\n"
            "    side_effects:\n"
            "      - type: set_field\n        target: delivered_at\n        value: \"NOW()\"\n",
            encoding="utf-8",
        )
        stats = validate_schema_dir_side_effects(str(tmp_path))
        assert stats == {"files": 1, "declarations": 1}

    def test_invalid_expression_fails(self, tmp_path):
        (tmp_path / "bad.yaml").write_text(
            "id: evt\nname: 事件\ntable_name: evt\n"
            "rules:\n"
            "  - id: bad_event\n    type: state_transition\n"
            "    state_field: status\n    to_state: delivered\n"
            "    side_effects:\n"
            "      - type: set_field\n        target: delivered_at\n"
            "        value: \"foo()\"\n",
            encoding="utf-8",
        )
        with pytest.raises(SideEffectDeclarationError):
            validate_schema_dir_side_effects(str(tmp_path))

    def test_real_schema_dir_is_valid(self):
        from meta.core.yaml_loader import get_yaml_schema_dir
        stats = validate_schema_dir_side_effects(get_yaml_schema_dir())
        assert stats["declarations"] >= 3  # change_event ×2 + audit_log ×1


# ---- 直接调用 apply_state_side_effects ----

class TestApplyHelper:

    def test_returns_applied_changes(self):
        rule = _deliver_rule()
        data = {"delivered_at": None}
        applied = apply_state_side_effects(
            rule,
            lambda field: data.get(field),
            lambda field, value: data.__setitem__(field, value),
            valid_fields={"delivered_at"},
        )
        assert len(applied) == 1
        target, old, new = applied[0]
        assert target == "delivered_at"
        assert old is None
        assert isinstance(new, datetime)