# -*- coding: utf-8 -*-
"""[2026-12-17 A10] 发布门禁长期守卫（spec-ops §3.4 / §3.5 / O2 / O4）。

覆盖：审批 fail-closed、密钥 fail-fast、发布记录 append-only 与远端写入、
prod-rollback 四组合矩阵（无 confirm 无审批 / confirm 无审批 / 审批无 confirm / 两者都有）。
"""
from __future__ import annotations

import argparse
import json
from argparse import Namespace

import pytest

import staging_round as sr
from lib.release_gate import (
    APPROVAL_ENV_VARS,
    RECORD_FIELDS,
    ReleaseGateError,
    append_release_record,
    approval_record,
    env_approval_granted,
    new_record,
    operator,
    remote_append_release_record,
    require_approval,
    require_secrets,
)

pytestmark = pytest.mark.unit


# ---------------------------- release_gate 基础 ----------------------------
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


def test_env_approval_granted_only_checks_owner_env_token():
    assert env_approval_granted('prod-deploy', env={}) is False
    assert env_approval_granted(
        'prod-deploy', env={'APPROVED_DEPLOY': '0'}) is False
    assert env_approval_granted(
        'prod-deploy', env={'APPROVED_DEPLOY': 'true'}) is False
    assert env_approval_granted(
        'prod-deploy', env={'APPROVED_DEPLOY': '1'}) is True
    assert env_approval_granted('unknown-action', env={}) is False
    for action, env_var in APPROVAL_ENV_VARS.items():
        assert env_approval_granted(action, env={env_var: '1'}) is True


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
        result='DEPLOYED', operator_name='tester',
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


# ---------------------------- staging_round fail-closed ----------------------------
def test_staging_round_prod_deploy_requires_approval(monkeypatch):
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
    monkeypatch.delenv('APPROVED_ROLLBACK', raising=False)
    monkeypatch.delenv('APPROVED_DEPLOY', raising=False)
    args = argparse.Namespace(to='20261217_001', confirm=True, dry_run=False)
    with pytest.raises(ReleaseGateError) as exc:
        sr.cmd_prod_rollback(args)
    assert exc.value.exit_code == 2
    assert 'APPROVED_ROLLBACK' in str(exc.value)


def test_staging_round_gateway_secret_from_env(monkeypatch):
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
    monkeypatch.delenv('ADMIN_PASSWORD', raising=False)
    with pytest.raises(ReleaseGateError) as exc:
        sr._admin_credentials('prod-verify')
    assert 'ADMIN_PASSWORD' in str(exc.value)

    monkeypatch.setenv('ADMIN_USERNAME', 'ops')
    monkeypatch.setenv('ADMIN_PASSWORD', "p@ss'word")
    assert sr._admin_credentials('prod-verify') == ('ops', "p@ss'word")
    payload = sr._login_payload_json()
    assert 'ops' in payload and 'p@ss' in payload


def test_staging_round_topology_constants(monkeypatch):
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

    monkeypatch.delenv('APPROVED_DEPLOY', raising=False)
    argv = ['staging_round.py', 'prod-deploy', '--files', 'meta/x.py',
            '--force-allow-stale']
    monkeypatch.setattr(sys, 'argv', argv)
    with pytest.raises(SystemExit) as exc:
        sr.main()
    assert exc.value.code == 2


# ---------------------------- prod-rollback 四组合矩阵 ----------------------------
def _patch_rollback_exec(monkeypatch):
    """打桩 prod-rollback：记录副作用，返回不触碰远端的最小结果。"""
    calls = {'mutate': [], 'emitted': [], 'recorded': []}
    monkeypatch.setattr(sr, 'use_prod_gateway', lambda *a, **k: None)
    monkeypatch.setattr(sr, 'PROD_HISTORY', None)
    monkeypatch.setattr(
        sr, '_load_prod_history',
        lambda: {'entries': [{'stamp': 's1', 'files': ['meta/x.py']}], 'deployed': {}})
    monkeypatch.setattr(sr, '_load_prod_release_records', lambda strict=False: [])
    monkeypatch.setattr(
        sr, '_resolve_rollback_target',
        lambda to, hist, recs: {
            'stamp': 's1', 'version': 'deploy-v20261217_001',
            'files': ['meta/x.py'], 'record': None})
    monkeypatch.setattr(sr, '_verify_prod_manifest',
                        lambda version, stamp: {'ok': True, 'checked': False, 'mode': 'legacy_bak'})

    def fake_exec(cmd, timeout=20):
        calls['mutate'].append(cmd)
        stdout = ''
        if cmd.startswith('find '):
            stdout = '/opt/app/deployments/meta/x.py.bak_s1\n'
        elif cmd.startswith('cp '):
            stdout = 'd41d8cd98f00b204e9800998ecf8427e  /opt/app/deployments/meta/x.py\n'
        return {'stdout': stdout, 'stderr': '', 'exit_code': 0, 'error': False,
                'body': '', 'reason': ''}

    monkeypatch.setattr(sr, 'remote_exec', fake_exec)
    monkeypatch.setattr(sr.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(
        sr, '_rollback_prod_frontend',
        lambda stamp, pre_stamp: {'ok': True, 'restored': True,
                                  'dir': '/x/frontend', 'backup': '/x/frontend.bak'})
    monkeypatch.setattr(
        sr, '_switch_prod_resolver',
        lambda version, stamp: {'switched': True, 'resolver': 'flat', 'mode': 'legacy_bak'})
    monkeypatch.setattr(
        sr, '_restart_prod_services',
        lambda: {'meta-backend.service': {'active': True, 'state': 'active'}})
    monkeypatch.setattr(
        sr, '_run_topology_health_gate',
        lambda env: {'passed': True, 'attempts': 1, 'checks': [{'name': 'backend', 'ok': True}]})
    monkeypatch.setattr(sr, '_emit_rollback_alert', lambda msg, detail=None: None)
    monkeypatch.setattr(sr, '_append_prod_release_record',
                        lambda rec: calls['emitted'].append(rec))
    monkeypatch.setattr(sr, '_record_prod_deploy', lambda entry: calls['recorded'].append(entry))
    return calls


def _rollback_args(confirm):
    return Namespace(to='s1', confirm=confirm, allow_db_forward_only=False)


def test_rollback_matrix_no_confirm_no_approval_dry_run(monkeypatch, capsys):
    monkeypatch.delenv('APPROVED_ROLLBACK', raising=False)
    monkeypatch.delenv('PROD_GW_SECRET', raising=False)
    calls = _patch_rollback_exec(monkeypatch)
    sr.cmd_prod_rollback(_rollback_args(confirm=False))
    out = capsys.readouterr().out
    assert 'DRY-RUN' in out
    assert calls['mutate'] == [], calls['mutate']
    assert calls['emitted'] == [] and calls['recorded'] == []


def test_rollback_matrix_confirm_no_approval_exit2_no_side_effects(monkeypatch):
    monkeypatch.delenv('APPROVED_ROLLBACK', raising=False)
    calls = _patch_rollback_exec(monkeypatch)
    with pytest.raises(ReleaseGateError) as exc:
        sr.cmd_prod_rollback(_rollback_args(confirm=True))
    assert exc.value.exit_code == 2
    assert 'APPROVED_ROLLBACK' in str(exc.value)
    assert calls['mutate'] == [], calls['mutate']
    assert calls['emitted'] == [] and calls['recorded'] == []


def test_rollback_matrix_approval_no_confirm_dry_run(monkeypatch, capsys):
    monkeypatch.setenv('APPROVED_ROLLBACK', '1')
    monkeypatch.setenv('PROD_GW_SECRET', 'unit-secret')
    calls = _patch_rollback_exec(monkeypatch)
    sr.cmd_prod_rollback(_rollback_args(confirm=False))
    out = capsys.readouterr().out
    assert 'DRY-RUN' in out
    assert calls['mutate'] == [], calls['mutate']
    assert calls['emitted'] == [] and calls['recorded'] == []


def test_rollback_matrix_approval_and_confirm_executes_mock(monkeypatch):
    monkeypatch.setenv('APPROVED_ROLLBACK', '1')
    monkeypatch.setenv('PROD_GW_SECRET', 'unit-secret')
    calls = _patch_rollback_exec(monkeypatch)
    sr.cmd_prod_rollback(_rollback_args(confirm=True))
    assert any('sqlite3 ' in c and '.backup' in c for c in calls['mutate'])
    assert len(calls['emitted']) == 1
    rec = calls['emitted'][0]
    assert rec['action'] == 'prod-rollback'
    assert rec['result'] == 'ROLLED_BACK'
    assert rec['approval'] == {'deploy': False, 'rollback': True, 'migration': None}
    assert rec['health']['passed'] is True
    assert len(calls['recorded']) == 1
