# -*- coding: utf-8 -*-
"""[P4-2 2026-11-23] 通用动作执行器测试（spec §5 G4）。"""
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core import bo_status_event, generic_action
from meta.core.event_outbox import EventContractRegistry
from meta.core.models_enums import FieldStorage
from meta.core.transition_engine import Transition
from meta.tests.shared import transition_event_fixtures as fixtures

BO_ID = 'demo'
TRANSITIONS = (Transition(object_type=BO_ID, action='submit',
                          from_states=('draft',), to_state='submitted',
                          extra_fields=('code',)),
               Transition(object_type=BO_ID, action='approve',
                          from_states=('draft',), to_state='submitted'),)


def _fake_meta():
    stored = FieldStorage.STORED
    return SimpleNamespace(
        table_name=fixtures.DEMO_TABLE,
        fields=[
            SimpleNamespace(id='status', db_column='status',
                            storage=stored, computed=False),
            SimpleNamespace(id='code', db_column='code',
                            storage=stored, computed=False),
        ],
    )


@pytest.fixture()
def ds(monkeypatch):
    monkeypatch.setattr('meta.core.table_name_validator.validate_table_name',
                        lambda name: name)
    monkeypatch.setattr(bo_status_event, '_contract_registry',
                        EventContractRegistry)
    monkeypatch.setattr('meta.core.transition_service.load_transitions',
                        lambda *args, **kwargs: {BO_ID: TRANSITIONS})
    monkeypatch.setattr('meta.core.transition_engine.load_transitions',
                        lambda *args, **kwargs: {BO_ID: TRANSITIONS})
    monkeypatch.setattr('meta.core.meta_repository._load_meta_object',
                        lambda object_id: _fake_meta())
    data_source = fixtures.new_connection()
    yield data_source
    data_source.close()


def test_generic_execute_returns_kernel_receipt_and_applies_extra_fields(ds):
    result = generic_action.execute(ds, BO_ID, 'submit', {'id': 1, 'code': 'D2'})

    assert result['success'] is True
    assert result['data']['new_status'] == 'submitted'
    assert fixtures.status_of(ds) == 'submitted'
    assert fixtures.code_of(ds) == 'D2'


def test_generic_execute_rejects_illegal_edge(ds):
    result = generic_action.execute(ds, BO_ID, 'close', {'id': 1})

    assert result['success'] is False
    assert result['code'] == 'E_TRANSITION_NOT_ALLOWED'
    assert fixtures.status_of(ds) == 'draft'


def test_generic_execute_is_noop_when_status_already_target(ds):
    """已是声明目标态时重复执行返回成功（审批任务重试不会报错）。"""
    assert generic_action.execute(ds, BO_ID, 'submit', {'id': 1})['success'] is True

    result = generic_action.execute(ds, BO_ID, 'approve', {'id': 1})

    assert result['success'] is True
    assert result['data']['new_status'] == 'submitted'
    assert fixtures.status_of(ds) == 'submitted'


def test_generic_execute_reports_missing_id(ds):
    result = generic_action.execute(ds, BO_ID, 'submit', {})

    assert result['success'] is False
    assert result['code'] == 'INVALID_ARGUMENT'


def test_generic_execute_reports_missing_record(ds):
    result = generic_action.execute(ds, BO_ID, 'submit', {'id': 999})

    assert result['success'] is False
    assert result['code'] == 'NOT_FOUND'


# ---------------------------------------------------------------- G-A 2026-11-24

APPROVAL_BO = 'demo_approval'
APPROVAL_TRANSITIONS = (
    Transition(object_type=APPROVAL_BO, action='activate',
               from_states=('draft',), to_state='active'),
)


def _approval_meta():
    stored = FieldStorage.STORED
    return SimpleNamespace(
        table_name=fixtures.APPROVAL_TABLE,
        fields=[
            SimpleNamespace(id=name, db_column=name, storage=stored,
                            computed=False)
            for name in ('status', 'approval_status', 'approved_by',
                         'approved_at', 'reject_reason')
        ],
    )


@pytest.fixture()
def approval_ds(monkeypatch):
    monkeypatch.setattr('meta.core.table_name_validator.validate_table_name',
                        lambda name: name)
    monkeypatch.setattr(bo_status_event, '_contract_registry',
                        EventContractRegistry)
    monkeypatch.setattr(
        'meta.core.transition_service.load_transitions',
        lambda *args, **kwargs: {APPROVAL_BO: APPROVAL_TRANSITIONS})
    monkeypatch.setattr(
        'meta.core.transition_engine.load_transitions',
        lambda *args, **kwargs: {APPROVAL_BO: APPROVAL_TRANSITIONS})
    monkeypatch.setattr('meta.core.meta_repository._load_meta_object',
                        lambda object_id: _approval_meta())
    data_source = fixtures.new_approval_connection()
    yield data_source
    data_source.close()


def test_approval_only_updates_projection_without_status(approval_ds):
    result = generic_action.execute(
        approval_ds, APPROVAL_BO, 'reject', {'id': 1},
        options={'approval_only': True, 'approval_status': 'rejected'})

    assert result['success'] is True
    snapshot = fixtures.approval_of(approval_ds)
    assert snapshot['status'] == 'draft'
    assert snapshot['approval_status'] == 'rejected'


def test_approval_only_rejects_non_pending(approval_ds, monkeypatch):
    monkeypatch.setattr('meta.core.meta_repository._load_meta_object',
                        lambda object_id: _approval_meta())
    rejected = fixtures.new_approval_connection('rejected')
    try:
        result = generic_action.execute(
            rejected, APPROVAL_BO, 'reject', {'id': 1},
            options={'approval_only': True, 'approval_status': 'approved'})
        assert result['success'] is False
        assert result['code'] == 'INVALID_STATUS'
    finally:
        rejected.close()


def test_approval_only_is_idempotent(approval_ds):
    options = {'approval_only': True, 'approval_status': 'rejected'}
    assert generic_action.execute(
        approval_ds, APPROVAL_BO, 'reject', {'id': 1}, options=options
    )['success'] is True
    assert generic_action.execute(
        approval_ds, APPROVAL_BO, 'reject', {'id': 1}, options=options
    )['success'] is True


def test_transition_with_approval_writes_approver_and_time(approval_ds):
    result = generic_action.execute(
        approval_ds, APPROVAL_BO, 'activate', {'id': 1},
        context={'actor': 7},
        options={'approval_status': 'approved',
                 'approver_field': 'approved_by',
                 'decided_at_field': 'approved_at'})

    assert result['success'] is True
    assert result['data']['new_status'] == 'active'
    assert result['data']['approval_status'] == 'approved'
    snapshot = fixtures.approval_of(approval_ds)
    assert snapshot['status'] == 'active'
    assert snapshot['approval_status'] == 'approved'
    assert snapshot['approved_by'] == 7
    assert snapshot['approved_at']


def test_approval_requires_approver(approval_ds):
    result = generic_action.execute(
        approval_ds, APPROVAL_BO, 'activate', {'id': 1},
        options={'approval_status': 'approved',
                 'approver_field': 'approved_by',
                 'decided_at_field': 'approved_at'})

    assert result['success'] is False
    assert result['code'] == 'APPROVER_REQUIRED'
    assert fixtures.approval_of(approval_ds)['status'] == 'draft'


def test_approval_only_copies_literal_params(approval_ds):
    """[G-B] copy_fields：入参 comment 映射到物理列 reject_reason。"""
    result = generic_action.execute(
        approval_ds, APPROVAL_BO, 'reject',
        {'id': 1, 'comment': '折扣超限'},
        options={'approval_only': True, 'approval_status': 'rejected',
                 'copy_fields': {'reject_reason': 'comment'}})

    assert result['success'] is True
    snapshot = fixtures.approval_of(approval_ds)
    assert snapshot['approval_status'] == 'rejected'
    assert snapshot['reject_reason'] == '折扣超限'


def test_approval_only_requires_declared_status(approval_ds):
    """[G-B] require_status：草稿单不允许审批决策。"""
    result = generic_action.execute(
        approval_ds, APPROVAL_BO, 'reject', {'id': 1},
        options={'approval_only': True, 'approval_status': 'rejected',
                 'require_status': ['submitted']})

    assert result['success'] is False
    assert result['code'] == 'INVALID_STATUS'
    assert fixtures.approval_of(approval_ds)['approval_status'] == 'pending'

