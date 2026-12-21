# -*- coding: utf-8 -*-
"""共享治理运行时契约（T-00 抽取，中性命名）。

统一：
  - JSON 报告契约（version/tool/ok/summary/checks/issues）
  - issue 字段与必填 fix_hint
  - strict/skipped fail-closed 语义
  - 子进程运行器、变更文件与退出码约定（0 通过 / 1 阻断 / 2 配置或运行异常）
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

CONTRACT_VERSION = 1
SEVERITIES = ('ERROR', 'WARN', 'INFO')

REQUIRED_ISSUE_KEYS = (
    'rule_id', 'check_id', 'severity', 'status', 'message', 'reason',
    'file', 'line', 'object', 'field', 'fix_hint', 'owner', 'spec_ref',
    'baseline_hit', 'baseline_key',
)


def default_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_yaml_file(path: Path) -> Any:
    from meta.core import yaml_compat as yaml

    with Path(path).open('r', encoding='utf-8') as handle:
        return yaml.safe_load(handle) or {}


def load_yaml_text(text: str) -> Any:
    from meta.core import yaml_compat as yaml

    return yaml.safe_load(text) or {}


def make_issue(
        rule_id: str,
        message: str,
        *,
        severity: str = 'ERROR',
        check_id: str = '',
        file: str = '',
        source_path: str = '',
        line: int = 0,
        object: str = '',
        field: str = '',
        fix_hint: str = '',
        owner: str = 'platform-governance',
        spec_ref: str = '',
        status: str = 'fail',
        reason: str = '',
        baseline_key: Optional[str] = None,
        **extra: Any,
) -> Dict[str, Any]:
    """构造统一 issue；fix_hint 缺失视为契约错误（N-2）。

    source_path 为 file 的兼容别名，不落重复字段（统一使用 file + line 作为真源路径）。
    """
    if severity not in SEVERITIES:
        raise ValueError('invalid severity: %s' % severity)
    if not fix_hint:
        raise ValueError('fix_hint is required for issue: %s' % rule_id)
    resolved_file = file or source_path
    payload: Dict[str, Any] = {
        'rule_id': rule_id,
        'check_id': check_id or rule_id,
        'severity': severity,
        'status': status,
        'message': message,
        'reason': reason,
        'file': resolved_file.replace('\\', '/'),
        'line': int(line or 0),
        'object': object,
        'field': field,
        'fix_hint': fix_hint,
        'owner': owner,
        'spec_ref': spec_ref,
        'baseline_hit': False,
        'baseline_key': baseline_key or (
            '%s|%s|%s|%s' % (check_id or rule_id, resolved_file.replace('\\', '/'), object, field)),
    }
    payload.update(extra)
    return payload


def skipped_check(check_id: str, reason: str) -> Dict[str, Any]:
    """显式 skipped（不伪造 pass；strict 下由 build_report 升级阻断）。"""
    return {
        'id': check_id, 'status': 'skipped', 'ok': True, 'reason': reason,
        'issues': [],
    }


def not_run_check(check_id: str, reason: str) -> Dict[str, Any]:
    return {
        'id': check_id, 'status': 'not_run', 'ok': False, 'reason': reason,
        'issues': [],
    }


def pass_check(check_id: str, issues: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
    return {
        'id': check_id, 'status': 'pass', 'ok': True, 'reason': '',
        'issues': list(issues or []),
    }


def fail_check(check_id: str, issues: Sequence[Dict[str, Any]], reason: str = '') -> Dict[str, Any]:
    return {
        'id': check_id, 'status': 'fail', 'ok': False, 'reason': reason,
        'issues': list(issues),
    }


def summarize(checks: Sequence[Dict[str, Any]],
              extra_issues: Sequence[Dict[str, Any]] = ()) -> Dict[str, Any]:
    all_issues: List[Dict[str, Any]] = []
    for check in checks:
        all_issues.extend(check.get('issues') or [])
    all_issues.extend(extra_issues)
    error = warn = info = baseline = 0
    for issue in all_issues:
        if issue.get('baseline_hit'):
            baseline += 1
            continue
        severity = issue.get('severity')
        if severity == 'ERROR':
            error += 1
        elif severity == 'WARN':
            warn += 1
        else:
            info += 1
    skipped = sum(1 for check in checks if check.get('status') in ('skipped', 'not_run'))
    return {
        'error': error, 'warn': warn, 'info': info,
        'baseline': baseline, 'skipped': skipped,
    }


def build_report(
        tool: str,
        root: Path,
        checks: Sequence[Dict[str, Any]],
        *,
        extra_issues: Sequence[Dict[str, Any]] = (),
        changed_only: bool = False,
        strict: bool = False,
        summary_extra: Optional[Dict[str, Any]] = None,
        evaluation_scope: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """聚合报告。

    fail-closed：
      - 存在 ERROR 或 not_run -> ok=False；
      - strict=True 时存在 skipped 检查 -> ok=False（避免静默跳过通过）。
    """
    all_issues: List[Dict[str, Any]] = []
    for check in checks:
        all_issues.extend(check.get('issues') or [])
    all_issues.extend(extra_issues)
    summary = summarize(checks, extra_issues)
    if summary_extra:
        summary.update(summary_extra)
    blocking = summary['error'] > 0
    not_run = any(check.get('status') == 'not_run' for check in checks)
    skipped_checks = [str(check.get('id')) for check in checks
                      if check.get('status') == 'skipped']
    strict_blocked = bool(strict and skipped_checks)
    ok = (not blocking) and (not not_run) and (not strict_blocked)
    report: Dict[str, Any] = {
        'version': CONTRACT_VERSION,
        'tool': tool,
        'ok': ok,
        'root': str(root),
        'changed_only': bool(changed_only),
        'strict': bool(strict),
        'summary': summary,
        'checks': list(checks),
        'issues': all_issues,
        'strict_blocked': strict_blocked,
        'skipped_checks': skipped_checks,
    }
    if evaluation_scope is not None:
        report['evaluation_scope'] = evaluation_scope
    return report


def report_exit_code(report: Dict[str, Any]) -> int:
    return 0 if report.get('ok') else 1


def emit_report(report: Dict[str, Any], json_target: str = '') -> None:
    """json_target: ''=不写；'-'=stdout；其他=写文件。"""
    if not json_target:
        return
    text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    if json_target == '-':
        print(text)
    else:
        path = Path(json_target)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')


def print_report_lines(report: Dict[str, Any]) -> None:
    mark = 'OK' if report.get('ok') else 'FAIL'
    print('[%s] %s' % (mark, report.get('tool')))
    for check in report.get('checks') or []:
        status = check.get('status')
        line = '  [%s] %s' % (str(status).upper(), check.get('id'))
        if check.get('reason'):
            line += ' (%s)' % check['reason']
        print(line)
        for issue in check.get('issues') or []:
            if issue.get('baseline_hit'):
                continue
            if issue.get('severity') == 'INFO':
                continue
            print('    - [%s] %s: %s | fix: %s' % (
                issue.get('rule_id'), issue.get('file') or '-',
                issue.get('message'), issue.get('fix_hint')))
    for issue in report.get('issues') or []:
        if issue.get('check_id') == 'BASELINE' and issue.get('severity') != 'INFO':
            if issue.get('baseline_hit'):
                continue
            print('  - [%s] %s' % (issue.get('rule_id'), issue.get('message')))


def run_command(argv: Sequence[str], cwd: Path, timeout: int = 900) -> Dict[str, Any]:
    """默认子进程运行器；异常转为 returncode=2 而非静默通过。"""
    try:
        proc = subprocess.run(
            list(argv), cwd=str(cwd), capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=timeout)
        return {
            'returncode': proc.returncode,
            'stdout': proc.stdout or '',
            'stderr': proc.stderr or '',
        }
    except Exception as exc:  # noqa: BLE001 - 运行异常必须显式暴露
        return {'returncode': 2, 'stdout': '', 'stderr': str(exc)}


def py_argv(*args: str) -> List[str]:
    return [sys.executable, *args]


def changed_files(root: Path, base: str = 'HEAD') -> Optional[List[str]]:
    """返回相对 root 的变更文件列表；git 不可用时返回 None（调用方升级为全量）。"""
    result: List[str] = []
    commands = [
        ['git', 'diff', '--name-only', '%s...HEAD' % base],
        ['git', 'diff', '--name-only'],
        ['git', 'ls-files', '--others', '--exclude-standard'],
    ]
    for cmd in commands:
        outcome = run_command(cmd, root, timeout=60)
        if outcome['returncode'] != 0:
            if cmd is commands[0]:
                continue
            return None if not result else sorted(set(result))
        result.extend(
            line.strip() for line in outcome['stdout'].splitlines() if line.strip())
    return sorted(set(result))


def filter_changed(issues: Sequence[Dict[str, Any]], changed: Optional[Iterable[str]]) -> List[Dict[str, Any]]:
    if changed is None:
        return list(issues)
    wanted = {str(item).replace('\\', '/') for item in changed}
    return [item for item in issues
            if not item.get('file') or str(item['file']).replace('\\', '/') in wanted]
