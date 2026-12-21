# -*- coding: utf-8 -*-
"""主数据工程门禁公共契约（MGI spec N-1/N-2/N-3）。

统一：
  - JSON 输出契约（version/tool/ok/summary/checks/issues）
  - issue 字段（rule_id/severity/status/message/fix_hint/owner/spec_ref/...）
  - 基线读取与校验（meta/config/masterdata_baselines.yaml，只减不增）
  - 子进程运行器与退出码约定（0 通过 / 1 阻断 / 2 配置或运行异常）
"""
from __future__ import annotations

import datetime as _dt
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

CONTRACT_VERSION = 1
SEVERITIES = ('ERROR', 'WARN', 'INFO')
BASELINE_SEGMENTS = ('gate', 'hardcode', 'lint', 'seed')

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
        line: int = 0,
        object: str = '',
        field: str = '',
        fix_hint: str = '',
        owner: str = '',
        spec_ref: str = '',
        status: str = 'fail',
        reason: str = '',
        baseline_key: Optional[str] = None,
        **extra: Any,
) -> Dict[str, Any]:
    """构造符合统一契约的 issue；fix_hint 缺失视为契约错误（N-2）。"""
    if severity not in SEVERITIES:
        raise ValueError('invalid severity: %s' % severity)
    if not fix_hint:
        raise ValueError('fix_hint is required for issue: %s' % rule_id)
    payload: Dict[str, Any] = {
        'rule_id': rule_id,
        'check_id': check_id or rule_id,
        'severity': severity,
        'status': status,
        'message': message,
        'reason': reason,
        'file': file.replace('\\', '/'),
        'line': int(line or 0),
        'object': object,
        'field': field,
        'fix_hint': fix_hint,
        'owner': owner or 'masterdata-governance',
        'spec_ref': spec_ref or 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md',
        'baseline_hit': False,
        'baseline_key': baseline_key or (
            '%s|%s|%s|%s' % (check_id or rule_id, file.replace('\\', '/'), object, field)),
    }
    payload.update(extra)
    return payload


def skipped_check(check_id: str, reason: str) -> Dict[str, Any]:
    """显式 skipped（禁止静默 PASS）。"""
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


def baseline_path(root: Path) -> Path:
    return Path(root) / 'meta' / 'config' / 'masterdata_baselines.yaml'


def load_baselines(root: Path) -> Dict[str, Any]:
    """读取统一基线；结构缺失时返回空段（由 validate_baselines 报错）。"""
    path = baseline_path(root)
    empty = {'version': 1, 'gate': [], 'hardcode': [], 'lint': [], 'seed': []}
    if not path.exists():
        return {'__exists__': False, **empty}
    data = load_yaml_file(path)
    if not isinstance(data, dict):
        return {'__exists__': True, '__invalid__': 'baseline 根节点必须是 mapping',
                **empty}
    result: Dict[str, Any] = {'__exists__': True, '__invalid__': ''}
    for segment in BASELINE_SEGMENTS:
        entries = data.get(segment)
        if entries is None:
            entries = []
        if not isinstance(entries, list):
            result['__invalid__'] = 'baseline 段 %s 必须是 list' % segment
            entries = []
        result[segment] = entries
    unknown = sorted(set(data.keys()) - {'version', *BASELINE_SEGMENTS})
    if unknown and not result['__invalid__']:
        result['__invalid__'] = 'baseline 含未知段: %s' % ','.join(unknown)
    return result


def _parse_date(raw: Any) -> Optional[_dt.date]:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return _dt.date.fromisoformat(raw)
    except ValueError:
        return None


def baseline_meta_issues(
        baselines: Dict[str, Any],
        *,
        today: Optional[_dt.date] = None,
        include_stale: bool = True,
) -> List[Dict[str, Any]]:
    """校验基线自身：必填字段/重复键/过期（ERROR）与死豁免（WARN）。"""
    today = today or _dt.date.today()
    issues: List[Dict[str, Any]] = []
    rel = 'meta/config/masterdata_baselines.yaml'
    if not baselines.get('__exists__'):
        issues.append(make_issue(
            'MGI-BASELINE', '缺少统一基线文件 %s' % rel, check_id='BASELINE',
            file=rel, fix_hint='创建 meta/config/masterdata_baselines.yaml（四段空列表）',
            baseline_key='BASELINE|%s|missing|' % rel))
        return issues
    if baselines.get('__invalid__'):
        issues.append(make_issue(
            'MGI-BASELINE', str(baselines['__invalid__']), check_id='BASELINE',
            file=rel, fix_hint='修正 masterdata_baselines.yaml 结构：version + gate/hardcode/lint/seed 四段列表',
            baseline_key='BASELINE|%s|invalid|' % rel))
    for segment in BASELINE_SEGMENTS:
        seen = set()
        for index, entry in enumerate(baselines.get(segment) or []):
            prefix = '%s[%d]' % (segment, index)
            if not isinstance(entry, dict):
                issues.append(make_issue(
                    'MGI-BASELINE', '%s 条目必须是 mapping' % prefix, check_id='BASELINE',
                    file=rel, fix_hint='改为 {key, owner, reason, expires_on} 结构',
                    baseline_key='BASELINE|%s|%s|shape' % (rel, prefix)))
                continue
            key = str(entry.get('key') or '').strip()
            owner = str(entry.get('owner') or '').strip()
            reason = str(entry.get('reason') or '').strip()
            expires_on = _parse_date(entry.get('expires_on'))
            problems = []
            if not key:
                problems.append('缺 key')
            if not owner:
                problems.append('缺 owner')
            if not reason:
                problems.append('缺 reason')
            if not expires_on:
                problems.append('expires_on 缺失或非 ISO 日期')
            if key and key in seen:
                problems.append('重复 key')
            if problems:
                issues.append(make_issue(
                    'MGI-BASELINE', '%s 基线条目非法：%s' % (prefix, '；'.join(problems)),
                    check_id='BASELINE', file=rel,
                    fix_hint='补齐 owner+reason+expires_on(YYYY-MM-DD)，删除重复键',
                    baseline_key='BASELINE|%s|%s|meta' % (rel, key or prefix)))
            if key:
                seen.add(key)
            if expires_on and expires_on < today:
                issues.append(make_issue(
                    'MGI-BASELINE', '%s 基线已过期（expires_on=%s）：%s' % (
                        prefix, expires_on.isoformat(), key or '?'),
                    check_id='BASELINE', file=rel,
                    fix_hint='修复违规后删除该基线条目，或经评审后更新 expires_on',
                    baseline_key='BASELINE|%s|%s|expired' % (rel, key or prefix)))
    return issues


def apply_baseline(
        issues: Sequence[Dict[str, Any]],
        entries: Sequence[Dict[str, Any]],
) -> tuple:
    """按 key 命中基线；返回 (issues_with_flags, matched_keys)。"""
    index = {}
    for entry in entries or []:
        if isinstance(entry, dict) and entry.get('key'):
            index[str(entry['key'])] = entry
    matched = set()
    result = []
    for issue in issues:
        item = dict(issue)
        key = str(item.get('baseline_key') or '')
        if key and key in index:
            item['baseline_hit'] = True
            matched.add(key)
        result.append(item)
    return result, matched


def stale_baseline_issues(
        entries: Sequence[Dict[str, Any]],
        matched_keys: Iterable[str],
        *,
        segment: str,
) -> List[Dict[str, Any]]:
    matched = set(matched_keys)
    rel = 'meta/config/masterdata_baselines.yaml'
    issues = []
    for entry in entries or []:
        if not isinstance(entry, dict) or not entry.get('key'):
            continue
        key = str(entry['key'])
        if key in matched:
            continue
        issues.append(make_issue(
            'BASELINE-STALE',
            '%s 段基线条目无命中（stale）：%s' % (segment, key),
            severity='WARN', check_id='BASELINE', file=rel,
            fix_hint='从 masterdata_baselines.yaml 的 %s 段删除该死豁免' % segment,
            status='warn', baseline_key='BASELINE|%s|%s|stale' % (rel, key)))
    return issues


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
) -> Dict[str, Any]:
    all_issues: List[Dict[str, Any]] = []
    for check in checks:
        all_issues.extend(check.get('issues') or [])
    all_issues.extend(extra_issues)
    summary = summarize(checks, extra_issues)
    if summary_extra:
        summary.update(summary_extra)
    blocking = summary['error'] > 0
    not_run = any(check.get('status') == 'not_run' for check in checks)
    ok = (not blocking) and (not not_run)
    report = {
        'version': CONTRACT_VERSION,
        'tool': tool,
        'ok': ok,
        'root': str(root),
        'changed_only': bool(changed_only),
        'strict': bool(strict),
        'summary': summary,
        'checks': list(checks),
        'issues': all_issues,
    }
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
        line = '  [%s] %s' % (status.upper(), check.get('id'))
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
