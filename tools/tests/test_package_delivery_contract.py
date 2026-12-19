# -*- coding: utf-8 -*-
"""AI-L9 契约映射测试：审批动作 / 计划 hash / 账本字段 / topology 包路径。"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from tools.lib import package_delivery_contract as pdc
from tools.lib import release_gate, release_manifest
from tools.validate_deploy_topology import (
    DEFAULT_TOPOLOGY,
    PACKAGE_PATH_KEYS,
    validate_topology,
)

pytestmark = pytest.mark.unit


def _topology():
    return yaml.safe_load(Path(DEFAULT_TOPOLOGY).read_text(encoding='utf-8'))


def test_package_approval_actions_registered_and_fail_closed():
    for action in pdc.PACKAGE_APPROVAL_ACTIONS:
        env_var = pdc.package_approval_env(action)
        assert env_var.startswith('APPROVED_')
        assert release_gate.APPROVAL_ENV_VARS[action] == env_var
        with pytest.raises(release_gate.ReleaseGateError):
            release_gate.require_approval(action, env_var, env={})
        assert release_gate.require_approval(
            action, env_var, env={env_var: '1'}) is True
    with pytest.raises(pdc.PackageDeliveryContractError) as exc:
        pdc.package_approval_env('unknown-action')
    assert exc.value.code == 'PACKAGE_APPROVAL_ACTION_UNKNOWN'


def test_plan_hash_is_deterministic_release_manifest_reuse():
    payload = {'b': [2, 1], 'a': {'y': True, 'x': '中文'}}
    reordered = {'a': {'x': '中文', 'y': True}, 'b': [2, 1]}
    digest = pdc.package_plan_hash(payload)
    assert digest == pdc.package_plan_hash(reordered)
    assert digest == release_manifest.canonical_json_sha256(payload)
    assert len(digest) == 64
    assert digest != pdc.package_plan_hash({'a': 1})
    assert release_manifest.canonical_json_bytes(payload).decode('utf-8') == (
        '{"a":{"x":"中文","y":true},"b":[2,1]}')


def test_package_deployment_record_contract():
    record = {
        'package_code': 'demo_pkg',
        'package_type': 'industry',
        'version': '1.0.0',
        'package_sha256': 'a' * 64,
        'plan_hash': 'b' * 64,
        'tenant_id': 1,
        'env': 'staging',
        'status': 'pending',
        'components': [{'kind': 'rule_model', 'result': 'ok'}],
    }
    assert pdc.validate_package_deployment_record(record) == record

    for bad in (
        {k: v for k, v in record.items() if k != 'plan_hash'},
        {**record, 'plan_hash': 'short'},
        {**record, 'package_sha256': 'XYZ'},
        {**record, 'status': 'ghost'},
        {**record, 'components': 'not-a-list'},
    ):
        with pytest.raises(pdc.PackageDeliveryContractError) as exc:
            pdc.validate_package_deployment_record(bad)
        assert exc.value.code == 'PACKAGE_LEDGER_INVALID'


def test_topology_declares_and_validates_package_paths():
    cfg = _topology()
    assert pdc.TOPOLOGY_PACKAGE_PATH_KEYS == PACKAGE_PATH_KEYS
    for env in ('staging', 'production'):
        for key in PACKAGE_PATH_KEYS:
            assert cfg[env]['paths'][key].startswith('/')
    assert validate_topology(cfg) == []

    relative = copy.deepcopy(cfg)
    relative['staging']['paths']['packages_root'] = 'relative/packages'
    assert any('绝对路径' in error
               for error in validate_topology(relative))

    overlap = copy.deepcopy(cfg)
    overlap['staging']['paths']['packages_root'] = (
        overlap['staging']['paths']['extensions_root'])
    assert any('packages_root 与 paths.extensions_root 不得重叠' in error
               for error in validate_topology(overlap))

    top_overlap = copy.deepcopy(cfg)
    top_overlap['production']['paths']['packages_root'] = (
        top_overlap['production']['apps_root'] + '/packages')
    assert any('不得与 apps_root 重叠' in error
               for error in validate_topology(top_overlap))

    cross_env = copy.deepcopy(cfg)
    cross_env['production']['paths']['extensions_root'] = (
        cross_env['staging']['paths']['extensions_root'])
    assert any('跨环境隔离' in error and 'extensions_root' in error
               for error in validate_topology(cross_env))
