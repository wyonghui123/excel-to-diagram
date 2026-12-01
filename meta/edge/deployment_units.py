# -*- coding: utf-8 -*-
"""部署单元边界与配置项（FR-013）。

依据: docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md §FR-013

口径:
  · 三个可选部署单元共享同一 ``meta`` 包与同一数据库；本期只解析配置，
    不拆分进程（拆分触发条件见 Spec：单场景并发终端 > 200 或需离线部署）。
  · 端口唯一真源 = ``scripts/ports.json``；进程环境变量 ``<PREFIX>_PORT``
    可临时覆盖，但代码内不得写死端口。
  · 队列路径默认 ``<repo>/.runtime/edge/<unit>/offline_queue.db``，
    可用 ``<PREFIX>_QUEUE_PATH`` 覆盖。
"""
import json
import os
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from meta.core.db_path import get_meta_db_path

_REPO_ROOT = Path(__file__).resolve().parents[2]
PORTS_FILE = _REPO_ROOT / 'scripts' / 'ports.json'

#: 单元 -> 职责 / 端口键 / 环境变量前缀 / 是否支持离线
DEPLOYMENT_UNITS = {
    'wms-exec': {
        'responsibility': '仓储作业终端/扫描枪/RF 服务',
        'port_key': 'wms_exec',
        'env_prefix': 'WMS_EXEC',
        'offline_capable': False,
    },
    'mes-exec': {
        'responsibility': '车间终端/报工/设备采集',
        'port_key': 'mes_exec',
        'env_prefix': 'MES_EXEC',
        'offline_capable': False,
    },
    'delivery-exec': {
        'responsibility': '配送/安装/离线交付',
        'port_key': 'delivery_exec',
        'env_prefix': 'DELIVERY_EXEC',
        'offline_capable': True,
    },
}


class DeploymentConfigError(RuntimeError):
    """部署单元配置缺失或非法。"""


def load_ports(ports_file: Optional[Any] = None) -> Dict[str, Any]:
    """读取端口真源（``scripts/ports.json``）。"""
    path = Path(ports_file) if ports_file else PORTS_FILE
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise DeploymentConfigError('端口真源不可读: %s (%s)' % (path, exc)) from exc
    if not isinstance(data, dict):
        raise DeploymentConfigError('端口真源格式非法（应为对象）: %s' % path)
    return data


def _resolve_port(unit: str, spec: Mapping[str, Any], ports: Mapping[str, Any],
                  environ: Mapping[str, str]) -> Dict[str, Any]:
    env_name = '%s_PORT' % spec['env_prefix']
    raw = environ.get(env_name)
    source = 'env'
    if raw is None or str(raw).strip() == '':
        raw = ports.get(spec['port_key'])
        source = 'ports.json'
    if raw is None or str(raw).strip() == '':
        raise DeploymentConfigError(
            '部署单元 %s 缺少端口配置: %s 或 ports.json[%s]'
            % (unit, env_name, spec['port_key']))
    try:
        port = int(raw)
    except (TypeError, ValueError) as exc:
        raise DeploymentConfigError(
            '部署单元 %s 端口不是整数: %r' % (unit, raw)) from exc
    if not 0 < port < 65536:
        raise DeploymentConfigError('部署单元 %s 端口越界: %r' % (unit, raw))
    return {'port': port, 'port_source': source}


def resolve_unit(name: str, environ: Optional[Mapping[str, str]] = None,
                 ports_file: Optional[Any] = None) -> Dict[str, Any]:
    """解析一个部署单元的启动配置（不启动进程）。

    Returns:
        dict: ``name`` / ``responsibility`` / ``port`` / ``port_source`` /
        ``database`` / ``queue_path`` / ``offline_capable``。
    """
    spec = DEPLOYMENT_UNITS.get(name)
    if spec is None:
        raise DeploymentConfigError(
            '未知部署单元: %s（可选: %s）' % (name, ', '.join(DEPLOYMENT_UNITS)))
    env = os.environ if environ is None else environ
    ports = load_ports(ports_file)
    resolved = _resolve_port(name, spec, ports, env)

    database = (env.get('SQLITE_DB_PATH') or env.get('ARCH_DB_PATH')
                or get_meta_db_path())
    queue_env = '%s_QUEUE_PATH' % spec['env_prefix']
    queue_path = env.get(queue_env) or str(
        _REPO_ROOT / '.runtime' / 'edge' / name / 'offline_queue.db')

    return {
        'name': name,
        'responsibility': spec['responsibility'],
        'port': resolved['port'],
        'port_source': resolved['port_source'],
        'database': database,
        'queue_path': queue_path,
        'offline_capable': spec['offline_capable'],
    }