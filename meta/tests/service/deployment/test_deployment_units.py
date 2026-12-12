# -*- coding: utf-8 -*-
"""FR-013 部署单元配置测试。

依据: docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md §FR-013

覆盖：
- 端口只认 ``scripts/ports.json`` 真源（三个单元键齐全）；
- env ``<PREFIX>_PORT`` 可覆盖，缺端口时报配置错误而不是回退硬编码；
- 三个单元共享同一数据库；
- 队列路径按单元隔离且可被 env 覆盖；
- 仅 ``delivery-exec`` 声明可离线。
"""
import json
import os
import sys

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core.db_path import get_meta_db_path  # noqa: E402
from meta.edge.deployment_units import (  # noqa: E402
    DEPLOYMENT_UNITS,
    DeploymentConfigError,
    load_ports,
    resolve_unit,
)

pytestmark = pytest.mark.unit


def test_ports_truth_source_declares_three_units():
    ports = load_ports()
    for key in ('wms_exec', 'mes_exec', 'delivery_exec'):
        assert isinstance(ports[key], int)
        assert 0 < ports[key] < 65536
    # 与既有 FE/BE 端口不冲突
    assert len({ports['frontend'], ports['backend'], ports['wms_exec'],
                ports['mes_exec'], ports['delivery_exec']}) == 5


def test_resolve_reads_ports_from_truth_source():
    ports = load_ports()
    for name, spec in DEPLOYMENT_UNITS.items():
        unit = resolve_unit(name, environ={})
        assert unit['port'] == ports[spec['port_key']]
        assert unit['port_source'] == 'ports.json'


def test_env_port_overrides_truth_source():
    unit = resolve_unit('wms-exec', environ={'WMS_EXEC_PORT': '39001'})
    assert unit['port'] == 39001
    assert unit['port_source'] == 'env'


def test_unknown_unit_rejected():
    with pytest.raises(DeploymentConfigError):
        resolve_unit('erp-exec', environ={})


def test_missing_port_raises_instead_of_hardcoding(tmp_path):
    ports_file = tmp_path / 'ports.json'
    ports_file.write_text(json.dumps({'frontend': 3006}), encoding='utf-8')
    with pytest.raises(DeploymentConfigError):
        resolve_unit('wms-exec', environ={}, ports_file=str(ports_file))


def test_unreadable_ports_file_raises(tmp_path):
    with pytest.raises(DeploymentConfigError):
        load_ports(tmp_path / 'missing.json')


def test_units_share_one_database():
    units = [resolve_unit(name, environ={}) for name in DEPLOYMENT_UNITS]
    assert len({unit['database'] for unit in units}) == 1
    assert units[0]['database'] == get_meta_db_path()


def test_queue_paths_are_per_unit_and_overridable():
    for name in DEPLOYMENT_UNITS:
        unit = resolve_unit(name, environ={})
        normalized = unit['queue_path'].replace('\\', '/')
        assert normalized.endswith('/.runtime/edge/%s/offline_queue.db' % name)
    overridden = resolve_unit(
        'delivery-exec',
        environ={'DELIVERY_EXEC_QUEUE_PATH': 'D:/edge/queue.db'})
    assert overridden['queue_path'] == 'D:/edge/queue.db'


def test_only_delivery_unit_is_offline_capable():
    assert resolve_unit('delivery-exec', environ={})['offline_capable'] is True
    assert resolve_unit('wms-exec', environ={})['offline_capable'] is False
    assert resolve_unit('mes-exec', environ={})['offline_capable'] is False


def test_units_resolve_startup_ready_config():
    """M4 门禁口径：本期不拆分进程，「独立进程可启动」= 三单元启动配置完整可解析。"""
    required = {'name', 'port', 'database', 'queue_path', 'offline_capable'}
    for name in DEPLOYMENT_UNITS:
        unit = resolve_unit(name, environ={})
        assert required <= set(unit)
        assert 0 < unit['port'] < 65536
        assert unit['database']
        assert unit['queue_path']
        assert isinstance(unit['offline_capable'], bool)