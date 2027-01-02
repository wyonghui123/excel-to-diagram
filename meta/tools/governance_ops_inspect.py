# -*- coding: utf-8 -*-
"""治理运营巡检 CLI（L23 23.18，供后台巡检/告警推送/运维 handoff）。

用法::

    python -m meta.tools.governance_ops_inspect --json
    python -m meta.tools.governance_ops_inspect --db /tmp/meta.db --env production --fail-on-alert
    python -m meta.tools.governance_ops_inspect --push --config tools/alert_monitor_config.json

口径：
  · 只读巡检，复用 ``package_delivery_ops.collect_governance_operations_report``
    的既有告警形状与阈值，不新建第二套阈值；
  · ``--push`` 复用既有 IM 推送 owner ``tools.alert_monitor.send_im``；
  · 退出码：0 正常/未要求失败，1 存在告警且指定 ``--fail-on-alert``，2 运行异常或推送失败。
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='治理运营只读巡检与告警推送')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径（默认平台库）')
    parser.add_argument('--tenant-id', type=int, default=None)
    parser.add_argument('--env', default=None)
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    parser.add_argument('--fail-on-alert', action='store_true',
                        help='存在告警时返回退出码 1（供巡检任务判定）')
    parser.add_argument('--push', action='store_true',
                        help='存在告警时通过既有 IM 推送通道发送')
    parser.add_argument('--config', default=None,
                        help='IM 配置路径（默认 tools/alert_monitor_config.json）')
    return parser


def format_alert_message(report: Dict[str, Any]) -> tuple:
    alerts = list(report.get('alerts') or [])
    title = '[ALERT] 治理运营巡检 %s 项告警' % len(alerts)
    lines = ['**治理运营巡检告警**', '']
    for alert in alerts:
        lines.append('- [%s] %s (%s): %s | %s' % (
            str(alert.get('severity') or '').upper(),
            alert.get('summary') or alert.get('id') or '?',
            alert.get('event') or alert.get('id') or '?',
            alert.get('detail') or '',
            alert.get('id') or '',
        ))
    slo = report.get('slo') or {}
    lines.append('')
    lines.append('SLO 状态: %s | 检查: %s' % (
        slo.get('status'), json.dumps(slo.get('checks') or {},
                                     ensure_ascii=False)))
    lines.append('生成时间: %s' % report.get('generated_at'))
    return title, '\n'.join(lines)


def push_alerts(report: Dict[str, Any], *, config_path: Optional[str] = None,
                send_im_fn=None) -> Dict[str, Any]:
    """复用 alert_monitor 的配置与 IM 推送；无告警时不推送。"""
    if not report.get('alerts'):
        return {'attempted': False, 'ok': True, 'skipped': 'no_alerts'}
    if send_im_fn is None:
        try:
            from tools import alert_monitor as am
        except Exception as exc:  # noqa: BLE001
            return {'attempted': True, 'ok': False,
                    'detail': 'alert_monitor import failed: %s' % exc}
        cfg = am.load_config(config_path or am.DEFAULT_CONFIG)
        if not cfg:
            return {'attempted': False, 'ok': True, 'skipped': 'no_config'}
        im_type = (cfg.get('im') or {}).get('default', 'feishu')
        at_all = bool((cfg.get('alert') or {}).get('at_all_on_fail', False))
        title, content = format_alert_message(report)
        try:
            ok, body = am.send_im(im_type, cfg, title, content, at_all)
        except Exception as exc:  # noqa: BLE001
            return {'attempted': True, 'ok': False,
                    'im_type': im_type, 'detail': str(exc)[:300]}
        return {'attempted': True, 'ok': bool(ok), 'im_type': im_type,
                'detail': str(body or '')[:300]}
    title, content = format_alert_message(report)
    ok, body = send_im_fn(title, content)
    return {'attempted': True, 'ok': bool(ok), 'detail': str(body or '')[:300]}


def _load_report(args, ds=None) -> Dict[str, Any]:
    from tools.lib import package_delivery_ops as ops

    if ds is None:
        from meta.core.datasource import get_data_source
        if args.db:
            ds = get_data_source('sqlite', database=args.db)
        else:
            from meta.core.db_path import get_meta_db_path
            ds = get_data_source('sqlite', database=get_meta_db_path())
    return ops.collect_governance_operations_report(
        ds, tenant_id=args.tenant_id, env=args.env)


def main(argv: Optional[List[str]] = None, *, ds=None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        report = _load_report(args, ds=ds)
    except Exception as exc:  # noqa: BLE001
        payload = {'ok': False, 'error': str(exc)}
        print(json.dumps(payload, ensure_ascii=False) if args.json else
              '[governance_ops_inspect] error: %s' % exc)
        return 2
    if args.push:
        report['push'] = push_alerts(report, config_path=args.config)
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        slo = report.get('slo') or {}
        print('[governance_ops_inspect] status=%s alerts=%s' % (
            slo.get('status'), slo.get('alerts_total')))
        if args.push and 'push' in report:
            print('  push: %s' % json.dumps(
                report['push'], ensure_ascii=False))
    push = report.get('push') or {}
    if push.get('attempted') and not push.get('ok'):
        return 2
    if args.fail_on_alert and report.get('alerts'):
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
