# -*- coding: utf-8 -*-
"""主数据领域静态 lint 统一入口（MGI spec §5）。

- 平台通用声明式规则：meta/masterdata/lint_rules/common.py（MDL-*）
- 领域规则插件：meta/masterdata/lint_rules/（按 §5.5 准入，当前仅保留可稳定规则）
- TM/WM 现有规则兼容：调用 tm_masterdata_lint / wms_masterdata_lint，规则编号原样保留
  （TM-1..8/MDM-9..14、MD-28）
- 输出统一 JSON 契约 + 基线（meta/config/masterdata_baselines.yaml lint 段）

用法：
  python -m meta.tools.masterdata_lint [--root .] [--domain tm] [--rule MDL-01]
      [--changed-only] [--json out.json] [--strict] [--list-rules]
退出码：0 通过；1 ERROR；2 运行异常。
"""
from __future__ import annotations

import argparse
import inspect
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from meta.masterdata.lint_rules import RULES, rules_for
from meta.tools import masterdata_common as common

_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §5'


def _adapter_issues(root: Path, domain: str, changed: Optional[Sequence[str]]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    if domain in ('', 'all', 'tm'):
        try:
            from meta.tools import tm_masterdata_lint
            for item in tm_masterdata_lint.run_lint(root) or []:
                rule_id = str(item.get('rule') or 'TM-?')
                file_rel = str(item.get('file') or '')
                message = str(item.get('message') or '')
                issues.append(common.make_issue(
                    rule_id, message, check_id=rule_id, domain='tm',
                    file=file_rel, object=message[:80],
                    fix_hint='按 %s 规则修正（python -m meta.tools.tm_masterdata_lint）' % rule_id,
                    owner='tm-governance', spec_ref=_SPEC,
                    baseline_key='%s|%s|%s' % (rule_id, file_rel, message[:80])))
        except Exception as exc:  # noqa: BLE001
            issues.append(common.make_issue(
                'TM-ADAPTER', 'TM lint 执行失败：%s' % exc, check_id='TM-ADAPTER',
                domain='tm', file='meta/tools/tm_masterdata_lint.py',
                fix_hint='python -m meta.tools.tm_masterdata_lint 查看失败原因',
                owner='tm-governance', spec_ref=_SPEC,
                baseline_key='TM-ADAPTER|exec|%s|' % type(exc).__name__))
    if domain in ('', 'all', 'wm'):
        try:
            from meta.tools import wms_masterdata_lint
            for item in wms_masterdata_lint.run_lint(root) or []:
                rule_id = str(item.get('rule') or 'MD-?')
                file_rel = str(item.get('file') or '')
                message = str(item.get('message') or '')
                issues.append(common.make_issue(
                    rule_id, message, check_id=rule_id, domain='wm',
                    file=file_rel, object=message[:80],
                    fix_hint='按 %s 规则修正（python -m meta.tools.wms_masterdata_lint）' % rule_id,
                    owner='wm-governance', spec_ref=_SPEC,
                    baseline_key='%s|%s|%s' % (rule_id, file_rel, message[:80])))
        except Exception as exc:  # noqa: BLE001
            issues.append(common.make_issue(
                'WM-ADAPTER', 'WM lint 执行失败：%s' % exc, check_id='WM-ADAPTER',
                domain='wm', file='meta/tools/wms_masterdata_lint.py',
                fix_hint='python -m meta.tools.wms_masterdata_lint 查看失败原因',
                owner='wm-governance', spec_ref=_SPEC,
                baseline_key='WM-ADAPTER|exec|%s|' % type(exc).__name__))
    return common.filter_changed(issues, changed) if changed is not None else issues


def run_lint(
        root: Optional[Path] = None,
        *,
        domain: str = '',
        rule_id: str = '',
        changed_only: bool = False,
        changed_files: Optional[Sequence[str]] = None,
        strict: bool = False,
) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    changed = None
    if changed_only:
        changed = list(changed_files) if changed_files is not None \
            else common.changed_files(root)
    selected_rules = rules_for(domain=domain, rule_id=rule_id)
    raw_issues: List[Dict[str, Any]] = []
    rules_executed: List[str] = []
    for rule in selected_rules:
        rules_executed.append(rule.rule_id)
        try:
            params = inspect.signature(rule.check).parameters
            if changed is not None and 'changed_files' in params:
                found = rule.check(root, changed_files=changed) or []
            else:
                found = rule.check(root) or []
        except Exception as exc:  # noqa: BLE001
            found = [common.make_issue(
                rule.rule_id, '规则 %s 执行异常：%s' % (rule.rule_id, exc),
                check_id=rule.rule_id, file='meta/masterdata/lint_rules',
                fix_hint='修复规则实现异常或补正反例测试', owner=rule.owner,
                spec_ref=rule.spec_ref,
                baseline_key='%s|exec|%s|' % (rule.rule_id, type(exc).__name__))]
        raw_issues.extend(found)
    supported_domains = ('', 'all', 'common', 'tm', 'wm')
    adapter_domain: Optional[str] = domain if domain in supported_domains else None
    adapters_skipped = False
    changed_norm = ({str(p).replace('\\', '/') for p in changed}
                    if changed is not None else None)
    if changed_norm is not None:
        relevant = any(
            p.startswith(('meta/schemas/', 'meta/services/', 'meta/config/',
                          'meta/masterdata/', 'meta/tools/'))
            for p in changed_norm)
        if not relevant:
            adapters_skipped = True
    wanted = {item.strip() for item in str(rule_id).split(',') if item.strip()}
    need_adapters = (not rule_id) or any(not item.startswith('MDL-') for item in wanted)
    if adapter_domain is None:
        # 未知/未注册 domain 显式报错，禁止回退到 TM/WM 误跑其他领域适配器
        raw_issues.append(common.make_issue(
            'LINT-DOMAIN', '不支持的 domain: %r（已注册: %s）' % (domain, ','.join(
                d for d in supported_domains if d) or 'none'),
            check_id='LINT-DOMAIN', file='meta/tools/masterdata_lint.py',
            object=domain,
            fix_hint='改用受支持 domain（common/tm/wm/all）或在 meta/masterdata/lint_rules 注册领域插件',
            owner='masterdata-governance', spec_ref=_SPEC,
            baseline_key='LINT-DOMAIN|%s|domain|' % domain))
    elif adapters_skipped or not need_adapters:
        pass  # changed-only：变更文件不触及适配器输入；或仅请求 MDL- 规则，跳过适配器执行
    elif not rule_id:
        raw_issues.extend(_adapter_issues(root, adapter_domain, changed))
    else:
        # 指定规则时若命中适配器规则编号，仍运行该 domain 对应的适配器并过滤
        raw_issues.extend([
            item for item in _adapter_issues(root, adapter_domain, changed)
            if item.get('rule_id') in wanted])
    raw_issues = common.filter_changed(raw_issues, changed) if changed is not None else raw_issues

    baselines = common.load_baselines(root)
    entries = baselines.get('lint') or []
    flagged, matched = common.apply_baseline(raw_issues, entries)
    extra = common.baseline_meta_issues(baselines)
    extra.extend(common.stale_baseline_issues(entries, matched, segment='lint'))

    checks: List[Dict[str, Any]] = []
    for rule in selected_rules:
        rule_issues = [i for i in flagged if i.get('rule_id') == rule.rule_id]
        checks.append(common.fail_check(rule.rule_id, rule_issues)
                      if any(i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                             for i in rule_issues)
                      else common.pass_check(rule.rule_id, rule_issues))
    # 适配器/外部规则按 rule_id 分组
    external_ids = sorted({str(i.get('rule_id')) for i in flagged
                           if not any(r.rule_id == i.get('rule_id') for r in selected_rules)})
    for rid in external_ids:
        group = [i for i in flagged if i.get('rule_id') == rid]
        checks.append(common.fail_check(rid, group)
                      if any(i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                             for i in group)
                      else common.pass_check(rid, group))
    evaluation_scope = {
        'mode': 'changed_clipped' if changed is not None else 'full',
        'changed_only': bool(changed_only),
        'changed_files': sorted(changed_norm) if changed_norm is not None else [],
        'rules_executed': rules_executed,
        'adapters_skipped': adapters_skipped,
    }
    return common.build_report(
        'masterdata_lint', root, checks, extra_issues=extra,
        changed_only=changed_only, strict=strict, evaluation_scope=evaluation_scope,
        summary_extra={'rules': len(checks),
                       'rules_executed': len(rules_executed),
                       'adapters_skipped': adapters_skipped,
                       'rule_ids': [r.rule_id for r in RULES]})


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='主数据领域静态 lint 统一入口')
    parser.add_argument('--root', default='')
    parser.add_argument('--domain', default='', help='common|tm|wm|all（未知 domain 显式报错）')
    parser.add_argument('--rule', default='', help='指定规则 ID（如 MDL-01/TM-1）')
    parser.add_argument('--changed-only', action='store_true')
    parser.add_argument('--base', default='HEAD')
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--list-rules', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.list_rules:
            print('%-8s %-11s %-7s %s' % ('RULE', 'DOMAIN', 'SEVERITY', 'NAME'))
            for rule in RULES:
                print('%-8s %-11s %-7s %s' % (
                    rule.rule_id, rule.domain, rule.severity, rule.name))
            print('%-8s %-11s %-7s %s' % (
                'TM-*/MDM', 'tm', 'ERROR', 'tm_masterdata_lint 兼容规则（TM-1..8/MDM-9..14）'))
            print('%-8s %-11s %-7s %s' % ('MD-28', 'wm', 'ERROR', 'wms_masterdata_lint 兼容规则'))
            return 0
        root = Path(args.root).resolve() if args.root else common.default_root()
        changed = common.changed_files(root, args.base) if args.changed_only else None
        report = run_lint(
            root, domain=args.domain, rule_id=args.rule,
            changed_only=args.changed_only, changed_files=changed, strict=args.strict)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: masterdata_lint 运行异常: %s' % exc, file=sys.stderr)
        return 2
    common.emit_report(report, args.json)
    if args.json != '-':
        common.print_report_lines(report)
    return common.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
