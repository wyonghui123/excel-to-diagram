# -*- coding: utf-8 -*-
"""单一事实/元数据驱动复审报告（MGI spec §7.3 / N-4）。

只聚合既有门禁输出，**不重算规则**（SSR-12）：
  - 门禁调用失败/输出不可解析 → 标记 NOT_RUN，不推断通过；
  - `--handoff` 输出机器可读交接，新会话先跑门禁 + 读 handoff，不依赖聊天记忆。

用法：
  python scripts/masterdata_review_report.py [--root .] [--base HEAD]
      [--json report.json] [--handoff handoff.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from meta.tools import masterdata_common as common  # noqa: E402
from meta.tools import masterdata_confirmations as confirmations  # noqa: E402

_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §7.3'
GATE_TOOLS = (
    ('metadata_gate_summary', ['-m', 'meta.tools.metadata_gate', '--json']),
    ('masterdata_meta_gate', ['-m', 'meta.tools.masterdata_meta_gate', '--json']),
    ('masterdata_lint', ['-m', 'meta.tools.masterdata_lint', '--json']),
    ('masterdata_confirmations',
     ['-m', 'meta.tools.masterdata_confirmations', '--check', '--json']),
)


def _classify(changed: Sequence[str]) -> Dict[str, Any]:
    schemas, migrations, services, docs, tests, other = [], [], [], [], [], []
    for path in changed:
        p = str(path).replace('\\', '/')
        if p.startswith('meta/schemas/') and p.endswith('.yaml'):
            schemas.append(Path(p).stem)
        elif p.startswith('meta/migrations/'):
            migrations.append(Path(p).name)
        elif p.startswith('meta/services/'):
            services.append(p)
        elif p.startswith('docs/masterdata/'):
            docs.append(p)
        elif p.startswith('tests/') or '/tests/' in p or p.startswith('meta/tests/'):
            tests.append(p)
        else:
            other.append(p)
    return {
        'schemas': sorted(set(schemas)),
        'migrations': sorted(set(migrations)),
        'services': sorted(set(services)),
        'docs': sorted(set(docs)),
        'tests': sorted(set(tests)),
        'other': sorted(set(other)),
    }


def _domain_hints(paths: Sequence[str]) -> List[str]:
    joined = ' '.join(paths).lower()
    hints = []
    for token, domain in (
        ('quality', 'quality'), ('inspection', 'quality'), ('sampling', 'quality'),
        ('calibration', 'quality'), ('supplier', 'quality_supply'),
        ('transport', 'tm'), ('tm_', 'tm'), ('carrier', 'tm'),
        ('warehouse', 'wm'), ('wms', 'wm'), ('location', 'wm'),
        ('equipment', 'asset'), ('asset', 'asset'), ('warranty', 'asset'),
        ('work_center', 'production'), ('production', 'production'), ('mes', 'production'),
    ):
        if token in joined and domain not in hints:
            hints.append(domain)
    return hints or ['all']


def _review_focus(touched: Dict[str, Any]) -> List[str]:
    focus: List[str] = []
    if touched.get('schemas'):
        focus.append('schema 字段/枚举/权限/UI/只读快照声明与真源一致性（MG-01/02/04/05/06）')
    if touched.get('migrations'):
        focus.append('迁移编号唯一/幂等/rollback/PG 对称/种子单源（MG-03/seed）')
    if touched.get('services'):
        focus.append('服务列常量/快照列/硬编码数值默认值/跨域直写（MG-05/07/MDL-01）')
    if touched.get('docs'):
        focus.append('待确认台账 YAML 与派生 md 同步、开关默认关闭（MG-08）')
    if touched.get('tests'):
        focus.append('测试期望变更是否掩盖真实漂移（N-3 反洗绿）')
    return focus or ['未检测到主数据相关改动；仍执行门禁聚合']


def _run_gate(name: str, tool_args: Sequence[str], root: Path,
              runner: Callable[[Sequence[str]], Dict[str, Any]]) -> Dict[str, Any]:
    tmp_fd = tempfile.NamedTemporaryFile(
        prefix='mgi_gate_', suffix='.json', delete=False)
    tmp_fd.close()
    tmp_path = Path(tmp_fd.name)
    argv = common.py_argv(*tool_args, str(tmp_path))
    try:
        outcome = runner(argv)
        rc = outcome.get('returncode', 2)
        if rc not in (0, 1) or not tmp_path.exists():
            return {
                'tool': name, 'status': 'NOT_RUN',
                'reason': '执行失败或无输出（rc=%s）：%s' % (
                    rc, ((outcome.get('stderr') or '').strip().splitlines() or [''])[-1][:240]),
                'summary': None, 'errors': [],
            }
        try:
            data = json.loads(tmp_path.read_text(encoding='utf-8'))
        except (TypeError, ValueError) as exc:
            return {
                'tool': name, 'status': 'NOT_RUN',
                'reason': 'JSON 输出不可解析：%s' % exc,
                'summary': None, 'errors': [],
            }
        errors = [
            {
                'rule_id': i.get('rule_id'), 'severity': i.get('severity'),
                'file': i.get('file'), 'message': i.get('message'),
                'fix_hint': i.get('fix_hint'),
            }
            for i in (data.get('issues') or [])
            if i.get('severity') == 'ERROR' and not i.get('baseline_hit')
        ]
        return {
            'tool': name,
            'status': 'PASS' if data.get('ok') else 'FAIL',
            'reason': '',
            'summary': data.get('summary'),
            'skipped': int((data.get('summary') or {}).get('skipped') or 0),
            'skipped_checks': list(data.get('skipped_checks') or []),
            'errors': errors[:50],
        }
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def build_report(
        root: Optional[Path] = None,
        *,
        base: str = 'HEAD',
        runner: Optional[Callable[[Sequence[str]], Dict[str, Any]]] = None,
        changed: Optional[Sequence[str]] = None,
        gates: bool = True,
        db_path: Optional[Path] = None,
        tenant: int = 1,
) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    if runner is None:
        def runner(argv: Sequence[str]) -> Dict[str, Any]:
            return common.run_command(argv, root)
    changed_list = list(changed) if changed is not None else (common.changed_files(root, base) or [])
    touched = _classify(changed_list)
    ledger, _err = confirmations.load_ledger(root)
    items = [it for it in (ledger.get('items') or []) if isinstance(it, dict)]
    hints = _domain_hints(changed_list)
    linked = [it for it in items
              if it.get('status') == 'open'
              and (('all' in hints) or (it.get('domain') in hints))]
    open_items = [it for it in items if it.get('status') == 'open']

    gate_results: Dict[str, Any] = {}
    if gates:
        for name, tool_args in GATE_TOOLS:
            gate_results[name] = _run_gate(name, tool_args, root, runner)
    fail_or_not_run = [
        {'tool': name, 'status': item.get('status'), 'reason': item.get('reason'),
         'errors': item.get('errors')}
        for name, item in gate_results.items()
        if item.get('status') in ('FAIL', 'NOT_RUN')
    ]
    skipped_gates = [
        {'tool': name, 'skipped': item.get('skipped', 0),
         'skipped_checks': item.get('skipped_checks') or []}
        for name, item in gate_results.items()
        if item.get('skipped', 0) > 0
    ]
    health_info: Dict[str, Any]
    if db_path is not None:
        from meta.tools import masterdata_health
        try:
            collected = masterdata_health.collect_health(db_path, tenant=tenant)
            health_info = {
                'status': 'ok' if collected.get('ok') else 'degraded',
                'db': collected.get('db'), 'summary': collected.get('summary'),
                'skipped_domains': [
                    k for k, v in (collected.get('domains') or {}).items()
                    if v.get('status') == 'skipped'],
            }
        except Exception as exc:  # noqa: BLE001
            health_info = {'status': 'error', 'reason': str(exc)}
    else:
        health_info = {
            'status': 'not_run',
            'reason': '未提供 --db，健康检查未实际运行（不得视为通过）',
        }
    handoff = {
        'base': base,
        'changed_files': sorted(changed_list),
        'touched_objects': touched,
        'gate_results': {k: {'status': v.get('status'), 'summary': v.get('summary'),
                             'skipped': v.get('skipped'), 'reason': v.get('reason')}
                         for k, v in gate_results.items()},
        'fail_or_not_run': fail_or_not_run,
        'skipped_gates': skipped_gates,
        'health': health_info,
        'open_confirmations': [
            {'id': it.get('id'), 'topic': it.get('topic'), 'domain': it.get('domain'),
             'due_date': it.get('due_date'), 'blocking_gate': it.get('blocking_gate')}
            for it in open_items
        ],
        'pending_questions': [
            {'id': it.get('id'), 'question': it.get('question')}
            for it in items if it.get('status') == 'open' and it.get('question')
        ],
        'next_actions': [
            '新会话开工先运行 masterdata_meta_gate/masterdata_lint/masterdata_confirmations，'
            '再读本 handoff；FAIL/NOT_RUN/skipped 项不允许视为通过',
        ],
    }
    gates_ok = all(
        v.get('status') == 'PASS' and v.get('skipped', 0) == 0
        for v in gate_results.values()) if gates else True
    health_ok = health_info.get('status') in ('ok', 'not_run')
    all_ok = gates_ok and health_ok
    return {
        'version': common.CONTRACT_VERSION,
        'tool': 'masterdata_review_report',
        'ok': bool(all_ok),
        'root': str(root),
        'base': base,
        'summary': {
            'changed_files': len(changed_list),
            'gates': len(gate_results),
            'fail_or_not_run': len(fail_or_not_run),
            'skipped_gates': len(skipped_gates),
            'health_status': health_info.get('status'),
            'open_confirmations': len(open_items),
        },
        'changed_files': sorted(changed_list),
        'touched_objects': touched,
        'domain_hints': hints,
        'gate_results': gate_results,
        'linked_confirmations': [
            {'id': it.get('id'), 'topic': it.get('topic'), 'domain': it.get('domain'),
             'status': it.get('status'), 'due_date': it.get('due_date'),
             'blocking_gate': it.get('blocking_gate')}
            for it in linked
        ],
        'review_focus': _review_focus(touched),
        'handoff': handoff,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='主数据单一事实复审报告（只聚合不重算）')
    parser.add_argument('--root', default='')
    parser.add_argument('--base', default='HEAD')
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--handoff', default='', help='写出机器可读交接 JSON 路径')
    parser.add_argument('--db', default='', help='可选：只读健康数据库路径（handoff 记录 health）')
    parser.add_argument('--tenant', type=int, default=1)
    parser.add_argument('--no-gates', action='store_true', help='只做 diff 映射（调试/快速）')
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve() if args.root else common.default_root()
        report = build_report(
            root, base=args.base, gates=not args.no_gates,
            db_path=Path(args.db) if args.db else None, tenant=args.tenant)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: masterdata_review_report 运行异常: %s' % exc, file=sys.stderr)
        return 2
    common.emit_report(report, args.json)
    if args.handoff:
        target = Path(args.handoff)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(report['handoff'], ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8')
    if args.json != '-':
        print('review report: base=%s changed=%d gates=%d fail_or_not_run=%d' % (
            report['base'], report['summary']['changed_files'],
            report['summary']['gates'], report['summary']['fail_or_not_run']))
        for name, item in report['gate_results'].items():
            print('  [%s] %s %s' % (item.get('status'), name, item.get('reason') or ''))
        for focus in report['review_focus']:
            print('  focus: %s' % focus)
    return common.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
