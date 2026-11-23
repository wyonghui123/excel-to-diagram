# -*- coding: utf-8 -*-
"""[P4-0 2026-11-23] apply_state 统一状态写入入口测试（spec-p4 §5 G1/G2）。"""
import pytest

from meta.core import bo_status_event
from meta.core.bo_error import BoDomainError
from meta.core.event_outbox import EventContractRegistry
from meta.core.state_action import apply_state
from meta.core.transition_engine import Transition
from meta.core.transition_service import (
    CODE_RECORD_NOT_FOUND,
    TransitionConflict,
    TransitionService,
)
from meta.tests.shared import transition_event_fixtures as fixtures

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

