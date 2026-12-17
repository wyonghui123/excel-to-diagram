# -*- coding: utf-8 -*-
"""部署拓扑后端声明契约测试（§3.13 #4 / G1.5）。

验证 tools/validate_deploy_topology.py:
- 真实 deploy_topology.yaml 通过校验且四类环境归属明确；
- 缺少 backend/database/owner、未注册后端、sqlite 声明 pg 字段、pg 缺 dsn_env/roles、
  roles 不自洽、明文凭证、同 target 重复 (backend, database) 均被拒。
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tools.validate_deploy_topology import DEFAULT_TOPOLOGY, validate_topology

pytestmark = pytest.mark.unit

PG_ROLES = {'migrator': 'meta_migrator', 'app': 'meta_app', 'ops': 'meta_ops'}


def _remote_extras(prefix, base_port, fe_port, log_port, core_port):
    paths_root = f'/opt/app/{prefix}'
    return {
        'host': '172.20.59.7',
        'services': {
            'backend': {'unit': f'{prefix}-backend.service', 'port': base_port,
                        'health_path': '/api/v1/health'},
            'unified': {'unit': f'{prefix}-unified.service', 'port': fe_port,
                        'health_path': '/'},
            'control_plane': {
                'log_service': {'port': log_port},
                'core_service': {'port': core_port, 'scheme': 'http', 'self_signed': False},
            },
        },
        'paths': {
            'frontend_dist_root': f'{paths_root}/frontend_dist_files',
            'releases_root': f'{paths_root}/releases',
            'backup_root': f'{paths_root}/backups',
            'backup_offsite_root': f'{paths_root}/backups/offsite',
            'log_root': f'{paths_root}/logs',
            'state_root': f'{paths_root}/state',
        },
        'health_check': {
            'base_url': f'http://172.20.59.7:{base_port}',
            'checks': [
                {'name': 'backend', 'url': f'http://172.20.59.7:{base_port}/api/v1/health',
                 'expected_status': [200], 'timeout_s': 5},
                {'name': 'frontend', 'url': f'http://172.20.59.7:{fe_port}/',
                 'expected_status': [200, 302], 'timeout_s': 5},
            ],
        },
        'isolation': {'shared_host': True, 'risk_ack': '2026-12-17'},
    }


def _sqlite(**over):
    base = {
        'owner': 'platform-ops',
        'backend': 'sqlite',
        'database': '/opt/app/staging/architecture.db',
        **_remote_extras('staging', 13011, 18081, 19101, 19200),
    }
    base.update(over)
    return base


def _pg(**over):
    base = {
        'owner': 'platform-ops',
        'backend': 'pg',
        'database': 'meta_prod',
        'dsn_env': 'PG_DSN',
        'roles': dict(PG_ROLES),
        **_remote_extras('production', 5001, 8081, 9101, 9200),
    }
    base.update(over)
    return base


def _local_sqlite(database):
    return {'owner': 'local-dev', 'backend': 'sqlite', 'database': database}


def _cfg(**over):
    base = {
        'dev': _local_sqlite('/opt/app/dev/architecture.db'),
        'integration': _local_sqlite('/opt/app/integration/architecture.db'),
        'staging': _sqlite(),
        'production': _pg(),
    }
    base.update(over)
    return base


def test_real_topology_passes():
    cfg = yaml.safe_load(Path(DEFAULT_TOPOLOGY).read_text(encoding='utf-8'))
    assert validate_topology(cfg) == []
    for name in ('dev', 'integration', 'staging', 'production'):
        assert cfg[name]['owner']
        assert cfg[name]['backend'] in ('sqlite', 'pg')
        assert cfg[name]['database']


def test_pg_target_with_instance_override_passes():
    cfg = _cfg(production=_pg(instances=[
        {
            'id': 'wms',
            'apps': [],
            'fe_port': 3101,
            'be_port': 3102,
            'backend': 'pg',
            'database': 'meta_wms',
            'dsn_env': 'META_MIGRATOR_DSN',
            'roles': dict(PG_ROLES),
        },
    ]))
    assert validate_topology(cfg) == []


def test_required_environment_ownership_declared():
    cfg = _cfg()
    cfg.pop('integration')
    errors = validate_topology(cfg)
    assert any("integration" in e for e in errors)


@pytest.mark.parametrize('field', ['owner', 'backend', 'database'])
def test_missing_required_field_rejected(field):
    target = _pg()
    target.pop(field)
    errors = validate_topology(_cfg(production=target))
    assert any(field in e for e in errors), errors


def test_unregistered_backend_rejected():
    errors = validate_topology(_cfg(production=_pg(backend='mysql')))
    assert any('未注册' in e for e in errors), errors


def test_sqlite_cannot_declare_pg_fields():
    errors = validate_topology(_cfg(staging=_sqlite(dsn_env='PG_DSN', roles=dict(PG_ROLES))))
    assert any('dsn_env' in e for e in errors), errors
    assert any('roles' in e for e in errors), errors


def test_sqlite_database_must_match_db_path():
    errors = validate_topology(_cfg(
        staging=_sqlite(database='/opt/app/staging/architecture.db',
                        db_path='/opt/app/staging/other.db')))
    assert any('db_path' in e for e in errors), errors


@pytest.mark.parametrize('patch, keyword', [
    ({'dsn_env': None}, 'dsn_env'),
    ({'dsn_env': 'UNKNOWN_DSN_ENV'}, '未注册'),
    ({'roles': {'migrator': 'meta_migrator', 'app': 'meta_app'}}, 'roles'),
    ({'roles': {'migrator': 'meta_migrator', 'app': 'wrong_app', 'ops': 'meta_ops'}}, '不自洽'),
    ({'database': '/opt/app/meta/pg.db'}, '合法库名'),
    ({'db_path': '/opt/app/meta/architecture.db'}, 'db_path'),
])
def test_pg_invalid_declarations_rejected(patch, keyword):
    errors = validate_topology(_cfg(production=_pg(**patch)))
    assert any(keyword in e for e in errors), errors


def test_plaintext_secret_rejected():
    errors = validate_topology(_cfg(production=_pg(password='plain-secret')))
    assert any('明文凭证' in e for e in errors), errors

    errors = validate_topology(_cfg(
        production=_pg(dsn_env='postgresql://meta_migrator:topsecret@127.0.0.1:5432/meta_prod')))
    assert any('含口令的 DSN' in e for e in errors), errors
    assert not any('topsecret' in e for e in errors), '错误信息不得回显明文口令'


def test_duplicate_backend_database_in_same_target_rejected():
    shared = {'id': 'dup', 'backend': 'pg', 'database': 'meta_prod'}
    errors = validate_topology(_cfg(production=_pg(instances=[
        shared,
        dict(shared, id='dup2'),
    ])))
    assert any('共享' in e for e in errors), errors
