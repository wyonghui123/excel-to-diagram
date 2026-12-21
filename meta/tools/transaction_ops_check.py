# -*- coding: utf-8 -*-
"""交易治理部署/运维 preflight/postcheck 薄编排（TBG spec §5.3，N-5）。

复用 transaction_meta_gate + transaction_health，不重写判定。
  preflight：静态门禁 + 运行态健康（core_flow 必需表 migration_pending 视为 blocked）
  postcheck：静态门禁 + 运行态健康复跑（health 未实跑/错误即 blocked）

用法：
  python -m meta.tools.transaction_ops_check --phase preflight|postcheck --db <path>
      [--root .] [--tenant 1] [--json] [--strict]
退出码：0 通过；1 阻断；2 配置/运行异常。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from meta.governance import health as ghealth
from meta.governance import runtime
from meta.transaction import config as tcfg
from meta.tools import transaction_health, transaction_meta_gate

_SPEC = tcfg.SPEC_REF


def _gate_issues(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [i for i in (report.get('issues') or [])
            if i.get('severity') == 'ERROR' and not i.get('baseline_hit')]


def _core_flow_objects(root: Path) -> set:
    cfg = tcfg.load_config(root)
    result = set()
    for flow in cfg.get('core_flows') or []:
        result.update(str(x) for x in (flow.get('objects') or []))
    return result


def _state_path(root: Path, state_file: Optional[Path]) -> Path:
    return Path(state_file) if state_file else (
        root / '.runtime' / 'transaction_ops_state.json')


def _load_state(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - 坏状态文件按缺失处理并重写
        return {}


def _snapshot(gate: Dict[str, Any], health_report: Optional[Dict[str, Any]],
              health_issues: List[Dict[str, Any]], blocked_reason: str,
              db_key: str, tenant: int) -> Dict[str, Any]:
    summary = (health_report or {}).get('summary') or {}
    return {
        'db': db_key, 'tenant': tenant,
        'gate_ok': bool(gate.get('ok')),
        'gate_summary': gate.get('summary'),
        'health_ok': bool((health_report or {}).get('ok')),
        'health_status': 'ok' if (health_report or {}).get('ok') else (
            'fail' if health_report is not None else 'blocked'),
        'health_summary': summary,
        'error': len(health_issues),
        'health_error': summary.get('error',
                                    len([i for i in health_issues
                                         if i.get('severity') == 'ERROR'])),
        'warn': summary.get('warn', 0),
        'migration_pending': len((health_report or {}).get('migration_pending') or []),
        'empty_flows': len((health_report or {}).get('empty_flows') or []),
        'orphans': len((health_report or {}).get('orphans') or []),
        'status_drift': len((health_report or {}).get('status_drift') or []),
        'blocked_reason': blocked_reason,
        'collectors': (health_report or {}).get('collectors') or [],
    }


def _delta(before: Optional[Dict[str, Any]], after: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if before is None:
        return None
    keys = ('error', 'warn', 'migration_pending', 'empty_flows',
            'orphans', 'status_drift')
    return {key: int(after.get(key) or 0) - int(before.get(key) or 0)
            for key in keys}


def run_ops_check(
        root: Optional[Path] = None,
        *,
        phase: str = 'preflight',
        db_path: Optional[Path] = None,
        tenant: int = 1,
        strict: bool = False,
        today: Optional[Any] = None,
        state_file: Optional[Path] = None,
) -> Dict[str, Any]:
    root = Path(root or runtime.default_root())
    if phase not in ('preflight', 'postcheck'):
        raise ValueError('unknown phase: %s' % phase)
    if db_path is None:
        raise tcfg.ConfigError('--db 必传：preflight/postcheck 必须显式指定只读数据库')
    gate = transaction_meta_gate.run_gate(root, strict=strict, today=today)
    gate_errors = _gate_issues(gate)
    checks: List[Dict[str, Any]] = [
        runtime.fail_check('OPS-GATE', gate_errors)
        if gate_errors else runtime.pass_check('OPS-GATE'),
    ]
    health_report: Optional[Dict[str, Any]] = None
    health_issues: List[Dict[str, Any]] = []
    blocked_reason = ''
    try:
        health_report = transaction_health.collect_health(
            root, db_path, tenant=tenant, strict=strict, today=today)
        health_issues = [i for i in (health_report.get('issues') or [])
                         if i.get('severity') == 'ERROR' and not i.get('baseline_hit')]
        core_objs = _core_flow_objects(root)
        pending_core = [p for p in (health_report.get('migration_pending') or [])
                        if p.get('object') in core_objs]
        if pending_core:
            blocked_reason = 'core_flow 必需表 migration_pending: %s' % ','.join(
                str(p.get('object')) for p in pending_core[:10])
            for item in pending_core[:10]:
                health_issues.append(runtime.make_issue(
                    'OPS-HEALTH-PENDING',
                    '核心链路对象 %s 的表 %s 尚未创建（待执行迁移 %s）' % (
                        item.get('object'), item.get('table'), item.get('migration')),
                    check_id='OPS-HEALTH', file='meta/config/transaction_governance.yaml',
                    object=str(item.get('object')),
                    fix_hint='执行待迁移后再运行 preflight/postcheck；不得将 migration_pending 视为通过',
                    owner='platform-governance', spec_ref=_SPEC,
                    baseline_key='OPS-HEALTH-PENDING|%s' % item.get('object')))
        if not health_report.get('ok'):
            blocked_reason = blocked_reason or 'transaction_health 存在 ERROR'
    except ghealth.DataSourceUnavailable as exc:
        blocked_reason = 'health 不可用: %s' % exc
        health_issues.append(runtime.make_issue(
            'OPS-HEALTH-DB', '运行态健康检查无法执行：%s' % exc,
            check_id='OPS-HEALTH', file='meta/tools/transaction_health.py',
            fix_hint='传入存在且可读的 --db 只读数据库路径；health 未实跑不得通过',
            owner='platform-governance', spec_ref=_SPEC,
            baseline_key='OPS-HEALTH-DB|unavailable|'))
    except Exception as exc:  # noqa: BLE001 - 配置/运行异常
        blocked_reason = 'health 执行异常: %s' % exc
        health_issues.append(runtime.make_issue(
            'OPS-HEALTH-EXEC', '运行态健康检查执行异常：%s' % exc,
            check_id='OPS-HEALTH', file='meta/tools/transaction_health.py',
            fix_hint='查看 transaction_health 输出并修复配置/DB；不得跳过健康检查',
            owner='platform-governance', spec_ref=_SPEC,
            baseline_key='OPS-HEALTH-EXEC|exec|'))
    checks.append(runtime.fail_check('OPS-HEALTH', health_issues, reason=blocked_reason)
                  if health_issues else runtime.pass_check('OPS-HEALTH'))
    db_key = str(db_path).replace('\\', '/')
    state_path = _state_path(root, state_file)
    state = _load_state(state_path)
    key = '%s|tenant=%s' % (db_key, tenant)
    before = state.get(key) if phase == 'postcheck' else None
    after = _snapshot(gate, health_report, health_issues, blocked_reason,
                      db_key, tenant)
    if phase == 'preflight':
        state[key] = after
        state[key]['generated_at'] = dt.datetime.now().isoformat(timespec='seconds')
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(
                json.dumps(state, ensure_ascii=False, indent=2) + '\n',
                encoding='utf-8')
        except OSError:
            pass  # 状态写入失败不影响阻断判定，postcheck 将显式报告 before 缺失
    before_after = {
        'before': before,
        'after': after,
        'delta': _delta(before, after),
        'before_available': before is not None,
        'note': '' if before is not None else (
            '未找到同一 --db/--tenant 的 preflight 快照（postcheck 仍已实际重跑 health）'),
    }
    report = runtime.build_report(
        'transaction_ops_check', root, checks, strict=strict,
        summary_extra={'phase': phase, 'tenant': tenant,
                       'blocked_reason': blocked_reason,
                       'before_available': before is not None})
    report.update({
        'phase': phase,
        'blocked_reason': blocked_reason,
        'gate': {'ok': gate.get('ok'), 'summary': gate.get('summary')},
        'health': health_report,
        'db': db_key,
        'before_after': before_after,
        'state_file': str(state_path).replace('\\', '/'),
        'state_file_key': key,
    })
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='交易治理 preflight/postcheck')
    parser.add_argument('--phase', choices=('preflight', 'postcheck'), default='preflight')
    parser.add_argument('--root', default='')
    parser.add_argument('--db', required=True)
    parser.add_argument('--tenant', type=int, default=1)
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--state-file', default='',
                        help='preflight/postcheck before-after 状态文件路径（默认 <root>/.runtime/transaction_ops_state.json）')
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else runtime.default_root()
    try:
        report = run_ops_check(
            root, phase=args.phase, db_path=Path(args.db),
            tenant=args.tenant, strict=args.strict,
            state_file=Path(args.state_file) if args.state_file else None)
    except Exception as exc:  # noqa: BLE001 - 配置/运行异常固定 exit 2
        print('ERROR: transaction_ops_check: %s' % exc, file=sys.stderr)
        return 2
    if args.json:
        import json
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        runtime.print_report_lines(report)
    return runtime.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
