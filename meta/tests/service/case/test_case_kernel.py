# -*- coding: utf-8 -*-
"""[K2 2026-11-20] 平台级 Case 内核纯逻辑单测。

覆盖 spec `docs/specs/spec-platform-case-2026-11-19/spec.md`：
  · §4.1 L1–L12（每条至少一正一反）；
  · §5.1 / §5.3 状态与动作状态迁移；
  · §5.2 阶段只前进（可跳阶、禁回退）；
  · §5.5 审批判定（恒审 / 阈值 / 边界）；
  · §7 事件名登记与幂等键。
"""
import os
import sys

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

import pytest

pytestmark = pytest.mark.unit

from meta.core.case_kernel import (  # noqa: E402
    CASE_EVENT_NAMES,
    CASE_TYPE_INVALID,
    CaseConfigError,
    CaseLifecycleError,
    CaseTypeConfig,
    build_case_event_payload,
    case_event_dedupe_key,
    lint_config,
    next_stage,
    requires_approval,
)
from meta.core.case_kernel.lifecycle import (  # noqa: E402
    CASE_ACTION_STATE_INVALID,
    CASE_STAGE_INVALID,
    CASE_STAGE_REGRESS,
    CASE_TRANSITION_INVALID,
    assert_action_transition,
    assert_transition,
    can_transition,
    can_transition_action,
    is_action_terminal,
)
from meta.core import event_names  # noqa: E402


# ─────────────────────────────────────────────────────────────────────────────
# 夹具
# ─────────────────────────────────────────────────────────────────────────────

def _row(**overrides):
    base = {
        'id': 1,
        'tenant_id': 1,
        'code': 'TEST_CASE',
        'name': '测试案例类型',
        'domain': 'quality',
        'source_object_types': '["quality_inspection"]',
        'default_severity': 'minor',
        'stages': '["triage", "disposition", "verification"]',
        'reason_enum_type_id': 'REASON_ENUM',
        'defect_enum_type_id': None,
        'allowed_action_codes': '["accept", "noop"]',
        'default_action_by_reason': '{}',
        'liability_mode': 'optional',
        'liability_party_types': None,
        'approval_action_codes': None,
        'approval_rules': None,
        'due_days': 30,
        'action_due_days': 7,
        'verification_days': None,
        'close_requires_verification': 0,
        'close_evidence_required': 0,
        'workflow_key': None,
        'workflow_version': None,
        'number_sequence_id': None,
        'config': None,
        'status': 'active',
        'sort_order': 100,
        'description': None,
    }
    base.update(overrides)
    return base


def _cfg(**overrides) -> CaseTypeConfig:
    return CaseTypeConfig.from_row(_row(**overrides))


def _expect_config_error(row_or_cfg, rule_prefix, **callbacks):
    with pytest.raises(CaseConfigError) as info:
        cfg = (row_or_cfg if isinstance(row_or_cfg, CaseTypeConfig)
               else CaseTypeConfig.from_row(_row(**row_or_cfg)))
        lint_config(cfg, **callbacks)
    assert info.value.code == CASE_TYPE_INVALID
    assert rule_prefix in str(info.value)


# ─────────────────────────────────────────────────────────────────────────────
# §4.1 装载
# ─────────────────────────────────────────────────────────────────────────────

def test_from_row_parses_json_columns():
    cfg = _cfg()
    assert cfg.source_object_types == ('quality_inspection',)
    assert cfg.stages == ('triage', 'disposition', 'verification')
    assert cfg.allowed_action_codes == ('accept', 'noop')
    assert cfg.initial_stage == 'triage'
    assert cfg.verification_stage == 'verification'
    assert cfg.is_active is True


def test_from_row_invalid_json_raises():
    with pytest.raises(CaseConfigError) as info:
        _cfg(stages='["triage",')
    assert info.value.code == CASE_TYPE_INVALID


def test_from_row_missing_row_raises():
    with pytest.raises(CaseConfigError):
        CaseTypeConfig.from_row(None)


def test_from_row_rejects_non_object_approval_rule():
    with pytest.raises(CaseConfigError):
        _cfg(approval_rules='["scrap"]')


# ─────────────────────────────────────────────────────────────────────────────
# §4.1 L1–L12
# ─────────────────────────────────────────────────────────────────────────────

def test_l1_domain_whitelist():
    _cfg(domain='delivery')
    _expect_config_error({'domain': 'finance'}, 'L1')


def test_l2_source_object_types():
    _cfg(source_object_types='["delivery", "delivery_line"]')
    _expect_config_error({'source_object_types': '[]'}, 'L2')
    _expect_config_error({'source_object_types': '["Delivery"]'}, 'L2')


def test_l3_stages():
    _cfg(stages='["triage", "verification"]')
    _expect_config_error({'stages': '["triage"]'}, 'L3')
    _expect_config_error({'stages': '["triage", "triage"]'}, 'L3')


def test_l4_allowed_action_codes():
    _cfg(allowed_action_codes='["accept"]')
    _expect_config_error({'allowed_action_codes': '["accept", "accept"]'}, 'L4')
    _expect_config_error({'allowed_action_codes': '["Accept"]'}, 'L4')
    _expect_config_error(
        {'allowed_action_codes': '["accept", "effectiveness_verify"]'}, 'L4')


def test_l5_default_action_by_reason():
    cfg = _cfg(default_action_by_reason='{"SHORT": "accept"}')
    lint_config(cfg, enum_value_exists=lambda t, v: v == 'SHORT')
    _expect_config_error(
        {'default_action_by_reason': '{"OVER": "accept"}'}, 'L5',
        enum_value_exists=lambda t, v: v == 'SHORT')
    _expect_config_error(
        {'default_action_by_reason': '{"SHORT": "replace"}'}, 'L5')


def test_l6_liability_required():
    _cfg(liability_mode='required', liability_party_types='["supplier"]')
    _expect_config_error(
        {'liability_mode': 'required', 'liability_party_types': None}, 'L6')
    _expect_config_error(
        {'liability_party_types': '["vendor"]'}, 'L6')


def test_l7_approval_codes_must_be_allowed():
    cfg = _cfg(approval_action_codes='["accept"]', approval_rules='null')
    assert lint_config(cfg) == []
    _expect_config_error({'approval_action_codes': '["scrap"]'}, 'L7')
    _expect_config_error({'approval_rules': '[{"action_code": "scrap"}]'}, 'L7')
    _expect_config_error({'approval_rules': '[{"min_amount": 1}]'}, 'L7')


def test_l8_thresholds_non_negative():
    _cfg(approval_rules='[{"action_code": "accept", "min_amount": 0}]')
    _expect_config_error(
        {'approval_rules': '[{"action_code": "accept", "min_amount": -1}]'}, 'L8')
    _expect_config_error(
        {'approval_rules': '[{"action_code": "accept", "min_qty": "x"}]'}, 'L8')


def test_l9_due_days_non_negative():
    _cfg(due_days=0, action_due_days=0, verification_days=0)
    _expect_config_error({'due_days': -1}, 'L9')
    _expect_config_error({'action_due_days': -1}, 'L9')


def test_l10_sequence_exists_callback():
    cfg = _cfg(number_sequence_id=9)
    lint_config(cfg, sequence_exists=lambda sid: sid == 9)
    _expect_config_error(cfg, 'L10', sequence_exists=lambda sid: False)


def test_l11_enum_type_exists_callback():
    cfg = _cfg()
    lint_config(cfg, enum_type_exists=lambda t: t == 'REASON_ENUM')
    _expect_config_error(cfg, 'L11', enum_type_exists=lambda t: False)


def test_l12_action_exists_callback():
    cfg = _cfg(default_action_by_reason='{"SHORT": "accept"}')
    lint_config(cfg, action_exists=lambda code: code in {'accept', 'noop'})
    _expect_config_error(
        cfg, 'L12', action_exists=lambda code: code == 'accept')


# ─────────────────────────────────────────────────────────────────────────────
# §5.1 / §5.3 状态机
# ─────────────────────────────────────────────────────────────────────────────

def test_case_transitions():
    for current, target in (('draft', 'open'), ('open', 'in_progress'),
                            ('in_progress', 'resolved'), ('resolved', 'closed'),
                            ('resolved', 'in_progress'), ('closed', 'open'),
                            ('open', 'cancelled')):
        assert can_transition(current, target) is True
        assert assert_transition(current, target) == target

    for current, target in (('open', 'draft'), ('draft', 'resolved'),
                            ('cancelled', 'open'), ('closed', 'cancelled')):
        assert can_transition(current, target) is False
        with pytest.raises(CaseLifecycleError) as info:
            assert_transition(current, target)
        assert info.value.code == CASE_TRANSITION_INVALID


def test_action_transitions():
    allowed = (('proposed', 'approval_pending'), ('proposed', 'approved'),
               ('proposed', 'cancelled'), ('approval_pending', 'approved'),
               ('approval_pending', 'rejected'), ('approved', 'executing'),
               ('approved', 'failed'), ('executing', 'executed'),
               ('executing', 'failed'), ('failed', 'approved'))
    for current, target in allowed:
        assert can_transition_action(current, target) is True
        assert assert_action_transition(current, target) == target

    for current, target in (('executed', 'cancelled'), ('rejected', 'approved'),
                            ('executing', 'approved'), ('proposed', 'executed')):
        with pytest.raises(CaseLifecycleError) as info:
            assert_action_transition(current, target)
        assert info.value.code == CASE_ACTION_STATE_INVALID

    assert is_action_terminal('executed')
    assert is_action_terminal('rejected')
    assert is_action_terminal('cancelled')
    assert not is_action_terminal('failed')


# ─────────────────────────────────────────────────────────────────────────────
# §5.2 阶段推进
# ─────────────────────────────────────────────────────────────────────────────

def test_next_stage_forward_and_jump():
    cfg = _cfg()
    assert next_stage(cfg, 'triage', 'disposition') == 'disposition'
    assert next_stage(cfg, 'triage', 'verification') == 'verification'
    assert next_stage(cfg, 'disposition', 'disposition') == 'disposition'


def test_next_stage_rejects_regress():
    cfg = _cfg()
    with pytest.raises(CaseLifecycleError) as info:
        next_stage(cfg, 'disposition', 'triage')
    assert info.value.code == CASE_STAGE_REGRESS


def test_next_stage_rejects_unknown_stage():
    cfg = _cfg()
    with pytest.raises(CaseLifecycleError) as info:
        next_stage(cfg, 'triage', 'closed')
    assert info.value.code == CASE_STAGE_INVALID


# ─────────────────────────────────────────────────────────────────────────────
# §5.5 审批判定
# ─────────────────────────────────────────────────────────────────────────────

def test_requires_approval_always_codes():
    cfg = _cfg(approval_action_codes='["accept"]')
    assert requires_approval(cfg, 'accept') is True
    assert requires_approval(cfg, 'noop') is False


def test_requires_approval_amount_threshold_boundary():
    cfg = _cfg(allowed_action_codes='["accept", "credit_only"]',
               approval_rules='[{"action_code": "credit_only", "min_amount": 500}]')
    assert requires_approval(cfg, 'credit_only', amount=500) is True
    assert requires_approval(cfg, 'credit_only', amount=499.99) is False
    assert requires_approval(cfg, 'credit_only', amount=None) is False
    assert requires_approval(cfg, 'accept', amount=9999) is False


def test_requires_approval_qty_and_combined_rules():
    cfg = _cfg(allowed_action_codes='["accept", "noop"]',
               approval_rules='[{"action_code": "noop", "min_qty": 10, '
                              '"min_amount": 100}]')
    assert requires_approval(cfg, 'noop', qty=10, amount=100) is True
    assert requires_approval(cfg, 'noop', qty=10, amount=99) is False
    assert requires_approval(cfg, 'noop', qty=9, amount=100) is False


# ─────────────────────────────────────────────────────────────────────────────
# §7 事件
# ─────────────────────────────────────────────────────────────────────────────

def test_case_events_registered():
    assert len(CASE_EVENT_NAMES) == 11
    assert CASE_EVENT_NAMES <= event_names.ALL_EVENTS
    for name in CASE_EVENT_NAMES:
        assert event_names.validate_event_name(name) == name
        assert event_names.is_known_event(name)


def test_build_case_event_payload_rejects_unknown_event():
    payload = build_case_event_payload(
        'case.opened', case_id=7, case_no='CASE-20261120-0001')
    assert payload['case_id'] == 7
    with pytest.raises(Exception):
        build_case_event_payload('case.unknown', case_id=7)


def test_dedupe_keys():
    assert case_event_dedupe_key('case.opened', case_id=7) == 'case.opened:7'
    assert case_event_dedupe_key(
        'case.action_executed', action_id=11) == 'case.action:11:executed'
    assert case_event_dedupe_key(
        'case.overdue', case_id=7, due_at='2026-11-21 00:00:00'
    ) == 'case.overdue:7:2026-11-21 00:00:00'
    assert case_event_dedupe_key(
        'case.overdue', case_id=7, due_at='2026-11-21 00:00:00',
        action_id=11, action_due_at='2026-11-22 00:00:00'
    ) == 'case.overdue:7:2026-11-21 00:00:00:action:11:2026-11-22 00:00:00'
    assert case_event_dedupe_key('case.closed', case_id=7) is None
