# -*- coding: utf-8 -*-
"""A10 守卫：环境事实单一加载器。

执行器 / 上传 / 健康检查 / 监控生成器 / 备份闭环 / 告警链中：
- 不得出现生产 host 或 staging/production 端口字面量；
- 不得直接 yaml.safe_load(deploy_topology.yaml)；
- 必须经 tools/lib/deploy_topology.py（DeployTarget / topology show）读取；
- 本地开发端口仅允许存在于 scripts/ports.json。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / 'tools'
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from lib.deploy_topology import DeployTarget  # noqa: E402

EXECUTOR_FILES = {
    'tools/staging_round.py': ROOT / 'tools' / 'staging_round.py',
    'tools/deploy_upload.py': ROOT / 'tools' / 'deploy_upload.py',
    'scripts/health-check.sh': ROOT / 'scripts' / 'health-check.sh',
    'tools/gen_monitoring_targets.py': ROOT / 'tools' / 'gen_monitoring_targets.py',
    'tools/lib/backup_ops.py': ROOT / 'tools' / 'lib' / 'backup_ops.py',
    # [2026-12-17 A5/A10] 告警链同样不得硬编码环境事实或明文凭据
    'tools/alert_monitor.py': ROOT / 'tools' / 'alert_monitor.py',
    'tools/alert_monitor_v0760.py': ROOT / 'tools' / 'alert_monitor_v0760.py',
    'tools/check_alert_monitor_health.py': ROOT / 'tools' / 'check_alert_monitor_health.py',
    'tools/yonaa_exec.py': ROOT / 'tools' / 'yonaa_exec.py',
    'tools/remote_capability_probe.py': ROOT / 'tools' / 'remote_capability_probe.py',
    'tools/remote_helper.py': ROOT / 'tools' / 'remote_helper.py',
}

PROD_HOST_LITERAL = '172.20.59.7'
ENV_PORT_LITERALS = (
    '5001', '8081', '13011', '18081', '19200',
    '9200', '9101', '19101', '9201', '9202', '9206',
)


def _read(rel: str) -> str:
    return EXECUTOR_FILES[rel].read_text(encoding='utf-8', errors='replace')


def _port_regex(port: str):
    # 数字边界：避免把 15001 / 192001 之类无关数字误判为端口字面量
    return re.compile(r'(?<![0-9.])' + re.escape(port) + r'(?![0-9.])')


def test_no_hardcoded_host_or_env_ports():
    offenders = []
    for rel in EXECUTOR_FILES:
        text = _read(rel)
        if PROD_HOST_LITERAL in text:
            offenders.append(f'{rel}: 硬编码环境 IP {PROD_HOST_LITERAL}')
        for port in ENV_PORT_LITERALS:
            if _port_regex(port).search(text):
                offenders.append(f'{rel}: 硬编码环境端口 {port}')
    assert offenders == [], '\n'.join(offenders)


def test_no_direct_yaml_load_of_topology():
    for rel, path in EXECUTOR_FILES.items():
        text = _read(rel)
        assert 'yaml.safe_load' not in text, f'{rel} 不得直接 yaml.safe_load（应经 DeployTarget）'
        assert 'yaml.load(' not in text, f'{rel} 不得直接 yaml.load（应经 DeployTarget）'
        assert 'spec22_endpoints' not in text, f'{rel} 仍引用旧 yaml 字段 spec22_endpoints'


def test_executors_use_single_loader():
    staging = _read('tools/staging_round.py')
    assert ('DeployTarget.from_name' in staging
            or 'from lib.deploy_topology import DeployTarget' in staging
            or 'from deploy_topology import DeployTarget' in staging), \
        'staging_round.py 未使用 DeployTarget 统一加载器'

    upload = _read('tools/deploy_upload.py')
    assert 'from lib.deploy_topology import DeployTarget' in upload
    assert 'health_checks()' in upload and 'health_base_url' in upload, \
        'deploy_upload.py healthcheck 应通过 DeployTarget 派生'

    health = _read('scripts/health-check.sh')
    assert 'tools.lib.deploy_topology show' in health, 'health-check.sh 未走拓扑 CLI'
    assert 'server-prod.toml' not in health, 'health-check.sh 仍读取废弃 toml'

    gen = _read('tools/gen_monitoring_targets.py')
    assert 'from lib.deploy_topology import DeployTarget' in gen
    assert 'DeployTarget.from_name' in gen

    backup = _read('tools/lib/backup_ops.py')
    assert 'from lib.deploy_topology import DeployTarget' in backup
    assert 'DeployTarget.from_name' in backup

    for rel in (
        'tools/alert_monitor.py',
        'tools/alert_monitor_v0760.py',
        'tools/yonaa_exec.py',
        'tools/remote_capability_probe.py',
        'tools/remote_helper.py',
    ):
        text = _read(rel)
        assert 'DeployTarget' in text and 'from_name' in text, \
            f'{rel} 未使用 DeployTarget 统一加载器'


def _collect_ports(obj, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == 'port' and isinstance(v, (int, str)) and str(v).isdigit():
                out.add(str(v))
            else:
                _collect_ports(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _collect_ports(item, out)


def test_topology_env_ports_not_duplicated_as_constants():
    """动态从拓扑取 staging/production 端口，确认执行器未以常量复写。"""
    ports = set()
    for env in ('staging', 'production'):
        t = DeployTarget.from_name(env)
        for name in ('backend', 'unified'):
            svc = t.service(name)
            if svc:
                _collect_ports(svc, ports)
        _collect_ports(t.control_plane_services(), ports)
    assert ports, '拓扑未解析出任何端口'
    violations = []
    for rel in EXECUTOR_FILES:
        text = _read(rel)
        for port in sorted(ports):
            if _port_regex(port).search(text):
                violations.append(f'{rel}: 环境端口 {port}')
    assert violations == [], '\n'.join(violations)


def test_scan_all_covers_alert_chain_with_no_hits():
    """A6/A10: --scan-all 必须覆盖告警链，且告警链当前 0 命中（防假绿）。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.validate_deploy_topology import SCAN_TARGET_FILES, scan_repo
    alert_chain = (
        'tools/alert_monitor.py',
        'tools/alert_monitor_v0760.py',
        'tools/check_alert_monitor_health.py',
        'tools/yonaa_exec.py',
        'tools/remote_capability_probe.py',
    )
    missing = [rel for rel in alert_chain if rel not in SCAN_TARGET_FILES]
    assert missing == [], f'SCAN_TARGET_FILES 未覆盖告警链: {missing}'
    files, hits = scan_repo()
    alert_hits = [h for h in hits if h.get('file') in alert_chain]
    assert alert_hits == [], f'告警链存在硬编码/明文命中: {alert_hits}'
    assert 'tools/remote_helper.py' in SCAN_TARGET_FILES, 'SCAN_TARGET_FILES 未覆盖 remote_helper'
    helper_hits = [h for h in hits if h.get('file') == 'tools/remote_helper.py']
    assert helper_hits == [], f'remote_helper 存在硬编码/明文命中: {helper_hits}'


def test_local_dev_ports_allowed_only_in_ports_json():
    ports_file = ROOT / 'scripts' / 'ports.json'
    assert ports_file.is_file(), 'scripts/ports.json 缺失'
    data = json.loads(ports_file.read_text(encoding='utf-8'))
    assert isinstance(data, dict) and data.get('frontend') and data.get('backend'), \
        'scripts/ports.json 缺少 frontend/backend 本地端口'
