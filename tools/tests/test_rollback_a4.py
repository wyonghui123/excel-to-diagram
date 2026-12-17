"""[2026-12-17 A4] 回滚改造单测：--to last-good / 组件覆盖 / MANIFEST / DB 只前滚 / 健康门控失败告警。"""
from __future__ import annotations

import json
from argparse import Namespace

import pytest

import staging_round as sr
from lib.release_gate import (
    RECORD_FIELDS,
    ReleaseGateError,
    latest_success_record,
    new_record,
    parse_release_records,
)

pytestmark = pytest.mark.unit


def _resp(stdout: str = '', stderr: str = '', exit_code: int = 0, error: bool = False, body: str = ''):
    return {'stdout': stdout, 'stderr': stderr, 'exit_code': exit_code,
            'error': error, 'body': body, 'reason': body}


def _rec(version: str, stamp: str, *, result: str = 'DEPLOYED', migration_phase: str = 'none',
         files=None, previous_version=None, env: str = 'production', action: str = 'prod-deploy'):
    return new_record(
        env, action,
        version=version,
        previous_version=previous_version,
        db_backend='sqlite',
        migration_phase=migration_phase,
        result=result,
        started_at='2026-12-17T00:00:00Z',
        finished_at='2026-12-17T00:01:00Z',
        extra={'stamp': stamp, 'files': files or ['meta/server.py']},
    )


def _write_history(tmp_path, entries):
    hist = {'entries': entries, 'deployed': {}}
    p = tmp_path / 'prod_hist.json'
    p.write_text(json.dumps(hist, ensure_ascii=False), encoding='utf-8')
    return p


class _FakeRemote:
    def __init__(self, records_text='', *, manifest='auto', manifest_ok=True,
                 frontend_backup=True, active='active', db_backup_error=False,
                 version_dir='NO'):
        self.records_text = records_text
        self.manifest = manifest
        self.manifest_ok = manifest_ok
        self.frontend_backup = frontend_backup
        self.active = active
        self.db_backup_error = db_backup_error
        self.version_dir = version_dir
        self.cmds = []

    def __call__(self, cmd, *args, **kwargs):
        self.cmds.append(cmd)
        if cmd.startswith('cat '):
            return _resp(self.records_text)
        if 'sqlite3 ' in cmd and '.backup' in cmd:
            if self.db_backup_error:
                return _resp(stderr='Error: unable to open database', exit_code=1, error=True, body='db')
            return _resp('')
        if cmd.startswith('ls -d '):
            if self.frontend_backup:
                return _resp(sr.PROD_FRONTEND_DIR + '.bak_20261217_001\n')
            return _resp('')
        if cmd.startswith('if [ -d ') and 'cp -a' in cmd:
            return _resp('OK\n')
        if cmd.startswith('find '):
            return _resp('/opt/app/deployments/meta/server.py.bak_20261217_001\n')
        if cmd.startswith('cp '):
            return _resp('d41d8cd98f00b204e9800998ecf8427e  /opt/app/deployments/meta/server.py\n')
        if cmd.startswith('test -f '):
            mode = self.manifest
            if mode == 'auto':
                return _resp('NO\n')
            return _resp('YES\n' if mode else 'NO\n')
        if cmd.startswith('cd ') and 'sha256sum -c' in cmd:
            if self.manifest_ok:
                return _resp('server.py: OK\n')
            return _resp('server.py: FAILED\n', exit_code=1)
        if cmd.startswith('test -d '):
            return _resp(self.version_dir + '\n')
        if cmd.startswith('ln -sfn '):
            return _resp('/opt/app/releases/versions/ok\n')
        if cmd.startswith('systemctl restart'):
            return _resp('')
        if cmd.startswith('systemctl is-active'):
            return _resp(self.active + '\n')
        if 'alerts.jsonl' in cmd:
            return _resp('')
        return _resp('')

    def mutating(self):
        return [c for c in self.cmds
                if not c.startswith('cat ')
                and not c.startswith('test -f ')
                and not c.startswith('test -d ')
                and not c.startswith('ls -d ')]


def _patch_common(monkeypatch, tmp_path, fake, *, health=True, history=None):
    entries = history if history is not None else [{
        'stamp': '20261217_001', 'files': ['meta/server.py'],
        'at': '2026-12-17T00:00:00+08:00',
    }]
    hp = _write_history(tmp_path, entries)
    monkeypatch.setattr(sr, 'PROD_HISTORY', hp)
    monkeypatch.setenv('APPROVED_ROLLBACK', '1')
    monkeypatch.setenv('PROD_GW_SECRET', 'test-secret')
    monkeypatch.setattr(sr, 'remote_exec', fake)
    monkeypatch.setattr(sr.time, 'sleep', lambda *_: None)
    gate_result = {'passed': health, 'attempts': 1, 'checks': [{'name': 'backend', 'ok': health}]}
    monkeypatch.setattr(sr, '_run_topology_health_gate', lambda env: dict(gate_result))
    emitted = []
    monkeypatch.setattr(sr, '_append_prod_release_record', lambda rec: emitted.append(rec))
    alerts = []
    monkeypatch.setattr(sr, '_emit_rollback_alert', lambda msg, detail=None: alerts.append((msg, detail)))
    recorded = []
    monkeypatch.setattr(sr, '_record_prod_deploy', lambda entry: recorded.append(entry))
    return {'emitted': emitted, 'alerts': alerts, 'recorded': recorded}


def _args(to='20261217_001', confirm=True, allow_db_forward_only=False):
    return Namespace(to=to, confirm=confirm, allow_db_forward_only=allow_db_forward_only)


# ---------------------------- release_gate A4 schema ----------------------------
def test_new_record_has_a4_schema_fields():
    rec = _rec('deploy-v20261217_001', '20261217_001', migration_phase='contract',
               files=['a.py'], previous_version='deploy-v0')
    for field in RECORD_FIELDS:
        assert field in rec, field
    assert rec['id']
    assert rec['previous_version'] == 'deploy-v0'
    assert rec['db_backend'] == 'sqlite'
    assert rec['db_forward_only'] is False
    assert rec['migration_phase'] == 'contract'
    assert rec['notes'] == ''


def test_parse_records_and_latest_success():
    text = '\n'.join([
        json.dumps(_rec('deploy-v001', 's1', result='DEPLOYED')),
        'not-json',
        json.dumps(_rec('deploy-v002', 's2', result='FAILED')),
        json.dumps(_rec('deploy-v003', 's3', result='success')),
        json.dumps(_rec('deploy-v004', 's4', result='ROLLED_BACK', action='prod-rollback')),
    ])
    records = parse_release_records(text)
    assert len(records) == 4
    best = latest_success_record(records, env_name='production')
    assert best['version'] == 'deploy-v003'
    assert latest_success_record([], env_name='production') is None


# ---------------------------- dry-run / 审批 / 只前滚 ----------------------------
def test_rollback_dry_run_lists_components_no_side_effects(monkeypatch, tmp_path, capsys):
    fake = _FakeRemote()
    _patch_common(monkeypatch, tmp_path, fake)
    sr.cmd_prod_rollback(_args(confirm=False))
    out = capsys.readouterr().out
    assert 'DRY-RUN' in out
    assert '前端 dist' in out
    assert 'resolver' in out
    assert 'meta-backend.service' in out
    assert 'meta-unified.service' in out
    assert 'migration_phase' in out
    assert fake.mutating() == [], fake.mutating()


def test_rollback_confirm_requires_approval(monkeypatch, tmp_path):
    fake = _FakeRemote()
    _patch_common(monkeypatch, tmp_path, fake)
    monkeypatch.delenv('APPROVED_ROLLBACK', raising=False)
    with pytest.raises(ReleaseGateError) as exc:
        sr.cmd_prod_rollback(_args(confirm=True))
    assert exc.value.exit_code == 2
    assert 'APPROVED_ROLLBACK' in str(exc.value)
    assert fake.cmds == []


def test_rollback_contract_denied_without_flag(monkeypatch, tmp_path, capsys):
    records = '\n'.join([
        json.dumps(_rec('deploy-v001', '20261217_001', result='DEPLOYED')),
        json.dumps(_rec('deploy-v002', '20261217_002', result='DEPLOYED',
                        migration_phase='contract', files=['server.py'])),
    ])
    fake = _FakeRemote(records_text=records)
    _patch_common(monkeypatch, tmp_path, fake)

    sr.cmd_prod_rollback(_args(to='last-good', confirm=False))
    assert '--allow-db-forward-only' in capsys.readouterr().out

    with pytest.raises(ReleaseGateError) as exc:
        sr.cmd_prod_rollback(_args(to='last-good', confirm=True))
    assert exc.value.exit_code == 2
    assert '--allow-db-forward-only' in str(exc.value)
    assert fake.mutating() == []


def test_rollback_last_good_resolves_latest_success(monkeypatch, tmp_path):
    records = '\n'.join([
        json.dumps(_rec('deploy-v001', 's1', result='DEPLOYED', files=['a.py'])),
        json.dumps(_rec('deploy-v002', 's2', result='success', files=['a.py', 'b.py'])),
        json.dumps(_rec('deploy-v003', 's3', result='FAILED', files=['c.py'])),
    ])
    hist = {'entries': [{'stamp': 's2', 'files': ['a.py', 'b.py']}]}
    resolved = sr._resolve_rollback_target('last-good', hist, parse_release_records(records))
    assert resolved['stamp'] == 's2'
    assert resolved['version'] == 'deploy-v002'
    assert resolved['files'] == ['a.py', 'b.py']

    with pytest.raises(ReleaseGateError):
        sr._resolve_rollback_target('last-good', hist, [])


# ---------------------------- 执行流 / 组件覆盖 ----------------------------
def test_rollback_success_covers_frontend_files_resolver_services(monkeypatch, tmp_path):
    records = '\n'.join([
        json.dumps(_rec('deploy-v001', '20261217_001', result='DEPLOYED')),
        json.dumps(_rec('deploy-v002', '20261217_002', result='FAILED', migration_phase='contract')),
    ])
    fake = _FakeRemote(records_text=records, manifest=False)
    cap = _patch_common(monkeypatch, tmp_path, fake)

    sr.cmd_prod_rollback(_args(to='last-good', confirm=True, allow_db_forward_only=True))

    cmds = '\n'.join(fake.cmds)
    assert 'frontend_dist_files.bak_20261217_001' in cmds
    assert 'cp /opt/app/deployments/meta/server.py.bak_20261217_001 /opt/app/deployments/meta/server.py' in cmds
    assert 'md5sum /opt/app/deployments/meta/server.py' in cmds
    assert 'systemctl restart meta-backend.service' in cmds
    assert 'systemctl restart meta-unified.service' in cmds
    assert 'systemctl is-active meta-backend.service' in cmds
    assert 'systemctl is-active meta-unified.service' in cmds

    assert len(cap['emitted']) == 1
    rec = cap['emitted'][0]
    assert rec['action'] == 'prod-rollback'
    assert rec['result'] == 'ROLLED_BACK'
    assert rec['version'] == 'deploy-v001'
    assert rec['previous_version'] == 'deploy-v002'
    assert rec['migration_phase'] == 'contract'
    assert rec['db_forward_only'] is True
    assert rec['approval'] == {'deploy': False, 'rollback': True, 'migration': None}
    assert rec['health']['passed'] is True
    assert rec['manifest']['checked'] is False
    assert rec['manifest']['mode'] == 'legacy_bak'
    assert rec['frontend']['restored'] is True
    assert rec['resolver']['resolver'] == 'flat_meta_package'
    assert cap['alerts'] == []
    assert rec['notes'] == ''


def test_rollback_missing_frontend_backup_is_skipped(monkeypatch, tmp_path):
    fake = _FakeRemote(frontend_backup=False, manifest=False)
    cap = _patch_common(monkeypatch, tmp_path, fake)
    sr.cmd_prod_rollback(_args(confirm=True))
    rec = cap['emitted'][0]
    assert rec['result'] == 'ROLLED_BACK'
    assert rec['frontend']['restored'] is False
    assert rec['frontend']['ok'] is True


def test_rollback_health_failure_records_failed_and_alerts(monkeypatch, tmp_path):
    fake = _FakeRemote(manifest=False)
    cap = _patch_common(monkeypatch, tmp_path, fake, health=False)
    with pytest.raises(SystemExit) as exc:
        sr.cmd_prod_rollback(_args(confirm=True))
    assert 'health gate' in str(exc.value)
    rec = cap['emitted'][0]
    assert rec['result'] == 'FAILED'
    assert rec['health']['passed'] is False
    assert 'health gate failed' in rec['notes']
    assert len(cap['alerts']) == 1
    assert 'rollback' in cap['alerts'][0][0]


def test_rollback_manifest_corrupt_aborts_before_mutation(monkeypatch, tmp_path):
    records = json.dumps(_rec('deploy-v001', '20261217_001', result='DEPLOYED'))
    fake = _FakeRemote(records_text=records, manifest=True, manifest_ok=False)
    cap = _patch_common(monkeypatch, tmp_path, fake)
    with pytest.raises(ReleaseGateError) as exc:
        sr.cmd_prod_rollback(_args(confirm=True))
    assert 'MANIFEST' in str(exc.value)
    assert exc.value.exit_code == 2
    assert cap['emitted'] == []
    assert not any('systemctl restart' in c for c in fake.cmds)
    assert not any('sqlite3 ' in c for c in fake.cmds)


def test_rollback_manifest_ok_verifies_before_execute(monkeypatch, tmp_path):
    records = json.dumps(_rec('deploy-v001', '20261217_001', result='DEPLOYED'))
    fake = _FakeRemote(records_text=records, manifest=True, manifest_ok=True)
    cap = _patch_common(monkeypatch, tmp_path, fake)
    sr.cmd_prod_rollback(_args(confirm=True))
    rec = cap['emitted'][0]
    assert rec['manifest']['checked'] is True
    assert rec['manifest']['ok'] is True
    assert any('sha256sum -c MANIFEST.sha256' in c for c in fake.cmds)


def test_rollback_db_backup_failure_records_failed(monkeypatch, tmp_path):
    fake = _FakeRemote(manifest=False, db_backup_error=True)
    cap = _patch_common(monkeypatch, tmp_path, fake)
    with pytest.raises(SystemExit):
        sr.cmd_prod_rollback(_args(confirm=True))
    rec = cap['emitted'][0]
    assert rec['result'] == 'FAILED'
    assert 'DB backup failed' in rec['notes']
    assert not any('systemctl restart' in c for c in fake.cmds)


def test_restart_prod_services_reads_units_from_topology(monkeypatch):
    fake = _FakeRemote()
    monkeypatch.setattr(sr, 'remote_exec', fake)
    monkeypatch.setattr(sr.time, 'sleep', lambda *_: None)
    results = sr._restart_prod_services()
    assert set(results) == {'meta-backend.service', 'meta-unified.service'}
    assert all(v['active'] for v in results.values())
