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


# --- P2 PG 兼容（批 65）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
