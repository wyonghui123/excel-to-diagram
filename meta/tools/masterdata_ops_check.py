# -*- coding: utf-8 -*-
"""MG-5 运维/部署期门禁复用（N-5/N-6，MGI spec §6.4 / §8.6）。

薄编排层：复用既有门禁与台账真源，不另写第二套判定。
  preflight：迁移版本唯一/rollback 入口、schema 漂移、台账校验（含开关默认值/人工审批证据）
  postcheck：门禁复跑（meta_gate + lint + confirmations）+ 健康汇总（只读）

用法：
  python -m meta.tools.masterdata_ops_check --phase preflight [--root .] [--json out.json] [--strict]
  python -m meta.tools.masterdata_ops_check --phase postcheck [--root .] [--json out.json] [--strict]
退出码：0 通过；1 阻断；2 运行异常。
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from meta.tools import masterdata_common as common

_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §6.4 / §8.6'
_VER_RE = re.compile(r'^v(\d+)__')


def _check_migration_versions(
        root: Path, runner: Callable[[Sequence[str]], Dict[str, Any]]) -> Dict[str, Any]:
    """复用 metadata_gate 的 migration_policy + migration_lint（不重写迁移判定）。"""
    issues: List[Dict[str, Any]] = []
    outcome = runner(common.py_argv(
        '-m', 'meta.tools.metadata_gate', '--steps', 'migration_policy,migration_lint'))
    if outcome.get('returncode', 2) != 0:
        tail = ((outcome.get('stdout') or '') + (outcome.get('stderr') or '')).strip()
        detail = tail.splitlines()[-1][:300] if tail else '无输出'
        issues.append(common.make_issue(
            'OPS-MIG', '迁移策略/回滚就绪检查失败（复用 metadata_gate）：%s' % detail,
            check_id='OPS-PRE-1', file='meta/migrations',
            fix_hint='python -m meta.tools.metadata_gate --steps '
                     'migration_policy,migration_lint 查看并修正',
            spec_ref=_SPEC, baseline_key='OPS-MIG|migration_policy|fail|'))
    return common.fail_check('OPS-PRE-1', issues) if issues else common.pass_check('OPS-PRE-1')


def run_ops_check(
        root: Optional[Path] = None,
        *,
        phase: str = 'preflight',
        runner: Optional[Callable[[Sequence[str]], Dict[str, Any]]] = None,
        strict: bool = False,
) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    if runner is None:
        def runner(argv: Sequence[str]) -> Dict[str, Any]:
            return common.run_command(argv, root)
    from meta.tools import masterdata_confirmations
    checks: List[Dict[str, Any]] = []
    if phase == 'preflight':
        checks.append(_check_migration_versions(root, runner))
        # 漂移复用 MG-01 同一命令
        from meta.tools import masterdata_meta_gate
        drift_check = masterdata_meta_gate._check_mg01(  # noqa: SLF001 - 复用同一判定
            root, runner)
        drift_check = {'id': 'OPS-PRE-2', **{k: v for k, v in drift_check.items()
                                             if k != 'id'}}
        checks.append(drift_check)
        confirm = masterdata_confirmations.run_confirmations(
            root, strict_overdue=strict, enforce_placeholders=True, check_view=True)
        for check in confirm.get('checks') or []:
            checks.append({'id': 'OPS-PRE-3', **{k: v for k, v in check.items()
                                                  if k != 'id'}})
    elif phase == 'postcheck':
        from meta.tools import masterdata_meta_gate
        from meta.tools import masterdata_lint
        meta_report = masterdata_meta_gate.run_meta_gate(root, runner=runner, strict=strict)
        for check in meta_report.get('checks') or []:
            checks.append({'id': 'OPS-POST-1/%s' % check['id'],
                           **{k: v for k, v in check.items() if k != 'id'}})
        lint_report = masterdata_lint.run_lint(root, strict=strict)
        lint_issues = [i for c in (lint_report.get('checks') or [])
                       for i in (c.get('issues') or [])]
        has_error = any(i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                        for i in lint_issues)
        checks.append(common.fail_check('OPS-POST-2', lint_issues)
                      if has_error else common.pass_check('OPS-POST-2', lint_issues))
        confirm = masterdata_confirmations.run_confirmations(
            root, strict_overdue=strict, enforce_placeholders=True, check_view=True)
        for check in confirm.get('checks') or []:
            checks.append({'id': 'OPS-POST-3', **{k: v for k, v in check.items()
                                                  if k != 'id'}})
        from meta.tools import masterdata_health
        health = masterdata_health.collect_health()
        health_ok = health.get('summary', {}).get('skipped', 0) == 0
        if health_ok:
            checks.append(common.pass_check('OPS-POST-4'))
        else:
            checks.append({
                'id': 'OPS-POST-4', 'status': 'skipped', 'ok': True,
                'reason': 'health 存在 skipped 域（%d）：%s' % (
                    health.get('summary', {}).get('skipped', 0),
                    ','.join(k for k, v in (health.get('domains') or {}).items()
                             if v.get('status') == 'skipped')),
                'issues': [],
            })
    else:
        raise ValueError('unknown phase: %s' % phase)
    extra: List[Dict[str, Any]] = []
    return common.build_report(
        'masterdata_ops_check', root, checks, extra_issues=extra, strict=strict,
        summary_extra={'phase': phase})


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='MG-5 运维/部署 preflight/postcheck')
    parser.add_argument('--phase', choices=('preflight', 'postcheck'), default='preflight')
    parser.add_argument('--root', default='')
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve() if args.root else common.default_root()
        report = run_ops_check(root, phase=args.phase, strict=args.strict)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: masterdata_ops_check 运行异常: %s' % exc, file=sys.stderr)
        return 2
    common.emit_report(report, args.json)
    if args.json != '-':
        common.print_report_lines(report)
    return common.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
