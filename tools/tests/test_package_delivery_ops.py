# -*- coding: utf-8 -*-
"""AI-L9r 运维探针测试：健康摘要/告警映射/备份覆盖/恢复演练/恢复后账本重放。"""
from __future__ import annotations

import gzip
import json
import sqlite3
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
for _path in (str(_REPO_ROOT), str(_REPO_ROOT / 'scripts')):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from tools.lib import package_delivery_ops as ops  # noqa: E402

pytestmark = pytest.mark.unit


class _SqliteDs:
    """最小只读 DataSource 适配（工具层测试不依赖应用服务）。"""

    def __init__(self, conn):
        self._conn = conn

    def query(self, sql, params=()):
        cur = self._conn.execute(sql, tuple(params))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _build_ops_db(tmp_path: Path, *, with_seed: bool = True) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / 'ops.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        'CREATE TABLE package_deployments ('
        'id INTEGER PRIMARY KEY, tenant_id INTEGER, env TEXT, '
        'package_code TEXT, package_type TEXT, version TEXT, '
        'package_sha256 TEXT, plan_hash TEXT, status TEXT, '
        'previous_version TEXT, rollback_ref TEXT, approval TEXT, '
        'operator TEXT, code_release_id TEXT, components_json TEXT, '
        'created_at TEXT, updated_at TEXT)')
    if with_seed:
        conn.execute(
            'CREATE TABLE seed_deployments ('
            'id INTEGER PRIMARY KEY, tenant_id INTEGER, env TEXT, '
            'seed_code TEXT, version TEXT, seed_sha256 TEXT, plan_hash TEXT, '
            'status TEXT, applied_by TEXT, applied_at TEXT, result_json TEXT, '
            'code_release_id TEXT)')
    conn.execute(
        'CREATE TABLE extension_package_installations ('
        'id INTEGER PRIMARY KEY, tenant_id INTEGER, publisher TEXT, '
        'namespace TEXT, package_code TEXT, installed_version TEXT, '
        'package_type TEXT, status TEXT, managed_json TEXT, '
        'source_deployment_id INTEGER, installed_at TEXT, updated_at TEXT)')
    conn.execute(
        'CREATE TABLE audit_logs ('
        'id INTEGER PRIMARY KEY, object_type TEXT, object_id TEXT, '
        'action TEXT, user_id TEXT, user_name TEXT, old_data TEXT, '
        'new_data TEXT, extra_data TEXT, created_at TEXT)')
    # PR-1.6：治理控制面表按 owner 备份清单补齐（最小列，供健康/备份/演练覆盖）
    existing = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    for table in ops.BACKUP_COVERED_LEDGER_TABLES:
        if table in existing:
            continue
        if table == ops.SEED_LEDGER_TABLE and not with_seed:
            continue
        columns = ['id INTEGER PRIMARY KEY'] + [
            '%s TEXT' % col for col in ops.REQUIRED_LEDGER_COLUMNS[table]]
        conn.execute('CREATE TABLE %s (%s)' % (table, ', '.join(columns)))
    conn.commit()
    conn.close()
    return db_path


def _insert_package(conn, *, tenant_id, env, package_code, version,
                    status, plan_hash='a' * 64, updated_at='2026-12-20T10:00:00',
                    payload='{"secret": true}'):
    conn.execute(
        'INSERT INTO package_deployments (tenant_id, env, package_code, '
        'package_type, version, package_sha256, plan_hash, status, '
        'components_json, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (tenant_id, env, package_code, 'industry', version, 'b' * 64,
         plan_hash, status, payload, updated_at, updated_at))


def test_health_summary_empty_is_healthy(tmp_path):
    db_path = _build_ops_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        summary = ops.collect_package_delivery_health(_SqliteDs(conn))
    finally:
        conn.close()
    assert summary['healthy'] is True
    assert summary['alerts'] == []
    assert summary['package_deployments']['total'] == 0
    assert summary['package_deployments']['failed'] == 0
    assert summary['package_deployments']['last_success_at'] is None
    assert summary['seed_deployments']['failed'] == 0
    assert summary['installations']['total'] == 0


def test_health_summary_missing_seed_ledger_is_unhealthy(tmp_path):
    db_path = _build_ops_db(tmp_path, with_seed=False)
    conn = sqlite3.connect(str(db_path))
    try:
        summary = ops.collect_package_delivery_health(_SqliteDs(conn))
    finally:
        conn.close()
    assert summary['seed_deployments']['available'] is False
    assert summary['healthy'] is False
    events = [alert['event'] for alert in summary['alerts']]
    assert 'package_delivery_store_unavailable' in events
    assert '"secret"' not in json.dumps(summary)


def test_health_summary_counts_alerts_and_no_payload_leak(tmp_path):
    db_path = _build_ops_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        _insert_package(conn, tenant_id=101, env='staging', package_code='pkg.a',
                        version='1.0.0', status='applied',
                        updated_at='2026-12-20T10:00:00')
        _insert_package(conn, tenant_id=101, env='staging', package_code='pkg.b',
                        version='1.0.0', status='failed',
                        updated_at='2026-12-20T11:00:00')
        _insert_package(conn, tenant_id=101, env='staging', package_code='pkg.c',
                        version='1.0.0', status='partial',
                        updated_at='2026-12-20T11:30:00')
        _insert_package(conn, tenant_id=202, env='production',
                        package_code='pkg.d', version='1.0.0', status='failed')
        conn.execute(
            "INSERT INTO seed_deployments (tenant_id, env, seed_code, version, "
            "seed_sha256, plan_hash, status, applied_at) VALUES "
            "(101, 'staging', 'acme.items', '1.0.0', ?, ?, 'failed', "
            "'2026-12-20T11:00:00')", ('c' * 64, 'd' * 64))
        conn.execute(
            "INSERT INTO seed_deployments (tenant_id, env, seed_code, version, "
            "seed_sha256, plan_hash, status, applied_at) VALUES "
            "(101, 'staging', 'acme.other', '1.0.0', ?, ?, 'partial', "
            "'2026-12-20T11:10:00')", ('c' * 64, 'e' * 64))
        conn.execute(
            "INSERT INTO extension_package_installations (tenant_id, publisher, "
            "namespace, package_code, installed_version, package_type, status) "
            "VALUES (101, 'acme', 'acme.industry', 'pkg.a', '1.0.0', "
            "'industry', 'installed')")
        conn.execute(
            "INSERT INTO audit_logs (object_type, action, extra_data, created_at) "
            "VALUES ('package_deployment', 'REPLAY_CONFLICT', ?, "
            "'2026-12-20T11:40:00')", (json.dumps({'env': 'staging'}),))
        conn.commit()

        ds = _SqliteDs(conn)
        summary = ops.collect_package_delivery_health(ds)
        assert summary['healthy'] is False
        assert summary['package_deployments']['total'] == 4
        assert summary['package_deployments']['applied'] == 1
        assert summary['package_deployments']['failed'] == 2
        assert summary['package_deployments']['partial'] == 1
        assert summary['package_deployments']['replay_conflicts'] == 1
        assert summary['package_deployments']['last_success_at'] == (
            '2026-12-20T10:00:00')
        alert_ids = {alert['id'] for alert in summary['alerts']}
        assert alert_ids == {
            'package_deployment_failed',
            'package_deployment_partial',
            'package_delivery_replay_conflict',
            'seed_deployment_failed',
            'seed_deployment_partial',
        }
        # 不泄露 payload 字段（components_json/result_json/managed_json）
        serialized = json.dumps(summary, ensure_ascii=False)
        for field in ops.PAYLOAD_FIELDS:
            assert field not in serialized
        assert 'secret' not in serialized
        assert set(summary['package_deployments']['recent_failures'][0]) == {
            'id', 'tenant_id', 'env', 'package_code', 'version', 'status',
            'updated_at',
        }

        # 租户/环境过滤
        scoped = ops.collect_package_delivery_health(
            ds, tenant_id=101, env='staging')
        assert scoped['package_deployments']['total'] == 3
        assert scoped['package_deployments']['failed'] == 1
        assert scoped['seed_deployments']['failed'] == 1
        prod = ops.collect_package_delivery_health(ds, tenant_id=202)
        assert prod['package_deployments']['total'] == 1
        assert prod['seed_deployments']['total'] == 0
        assert prod['installations']['total'] == 0
    finally:
        conn.close()


def test_governance_health_alerts_and_otel(tmp_path):
    db_path = _build_ops_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO rollout_plans (strategy, status) VALUES ('ring', 'failed')")
        conn.execute(
            "INSERT INTO audit_logs (object_type, action) "
            "VALUES ('package_deployment', 'GOV_BREAK_GLASS_USED')")
        conn.commit()
        summary = ops.collect_package_delivery_health(_SqliteDs(conn))
        assert summary['governance_control_plane']['available'] is True
        alert_ids = {alert['id'] for alert in summary['alerts']}
        assert {'governance_rollout_failed', 'break_glass_used'} <= alert_ids
        attrs = ops.governance_otel_attributes(summary)
        assert attrs['governance.health'] == 'unhealthy'
        assert attrs['governance.break_glass_count'] == 1
        assert attrs['governance.rollouts.failed'] == 1
        assert 'secret' not in json.dumps(attrs)
        assert ops.governance_otel_attributes(None) == {
            'governance.health': 'unknown'}
        # 备份覆盖包含治理控制面表
        report = ops.backup_coverage_report(db_path)
        assert report['ok'] is True
        assert set(ops.GOVERNANCE_BACKUP_TABLES) <= set(report['covered_tables'])
    finally:
        conn.close()


def test_governance_operations_alerts_for_expired_approval_and_failed_change(tmp_path):
    db_path = _build_ops_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO governance_approval_requests "
            "(change_request_id, action, status, plan_hash, expires_at) "
            "VALUES (1, 'approve', 'pending', 'h', '2000-01-01T00:00:00+00:00')")
        conn.execute(
            "INSERT INTO governance_change_requests "
            "(change_code, change_type, status, plan_hash) "
            "VALUES ('C1', 'extension_package', 'failed', 'h')")
        conn.execute(
            "INSERT INTO governance_change_requests "
            "(change_code, change_type, status, plan_hash) "
            "VALUES ('C2', 'extension_package', 'partially_applied', 'h')")
        conn.commit()
        ds = _SqliteDs(conn)
        summary = ops.collect_package_delivery_health(ds)
        alert_ids = {alert['id'] for alert in summary['alerts']}
        assert {'approval_expired', 'change_apply_failed',
                'change_partial'} <= alert_ids
        gov = summary['governance_control_plane']
        assert gov['expired_pending_approvals'] == 1
        assert gov['failed_changes'] == 1
        assert gov['partial_changes'] == 1
        report = ops.collect_governance_operations_report(ds)
        assert report['ok'] is False
        assert report['slo']['status'] == 'critical'
        assert report['slo']['critical_alerts'] >= 1
        assert 'approval_expired' in report['slo']['by_event']
    finally:
        conn.close()


def test_event_mapping_positive_and_negative():
    alert = ops.map_package_delivery_event({
        'event': 'package_deploy_failed',
        'tenant_id': 101,
        'env': 'staging',
        'package_code': 'pkg.b',
        'detail': 'failed=1',
    })
    assert alert['id'] == 'package_deployment_failed'
    assert alert['severity'] == 'critical'
    assert alert['event'] == 'package_deploy_failed'
    assert alert['tenant_id'] == 101
    with pytest.raises(ValueError):
        ops.map_package_delivery_event({'event': 'unknown_event'})
    missing = ops.evaluate_package_delivery_alerts(None)
    assert missing[0]['id'] == 'package_delivery_health_missing'


def test_backup_coverage_report(tmp_path):
    db_path = _build_ops_db(tmp_path)
    report = ops.backup_coverage_report(db_path)
    assert report['ok'] is True
    assert set(report['covered_tables']) == set(
        ops.BACKUP_COVERED_LEDGER_TABLES)

    conn = sqlite3.connect(str(db_path))
    conn.execute('DROP TABLE seed_deployments')
    conn.commit()
    conn.close()
    missing = ops.backup_coverage_report(db_path)
    assert missing['ok'] is False
    assert 'seed_deployments' in missing['missing_tables']

    # 缺 plan_hash 列 → fail-closed
    db_path2 = tmp_path / 'bad_cols.db'
    conn = sqlite3.connect(str(db_path2))
    conn.execute(
        'CREATE TABLE package_deployments (id INTEGER PRIMARY KEY, '
        'tenant_id INTEGER, env TEXT, package_code TEXT, version TEXT, '
        'package_sha256 TEXT, status TEXT)')
    conn.execute('CREATE TABLE seed_deployments (id INTEGER PRIMARY KEY, '
                 'tenant_id INTEGER, env TEXT, seed_code TEXT, version TEXT, '
                 'seed_sha256 TEXT, plan_hash TEXT, status TEXT)')
    conn.execute('CREATE TABLE extension_package_installations ('
                 'id INTEGER PRIMARY KEY, tenant_id INTEGER, package_code TEXT, '
                 'installed_version TEXT, status TEXT, source_deployment_id INTEGER)')
    conn.commit()
    conn.close()
    bad = ops.backup_coverage_report(db_path2)
    assert bad['ok'] is False
    assert 'plan_hash' in bad['missing_columns']['package_deployments']


def test_inspect_restored_ledgers_applicable_and_not(tmp_path):
    minimal = tmp_path / 'minimal.db'
    conn = sqlite3.connect(str(minimal))
    conn.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)')
    conn.commit()
    conn.close()
    result = ops.inspect_restored_ledgers(minimal)
    assert result['applicable'] is False
    assert result['status'] == 'not_applicable'
    assert result['ok'] is True

    full = _build_ops_db(tmp_path / 'full')
    full_conn = sqlite3.connect(str(full))
    full_conn.execute('CREATE TABLE schema_migrations (version TEXT)')
    full_conn.commit()
    full_conn.close()
    ok_report = ops.inspect_restored_ledgers(full)
    assert ok_report['applicable'] is True
    assert ok_report['status'] == 'ok'
    assert ok_report['ok'] is True

    platform_missing = tmp_path / 'platform_missing.db'
    conn = sqlite3.connect(str(platform_missing))
    conn.execute('CREATE TABLE schema_migrations (version TEXT)')
    conn.commit()
    conn.close()
    bad = ops.inspect_restored_ledgers(platform_missing)
    assert bad['applicable'] is True
    assert bad['ok'] is False
    assert bad['status'] == 'fail'


def _make_drill_backup(tmp_path: Path, name: str, *, platform: bool) -> Path:
    source = tmp_path / (name + '.src.db')
    conn = sqlite3.connect(str(source))
    if platform:
        conn.execute('CREATE TABLE schema_migrations (version TEXT)')
        # 列清单由 owner 契约派生，避免测试维护第二份字段清单
        for table in ops.BACKUP_COVERED_LEDGER_TABLES:
            if name == 'missing_seed.bak' and table == ops.SEED_LEDGER_TABLE:
                continue
            columns = ['id INTEGER PRIMARY KEY'] + [
                '%s TEXT' % col
                for col in ops.REQUIRED_LEDGER_COLUMNS[table]]
            conn.execute('CREATE TABLE %s (%s)' % (
                table, ', '.join(columns)))
    else:
        conn.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)')
    conn.commit()
    conn.close()
    raw = source.read_bytes()
    out = tmp_path / 'backup_dir' / name
    out.parent.mkdir(parents=True, exist_ok=True)
    if name.endswith('.gz'):
        with gzip.open(out, 'wb') as fh:
            fh.write(raw)
    else:
        out.write_bytes(raw)
    return out


def test_recover_drill_includes_ledger_tables(tmp_path):
    import recover_db
    backup = _make_drill_backup(tmp_path, 'db_platform.bak', platform=True)
    report_path = tmp_path / 'drill.json'
    rc = recover_db.main([
        '--drill', '--backup-dir', str(backup.parent),
        '--db', str(tmp_path / 'source.db'),
        '--report', str(report_path), '--env', 'production',
    ])
    assert rc == 2
    report = json.loads(report_path.read_text(encoding='utf-8'))
    assert report['ok'] is True
    assert report['checks']['ledger_tables']['applicable'] is True
    assert report['checks']['ledger_tables']['status'] == 'ok'
    assert set(report['checks']['ledger_tables']['covered_tables']) == set(
        ops.BACKUP_COVERED_LEDGER_TABLES)

    # 平台库恢复后缺 seed_deployments → 演练失败
    bad_dir = tmp_path / 'bad_backup'
    bad_dir.mkdir()
    bad = _make_drill_backup(tmp_path, 'missing_seed.bak', platform=True)
    target = bad_dir / 'missing_seed.bak'
    target.write_bytes(bad.read_bytes())
    bad_report = tmp_path / 'bad_drill.json'
    bad_rc = recover_db.main([
        '--drill', '--backup-dir', str(bad_dir),
        '--db', str(tmp_path / 'source.db'),
        '--report', str(bad_report), '--env', 'production',
    ])
    assert bad_rc == 3
    bad_data = json.loads(bad_report.read_text(encoding='utf-8'))
    assert bad_data['ok'] is False
    assert bad_data['checks']['ledger_tables']['status'] == 'fail'
    assert '交割账本' in bad_data['error'] or '交付账本' in bad_data['error']


def test_restored_ledger_replay_idempotent_and_plan_hash_conflict(tmp_path):
    """恢复后账本重放：同 plan_hash 幂等，不同 plan_hash 冲突 fail-closed。"""
    from meta.core.datasource import get_data_source
    from meta.migrations import v624__package_deployments as v624
    from meta.services.rule_package_delivery_service import (
        PACKAGE_LEDGER_REPLAY_CONFLICT,
        PackageDeliveryError,
        RulePackageDeliveryService,
    )

    db_path = tmp_path / 'restored.db'
    conn = sqlite3.connect(str(db_path))
    conn.commit()
    conn.close()
    assert v624.migrate(db_path) is True
    ds = get_data_source('sqlite', database=str(db_path))
    svc = RulePackageDeliveryService(ds)
    record = {
        'package_code': 'acme.industry.erp',
        'package_type': 'industry',
        'version': '1.0.0',
        'package_sha256': 'a' * 64,
        'plan_hash': 'b' * 64,
        'tenant_id': 101,
        'env': 'production',
        'status': 'applied',
        'components': [],
    }
    first = svc.record_deployment(record)
    assert first['created'] is True and first['idempotent'] is False
    replay = svc.record_deployment(record)
    assert replay['created'] is False and replay['idempotent'] is True
    assert ds.query(
        'SELECT COUNT(*) AS cnt FROM package_deployments')[0]['cnt'] == 1
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.record_deployment(dict(record, plan_hash='c' * 64))
    assert exc_info.value.code == PACKAGE_LEDGER_REPLAY_CONFLICT
    assert ds.query(
        'SELECT COUNT(*) AS cnt FROM package_deployments')[0]['cnt'] == 1


def test_backup_coverage_includes_quality_and_new_governance_tables(tmp_path):
    db_path = _build_ops_db(tmp_path)
    report = ops.inspect_restored_ledgers(str(db_path))
    assert report['ok'] is True
    for table in ('equipment_calibration_specs', 'equipment_calibrations',
                  'sampling_plans', 'governance_execution_refs',
                  'seed_manifest_batches', 'feature_flag_overrides',
                  'feature_flag_targeting_rules'):
        assert table in ops.BACKUP_COVERED_LEDGER_TABLES
        assert table in ops.REQUIRED_LEDGER_COLUMNS
    assert report['append_only_audit']['ok'] is False  # 尚未安装触发器


def test_governance_event_attributes_and_metric_points():
    event = {
        'event': 'policy_decision', 'change_id': 'CHG-1', 'tenant_id': 101,
        'env': 'production', 'agent_id': 'coder', 'outcome': 'deny',
        'error_code': 'POLICY_DENIED', 'policy_version': 'v1',
        'components_json': '{"secret": true}', 'secret': 'top-secret',
        'prompt': 'do not leak', 'api_key': 'k-123',
    }
    attrs = ops.governance_event_attributes(event)
    assert attrs['governance.event'] == 'policy_decision'
    assert attrs['governance.change_id'] == 'CHG-1'
    assert attrs['governance.tenant_id'] == 101
    assert attrs['governance.agent_id'] == 'coder'
    assert attrs['governance.error_code'] == 'POLICY_DENIED'
    for key in attrs:
        assert key in {
            'governance.event', 'governance.change_id',
            'governance.execution_ref', 'governance.step_ref',
            'governance.artifact_digest', 'governance.tenant_id',
            'governance.env', 'governance.agent_id',
            'governance.approval_ref', 'governance.policy_version',
            'governance.effect_kind', 'governance.outcome',
            'governance.error_code', 'governance.trace_id'}
    assert 'secret' not in json.dumps(attrs)
    assert 'components_json' not in attrs

    cases = [
        ({'event': 'policy_decision', 'outcome': 'deny'},
         {'governance.policy.decisions', 'governance.policy.denied'}),
        ({'event': 'approval_decided', 'outcome': 'reject',
          'duration_ms': 120.0},
         {'governance.approval.decisions', 'governance.approval.rejected',
          'governance.approval.duration_ms'}),
        ({'event': 'approval_expired'},
         {'governance.approval.expired'}),
        ({'event': 'change_step', 'step_ref': '1'},
         {'governance.step.executions'}),
        ({'event': 'change_executed', 'outcome': 'applied'},
         {'governance.change.executions'}),
        ({'event': 'change_compensated', 'outcome': 'failed'},
         {'governance.compensation.executions',
          'governance.compensation.failed'}),
        ({'event': 'rollout_health_gate_failed'},
         {'governance.rollout.health_gate_failed'}),
        ({'event': 'registry_verified', 'outcome': 'failed'},
         {'governance.registry.verifications',
          'governance.registry.verify_failed'}),
        ({'event': 'registry_revoked'}, {'governance.registry.revoked'}),
        ({'event': 'flag_evaluated', 'outcome': 'rejected',
          'reason_code': 'FLAG_UNKNOWN'},
         {'governance.flag.evaluations', 'governance.flag.rejected'}),
        ({'event': 'agent_run_denied', 'error_code': 'AGENT_SCOPE_DENIED'},
         {'governance.agent.scope_denied'}),
        ({'event': 'agent_budget_exceeded'},
         {'governance.agent.budget_exceeded'}),
    ]
    for event, expected in cases:
        names = {point['name'] for point in ops.governance_metric_points(event)}
        assert expected.issubset(names), (event, names)


def test_append_only_triggers_and_worm_archive(tmp_path):
    db_path = _build_ops_db(tmp_path)
    before = ops.archive_append_only_ledgers(
        str(db_path), archive_dir=tmp_path / 'archive')
    assert before['ok'] is False
    assert '触发器' in before['error']

    report = ops.ensure_append_only_triggers(str(db_path))
    assert report['ok'] is True
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO governance_approval_decisions "
        "(approval_request_id, approver_id, decision, created_at) "
        "VALUES (1, 'bob', 'approve', '2026-12-21T00:00:00+00:00')")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE governance_approval_decisions SET decision = 'reject' "
            "WHERE approver_id = 'bob'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute('DELETE FROM governance_approval_decisions')
    conn.rollback()
    conn.close()

    first = ops.archive_append_only_ledgers(
        str(db_path), archive_dir=tmp_path / 'archive',
        now='2026-12-21T00:00:00+00:00')
    assert first['ok'] is True
    assert Path(first['archive_path']).exists()
    assert first['row_counts']['governance_approval_decisions'] == 1
    second = ops.archive_append_only_ledgers(
        str(db_path), archive_dir=tmp_path / 'archive',
        now='2026-12-21T00:01:00+00:00')
    assert second['ok'] is True
    assert second['previous_digest'] == first['digest']
    assert second['digest'] != first['digest']
    index = json.loads(
        Path(second['index_path']).read_text(encoding='utf-8'))
    assert len(index['entries']) == 2
    assert index['entries'][1]['previous_digest'] == first['digest']
    duplicate = ops.archive_append_only_ledgers(
        str(db_path), archive_dir=tmp_path / 'archive',
        now='2026-12-21T00:01:00+00:00')
    assert duplicate['ok'] is False
