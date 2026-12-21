# -*- coding: utf-8 -*-
"""L23 B0 证据事件（EvidenceEvent）纯契约测试（spec G7 / §3.1）。"""
from __future__ import annotations

import pytest

from meta.core import evidence_contract as evidence

pytestmark = pytest.mark.unit

SHA = 'a' * 64


def _event(**overrides):
    data = {
        'event_id': 'evt-0001',
        'event_type': 'change_step_verified',
        'occurred_at': '2026-12-21T10:00:00Z',
        'tenant_id': 101,
        'env': 'staging',
        'change_id': 'CR-staging-20261221-abcdef',
        'execution_ref': 'ER-staging-0123456789abcdef',
        'step_ref': 'step-1',
        'actor': {'actor_type': 'agent', 'actor_id': 'agent-01'},
        'policy_ref': 'PD-20261221-0001',
        'approval_ref': 'approval:9',
        'outcome': 'succeeded',
        'trace_id': '0123456789abcdef',
        'payload_digest': SHA,
    }
    data.update(overrides)
    return data


def test_evidence_event_positive_and_digest_only():
    normalized = evidence.validate_evidence_event(_event())
    assert normalized['event_type'] == 'change_step_verified'
    assert normalized['actor'] == {
        'actor_type': 'agent', 'actor_id': 'agent-01'}
    assert normalized['payload_digest'] == SHA
    assert normalized['outcome'] == 'succeeded'

    digest = evidence.payload_digest({'rows': 3, 'kind': 'seed'})
    assert len(digest) == 64
    assert digest == evidence.payload_digest({'kind': 'seed', 'rows': 3})


def test_evidence_event_rejects_payload_secrets_and_bad_fields():
    with pytest.raises(evidence.EvidenceContractError) as exc_info:
        evidence.validate_evidence_event(_event(payload={'rows': [1, 2]}))
    assert exc_info.value.code == 'EVIDENCE_INVALID'

    with pytest.raises(evidence.EvidenceContractError) as exc_info:
        evidence.validate_evidence_event(
            _event(actor={'actor_type': 'agent', 'actor_id': 'a1',
                          'token': 'raw'}))
    assert exc_info.value.code == 'EVIDENCE_INVALID'

    with pytest.raises(evidence.EvidenceContractError) as exc_info:
        evidence.validate_evidence_event(_event(outcome='maybe'))
    assert exc_info.value.code == 'EVIDENCE_INVALID'

    with pytest.raises(evidence.EvidenceContractError) as exc_info:
        evidence.validate_evidence_event(_event(payload_digest='short'))
    assert exc_info.value.code == 'EVIDENCE_INVALID'

    with pytest.raises(evidence.EvidenceContractError) as exc_info:
        evidence.validate_evidence_event(_event(event_type='Bad Type!'))
    assert exc_info.value.code == 'EVIDENCE_INVALID'

    with pytest.raises(evidence.EvidenceContractError) as exc_info:
        evidence.validate_evidence_event(_event(free_text='hello'))
    assert exc_info.value.code == 'EVIDENCE_INVALID'

    with pytest.raises(evidence.EvidenceContractError) as exc_info:
        evidence.validate_actor({'actor_type': 'robot', 'actor_id': 'r1'})
    assert exc_info.value.code == 'EVIDENCE_INVALID'
