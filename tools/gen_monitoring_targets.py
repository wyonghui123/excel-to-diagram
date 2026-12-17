#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A8: 从部署拓扑生成/校验 Prometheus 采集配置。

环境事实唯一真源 = tools/config/deploy_topology.yaml（经 tools/lib/deploy_topology.py）。
本脚本不读取其它配置文件，也不硬编码 host/端口；config/monitoring/prometheus.yml
由本脚本生成，CI/schema-check 通过 `--check` 防止漂移。

用法:
    python tools/gen_monitoring_targets.py                 # 打印生成的 prometheus.yml
    python tools/gen_monitoring_targets.py --write         # 写入 config/monitoring/prometheus.yml
    python tools/gen_monitoring_targets.py --check         # 校验配置/告警规则是否与拓扑一致
    python tools/gen_monitoring_targets.py --env staging --json   # 输出 target 映射 JSON
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / 'tools'
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from lib.deploy_topology import DeployTarget  # noqa: E402

DEFAULT_CONFIG = REPO_ROOT / 'config' / 'monitoring' / 'prometheus.yml'
DEFAULT_ALERTS = REPO_ROOT / 'config' / 'monitoring' / 'prometheus-alerts.yml'
DEFAULT_ENV = 'production'

# 控制面服务名 -> Prometheus job 名（告警规则按此命名引用）
CONTROL_PLANE_JOB_NAMES: Dict[str, str] = {
    'log_service': 'control-plane-log',
    'core_service': 'control-plane-core',
    'observability_service': 'control-plane-observability',
    'ops_scheduler': 'control-plane-ops-scheduler',
    'health_supervisor': 'control-plane-health-supervisor',
}

# 告警规则必须覆盖的规则名（A5/A8）
REQUIRED_ALERT_RULES = (
    'AlertMonitorHeartbeatStale',
    'AlertMonitorHeartbeatMissing',
    'ControlPlaneDown',
    'CoreServiceDown',
    'LogServiceDown',
)

# 已失效、必须清理的旧采集任务（对应旧端口 8080 / 9091，拓扑中无声明）
LEGACY_JOB_NAMES = ('admin', 'pushgateway')


def _control_plane_job_name(service_name: str) -> str:
    return CONTROL_PLANE_JOB_NAMES.get(service_name, 'control-plane-' + service_name.replace('_', '-'))


def build_targets(env: str = DEFAULT_ENV, target: Optional[DeployTarget] = None) -> Dict[str, Any]:
    """经 DeployTarget 读取拓扑，返回 jobs / blackbox_targets 映射。"""
    t = target if target is not None else DeployTarget.from_name(env)
    host = (t.host or '').strip()
    if not host:
        raise ValueError(f"environment '{env}' 未声明 host，无法生成监控 target")

    jobs: Dict[str, List[str]] = {}
    control_plane: Dict[str, Dict[str, Any]] = {}

    def _addr(port: Any) -> Optional[str]:
        if port in (None, ''):
            return None
        try:
            return f'{host}:{int(port)}'
        except (TypeError, ValueError):
            return None

    backend = t.service('backend')
    if backend:
        addr = _addr(backend.get('port'))
        if addr:
            jobs['backend'] = [addr]

    unified = t.service('unified')
    if unified:
        addr = _addr(unified.get('port'))
        if addr:
            jobs['frontend'] = [addr]

    for name, svc in t.control_plane_services().items():
        if not isinstance(svc, dict):
            continue
        addr = _addr(svc.get('port'))
        if not addr:
            continue
        job = _control_plane_job_name(name)
        jobs[job] = [addr]
        control_plane[name] = {
            'job': job,
            'target': addr,
            'port': int(svc['port']),
            'scheme': (svc.get('scheme') or 'http').lower(),
            'self_signed': bool(svc.get('self_signed', False)),
            'status': svc.get('status'),
        }

    if host:
        jobs['node'] = [f'{host}:9100']

    blackbox_targets: List[str] = []
    for chk in t.health_checks():
        url = (chk or {}).get('url')
        if url:
            blackbox_targets.append(str(url))

    return {
        'environment': env,
        'host': host,
        'jobs': jobs,
        'blackbox_targets': blackbox_targets,
        'control_plane': control_plane,
    }


def _render_control_plane_job(env: str, name: str, info: Dict[str, Any], t: DeployTarget) -> List[str]:
    lines = [
        f'  # 控制面: {name} — 拓扑 services.control_plane.{name}',
        f"  - job_name: '{info['job']}'",
        '    static_configs:',
        f"      - targets: ['{info['target']}']",
        "    metrics_path: '/metrics'",
    ]
    if info.get('scheme') == 'https':
        lines.append('    scheme: https')
        if info.get('self_signed'):
            lines.append('    tls_config:')
            lines.append('      insecure_skip_verify: true')
    lines.extend([
        '    scrape_interval: 15s',
        '    scrape_timeout: 5s',
    ])
    if info.get('status'):
        lines.insert(1, f"  # status={info['status']}")
    return lines


def render_prometheus_yml(env: str = DEFAULT_ENV, target: Optional[DeployTarget] = None) -> str:
    """生成完整的 config/monitoring/prometheus.yml（LF 行尾，确定性输出）。"""
    t = target if target is not None else DeployTarget.from_name(env)
    data = build_targets(env, t)
    host = data['host']
    jobs = data['jobs']

    lines: List[str] = [
        '# 本文件由 tools/gen_monitoring_targets.py 从拓扑真源 tools/config/deploy_topology.yaml 生成。',
        f'# 环境: {env}  重新生成: python tools/gen_monitoring_targets.py --env {env} --write',
        '# 请勿手工修改；漂移校验: python tools/gen_monitoring_targets.py --check',
        '# [2026-12-17 A8] 已移除失效采集目标: admin 与 pushgateway（旧端口不在拓扑服务声明中）。',
        '',
        'global:',
        '  scrape_interval: 15s',
        '  evaluation_interval: 15s',
        '  external_labels:',
        "    cluster: 'excel-to-diagram'",
        f"    environment: '{env}'",
        '',
        'alerting:',
        '  alertmanagers:',
        '    - static_configs:',
        '        - targets: []',
        '',
        'rule_files:',
        '  - /etc/prometheus/rules/*.yml',
        '',
        'scrape_configs:',
        '  # Prometheus 自身监控',
        "  - job_name: 'prometheus'",
        '    static_configs:',
        "      - targets: ['localhost:9090']",
    ]

    if 'backend' in jobs:
        lines.extend([
            '',
            '  # 后端服务监控 (Python/Flask) — 拓扑 services.backend',
            "  - job_name: 'backend'",
            '    static_configs:',
            "      - targets: ['%s']" % "', '".join(jobs['backend']),
            "    metrics_path: '/metrics'",
            '    scrape_interval: 10s',
            '    scrape_timeout: 5s',
        ])

    if 'frontend' in jobs:
        lines.extend([
            '',
            '  # 前端入口监控 — 拓扑 services.unified',
            "  - job_name: 'frontend'",
            '    static_configs:',
            "      - targets: ['%s']" % "', '".join(jobs['frontend']),
            "    metrics_path: '/metrics'",
            '    scrape_interval: 30s',
        ])

    for name, info in data['control_plane'].items():
        lines.append('')
        lines.extend(_render_control_plane_job(env, name, info, t))

    if 'node' in jobs:
        lines.extend([
            '',
            '  # Node Exporter (系统指标)',
            "  - job_name: 'node'",
            '    static_configs:',
            "      - targets: ['%s']" % "', '".join(jobs['node']),
            '    scrape_interval: 15s',
        ])

    if data['blackbox_targets']:
        lines.extend([
            '',
            '  # Blackbox Exporter (HTTP探测) — 目标来自拓扑 health_check.checks',
            "  - job_name: 'blackbox'",
            '    metrics_path: /probe',
            '    params:',
            '      module: [http_2xx]',
            '    static_configs:',
            '      - targets:',
        ])
        for url in data['blackbox_targets']:
            lines.append(f'          - {url}')
        lines.extend([
            '    relabel_configs:',
            '      - source_labels: [__address__]',
            '        target_label: __param_target',
            '      - source_labels: [__param_target]',
            '        target_label: instance',
            '      - target_label: __address__',
            f'        replacement: {host}:9115',
        ])

    return '\n'.join(lines) + '\n'


def validate_alert_rules_text(alerts_text: str, host: Optional[str] = None) -> List[str]:
    """校验 prometheus-alerts.yml 必含心跳/控制面规则、且不含已清理 job / 拓扑 IP。"""
    errors: List[str] = []
    for rule in REQUIRED_ALERT_RULES:
        if f'alert: {rule}' not in alerts_text:
            errors.append(f'告警规则缺失: {rule}')
    for legacy in LEGACY_JOB_NAMES:
        if f'job="{legacy}"' in alerts_text or f"job='{legacy}'" in alerts_text:
            errors.append(f'告警规则仍引用已移除的旧 job: {legacy}')
    if host and host in alerts_text:
        errors.append(f'告警规则不应硬编码拓扑 host: {host}')
    return errors


def check(config_path: Path = DEFAULT_CONFIG, alerts_path: Path = DEFAULT_ALERTS,
          env: str = DEFAULT_ENV, target: Optional[DeployTarget] = None) -> List[str]:
    """返回漂移/规则错误列表（空列表 = 通过）。"""
    errors: List[str] = []
    expected = render_prometheus_yml(env, target)
    if not config_path.is_file():
        errors.append(f'缺少监控配置: {config_path}')
    else:
        actual = config_path.read_text(encoding='utf-8').replace('\r\n', '\n')
        if actual != expected:
            exp_lines = expected.splitlines()
            act_lines = actual.splitlines()
            detail = ''
            for i in range(max(len(exp_lines), len(act_lines))):
                a = exp_lines[i] if i < len(exp_lines) else '<EOF>'
                b = act_lines[i] if i < len(act_lines) else '<EOF>'
                if a != b:
                    detail = f'line {i + 1}: expected={a!r} actual={b!r}'
                    break
            errors.append(
                'prometheus.yml 与拓扑生成结果不一致（运行 `python tools/gen_monitoring_targets.py --write` 重新生成）'
                + (f'；{detail}' if detail else '')
            )
    if not alerts_path.is_file():
        errors.append(f'缺少告警规则文件: {alerts_path}')
    else:
        host = None
        try:
            host = build_targets(env, target)['host']
        except Exception:  # noqa: BLE001 - target 不可用时仅跳过 host 检查
            host = None
        errors.extend(validate_alert_rules_text(alerts_path.read_text(encoding='utf-8'), host=host))
    return errors


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='从部署拓扑生成/校验 Prometheus target 配置')
    parser.add_argument('--env', default=DEFAULT_ENV, help='拓扑环境名 (default: production)')
    parser.add_argument('--config', default=str(DEFAULT_CONFIG), help='prometheus.yml 路径')
    parser.add_argument('--alerts', default=str(DEFAULT_ALERTS), help='prometheus-alerts.yml 路径')
    parser.add_argument('--write', action='store_true', help='把生成结果写入 --config')
    parser.add_argument('--check', action='store_true', help='校验 --config/--alerts 是否与拓扑一致（漂移即 exit 1）')
    parser.add_argument('--json', action='store_true', help='输出 target 映射 JSON')
    args = parser.parse_args(argv)

    try:
        if args.json:
            print(json.dumps(build_targets(args.env), ensure_ascii=False, indent=2))
            return 0
        if args.check:
            errors = check(Path(args.config), Path(args.alerts), args.env)
            if errors:
                for err in errors:
                    print(f'[FAIL] {err}')
                return 1
            data = build_targets(args.env)
            total = sum(len(v) for v in data['jobs'].values()) + len(data['blackbox_targets'])
            print(f"[OK] monitoring targets in sync (env={args.env}, jobs={len(data['jobs'])}, targets={total})")
            return 0
        rendered = render_prometheus_yml(args.env)
        if args.write:
            out = Path(args.config)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(rendered.encode('utf-8'))
            print(f'[OK] wrote {out}')
            return 0
        sys.stdout.write(rendered)
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI 边界统一报错
        print(f'[FAIL] {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
