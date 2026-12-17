# -*- coding: utf-8 -*-
"""deploy_topology.yaml 结构校验规则 1–5 测试（spec-ops §3.1）。"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from tools.validate_deploy_topology import DEFAULT_TOPOLOGY, validate_topology

pytestmark = pytest.mark.unit


def _cfg():
    return yaml.safe_load(Path(DEFAULT_TOPOLOGY).read_text(encoding='utf-8'))


def _errors(cfg):
    return validate_topology(cfg)


def test_real_yaml_valid():
    assert _errors(_cfg()) == []


@pytest.mark.parametrize('env', ['staging', 'production'])
@pytest.mark.parametrize('svc', ['backend', 'unified'])
def test_rule1_missing_service_rejected(env, svc):
    cfg = _cfg()
    cfg[env]['services'].pop(svc)
    assert any(svc in e and 'services' in e for e in _errors(cfg))


@pytest.mark.parametrize('field', ['unit', 'port', 'health_path'])
def test_rule1_service_missing_field_rejected(field):
    cfg = _cfg()
    cfg['staging']['services']['backend'].pop(field)
    assert any(field in e for e in _errors(cfg))


def test_rule1_service_invalid_values_rejected():
    cfg = _cfg()
    cfg['staging']['services']['backend']['port'] = '13011'
    cfg['staging']['services']['unified']['health_path'] = 'health'
    errors = _errors(cfg)
    assert any('port 非法' in e for e in errors), errors
    assert any('health_path' in e for e in errors), errors


def test_rule1_control_plane_port_required():
    cfg = _cfg()
    cfg['production']['services']['control_plane']['log_service'].pop('port')
    assert any('log_service.port' in e for e in _errors(cfg))


def test_rule2_base_url_port_must_match_backend_or_unified():
    cfg = _cfg()
    cfg['staging']['health_check']['base_url'] = 'http://172.20.59.7:9999'
    assert any('health_check.base_url' in e for e in _errors(cfg))


def test_rule2_base_url_host_must_match_env_host():
    cfg = _cfg()
    cfg['production']['health_check']['base_url'] = 'http://10.0.0.1:5001'
    assert any('host' in e for e in _errors(cfg))


def test_rule2_check_url_port_must_be_declared():
    cfg = _cfg()
    cfg['staging']['health_check']['checks'][1]['url'] = 'http://172.20.59.7:7777/'
    assert any('checks' in e and '端口' in e for e in _errors(cfg))


def test_rule2_checks_required_and_shape_validated():
    cfg = _cfg()
    cfg['staging']['health_check'].pop('checks')
    assert any('health_check.checks' in e for e in _errors(cfg))

    cfg = _cfg()
    chk = cfg['staging']['health_check']['checks'][0]
    chk['expected_status'] = []
    chk['timeout_s'] = 0
    errors = _errors(cfg)
    assert any('expected_status' in e for e in errors), errors
    assert any('timeout_s' in e for e in errors), errors


def test_rule3_paths_must_be_absolute():
    cfg = _cfg()
    cfg['production']['paths']['state_root'] = 'relative/state'
    assert any('绝对路径' in e for e in _errors(cfg))


def test_rule3_paths_forbidden_duplicate_keys():
    cfg = _cfg()
    cfg['staging']['paths']['deploy_root'] = cfg['staging']['deploy_root']
    cfg['staging']['paths']['db_path'] = cfg['staging']['db_path']
    errors = _errors(cfg)
    assert any('paths 不得重复声明 deploy_root' in e for e in errors), errors
    assert any('paths 不得重复声明 db_path' in e for e in errors), errors


def test_rule3_paths_required_keys():
    cfg = _cfg()
    cfg['production']['paths'].pop('backup_offsite_root')
    assert any('backup_offsite_root' in e for e in _errors(cfg))


def test_rule5_cross_env_paths_must_not_overlap():
    cfg = _cfg()
    cfg['production']['paths']['state_root'] = cfg['staging']['paths']['state_root']
    errors = _errors(cfg)
    assert any('跨环境隔离' in e and 'state_root' in e for e in errors), errors

    cfg = _cfg()
    cfg['production']['paths']['backup_root'] = (
        cfg['staging']['paths']['backup_root'] + '/nested')
    errors = _errors(cfg)
    assert any('跨环境隔离' in e and 'backup_root' in e for e in errors), errors


def test_rule5_deploy_root_overlap_rejected():
    cfg = _cfg()
    cfg['production']['deploy_root'] = cfg['staging']['deploy_root'] + '/sub'
    assert any('deploy_root 重叠' in e for e in _errors(cfg))


def test_rule5_same_host_requires_isolation_declaration():
    cfg = _cfg()
    cfg['production'].pop('isolation')
    errors = _errors(cfg)
    assert any("target 'production'" in e and 'isolation' in e for e in errors), errors

    cfg = _cfg()
    cfg['staging']['isolation'] = {'shared_host': True}
    assert any('risk_ack' in e for e in _errors(cfg)), _errors(cfg)

    cfg = _cfg()
    cfg['staging']['isolation'] = {'shared_host': False, 'risk_ack': '2026-12-17'}
    assert any('shared_host' in e for e in _errors(cfg)), _errors(cfg)


def test_rule5_different_hosts_allow_no_isolation():
    cfg = _cfg()
    cfg['production']['host'] = '10.0.0.2'
    cfg['production']['isolation'] = {}
    cfg['production']['health_check']['base_url'] = 'http://10.0.0.2:5001'
    cfg['production']['health_check']['checks'][0]['url'] = 'http://10.0.0.2:5001/api/v1/health'
    cfg['production']['health_check']['checks'][1]['url'] = 'http://10.0.0.2:8081/'
    errors = _errors(cfg)
    assert errors == [], errors
