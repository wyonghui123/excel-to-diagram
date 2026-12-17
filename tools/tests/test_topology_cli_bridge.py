# -*- coding: utf-8 -*-
"""拓扑统一加载器/CLI 桥接测试（spec-ops §3.2）。"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tools.lib.deploy_topology import (
    DeployTarget,
    InstanceDeclError,
)
from tools.validate_deploy_topology import DEFAULT_TOPOLOGY, validate_topology

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]


def _cfg():
    return yaml.safe_load(Path(DEFAULT_TOPOLOGY).read_text(encoding='utf-8'))


def _run_cli(*args):
    return subprocess.run(
        [sys.executable, '-m', 'tools.lib.deploy_topology', *args],
        cwd=str(REPO_ROOT), capture_output=True, text=True,
    )


def test_cli_get_health_checks_matches_yaml():
    cfg = _cfg()
    res = _run_cli('get', 'staging', 'health_checks', '--json')
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == cfg['staging']['health_check']['checks']


def test_cli_show_and_get_paths():
    cfg = _cfg()
    res = _run_cli('show', 'production', '--json')
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert data['paths'] == cfg['production']['paths']
    assert data['services']['backend']['port'] == 5001
    assert data['services']['unified']['port'] == 8081

    res = _run_cli('get', 'production', 'paths.state_root')
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == cfg['production']['paths']['state_root']

    res = _run_cli('get', 'production', 'services.backend.port')
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == '5001'


def test_cli_get_missing_key_fails():
    res = _run_cli('get', 'staging', 'paths.not_exist')
    assert res.returncode == 2
    assert 'not found' in res.stderr


def test_cli_validate_passes():
    res = _run_cli('validate')
    assert res.returncode == 0, res.stdout + res.stderr
    assert '[OK]' in res.stdout


def test_implicit_instance_still_staging_default():
    target = DeployTarget.from_name('staging')
    instances = target.resolve_instances()
    assert [i.id for i in instances] == ['staging_default']
    assert instances[0].db_path == target.db_path


def test_loader_accessors():
    staging = DeployTarget.from_name('staging')
    assert staging.paths['frontend_dist_root'].endswith('frontend_dist_files')
    assert staging.state_dir == staging.paths['state_root']
    files = staging.state_files
    assert files['heartbeat'].endswith('/alert_monitor_heartbeat.json')
    assert files['release_history'].endswith('/release_history.jsonl')
    assert files['backup_status'].endswith('/backup_status.json')
    assert files['backup_scheduler_status'].endswith('/backup_scheduler_status.json')
    assert files['drills'].endswith('/drills')
    assert staging.state_path('heartbeat') == files['heartbeat']
    with pytest.raises(KeyError):
        staging.state_path('unknown')

    assert staging.service('backend')['port'] == 13011
    assert staging.service('unified')['port'] == 18081
    assert staging.service('core_service')['port'] == 19200
    assert staging.control_plane_services()['log_service']['port'] == 19101
    checks = staging.health_checks()
    assert [c['name'] for c in checks] == ['backend', 'frontend']

    dev = DeployTarget.from_name('dev')
    assert dev.health_checks() == []
    assert dev.paths == {}
    assert dev.state_dir is None
    assert dev.state_files == {}


def test_dev_integration_may_omit_services_and_paths():
    cfg = _cfg()
    assert validate_topology(cfg) == []
    assert 'services' not in cfg['dev']
    assert 'paths' not in cfg['integration']


@pytest.mark.parametrize('field', ['name', 'weight'])
def test_unknown_instance_fields_rejected_in_loader(field):
    cfg = _cfg()
    target = copy.deepcopy(cfg['staging'])
    target['instances'] = [{
        'id': 'wms_one', 'apps': [], 'db_path': '/opt/app/staging/meta/wms.db',
        'fe_port': 3246, 'be_port': 3250, field: 'x',
    }]
    with pytest.raises(InstanceDeclError, match='未知字段'):
        DeployTarget.from_dict('staging', target)


@pytest.mark.parametrize('field', ['name', 'weight'])
def test_unknown_instance_fields_rejected_in_validator(field):
    cfg = _cfg()
    cfg['staging']['instances'] = [{
        'id': 'wms_one', 'apps': [], 'db_path': '/opt/app/staging/meta/wms.db',
        'fe_port': 3246, 'be_port': 3250, field: 'x',
    }]
    errors = validate_topology(cfg)
    assert any('未知字段' in e for e in errors), errors
