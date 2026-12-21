# -*- coding: utf-8 -*-
"""L23 23.18 治理可观测桥接测试：span 写入既有 telemetry、指标点、敏感字段过滤。"""
from __future__ import annotations

import pytest

from meta.core import governance_otel
from telemetry.storage import get_storage, reset_storage

pytestmark = pytest.mark.unit


def test_record_governance_event_span_metric_and_redaction():
    governance_otel.reset_metrics()
    reset_storage()
    result = governance_otel.record_governance_event({
        'event': 'policy_decision', 'change_id': 'CR-1', 'tenant_id': 101,
        'env': 'production', 'agent_id': 'agent-1', 'outcome': 'deny',
        'error_code': 'POLICY_DENIED', 'policy_version': 'v1',
        'components_json': '{"secret": true}', 'secret': 'top-secret',
        'prompt': 'raw prompt',
    }, duration_ms=12.5)
    assert result['ok'] is True
    assert result['trace_id']
    assert result['attributes']['governance.change_id'] == 'CR-1'
    assert 'secret' not in result['attributes']
    assert 'prompt' not in result['attributes']
    names = {item['name'] for item in result['metrics']}
    assert {'governance.policy.decisions', 'governance.policy.denied'}.issubset(
        names)
    snapshot = governance_otel.get_metrics_snapshot()
    assert snapshot['counters']['governance.policy.decisions'] == 1.0
    assert snapshot['counters']['governance.policy.denied'] == 1.0
    traces = get_storage().get_recent(limit=5)
    assert any(
        span['attributes'].get('governance.change_id') == 'CR-1'
        for trace in traces for span in trace['spans'])
    assert 'top-secret' not in repr(traces)


def test_find_traces_filters_by_governance_attributes():
    reset_storage()
    governance_otel.record_governance_event({
        'event': 'agent_run_started', 'agent_id': 'agent-obs',
        'execution_ref': 'RUN-OBS-1', 'tenant_id': 101, 'env': 'staging',
        'outcome': 'running',
    })
    governance_otel.record_governance_event({
        'event': 'agent_run_started', 'agent_id': 'agent-other',
        'execution_ref': 'RUN-OBS-2', 'tenant_id': 101, 'env': 'staging',
        'outcome': 'running',
    })
    found = governance_otel.find_traces(
        execution_ref='RUN-OBS-1', agent_id='agent-obs')
    assert found['available'] is True
    assert found['trace_id']
    assert len(found['traces']) == 1
    assert found['traces'][0]['trace_id'] == found['trace_id']
    assert governance_otel.find_traces(
        execution_ref='RUN-MISSING')['trace_id'] is None


def test_record_event_outcome_failure_marks_span_error():
    reset_storage()
    governance_otel.record_governance_event({
        'event': 'change_executed', 'change_id': 'CR-2', 'outcome': 'failed',
        'error_code': 'EFFECT_FAILED', 'tenant_id': 101,
        'env': 'production',
    })
    traces = get_storage().get_recent(limit=5)
    span = [s for t in traces for s in t['spans']
            if s['attributes'].get('governance.change_id') == 'CR-2'][0]
    assert span['status'] == 'error'
    assert span['error'] == 'EFFECT_FAILED'
