# -*- coding: utf-8 -*-
"""域规则 dry-run 预演测试（B20）。

钉死的行为:
- dry-run 与真实执行同口径（状态迁移 / 取号 / 删除判定）；
- 缺失快照字段返回明确错误码，不隐式查库；
- 全部预演入口无副作用（不连库、不改入参、不写序列、不投事件）。
"""
from datetime import date, datetime

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core import rule_dry_run
from meta.core.declaration_loader import load_declaration
from meta.core.number_sequence_engine import NumberSequenceEngine
from meta.core.record_validations import validate_record
from meta.core.reference_restrict_checker import ReferenceRestrictChecker
from meta.core.state_action import apply_state
from meta.core.transition_engine import Transition
from meta.core.yaml_loader import (
    DeletionPolicy, RestrictRule, parse_deletion_policy, parse_meta_object,
)
from meta.tests.shared import transition_event_fixtures as fixtures

pytestmark = pytest.mark.unit


# ----------------------------------------------------------------------
# 状态迁移
# ----------------------------------------------------------------------
def _submit_transitions():
    return (
        Transition(object_type='demo', action='submit',
                   from_states=('draft',), to_state='submitted'),
    )


def test_transition_dry_run_matches_real_apply(monkeypatch):
    monkeypatch.setattr('meta.core.table_name_validator.validate_table_name',
                        lambda name: name)
    monkeypatch.setattr('meta.core.bo_status_event.emit_transition_event',
                        lambda *args, **kwargs: [])
    transitions = _submit_transitions()
    conn = fixtures.new_connection()
    try:
        preview = rule_dry_run.dry_run_transition(
            'demo', 'submit', record={'status': 'draft'},
            declaration={}, table=fixtures.DEMO_TABLE,
            transitions=transitions)
        assert preview['ok'] is True
        assert preview['dry_run'] is True
        assert preview['to_state'] == 'submitted'
        assert fixtures.status_of(conn) == 'draft'

        real = apply_state(conn, 'demo', fixtures.DEMO_TABLE, 'submit', 1,
                           transitions=transitions, audit=False)
        assert real['to_state'] == preview['to_state']
        assert fixtures.status_of(conn) == preview['to_state']

        rejected = rule_dry_run.dry_run_transition(
            'demo', 'submit', record={'status': 'submitted'},
            declaration={}, table=fixtures.DEMO_TABLE,
            transitions=transitions)
        assert rejected['ok'] is False
        assert rejected['allowed'] is False
        assert rejected['to_state'] is None
        assert rejected['code']
    finally:
        conn.close()


def test_transition_dry_run_reports_incomplete_snapshot():
    result = rule_dry_run.dry_run_transition('sales_order', 'submit',
                                             record={})
    assert result['ok'] is False
    assert result['allowed'] is False
    assert result['code'] == rule_dry_run.E_DRY_RUN_SNAPSHOT_INCOMPLETE


def test_transition_dry_run_top_domain_legal():
    result = rule_dry_run.dry_run_transition(
        'sales_order', 'submit', record={'id': 1, 'status': 'draft'})
    assert result['ok'] is True
    assert result['to_state']


# ----------------------------------------------------------------------
# 字段校验
# ----------------------------------------------------------------------
def test_validation_dry_run_matches_engine():
    raw = load_declaration('sales_order')
    meta = parse_meta_object(raw)
    record = {'status': 'draft'}
    snapshot = dict(record)
    result = rule_dry_run.dry_run_validation('sales_order', record,
                                             declaration=raw)
    assert result['ok'] is True
    assert result['errors'] == validate_record(meta, snapshot, mode='create')
    assert record == snapshot


def test_validation_dry_run_reports_rule_error():
    raw = load_declaration('sales_order')
    result = rule_dry_run.dry_run_validation(
        'sales_order',
        {'requested_date': '2026-12-01', 'order_date': '2026-12-10'},
        declaration=raw)
    assert result['ok'] is True
    assert result['valid'] is False
    assert result['errors']


# ----------------------------------------------------------------------
# 字段状态策略
# ----------------------------------------------------------------------
def test_field_policy_dry_run_matches_engine():
    from meta.services.field_policy_engine import FieldPolicyEngine, PolicyContext

    raw = load_declaration('sales_order')
    meta = parse_meta_object(raw)
    state = 'completed'
    engine = FieldPolicyEngine(meta, None)
    context = PolicyContext(row=None, state=state, action='update',
                            user_context=None)
    readonly = [fid for fid, editable in (
        (field.id, engine.is_field_editable(field.id, context))
        for field in meta.fields
    ) if not editable]
    assert readonly
    field_id = readonly[0]
    result = rule_dry_run.dry_run_field_policy(
        'sales_order', field_id, state=state, declaration=raw)
    assert result['ok'] is True
    assert result['editable'] is False


# ----------------------------------------------------------------------
# 删除判定
# ----------------------------------------------------------------------
def test_deletion_dry_run_matches_check_details():
    policy = DeletionPolicy(
        restrict_on=[RestrictRule(table=fixtures.DEMO_TABLE,
                                 foreign_key='id', message='被引用')],
        cascade_delete=['demo_lines'],
    )
    conn = fixtures.new_connection()
    try:
        violations = ReferenceRestrictChecker.check_details(
            conn, None, 1, policy=policy)
    finally:
        conn.close()
    assert len(violations) == 1
    assert violations[0]['table'] == fixtures.DEMO_TABLE
    assert violations[0]['count'] == 1

    blocked = rule_dry_run.dry_run_deletion(
        'demo',
        references={(fixtures.DEMO_TABLE, 'id'): 1},
        policy=policy, declaration={})
    assert blocked['deletable'] is False
    assert blocked['allowed'] is False
    assert blocked['mode'] == 'restrict'
    assert blocked['cascade_delete'] == ['demo_lines']
    assert blocked['blocked_by'][0]['table'] == violations[0]['table']
    assert blocked['blocked_by'][0]['foreign_key'] == violations[0]['foreign_key']
    assert blocked['blocked_by'][0]['count'] == 1

    free = rule_dry_run.dry_run_deletion(
        'demo', references={}, policy=policy, declaration={})
    assert free['deletable'] is True
    assert free['blocked_by'] == []


def test_deletion_dry_run_resolves_declaration_policy():
    raw = load_declaration('sales_order')
    policy = parse_deletion_policy(raw)
    assert policy.cascade_delete
    result = rule_dry_run.dry_run_deletion(
        'sales_order', references={}, declaration=raw)
    assert result['ok'] is True
    assert result['deletable'] is True
    assert result['mode'] == 'restrict'
    assert result['cascade_delete'] == list(policy.cascade_delete)


# ----------------------------------------------------------------------
# 取号预演
# ----------------------------------------------------------------------
@pytest.fixture()
def seq_ds(tmp_path):
    from meta.tests import test_db_support as _tds
    ds = _tds.make_ds(tmp_path, 'dry_run_seq.db')
    yield ds


def test_numbering_dry_run_matches_allocate(seq_ds):
    raw = load_declaration('sales_order')
    config = dict(raw['seeds']['numbering'])
    config['no_field'] = raw['document']['number_field']
    config['date_field'] = raw['document']['business_date_field']
    dates = {'order_date': date(2026, 12, 16)}
    engine = NumberSequenceEngine(seq_ds)

    first_preview = rule_dry_run.dry_run_numbering(
        'sales_order', date_values={'order_date': '2026-12-16'})
    assert first_preview['ok'] is True
    assert first_preview['sequence_code'] == 'SO_STD'
    assert engine.allocate(config, {}, dates) == first_preview['sample']

    second_preview = rule_dry_run.dry_run_numbering(
        'sales_order', date_values={'order_date': '2026-12-16'},
        current_value=1)
    assert second_preview['next_value'] == 2
    assert engine.allocate(config, {}, dates) == second_preview['sample']
    assert second_preview['sample'] != first_preview['sample']


def test_numbering_dry_run_not_declared():
    result = rule_dry_run.dry_run_numbering(
        'demo', declaration={'id': 'demo'})
    assert result['ok'] is False
    assert result['code'] == rule_dry_run.E_NUMBERING_NOT_DECLARED


def test_numbering_dry_run_invalid_pattern():
    result = rule_dry_run.dry_run_numbering(
        'demo', declaration={'numbering': {'code': 'X', 'pattern': 'NO-SEQ'}})
    assert result['ok'] is False
    assert result['code'] == rule_dry_run.E_NUMBERING_PREVIEW_FAILED


# ----------------------------------------------------------------------
# 审批触发预演
# ----------------------------------------------------------------------
def _approval_policies():
    base = {
        'id': 9001, 'code': 'GEN_POLICY', 'scope_bo': 'sales_order',
        'trigger_action': 'submit', 'status': 'active', 'priority': 0,
        'conditions': [],
        'steps': [
            {'stage_no': 1, 'step_no': 1, 'min_amount': None,
             'max_amount': None, 'approver_type': 'role',
             'approver_ref': 'manager'},
        ],
    }
    unmatched = dict(base, id=9002, code='GEN_UNMATCHED', conditions=[
        {'field_id': 'id', 'operator': 'eq', 'value_number': -999},
    ])
    return [base, unmatched]


def test_approval_dry_run_matched_and_unmatched():
    record = {'id': 1, 'status': 'draft', 'gross_amount': 50}
    matched = rule_dry_run.dry_run_approval(
        'sales_order', record, policies=_approval_policies(),
        now=datetime(2026, 12, 16, 10, 0))
    assert matched['ok'] is True
    assert matched['required'] is True
    assert matched['reason'] == 'matched'
    assert matched['policy_id'] == 9001
    assert matched['amount'] == 50.0
    assert len(matched['steps']) == 1

    unmatched = rule_dry_run.dry_run_approval(
        'sales_order', record, policies=_approval_policies()[1:],
        now=datetime(2026, 12, 16, 10, 0))
    assert unmatched['required'] is False
    assert unmatched['reason'] == 'no_policy'


def test_approval_dry_run_no_snapshot_and_invalid_object():
    no_snapshot = rule_dry_run.dry_run_approval(
        'sales_order', {'id': 1}, policies=None)
    assert no_snapshot['reason'] == 'no_policy_snapshot'
    invalid = rule_dry_run.dry_run_approval(
        'demo', {'id': 1}, policies=_approval_policies())
    assert invalid['reason'] == 'invalid_object'


def test_approval_dry_run_step_band_filter():
    policy = _approval_policies()[0]
    policy['steps'] = [
        {'stage_no': 1, 'step_no': 1, 'min_amount': 0, 'max_amount': 99,
         'approver_type': 'role', 'approver_ref': 'low'},
        {'stage_no': 1, 'step_no': 1, 'min_amount': 100, 'max_amount': None,
         'approver_type': 'role', 'approver_ref': 'high'},
    ]
    result = rule_dry_run.dry_run_approval(
        'sales_order', {'id': 1, 'gross_amount': 150},
        policies=[policy], now=datetime(2026, 12, 16, 10, 0))
    assert [step['approver_ref'] for step in result['steps']] == ['high']


# ----------------------------------------------------------------------
# 无副作用
# ----------------------------------------------------------------------
def test_dry_run_never_touches_database(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError('dry-run 不得连接数据库')

    monkeypatch.setattr('sqlite3.connect', _boom)
    record = {'id': 1, 'status': 'draft', 'gross_amount': 10}
    snapshot = dict(record)
    result = rule_dry_run.simulate(
        'sales_order', 'submit', record=record,
        references={}, policies=_approval_policies(),
        current_value=None, date_values={'order_date': '2026-12-16'},
        field_id='status', field_state='draft',
        now=datetime(2026, 12, 16, 10, 0))
    assert result['dry_run'] is True
    assert result['transition']['ok'] is True
    assert result['numbering']['ok'] is True
    assert result['deletion']['deletable'] is True
    assert result['approval']['required'] is True
    assert 'field_policy' in result
    assert record == snapshot
