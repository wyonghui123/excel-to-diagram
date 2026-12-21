# -*- coding: utf-8 -*-
"""交易治理复审与智能体交接报告（TBG spec §6.2 N-4 / T-6）。

只聚合 transaction_meta_gate + transaction_health，不重算规则、不伪造 PASS。
用法：
  python scripts/transaction_review_report.py [--root .] [--base HEAD] [--db <path>]
      [--tenant 1] [--json [out.json|-]] [--handoff handoff.json]
退出码：0 通过；1 存在 FAIL/NOT_RUN/blocked；2 运行异常。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.governance import health as ghealth  # noqa: E402
from meta.governance import runtime  # noqa: E402
from meta.governance.baseline import load_baselines  # noqa: E402
from meta.governance.schema_index import SchemaIndex  # noqa: E402
from meta.transaction import config as tcfg  # noqa: E402
from meta.tools import transaction_health, transaction_meta_gate  # noqa: E402

_DECL_RULE = {
    'status_only_exemptions': 'TBG-01',
    'audit_exemptions': 'TBG-02',
    'immutable_ledgers': 'TBG-03',
    'internal_only': 'TBG-05',
}


def _changed_objects(root: Path, base: str) -> List[str]:
    changed = runtime.changed_files(root, base)
    if not changed:
        return []
    index = SchemaIndex(root)
    result = set()
    for rel in changed:
        norm = str(rel).replace('\\', '/')
        prefix = 'meta/schemas/'
        if norm.startswith(prefix):
            filename = norm[len(prefix):]
            for rec in index.all():
                if rec.get('filename') == filename:
                    result.add(str(rec.get('object_id')))
    return sorted(result)


def _pending_exemptions(root: Path) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    try:
        cfg = tcfg.load_config(root)
    except Exception:  # noqa: BLE001 - 配置异常由 gate 报出
        cfg = {'declarations': {}}
    for key, rule_id in _DECL_RULE.items():
        for entry in (cfg.get('declarations') or {}).get(key) or []:
            if not isinstance(entry, dict):
                continue
            items.append({
                'source': 'declaration', 'rule_id': rule_id,
                'key': str(entry.get('object') or ''),
                'object': str(entry.get('object') or ''),
                'owner': str(entry.get('owner') or ''),
                'expires_on': str(entry.get('expires_on') or ''),
                'approved_by': str(entry.get('approved_by') or ''),
                'decision_ref': str(entry.get('decision_ref') or ''),
                'status': 'declared',
            })
    try:
        baselines = load_baselines(root, tcfg.TBG_BASELINE_SPEC)
    except Exception:  # noqa: BLE001
        baselines = {}
    for segment in tcfg.BASELINE_RULES:
        for entry in baselines.get(segment) or []:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get('key') or '')
            parts = key.split('|')
            items.append({
                'source': 'baseline', 'rule_id': segment, 'key': key,
                'object': parts[2] if len(parts) >= 3 else '',
                'owner': str(entry.get('owner') or ''),
                'expires_on': str(entry.get('expires_on') or ''),
                'approved_by': str(entry.get('approved_by') or ''),
                'decision_ref': str(entry.get('decision_ref') or ''),
                'status': 'baseline',
            })
    return items


def build_report(
        root: Optional[Path] = None,
        *,
        base: str = 'HEAD',
        db_path: Optional[Path] = None,
        tenant: int = 1,
) -> Dict[str, Any]:
    root = Path(root or ROOT)
    gate = transaction_meta_gate.run_gate(root, base=base)
    gate_errors: List[Dict[str, Any]] = [
        i for i in (gate.get('issues') or [])
        if i.get('severity') == 'ERROR' and not i.get('baseline_hit')
    ]
    health_info: Dict[str, Any]
    if db_path is None:
        health_info = {
            'status': 'not_run',
            'ok': False,
            'reason': '未提供 --db，运行态 health 未执行（不得视为通过）',
        }
        health_issues: List[Dict[str, Any]] = []
    else:
        try:
            health_report = transaction_health.collect_health(
                root, db_path, tenant=tenant)
            health_info = {
                'status': 'ok' if health_report.get('ok') else 'fail',
                'ok': bool(health_report.get('ok')),
                'db': health_report.get('db'),
                'summary': health_report.get('summary'),
                'collectors': health_report.get('collectors'),
                'issues': [
                    {'rule_id': i.get('rule_id'), 'severity': i.get('severity'),
                     'message': i.get('message'), 'fix_hint': i.get('fix_hint')}
                    for i in (health_report.get('issues') or [])
                    if i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                ],
                'migration_pending': health_report.get('migration_pending') or [],
                'empty_flows': health_report.get('empty_flows') or [],
            }
            health_issues = health_info['issues']
        except ghealth.DataSourceUnavailable as exc:
            health_info = {
                'status': 'blocked', 'ok': False,
                'reason': 'db_unavailable: %s' % exc,
                'issues': [], 'migration_pending': [], 'empty_flows': [],
            }
            health_issues = [{
                'rule_id': 'TRANSACTION-HEALTH-DB', 'severity': 'ERROR',
                'message': str(exc), 'fix_hint': '传入存在且可读的只读 --db 路径',
            }]
    ok = bool(gate.get('ok')) and bool(health_info.get('ok'))
    skipped_checks = list(gate.get('skipped_checks') or [])
    not_run_items: List[Dict[str, Any]] = []
    if health_info.get('status') in ('not_run', 'blocked'):
        not_run_items.append({
            'source': 'health', 'status': health_info.get('status'),
            'reason': health_info.get('reason') or '',
        })
    for collector in health_info.get('collectors') or []:
        if str(collector.get('status')) in ('skipped', 'not_run'):
            not_run_items.append({
                'source': 'health', 'collector': collector.get('id'),
                'status': collector.get('status'), 'reason': '',
            })
    changed_objects = _changed_objects(root, base)
    pending_exemptions = _pending_exemptions(root)
    handoff = {
        'base': base,
        'gate': {
            'ok': gate.get('ok'), 'summary': gate.get('summary'),
            'skipped_checks': skipped_checks,
        },
        'health': {
            'status': health_info.get('status'),
            'db': health_info.get('db'),
            'summary': health_info.get('summary'),
        },
        'fail_items': [
            {'source': 'gate', **item} for item in gate_errors[:50]
        ] + [
            {'source': 'health', **item} for item in health_issues[:50]
        ],
        'not_run': not_run_items,
        'skipped': skipped_checks,
        'changed_objects': changed_objects,
        'health_summary': health_info.get('summary') or {
            'status': health_info.get('status')},
        'db': health_info.get('db'),
        'pending_exemptions': pending_exemptions,
        'migration_pending': health_info.get('migration_pending') or [],
        'empty_flows': health_info.get('empty_flows') or [],
        'skipped_checks': skipped_checks,
        'next_commands': [
            'python -m meta.tools.transaction_meta_gate --strict --json -',
            'python -m meta.tools.transaction_health --db <只读库> --json',
            'python -m meta.tools.transaction_ops_check --phase preflight --db <只读库> --json',
            '新会话先读 handoff 与事务 spec，再按 fix_hint 修改；FAIL/NOT_RUN 不得视为通过',
        ],
    }
    return {
        'version': runtime.CONTRACT_VERSION,
        'tool': 'transaction_review_report',
        'ok': ok,
        'root': str(root),
        'base': base,
        'summary': {
            'gate_error': len(gate_errors),
            'health_error': len(health_issues),
            'migration_pending': len(handoff['migration_pending']),
            'empty_flows': len(handoff['empty_flows']),
            'changed_objects': len(changed_objects),
            'pending_exemptions': len(pending_exemptions),
            'health_status': health_info.get('status'),
        },
        'gate': gate,
        'health': health_info,
        'handoff': handoff,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='交易治理复审与 handoff 报告（只聚合不重算）')
    parser.add_argument('--root', default='')
    parser.add_argument('--base', default='HEAD')
    parser.add_argument('--db', default='')
    parser.add_argument('--tenant', type=int, default=1)
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--handoff', default='', help='写出机器可读交接 JSON 路径')
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else ROOT
    try:
        report = build_report(
            root, base=args.base,
            db_path=Path(args.db) if args.db else None, tenant=args.tenant)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: transaction_review_report: %s' % exc, file=sys.stderr)
        return 2
    runtime.emit_report(report, args.json)
    if args.handoff:
        target = Path(args.handoff)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(report['handoff'], ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8')
    if args.json != '-':
        print('transaction review: ok=%s gate=%s health=%s' % (
            report['ok'], report['summary']['gate_error'],
            report['summary']['health_status']))
    return runtime.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
