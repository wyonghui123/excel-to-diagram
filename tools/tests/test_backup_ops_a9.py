# -*- coding: utf-8 -*-
"""A9 备份闭环守卫测试。

覆盖:
- backup_ops 状态记录（成功/失败）、阈值健康评估、异地副本 sha256 校验
- backup-scheduler cron 校验（权限 0644/root、语法、full+db 任务）与状态记录
- 拓扑派生路径（无硬编码环境事实）
- recover_db SQLite 恢复演练 + 演练报告（RTO/RPO/校验/后端）
- alert_monitor 备份状态检查接入
"""
from __future__ import annotations

import gzip
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / 'tools'
SCRIPTS_DIR = REPO_ROOT / 'scripts'
for p in (str(TOOLS_DIR), str(REPO_ROOT), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from lib import backup_ops as bo  # noqa: E402
import alert_monitor_v0760 as v0760  # noqa: E402
import recover_db  # noqa: E402


def _make_file(path: Path, content: bytes = b'backup-data') -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


# ---------------------------------------------------------------- record/health
def test_record_success_writes_sha256_offsite_and_fields(tmp_path):
    art = _make_file(tmp_path / 'backups' / 'db' / 'db_2026121701.sql.gz')
    status_path = tmp_path / 'state' / 'backup_status.json'
    offsite_root = tmp_path / 'offsite'

    data = bo.record_backup(
        'production', 'full', artifact=str(art), offsite_root=str(offsite_root),
        offsite_subdir='db', backend='sqlite', retention_days=7,
        override=str(status_path), now=1700000000)

    assert status_path.is_file()
    assert data['last_result'] == 'success'
    assert data['sha256'] == bo.sha256_file(art)
    assert data['size_bytes'] == art.stat().st_size
    assert data['backend'] == 'sqlite'
    assert data['retention'] == 7
    assert data['last_full_success_at'] == data['last_db_success_at']
    assert data['offsite_copied'] is True
    assert data['offsite_verified'] is True
    off = Path(data['offsite_artifact'])
    assert off == offsite_root / 'db' / art.name
    assert data['offsite_sha256'] == data['sha256']
    assert off.read_bytes() == art.read_bytes()

    alerts = bo.evaluate_backup_health(data, now=1700000000 + 3600)
    assert alerts == []


def test_record_failure_retains_last_success_and_increments(tmp_path):
    art = _make_file(tmp_path / 'db.bak')
    status_path = tmp_path / 'backup_status.json'
    bo.record_backup('production', 'full', artifact=str(art),
                     override=str(status_path), now=1700000000)
    data = bo.record_backup('production', 'db', result='failure', error='disk full',
                            override=str(status_path), now=1700000100)
    assert data['last_result'] == 'failure'
    assert data['last_error'] == 'disk full'
    assert data['consecutive_failures'] == 1
    assert data['last_success_at'] is not None
    assert bo.parse_ts(data['last_failure_at']) > bo.parse_ts(data['last_success_at'])

    alerts = bo.evaluate_backup_health(data, now=1700000200)
    ids = {a['id'] for a in alerts}
    assert 'backup_last_failed' in ids


def test_health_thresholds_and_missing_cases(tmp_path):
    now = 1700000000
    base = {
        'last_result': 'success',
        'last_success_at': bo.iso_ts(bo.utc_now(now)),
        'last_full_success_at': bo.iso_ts(bo.utc_now(now)),
        'last_db_success_at': bo.iso_ts(bo.utc_now(now)),
        'offsite_copied': True,
        'sha256': 'a' * 64,
        'offsite_sha256': 'a' * 64,
    }
    assert bo.evaluate_backup_health(base, now=now + 60) == []

    # >26h 无 full
    stale_full = dict(base, last_full_success_at=bo.iso_ts(bo.utc_now(now - 27 * 3600)))
    ids = {a['id'] for a in bo.evaluate_backup_health(stale_full, now=now + 60)}
    assert 'backup_full_stale' in ids

    # >2h 无 db
    stale_db = dict(base, last_db_success_at=bo.iso_ts(bo.utc_now(now - 3 * 3600)))
    ids = {a['id'] for a in bo.evaluate_backup_health(stale_db, now=now + 60)}
    assert 'backup_db_stale' in ids

    # 从未成功
    ids = {a['id'] for a in bo.evaluate_backup_health({'last_result': 'failure'}, now=now)}
    assert {'backup_never_succeeded', 'backup_last_failed'} <= ids

    # 状态缺失
    ids = {a['id'] for a in bo.evaluate_backup_health({}, now=now)}
    assert ids == {'backup_status_missing'}

    # 异地缺失 / sha 不一致
    no_off = dict(base, offsite_copied=False, offsite_sha256=None)
    ids = {a['id'] for a in bo.evaluate_backup_health(no_off, now=now + 60)}
    assert 'backup_offsite_missing' in ids
    bad_sha = dict(base, offsite_sha256='b' * 64)
    ids = {a['id'] for a in bo.evaluate_backup_health(bad_sha, now=now + 60)}
    assert 'backup_offsite_sha_mismatch' in ids


def test_copy_offsite_verifies_sha256(tmp_path):
    src = _make_file(tmp_path / 'app.tar.gz', b'payload')
    res = bo.copy_offsite(str(src), str(tmp_path / 'offsite'), subdir='app')
    assert res['ok'] is True
    assert res['verified'] is True
    assert res['sha256'] == bo.sha256_file(src)
    assert Path(res['dest']).read_bytes() == b'payload'

    missing = bo.copy_offsite(str(tmp_path / 'nope.bin'), str(tmp_path / 'offsite'))
    assert missing['ok'] is False


def test_cli_record_backup_and_health(tmp_path, capsys):
    art = _make_file(tmp_path / 'db.bak')
    status_path = tmp_path / 'backup_status.json'
    rc = bo.main(['record-backup', '--type', 'full', '--artifact', str(art),
                  '--status-path', str(status_path),
                  '--offsite-root', str(tmp_path / 'offsite'), '--offsite-subdir', 'db', '--json'])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data['last_result'] == 'success'
    assert status_path.is_file()

    rc = bo.main(['health', '--status-path', str(status_path), '--json'])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload['ok'] is True


def test_topology_env_uses_topology_not_hardcoded():
    env = bo.topology_env('production')
    assert env['BACKUP_ENV'] == 'production'
    assert env['TOPOLOGY_BACKUP_ROOT']
    assert env['TOPOLOGY_BACKUP_OFFSITE_ROOT']
    assert env['TOPOLOGY_STATE_ROOT']
    assert env['TOPOLOGY_BACKEND'] in ('sqlite', 'pg', 'postgresql')
    # 路径来自拓扑而非脚本硬编码
    from lib.deploy_topology import DeployTarget
    t = DeployTarget.from_name('production')
    assert env['TOPOLOGY_BACKUP_ROOT'] == str(t.paths['backup_root'])


# ---------------------------------------------------------------- scheduler
GOOD_CRON = """# backup
0 2 * * * root cd /opt/app/x && ./scripts/backup.sh --type full --retention 7 >> logs/b.log 2>&1
0 * * * * root cd /opt/app/x && ./scripts/backup.sh --type db --retention 1 >> logs/h.log 2>&1
0 4 1 * * root cd /opt/app/x && python3 scripts/recover_db.py --drill --report var/drills/x.json >> logs/d.log 2>&1
"""


def test_scheduler_check_ok_and_record(tmp_path, monkeypatch):
    cron = tmp_path / 'excel-to-diagram-backup'
    cron.write_text(GOOD_CRON, encoding='utf-8')
    monkeypatch.setattr(bo, '_file_mode', lambda st: 0o644)
    res = bo.check_scheduler(cron, require_root_owner=False)
    assert res['ok'] is True, res['errors']
    assert res['permissions'] == '0644'
    assert res['full_jobs'] == 1 and res['db_jobs'] == 1 and res['drill_jobs'] == 1

    status_path = tmp_path / 'backup_scheduler_status.json'
    monkeypatch.setattr(bo, '_file_mode', lambda st: 0o644)
    rec = bo.record_scheduler_status('production', cron, override=str(status_path),
                                     require_root_owner=False, now=1700000000)
    assert rec['ok'] is True
    assert status_path.is_file()
    saved = json.loads(status_path.read_text(encoding='utf-8'))
    assert saved['ok'] is True and saved['installed_at'] == '2023-11-14T22:13:20Z'


def test_scheduler_check_detects_missing_perm_and_jobs(tmp_path, monkeypatch):
    missing = bo.check_scheduler(tmp_path / 'nope', require_root_owner=False)
    assert missing['ok'] is False
    assert any('不存在' in e for e in missing['errors'])

    cron = tmp_path / 'cron-bad'
    cron.write_text('not a cron line\na b c d e root /bin/true\n0 2 * * * root echo hi\n', encoding='utf-8')
    monkeypatch.setattr(bo, '_file_mode', lambda st: 0o600)
    res = bo.check_scheduler(cron, require_root_owner=False)
    assert res['ok'] is False
    joined = '\n'.join(res['errors'])
    assert '权限' in joined
    assert 'full' in joined and 'db' in joined
    assert '恢复演练' in joined
    assert 'schedule 非法' in joined


def test_scheduler_remove_records_status(tmp_path):
    status_path = tmp_path / 'sched.json'
    rec = bo.record_scheduler_status('production', tmp_path / 'nope', removed=True,
                                     override=str(status_path), require_root_owner=False)
    assert rec['removed'] is True
    saved = json.loads(status_path.read_text(encoding='utf-8'))
    assert saved['removed'] is True


# ---------------------------------------------------------------- recover drill
def _make_sqlite_backup(tmp_path: Path, name: str, gz: bool = False) -> Path:
    db = tmp_path / 'source.db'
    conn = sqlite3.connect(db)
    conn.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)')
    conn.executemany('INSERT INTO items (name) VALUES (?)', [('a',), ('b',), ('c',)])
    conn.commit()
    conn.close()
    raw = db.read_bytes()
    out = tmp_path / 'backup_dir' / name
    out.parent.mkdir(parents=True, exist_ok=True)
    if gz:
        with gzip.open(out, 'wb') as fh:
            fh.write(raw)
    else:
        out.write_bytes(raw)
    return out


@pytest.mark.parametrize('name,gz', [('db_20261217.sql.gz', True), ('db_20261217.bak', False)])
def test_sqlite_drill_report(tmp_path, name, gz, monkeypatch):
    backup = _make_sqlite_backup(tmp_path, name, gz=gz)
    report_path = tmp_path / 'report' / 'drill.json'
    rc = recover_db.main([
        '--drill', '--backup-dir', str(backup.parent), '--db', str(tmp_path / 'source.db'),
        '--report', str(report_path), '--env', 'production',
    ])
    assert rc == 2
    report = json.loads(report_path.read_text(encoding='utf-8'))
    assert report['kind'] == 'restore_drill'
    assert report['backend'] == 'sqlite'
    assert report['ok'] is True
    assert report['checks']['integrity_check'] == 'ok'
    assert report['checks']['table_count'] == 1
    assert report['restore_duration_ms'] >= 0
    assert report['rto_seconds'] >= 0
    assert report['rto_target_seconds'] == recover_db.RTO_TARGET_SEC
    assert report['rpo_seconds'] is not None
    assert report['backup_filename'] == name
    assert report['backup_size_bytes'] == backup.stat().st_size


def test_sqlite_drill_corrupt_backup_fails_with_report(tmp_path):
    bad = tmp_path / 'backups' / 'db' / 'db_bad.bak'
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_bytes(b'not a sqlite database' * 10)
    report_path = tmp_path / 'bad-drill.json'
    rc = recover_db.main([
        '--drill', '--backup-dir', str(bad.parent), '--db', str(tmp_path / 'x.db'),
        '--report', str(report_path),
    ])
    assert rc == 3
    report = json.loads(report_path.read_text(encoding='utf-8'))
    assert report['ok'] is False
    assert report['error']


# ---------------------------------------------------------------- alert monitor
def test_alert_monitor_backup_status_healthy_and_alerts(tmp_path, monkeypatch):
    status_path = tmp_path / 'backup_status.json'
    monkeypatch.setenv('BACKUP_STATUS_PATH', str(status_path))

    res = v0760.check_backup_status()
    assert res and res[0]['ok'] is False
    assert res[0]['name'] == 'backup:backup_status_missing'

    art = _make_file(tmp_path / 'db.bak')
    data = bo.record_backup('production', 'full', artifact=str(art),
                            offsite_root=str(tmp_path / 'offsite'), override=str(status_path))
    res = v0760.check_backup_status()
    assert res and res[0]['ok'] is True
    assert res[0]['name'] == 'backup_status'

    stale = dict(data, last_full_success_at='2020-01-01T00:00:00Z',
                 last_db_success_at='2020-01-01T00:00:00Z', last_success_at='2020-01-01T00:00:00Z')
    status_path.write_text(json.dumps(stale), encoding='utf-8')
    res = v0760.check_backup_status()
    names = {r['name'] for r in res}
    assert 'backup:backup_full_stale' in names
    assert 'backup:backup_db_stale' in names
    assert all(r['ok'] is False for r in res)

    assert 'backup_status' in v0760.CHECKS


# ---------------------------------------------------------------- static wiring
def test_scripts_wired_to_topology_and_status():
    backup_sh = (SCRIPTS_DIR / 'backup.sh').read_text(encoding='utf-8')
    assert 'topology-env' in backup_sh
    assert 'record-backup' in backup_sh
    assert 'record_backup_failure_trap' in backup_sh
    assert 'trap record_backup_failure_trap ERR' in backup_sh
    assert '--offsite-root' in backup_sh
    assert 'report_file=$(generate_report)' in backup_sh

    conf = (SCRIPTS_DIR / 'backup.conf').read_text(encoding='utf-8')
    assert '/opt/app/backups' not in conf
    assert 'BACKUP_DIR=' not in conf

    sched = (SCRIPTS_DIR / 'backup-scheduler.sh').read_text(encoding='utf-8')
    assert 'install|remove|status|check|--check' in sched
    assert 'scheduler-record' in sched
    assert 'scheduler-check' in sched
    assert 'chmod 644 "$CRON_FILE"' in sched
    assert 'chown root:root "$CRON_FILE"' in sched
    assert 'recover_db.py --drill' in sched
    assert 'governance_audit_worm --ensure-triggers --verify --archive' in sched
