# -*- coding: utf-8 -*-
"""[2026-12-17 A2] 发布门禁 / 健康门控单测（spec-ops §3.4–§3.7 / O4）。"""
from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from lib.health_gate import (
    HEALTH_GATE_INTERVAL_S,
    HEALTH_GATE_MAX_ATTEMPTS,
    resolve_gate_config,
    run_health_gate,
)
from lib.release_gate import (
    RECORD_FIELDS,
    ReleaseGateError,
    append_release_record,
    approval_record,
    new_record,
    operator,
    remote_append_release_record,
    require_approval,
    require_secrets,
)

pytestmark = pytest.mark.unit


# ---------------------------- release_gate ----------------------------
@pytest.mark.parametrize('env', [{}, {'APPROVED_DEPLOY': '0'}, {'APPROVED_DEPLOY': 'true'}])
def test_require_approval_fail_closed(env):
    with pytest.raises(ReleaseGateError) as exc:
        require_approval('prod-deploy', 'APPROVED_DEPLOY', env=env)
    err = exc.value
    assert err.exit_code == 2
    assert err.env_var == 'APPROVED_DEPLOY'
    msg = str(err)
    assert 'APPROVED_DEPLOY' in msg
    assert '审批' in msg


def test_require_approval_passes_when_flag_is_1():
    assert require_approval('prod-rollback', 'APPROVED_ROLLBACK',
                            env={'APPROVED_ROLLBACK': '1'}) is True


def test_require_secrets_missing_fail_fast():
    with pytest.raises(ReleaseGateError) as exc:
        require_secrets(['ADMIN_PASSWORD', 'PROD_GW_SECRET'], action='prod-preflight', env={})
    err = exc.value
    assert err.exit_code == 2
    assert set(err.missing) == {'ADMIN_PASSWORD', 'PROD_GW_SECRET'}
    assert 'ADMIN_PASSWORD' in str(err)


def test_require_secrets_returns_values():
    out = require_secrets(['A'], action='x', env={'A': 'v'})
    assert out == {'A': 'v'}


def test_operator_prefers_release_operator():
    assert operator({'RELEASE_OPERATOR': 'alice', 'USER': 'bob'}) == 'alice'
    assert operator({'USER': 'bob'}) == 'bob'
    assert operator({}) == 'unknown'


def test_new_record_has_all_required_fields():
    rec = new_record(
        'production', 'prod-deploy',
        version='20261217_001', commit='abc123', artifact_sha256='deadbeef',
        approval=approval_record(deploy=True), health={'passed': True},
        result='DEPLOYED',
        operator_name='tester',
    )
    for field in RECORD_FIELDS:
        assert field in rec, field
    assert rec['env'] == 'production'
    assert rec['approval'] == {'deploy': True, 'rollback': False, 'migration': None}
    assert rec['operator'] == 'tester'
    assert rec['action'] == 'prod-deploy'
    assert rec['schema_version'] == 1
    assert rec['finished_at'] is None


def test_append_release_record_is_append_only(tmp_path):
    path = tmp_path / 'state' / 'release_history.jsonl'
    r1 = new_record('production', 'prod-deploy', operator_name='a', result='DEPLOYED')
    r2 = new_record('production', 'prod-rollback', operator_name='b', result='ROLLED_BACK')
    append_release_record(r1, path)
    append_release_record(r2, path)
    lines = [json.loads(x) for x in path.read_text(encoding='utf-8').splitlines() if x.strip()]
    assert [x['action'] for x in lines] == ['prod-deploy', 'prod-rollback']
    assert lines[0]['operator'] == 'a' and lines[1]['operator'] == 'b'


def test_remote_append_release_record_uses_base64_and_exec():
    calls = []

    def fake_exec(cmd, timeout=20):
        calls.append((cmd, timeout))
        return {'stdout': '', 'error': None}

    rec = new_record('production', 'prod-deploy', operator_name='tester', result='DEPLOYED')
    remote_append_release_record(rec, '/var/lib/x/production/release_history.jsonl', fake_exec)
    assert len(calls) == 1
    cmd, _timeout = calls[0]
    assert 'mkdir -p /var/lib/x/production' in cmd
    assert 'release_history.jsonl' in cmd
    assert 'base64.b64decode' in cmd


# ---------------------------- health_gate ----------------------------
class _FakeTarget:
    def __init__(self, checks=None, gate=None):
        self._checks = checks if checks is not None else [
            {'name': 'backend', 'url': 'http://h:1/health', 'expected_status': [200], 'timeout_s': 1},
        ]
        self.health_gate = gate or {}

    def health_checks(self):
        return list(self._checks)


def test_health_gate_constants_single_source():
    assert HEALTH_GATE_MAX_ATTEMPTS == 5
    assert HEALTH_GATE_INTERVAL_S == 10


def test_resolve_gate_config_precedence():
    t = _FakeTarget(gate={'max_attempts': 3, 'interval_s': 2})
    assert resolve_gate_config(t, env={}) == {'max_attempts': 3, 'interval_s': 2.0}
    out = resolve_gate_config(t, env={'HEALTH_GATE_MAX_ATTEMPTS': '7',
                                      'HEALTH_GATE_INTERVAL_S': '0.5'})
    assert out == {'max_attempts': 7, 'interval_s': 0.5}
    assert resolve_gate_config(_FakeTarget(), env={}) == {
        'max_attempts': HEALTH_GATE_MAX_ATTEMPTS, 'interval_s': float(HEALTH_GATE_INTERVAL_S)}


def test_health_gate_passes_on_first_attempt():
    sleeps = []
    res = run_health_gate(
        _FakeTarget(),
        probe_fn=lambda c: {'name': c['name'], 'status': 200, 'ok': True},
        sleep_fn=sleeps.append, log_fn=lambda m: None, env={})
    assert res['passed'] is True
    assert res['attempts'] == 1
    assert sleeps == []


def test_health_gate_retries_then_succeeds():
    calls = {'n': 0}
    sleeps = []

    def probe(c):
        calls['n'] += 1
        ok = calls['n'] >= 3
        return {'name': c['name'], 'status': 200 if ok else 503, 'ok': ok}

    res = run_health_gate(
        _FakeTarget(), probe_fn=probe, sleep_fn=sleeps.append,
        log_fn=lambda m: None, max_attempts=5, interval_s=2, env={})
    assert res['passed'] is True
    assert res['attempts'] == 3
    assert sleeps == [2, 2]


def test_health_gate_fails_after_max_attempts():
    logs = []
    sleeps = []
    res = run_health_gate(
        _FakeTarget(),
        probe_fn=lambda c: {'name': c['name'], 'status': 500, 'ok': False},
        sleep_fn=sleeps.append, log_fn=logs.append, max_attempts=4, interval_s=1, env={})
    assert res['passed'] is False
    assert res['attempts'] == 4
    assert len(sleeps) == 3
    assert len(logs) == 4
    assert res['checks'][0]['status'] == 500


def test_health_gate_no_checks_fails_closed():
    res = run_health_gate(_FakeTarget(checks=[]), probe_fn=lambda c: {'ok': True},
                          sleep_fn=lambda s: None, log_fn=lambda m: None, env={})
    assert res['passed'] is False
    assert 'no health_check.checks' in res['error']


def test_health_gate_probe_exception_is_failure():
    def boom(c):
        raise RuntimeError('network down')

    res = run_health_gate(_FakeTarget(), probe_fn=boom, sleep_fn=lambda s: None,
                          log_fn=lambda m: None, max_attempts=2, interval_s=1, env={})
    assert res['passed'] is False
    assert res['checks'][0]['ok'] is False
    assert 'network down' in res['checks'][0]['error']


# ---------------------------- staging_round fail-closed ----------------------------
def test_staging_round_prod_deploy_requires_approval(monkeypatch):
    import argparse

    import staging_round as sr

    monkeypatch.delenv('APPROVED_DEPLOY', raising=False)
    args = argparse.Namespace(
        files=['meta/x.py'], skip_stale_check=False, force_allow_stale=False,
        stale_days=None, verify_endpoints=None, skip_preflight=False,
        db_backup=True, allow_db_forward_only=False)
    with pytest.raises(ReleaseGateError) as exc:
        sr.cmd_prod_deploy(args)
    assert exc.value.exit_code == 2
    assert 'APPROVED_DEPLOY' in str(exc.value)


def test_staging_round_prod_rollback_confirm_requires_approval(monkeypatch):
    import argparse

    import staging_round as sr

    monkeypatch.delenv('APPROVED_ROLLBACK', raising=False)
    monkeypatch.delenv('APPROVED_DEPLOY', raising=False)
    args = argparse.Namespace(to='20261217_001', confirm=True, dry_run=False)
    with pytest.raises(ReleaseGateError) as exc:
        sr.cmd_prod_rollback(args)
    assert exc.value.exit_code == 2
    assert 'APPROVED_ROLLBACK' in str(exc.value)


def test_staging_round_gateway_secret_from_env(monkeypatch):
    import staging_round as sr

    monkeypatch.delenv('STAGING_GW_SECRET', raising=False)
    monkeypatch.delenv('GW_SECRET', raising=False)
    with pytest.raises(ReleaseGateError) as exc:
        sr.require_gateway_secret('staging', 'preflight')
    assert exc.value.exit_code == 2
    assert 'STAGING_GW_SECRET' in str(exc.value)

    monkeypatch.setenv('STAGING_GW_SECRET', 'unit-secret')
    assert sr.require_gateway_secret('staging', 'preflight') == 'unit-secret'
    assert sr._gateway_secret('staging') == 'unit-secret'


def test_staging_round_admin_password_required(monkeypatch):
    import staging_round as sr

    monkeypatch.delenv('ADMIN_PASSWORD', raising=False)
    with pytest.raises(ReleaseGateError) as exc:
        sr._admin_credentials('prod-verify')
    assert 'ADMIN_PASSWORD' in str(exc.value)

    monkeypatch.setenv('ADMIN_USERNAME', 'ops')
    monkeypatch.setenv('ADMIN_PASSWORD', 'p@ss\'word')
    assert sr._admin_credentials('prod-verify') == ('ops', "p@ss'word")
    payload = sr._login_payload_json()
    assert 'ops' in payload and 'p@ss' in payload


def test_staging_round_topology_constants(monkeypatch):
    import staging_round as sr

    sr._topology_target('staging')  # 其他用例可能切过 prod 网关全局态, 先恢复 staging
    assert sr.HOST == '172.20.59.7'
    assert sr.GW_PORT == 19200
    assert sr.GW_HTTPS is False
    assert sr.STAGING_FRONTEND_DIR == '/opt/app/staging/frontend_dist_files'
    assert sr.STAGING_PUBLIC_URL == 'http://172.20.59.7:18081'
    assert sr.PROD_BACKEND_PORT == 5001
    assert sr.PROD_BACKEND_SERVICE == 'meta-backend.service'
    assert sr.PROD_DEPLOY_ROOT == '/opt/app/deployments'
    assert sr.PROD_DB_PATH == '/opt/app/deployments/meta/architecture.db'
    assert sr.PROD_FRONTEND_DIR == '/opt/app/deployments/frontend_dist_files'
    assert sr.PROD_PUBLIC_URL == 'http://172.20.59.7:8081'


def test_staging_round_main_catches_release_gate_error(monkeypatch):
    import sys

    import staging_round as sr

    monkeypatch.delenv('APPROVED_DEPLOY', raising=False)
    argv = ['staging_round.py', 'prod-deploy', '--files', 'meta/x.py',
            '--force-allow-stale']
    monkeypatch.setattr(sys, 'argv', argv)
    with pytest.raises(SystemExit) as exc:
        sr.main()
    assert exc.value.code == 2
