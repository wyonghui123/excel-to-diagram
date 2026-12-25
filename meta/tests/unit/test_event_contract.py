# -*- coding: utf-8 -*-
"""T2-01 事件信封契约单测。"""
import pytest

from meta.core import event_contract, event_names


def _valid_payload():
    return {
        'event_name': event_names.CASE_OPENED,
        'occurred_at': '2026-12-25T10:00:00+08:00',
        'actor': 'user:1',
        'subject_type': 'case',
        'subject_id': 'case-1',
        'trace_id': 'trace-1',
        'idempotency_key': 'case-1:opened',
        'payload': {'case_no': 'C-001'},
    }


def test_valid_envelope_passes():
    payload = _valid_payload()
    assert event_contract.validate_event_envelope(
        payload, event_names.CASE_OPENED) is payload


def test_unknown_event_rejected():
    with pytest.raises(event_contract.EventEnvelopeError, match='未登记'):
        event_contract.validate_event_envelope(
            _valid_payload(), 'case.not_an_event')


def test_missing_field_rejected():
    payload = _valid_payload()
    payload.pop('trace_id')
    with pytest.raises(event_contract.EventEnvelopeError, match='trace_id'):
        event_contract.validate_event_envelope(payload, event_names.CASE_OPENED)


def test_non_iso_occurred_at_rejected():
    payload = _valid_payload()
    payload['occurred_at'] = 'yesterday'
    with pytest.raises(event_contract.EventEnvelopeError, match='occurred_at'):
        event_contract.validate_event_envelope(payload, event_names.CASE_OPENED)


def test_mismatched_event_name_rejected():
    payload = _valid_payload()
    payload['event_name'] = event_names.CASE_CLOSED
    with pytest.raises(event_contract.EventEnvelopeError, match='不一致'):
        event_contract.validate_event_envelope(payload, event_names.CASE_OPENED)


def test_app_publish_event_registered(tmp_path):
    app_dir = tmp_path / 'apps' / 'demo'
    app_dir.mkdir(parents=True)
    (app_dir / 'app.yaml').write_text(
        'events:\n  publish:\n    - name: demo.order_approved\n',
        encoding='utf-8')
    payload = _valid_payload()
    payload['event_name'] = 'demo.order_approved'
    assert event_contract.validate_event_envelope(
        payload, 'demo.order_approved', root=tmp_path) is payload
    assert 'demo.order_approved' in event_contract.known_event_names(tmp_path)


def test_attach_envelope_maps_fields_without_overwriting():
    payload = {'order_no': 'SO-1', 'actor': 'explicit-user'}
    mapped = event_contract.attach_envelope(
        payload,
        event_name=event_names.CASE_OPENED,
        occurred_at='2026-12-25T10:00:00+08:00',
        actor='system',
        subject_type='case',
        subject_id=123,
        trace_id='trace-9',
        idempotency_key='case:123:opened',
    )
    # 不覆盖已有业务键，不改原对象
    assert mapped['actor'] == 'explicit-user'
    assert payload == {'order_no': 'SO-1', 'actor': 'explicit-user'}
    assert mapped['event_name'] == event_names.CASE_OPENED
    assert mapped['subject_id'] == '123'
    assert mapped['occurred_at'] == '2026-12-25T10:00:00+08:00'
    assert mapped['trace_id'] == 'trace-9'
    assert mapped['idempotency_key'] == 'case:123:opened'
