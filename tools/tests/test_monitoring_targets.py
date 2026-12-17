# -*- coding: utf-8 -*-
"""A8 守卫: Prometheus target 配置由拓扑生成、无漂移、无旧端口、告警规则完整。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / 'tools'
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import gen_monitoring_targets as gmt  # noqa: E402
from lib.deploy_topology import DeployTarget  # noqa: E402


def test_repo_monitoring_config_in_sync_with_topology():
    assert gmt.check() == []


def test_cli_check_passes_and_json_matches_topology(capsys):
    rc = gmt.main(['--check'])
    out = capsys.readouterr().out
    assert rc == 0
    assert '[OK]' in out

    rc_json = gmt.main(['--json'])
    payload = json.loads(capsys.readouterr().out)
    assert rc_json == 0
    assert payload['environment'] == 'production'
    assert 'backend' in payload['jobs']
    assert 'frontend' in payload['jobs']
    assert any(j.startswith('control-plane-') for j in payload['jobs'])


def test_cli_check_detects_drift(tmp_path, capsys):
    original = gmt.DEFAULT_CONFIG.read_text(encoding='utf-8')
    drifted = tmp_path / 'prometheus.yml'
    drifted.write_bytes(original.replace("job_name: 'backend'", "job_name: 'backend-old'", 1).encode('utf-8'))
    rc = gmt.main(['--check', '--config', str(drifted), '--alerts', str(gmt.DEFAULT_ALERTS)])
    out = capsys.readouterr().out
    assert rc == 1
    assert 'prometheus.yml' in out and '[FAIL]' in out


def test_cli_check_detects_missing_alert_rule(tmp_path, capsys):
    alerts = tmp_path / 'prometheus-alerts.yml'
    text = gmt.DEFAULT_ALERTS.read_text(encoding='utf-8')
    alerts.write_bytes(text.replace('alert: ControlPlaneDown', 'alert: RenamedRule').encode('utf-8'))
    rc = gmt.main(['--check', '--config', str(gmt.DEFAULT_CONFIG), '--alerts', str(alerts)])
    out = capsys.readouterr().out
    assert rc == 1
    assert 'ControlPlaneDown' in out


def test_production_targets_derived_from_topology():
    t = DeployTarget.from_name('production')
    data = gmt.build_targets('production')
    assert data['host'] == t.host
    assert data['jobs']['backend'] == [f"{t.host}:{t.service('backend')['port']}"]
    assert data['jobs']['frontend'] == [f"{t.host}:{t.service('unified')['port']}"]
    cp = t.control_plane_services()
    for name, info in data['control_plane'].items():
        assert info['port'] == cp[name]['port']
        assert data['jobs'][info['job']] == [f"{t.host}:{cp[name]['port']}"]
    assert data['blackbox_targets'] == [c['url'] for c in t.health_checks() if c.get('url')]


def test_staging_targets_follow_topology_and_render_env():
    prod = gmt.build_targets('production')
    staging = gmt.build_targets('staging')
    assert staging['jobs']['backend'] != prod['jobs']['backend']
    rendered = gmt.render_prometheus_yml('staging')
    assert "environment: 'staging'" in rendered
    assert staging['jobs']['backend'][0] in rendered


def test_no_legacy_jobs_or_ports_in_generated_config():
    rendered = gmt.render_prometheus_yml('production')
    assert 'job_name: \'admin\'' not in rendered
    assert 'job_name: \'pushgateway\'' not in rendered
    assert ':8080' not in rendered
    assert ':9091' not in rendered
    assert '/metrics' in rendered


def test_fake_target_changes_rendered_config_not_hardcoded():
    fake = DeployTarget.from_dict('staging', {
        'host': '10.9.8.7',
        'deploy_root': '/srv/staging/deploy',
        'resolver': 'symlink_namespace_package',
        'backend': 'sqlite',
        'database': '/srv/staging/meta.db',
        'db_path': '/srv/staging/meta.db',
        'services': {
            'backend': {'port': 15011},
            'unified': {'port': 15081},
            'control_plane': {
                'core_service': {'port': 15200, 'scheme': 'https', 'self_signed': True},
                'log_service': {'port': 15101},
            },
        },
        'health_check': {
            'base_url': 'http://10.9.8.7:15011',
            'checks': [{'name': 'backend', 'url': 'http://10.9.8.7:15011/api/v1/health'}],
        },
    })
    rendered = gmt.render_prometheus_yml('staging', fake)
    data = gmt.build_targets('staging', fake)
    assert data['jobs']['backend'] == ['10.9.8.7:15011']
    assert data['jobs']['frontend'] == ['10.9.8.7:15081']
    assert data['jobs']['control-plane-core'] == ['10.9.8.7:15200']
    assert data['jobs']['control-plane-log'] == ['10.9.8.7:15101']
    assert "targets: ['10.9.8.7:15011']" in rendered
    assert '10.9.8.7:15011/api/v1/health' in rendered
    assert 'scheme: https' in rendered and 'insecure_skip_verify: true' in rendered
    assert '172.20.59.7' not in rendered


def test_alert_rules_cover_heartbeat_and_control_plane_without_hardcoded_host():
    text = gmt.DEFAULT_ALERTS.read_text(encoding='utf-8')
    assert gmt.validate_alert_rules_text(text, host='172.20.59.7') == []
    assert 'AlertMonitorHeartbeatStale' in text
    assert 'ControlPlaneDown' in text


def test_validate_alert_rules_flags_legacy_job_and_ip():
    bad = "alert: AdminDown\nexpr: up{job=\"admin\"} == 0\n# 172.20.59.7\n"
    errors = gmt.validate_alert_rules_text(bad, host='172.20.59.7')
    assert any('admin' in e for e in errors)
    assert any('172.20.59.7' in e for e in errors)
    assert any('ControlPlaneDown' in e for e in errors)
