# -*- coding: utf-8 -*-
"""交易领域静态 lint 统一入口（TBG spec §5.4，P1 试点，advisory/WARN）。

规则包：meta/transaction/lint_rules/（TINV-01 / TQL-01 / TFIN-01）
- 规则经共享接口 meta.governance.rules 注册；领域规则默认 WARN/advisory，不替代
  metadata_gate（TBG-01..07）或 MG-05/MG-06 通用判定；
- `domain_lint.enabled` 非空时仅运行登记启用的规则，空列表=运行全部已注册交易规则；
- 未知 domain 显式 ERROR，禁止静默通过/回退。

用法：
  python -m meta.tools.transaction_lint [--root .] [--domain inventory|quality|finance|all]
      [--rule TINV-01] [--changed-only] [--json [out|-]] [--strict] [--list-rules]
退出码：0 通过（仅 WARN 时仍 0）；1 ERROR；2 配置/运行异常。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from meta.governance import runtime
from meta.transaction import config as tcfg
from meta.transaction.lint_rules import rules_for as tx_rules_for
from meta.transaction import lint_rules as _lint_rules  # noqa: F401 - 导入即注册

_SPEC = tcfg.SPEC_REF + ' §5.4'
_DOMAINS = ('inventory', 'quality', 'finance')


def _enabled_ids(root: Path) -> List[str]:
    try:
        cfg = tcfg.load_config(root)
    except tcfg.ConfigError:
        raise
    enabled = (cfg.get('domain_lint') or {}).get('enabled') or []
    return [str(x) for x in enabled]


def run_lint(
        root: Optional[Path] = None,
        *,
        domain: str = '',
        rule_id: str = '',
        changed_only: bool = False,
        changed_files: Optional[Sequence[str]] = None,
        strict: bool = False,
) -> Dict[str, Any]:
    root = Path(root or runtime.default_root())
    enabled = _enabled_ids(root)
    config_error = False
    raw_issues: List[Dict[str, Any]] = []
    selected_rules: List[Any] = []
    all_rules = tx_rules_for()
    known_ids = {r.rule_id for r in all_rules}
    known_domains = {r.domain for r in all_rules} | set(_DOMAINS)
    common_make = lambda rid, msg, obj: runtime.make_issue(
        rid, msg, severity='ERROR', check_id=rid,
        file='meta/tools/transaction_lint.py', object=obj,
        fix_hint=('meta/config/transaction_governance.yaml 的 domain_lint.enabled '
                  '仅允许领域名（%s）或规则 ID（%s）' % (
                      ','.join(sorted(known_domains)), ','.join(sorted(known_ids)))),
        owner='platform-governance', spec_ref=_SPEC,
        baseline_key='%s|config|%s|' % (rid, obj))
    unknown_enabled = [str(x) for x in enabled
                       if str(x) not in known_ids and str(x) not in known_domains]
    if unknown_enabled:
        raw_issues.append(common_make(
            'TRANSACTION-LINT-ENABLED',
            'domain_lint.enabled 含未知领域/规则：%s（禁止静默跳过）' % ','.join(unknown_enabled),
            ','.join(unknown_enabled)))
        config_error = True
    if domain and domain not in ('all',) + _DOMAINS:
        raw_issues.append(common_make(
            'TRANSACTION-LINT-DOMAIN',
            '不支持的交易 lint domain: %r（已注册: %s）' % (domain, ','.join(_DOMAINS)),
            domain))
        config_error = True
    if rule_id and rule_id not in known_ids:
        raw_issues.append(common_make(
            'TRANSACTION-LINT-RULE',
            '未知交易 lint 规则: %r（已注册: %s）' % (rule_id, ','.join(sorted(known_ids))),
            rule_id))
        config_error = True
    if not config_error:
        selected_rules = tx_rules_for(domain=domain, rule_id=rule_id)
        if enabled:
            selected_rules = [r for r in selected_rules
                              if r.rule_id in enabled or r.domain in enabled]
        raw_issues = []
    changed = None
    if changed_only:
        changed = list(changed_files) if changed_files is not None \
            else runtime.changed_files(root)
        if changed and any(
                str(f).replace('\\', '/').startswith(('meta/transaction/lint_rules/', 'meta/config/transaction_'))
                for f in changed):
            # 领域插件/配置变更时全量评估，避免只跑变更 schema 漏掉规则自身回归
            changed = None
    for rule in selected_rules:
        try:
            found = rule.check(root) or []
        except Exception as exc:  # noqa: BLE001
            found = [runtime.make_issue(
                rule.rule_id, '规则 %s 执行异常：%s' % (rule.rule_id, exc),
                severity='ERROR', check_id=rule.rule_id,
                file='meta/transaction/lint_rules', object=rule.rule_id,
                fix_hint='修复规则实现异常或补正反例测试', owner=rule.owner,
                spec_ref=rule.spec_ref,
                baseline_key='%s|exec|%s|' % (rule.rule_id, type(exc).__name__))]
        raw_issues.extend(found)
    if changed is not None:
        raw_issues = runtime.filter_changed(raw_issues, changed)
    raw_issues.sort(key=lambda i: (str(i.get('rule_id')), str(i.get('file')), str(i.get('object'))))

    checks: List[Dict[str, Any]] = []
    if not config_error:
        for rule in selected_rules:
            group = [i for i in raw_issues if i.get('rule_id') == rule.rule_id]
            has_error = any(i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                            for i in group)
            checks.append(runtime.fail_check(rule.rule_id, group)
                          if has_error else runtime.pass_check(rule.rule_id, group))
    extra = [i for i in raw_issues if i.get('rule_id') in (
        'TRANSACTION-LINT-DOMAIN', 'TRANSACTION-LINT-ENABLED', 'TRANSACTION-LINT-RULE')]
    report = runtime.build_report(
        'transaction_lint', root, checks, extra_issues=extra,
        changed_only=changed_only, strict=strict,
        summary_extra={
            'rules': len(checks),
            'rule_ids': [r.rule_id for r in selected_rules],
            'enabled_from_config': enabled,
            'advisory': True,
        })
    report['domain_lint'] = {'domain': domain or 'all', 'enabled': enabled}
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='交易领域静态 lint（advisory/WARN 插件试点）')
    parser.add_argument('--root', default='')
    parser.add_argument('--domain', default='', help='inventory|quality|finance|all')
    parser.add_argument('--rule', default='', help='指定规则 ID（如 TINV-01）')
    parser.add_argument('--changed-only', action='store_true')
    parser.add_argument('--base', default='HEAD')
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--list-rules', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.list_rules:
            print('%-8s %-10s %-6s %s' % ('RULE', 'DOMAIN', 'SEVERITY', 'NAME'))
            for rule in tx_rules_for():
                print('%-8s %-10s %-6s %s' % (
                    rule.rule_id, rule.domain, rule.severity, rule.name))
            return 0
        root = Path(args.root).resolve() if args.root else runtime.default_root()
        changed = runtime.changed_files(root, args.base) if args.changed_only else None
        report = run_lint(
            root, domain=args.domain, rule_id=args.rule,
            changed_only=args.changed_only, changed_files=changed,
            strict=args.strict)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: transaction_lint 运行异常: %s' % exc, file=sys.stderr)
        return 2
    runtime.emit_report(report, args.json)
    if args.json != '-':
        runtime.print_report_lines(report)
    return runtime.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
