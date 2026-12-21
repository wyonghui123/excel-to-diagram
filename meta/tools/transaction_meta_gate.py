# -*- coding: utf-8 -*-
"""交易业务数据静态元数据契约门禁（TBG spec §4，v1.1）。

规则：
  TBG-01 business_document 有 status/state 字段必须声明 transitions 或显式豁免
  TBG-02 audit.enabled=true 或 audit_exemptions/基线
  TBG-03 deletion_policy 缺失/cascade 违规（不可变台账不得 cascade）
  TBG-04 只读字段不得出现在可编辑表单（委派 validate_readonly_forms，单一实现）
  TBG-05 ui_view_config 或 internal_only 声明/基线
  TBG-07 声明/基线卫生、审批字段、过期/stale、--base 只减不增

用法：
  python -m meta.tools.transaction_meta_gate [--root .] [--changed-only] [--base HEAD]
      [--check TBG-01,...] [--strict] [--json [out.json|-]] [--emit-baseline]
退出码：0 通过；1 存在 ERROR；2 配置/运行异常。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.governance import runtime
from meta.governance.baseline import (
    apply_baseline,
    baseline_growth_issues,
    baseline_meta_issues,
    load_baselines,
    stale_baseline_issues,
)
from meta.governance.schema_index import SchemaIndex
from meta.transaction import config as tcfg

_SPEC = tcfg.SPEC_REF
_CONFIG_REL = tcfg.CONFIG_REL
_BASELINE_SPEC = tcfg.TBG_BASELINE_SPEC


def _schema_rel(rec: Dict[str, Any]) -> str:
    return 'meta/schemas/%s' % rec.get('filename')


def _check_rule(rule_id: str, issues: List[Dict[str, Any]]) -> Dict[str, Any]:
    has_error = any(
        i.get('severity') == 'ERROR' and not i.get('baseline_hit') for i in issues)
    return runtime.fail_check(rule_id, issues) if has_error else runtime.pass_check(rule_id, issues)


def _delegated_tbg01_issues(root: Path, rec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """委派 declaration_schema/yaml_loader 做 states/transitions 结构与成员校验。"""
    raw_doc = rec.get('raw') or {}
    if not raw_doc.get('states') and not raw_doc.get('transitions'):
        return []
    obj = rec['object_id']
    rel = _schema_rel(rec)
    found: List[Dict[str, Any]] = []
    try:
        from meta.core.declaration_schema import validate_declaration
        for item in validate_declaration(raw_doc, source=rec.get('filename') or obj):
            path = str(getattr(item, 'path', '') or '')
            if not path.startswith(('states', 'transitions')):
                continue
            if str(getattr(item, 'level', '')).upper() != 'ERROR':
                continue
            found.append(runtime.make_issue(
                'TBG-01', '声明结构校验（委派 %s）：%s' % (path, item.message),
                check_id='TBG-01', file=rel, line=int(getattr(item, 'line', 0) or 0),
                object=obj, field=path,
                fix_hint='修正 %s 中 %s 的声明结构（合法键/类型以 declaration_schema 为准）' % (
                    rel, path),
                owner='platform-governance', spec_ref=_SPEC,
                baseline_key='TBG-01|%s|%s|delegated-%s' % (rel, obj, path)))
    except Exception as exc:  # noqa: BLE001
        found.append(runtime.make_issue(
            'TBG-01', '声明结构校验器执行失败：%s' % exc, check_id='TBG-01',
            file=rel, object=obj, field='states/transitions',
            fix_hint='修复 meta/core/declaration_schema.py 导入/执行异常',
            owner='platform-governance', spec_ref=_SPEC,
            baseline_key='TBG-01|%s|%s|delegated-exc' % (rel, obj)))
    try:
        from meta.core import yaml_loader
        try:
            yaml_loader.parse_meta_object(raw_doc, source_file=rel)
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            low = msg.lower()
            if 'state' in low or 'transition' in low:
                found.append(runtime.make_issue(
                    'TBG-01', '状态机声明校验（委派 yaml_loader）：%s' % msg[:400],
                    check_id='TBG-01', file=rel, object=obj, field='states/transitions',
                    fix_hint='修正 %s 的 states/transitions，使其引用已声明状态目录' % rel,
                    owner='platform-governance', spec_ref=_SPEC,
                    baseline_key='TBG-01|%s|%s|delegated-state' % (rel, obj)))
    except Exception:  # noqa: BLE001 - 导入异常不阻断其它检查
        pass
    # 顶层 transitions 的 from/to 成员校验（yaml_loader._validate_state_declarations
    # 当前只覆盖 rules.state_transition，顶层 transitions 在此按同一 states 目录口径复核）
    states = {str(s.get('code')) for s in (raw_doc.get('states') or [])
              if isinstance(s, dict) and s.get('code') is not None}
    if states and isinstance(raw_doc.get('transitions'), list):
        for idx, trans in enumerate(raw_doc.get('transitions') or []):
            if not isinstance(trans, dict):
                continue
            from_raw = trans.get('from')
            from_values = from_raw if isinstance(from_raw, list) else [from_raw]
            to_raw = trans.get('to')
            to_values = to_raw if isinstance(to_raw, list) else [to_raw]
            unknown = []
            for value in list(from_values) + list(to_values):
                if value is None:
                    continue
                text = str(value)
                if text in ('', '*'):
                    continue
                if text not in states:
                    unknown.append(text)
            if unknown:
                found.append(runtime.make_issue(
                    'TBG-01', '状态机声明校验（委派 yaml_loader 口径）：transitions[%d] 引用未声明状态 %s' % (
                        idx, ','.join(sorted(set(unknown)))),
                    check_id='TBG-01', file=rel, object=obj,
                    field='transitions[%d]' % idx,
                    fix_hint='修正 %s transitions[%d] 的 from/to，使其落在 states 目录内' % (
                        rel, idx),
                    owner='platform-governance', spec_ref=_SPEC,
                    baseline_key='TBG-01|%s|%s|delegated-transition-%d' % (rel, obj, idx)))
    return found


def _mg05_transaction_binding_issues(root: Path) -> List[Dict[str, Any]]:
    """聚合既有 MG-05 服务列/快照绑定结果（只取交易范围 tx.* binding）。"""
    registry = root / 'meta' / 'config' / 'masterdata_service_bindings.yaml'
    if not registry.exists():
        return []
    try:
        data = runtime.load_yaml_file(registry)
    except Exception:  # noqa: BLE001 - 注册表解析问题由 MG-05 自身处理
        return []
    bindings = data.get('bindings') if isinstance(data, dict) else None
    tx_ids = {str(b.get('id')) for b in (bindings or [])
              if isinstance(b, dict) and str(b.get('id') or '').startswith('tx.')}
    if not tx_ids:
        return []
    repo_root = Path(__file__).resolve().parents[2]
    outcome = runtime.run_command(
        runtime.py_argv(
            '-m', 'meta.tools.masterdata_meta_gate', '--root', str(root),
            '--check', 'MG-05', '--json', '-'),
        cwd=repo_root, timeout=180)
    stdout = str(outcome.get('stdout') or '')
    try:
        payload = json.loads(stdout)
    except Exception:
        start = stdout.find('{')
        try:
            payload = json.loads(stdout[start:]) if start >= 0 else None
        except Exception:
            payload = None
    if not isinstance(payload, dict):
        return [runtime.make_issue(
            'TBG-04', '委派 MG-05 交易绑定校验失败：masterdata_meta_gate 输出不可解析',
            check_id='TBG-04', file='meta/config/masterdata_service_bindings.yaml',
            object='tx.bindings',
            fix_hint='检查 masterdata_meta_gate --check MG-05 --json - 的运行输出',
            owner='platform-governance', spec_ref=_SPEC,
            baseline_key='TBG-04|mg05|tx.bindings|delegate-fail')]
    found: List[Dict[str, Any]] = []
    for item in payload.get('issues') or []:
        if not isinstance(item, dict):
            continue
        obj = str(item.get('object') or '')
        msg = str(item.get('message') or '')
        if obj not in tx_ids and not any(bid in msg for bid in tx_ids):
            continue
        found.append(runtime.make_issue(
            'TBG-04', 'MG-05 交易快照/服务列契约：%s' % (msg or '违规'),
            check_id='TBG-04', file=str(item.get('file') or 'meta/config/masterdata_service_bindings.yaml'),
            line=int(item.get('line') or 0), object=obj or 'tx.bindings',
            field=str(item.get('field') or ''),
            fix_hint=str(item.get('fix_hint') or
                         '修正交易快照/服务列绑定或 schema 声明，详见 MG-05 修复提示'),
            owner='platform-governance', spec_ref=_SPEC,
            baseline_key=str(item.get('baseline_key') or '') or None))
    return found


def _force_full(changed: Sequence[str]) -> bool:
    for raw in changed:
        path = str(raw).replace('\\', '/')
        if path in (tcfg.CONFIG_REL, tcfg.BASELINE_REL, 'meta/config/masterdata_service_bindings.yaml'):
            return True
        if path.startswith('meta/governance/') or path.startswith('meta/transaction/') \
                or path.startswith('meta/tools/transaction_'):
            return True
    return False


def _emit_baseline_yaml(checks: Sequence[Dict[str, Any]]) -> str:
    lines = ['version: 1', 'baselines:']
    for rule in tcfg.BASELINE_RULES:
        entries: List[Dict[str, Any]] = []
        for check in checks:
            if check.get('id') != rule:
                continue
            for issue in check.get('issues') or []:
                if issue.get('baseline_hit') or issue.get('severity') != 'ERROR':
                    continue
                entries.append(issue)
        lines.append('  %s:' % rule)
        if not entries:
            lines[-1] = '  %s: []' % rule
            continue
        for issue in entries:
            key = str(issue.get('baseline_key') or '')
            if not key:
                continue
            lines.append(
                '    - {key: "%s", owner: "", reason: "", expires_on: "", '
                'approved_by: "", decision_ref: ""}' % key)
    return '\n'.join(lines) + '\n'


def run_gate(
        root: Optional[Path] = None,
        *,
        changed_only: bool = False,
        base: str = 'HEAD',
        checks: Optional[Sequence[str]] = None,
        strict: bool = False,
        today: Optional[_dt.date] = None,
        changed_files: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    root = Path(root or runtime.default_root())
    today = today or _dt.date.today()
    cfg = tcfg.load_config(root)
    selected = list(tcfg.RULE_IDS if not checks else checks)
    unknown = [c for c in selected if c not in tcfg.RULE_IDS]
    if unknown:
        raise tcfg.ConfigError('未知交易检查: %s（支持: %s）' % (
            ','.join(unknown), ','.join(tcfg.RULE_IDS)))

    index = SchemaIndex(root)
    scope_records = [r for r in index.all() if tcfg.in_scope(r, cfg)]

    changed: Optional[List[str]] = None
    force_full = True
    evaluation_scope: Dict[str, Any] = {
        'changed_only': bool(changed_only), 'force_full': False,
        'evaluated_files': len(scope_records), 'skipped_unchanged_objects': 0,
    }
    if changed_only:
        changed = list(changed_files) if changed_files is not None \
            else runtime.changed_files(root, base)
        if changed is None:
            force_full = True
        else:
            force_full = _force_full(changed)
            if not force_full:
                wanted = {str(p).replace('\\', '/') for p in changed}
                scoped = [r for r in scope_records if _schema_rel(r) in wanted]
                evaluation_scope.update({
                    'force_full': False,
                    'evaluated_files': len(scoped),
                    'skipped_unchanged_objects': len(scope_records) - len(scoped),
                    'changed_files': sorted(wanted),
                })
                scope_records = scoped
            else:
                evaluation_scope['force_full'] = True
    else:
        evaluation_scope['force_full'] = True

    decl_map, decl_issues = tcfg.validate_declarations(cfg, index, today)
    baselines = load_baselines(root, _BASELINE_SPEC)
    entries_by_seg = {segment: list(baselines.get(segment) or [])
                      for segment in tcfg.BASELINE_RULES}
    matched_by_seg: Dict[str, set] = {segment: set() for segment in tcfg.BASELINE_RULES}
    baseline_object_issues = _baseline_object_issues(index, cfg, entries_by_seg)

    checks_out: List[Dict[str, Any]] = []

    def eval_rule(rule_id: str, raw_issues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        flagged, matched = apply_baseline(raw_issues, entries_by_seg.get(rule_id, []))
        matched_by_seg.setdefault(rule_id, set()).update(matched)
        checks_out.append(_check_rule(rule_id, flagged))
        return flagged

    if 'TBG-01' in selected:
        raw: List[Dict[str, Any]] = []
        state_cats = set(cfg['state_machine_categories'])
        for rec in scope_records:
            if rec.get('category') not in state_cats:
                continue
            sf = tcfg.status_fields(rec, cfg)
            if not sf:
                continue
            if rec.get('transitions'):
                continue
            obj = rec['object_id']
            if obj in decl_map['TBG-01']:
                continue
            raw.append(runtime.make_issue(
                'TBG-01', '单据头 %s 有 status 字段（%s）但未声明 transitions，且无显式豁免' % (
                    obj, ','.join(sf)),
                check_id='TBG-01', file=_schema_rel(rec), object=obj, field='status',
                fix_hint='在 %s 补充 transitions 状态迁移声明，或经人工审批在 %s 登记 status_only_exemptions' % (
                    _schema_rel(rec), _CONFIG_REL),
                owner='platform-governance', spec_ref=_SPEC,
                baseline_key=tcfg.baseline_key('TBG-01', rec, 'status')))
        for rec in scope_records:
            raw.extend(_delegated_tbg01_issues(root, rec))
        eval_rule('TBG-01', raw)

    if 'TBG-02' in selected:
        raw = []
        for rec in scope_records:
            obj = rec['object_id']
            audit = (rec.get('raw') or {}).get('audit')
            enabled = isinstance(audit, dict) and audit.get('enabled') is True
            if enabled or obj in decl_map['TBG-02']:
                continue
            raw.append(runtime.make_issue(
                'TBG-02', '交易对象 %s 未开启 audit' % obj,
                check_id='TBG-02', file=_schema_rel(rec), object=obj, field='audit.enabled',
                fix_hint='开启 audit.enabled=true，或在 %s 登记 audit_exemptions（含 class/审批字段）' % _CONFIG_REL,
                owner='platform-governance', spec_ref=_SPEC,
                baseline_key=tcfg.baseline_key('TBG-02', rec, 'audit.enabled')))
        eval_rule('TBG-02', raw)

    if 'TBG-03' in selected:
        raw = []
        immutable_ledgers = decl_map['TBG-03']
        for rec in scope_records:
            obj = rec['object_id']
            deletion = (rec.get('raw') or {}).get('deletion_policy')
            if not deletion:
                raw.append(runtime.make_issue(
                    'TBG-03', '交易对象 %s 缺少 deletion_policy 声明' % obj,
                    check_id='TBG-03', file=_schema_rel(rec), object=obj, field='deletion_policy',
                    fix_hint='在 %s 声明 deletion_policy（账本/台账应为 restrict 或显式不可变策略）' % _schema_rel(rec),
                    owner='platform-governance', spec_ref=_SPEC,
                    baseline_key=tcfg.baseline_key('TBG-03', rec, 'deletion_policy')))
            elif obj in immutable_ledgers and str(deletion) == 'cascade':
                raw.append(runtime.make_issue(
                    'TBG-03', '不可变台账 %s 不得声明 deletion_policy=cascade' % obj,
                    check_id='TBG-03', file=_schema_rel(rec), object=obj, field='deletion_policy',
                    fix_hint='将 deletion_policy 改为 restrict 或显式账本策略',
                    owner='platform-governance', spec_ref=_SPEC,
                    baseline_key=tcfg.baseline_key('TBG-03', rec, 'deletion_policy')))
        eval_rule('TBG-03', raw)

    if 'TBG-04' in selected:
        from meta.tools import validate_ui_view_config as ui_validator
        docs = [(rec['filename'], rec.get('raw') or {})
                for rec in scope_records if (rec.get('raw') or {}).get('ui_view_config')]
        raw = []
        for label, where, message in ui_validator.validate_readonly_forms(docs=docs):
            raw.append(runtime.make_issue(
                'TBG-04', '只读表单契约：%s' % message, check_id='TBG-04',
                file='meta/schemas/%s' % label, field=where,
                fix_hint='修正 ui_view_config 只读列声明（只读字段不得作为可编辑表单入口）',
                owner='platform-governance', spec_ref=_SPEC))
        raw.extend(_mg05_transaction_binding_issues(root))
        checks_out.append(_check_rule('TBG-04', raw))

    if 'TBG-05' in selected:
        raw = []
        for rec in scope_records:
            obj = rec['object_id']
            if (rec.get('raw') or {}).get('ui_view_config') or obj in decl_map['TBG-05']:
                continue
            raw.append(runtime.make_issue(
                'TBG-05', '交易对象 %s 无 ui_view_config 且未声明 internal_only' % obj,
                check_id='TBG-05', file=_schema_rel(rec), object=obj, field='ui_view_config',
                fix_hint='补充 ui_view_config，或在 %s 的 internal_only 声明（含审批字段）' % _CONFIG_REL,
                owner='platform-governance', spec_ref=_SPEC,
                baseline_key=tcfg.baseline_key('TBG-05', rec, 'ui_view_config')))
        eval_rule('TBG-05', raw)

    # TBG-07：声明/基线卫生与冲突检测
    extra: List[Dict[str, Any]] = []
    baseline_meta = baseline_meta_issues(baselines, spec=_BASELINE_SPEC, today=today)
    growth_issues, growth_status = baseline_growth_issues(
        root, _BASELINE_SPEC, base, baselines, today=today)
    stale_issues: List[Dict[str, Any]] = []
    for segment in tcfg.BASELINE_RULES:
        if segment not in selected:
            continue
        stale_issues.extend(stale_baseline_issues(
            entries_by_seg.get(segment, []), matched_by_seg.get(segment, set()),
            spec=_BASELINE_SPEC, segment=segment, strict=strict))
    # 声明与基线冲突（同 rule+object）
    config_conflicts: List[Dict[str, Any]] = []
    for obj in decl_map.get('TBG-01', set()):
        if any(_entry_object(e) == obj for e in entries_by_seg.get('TBG-01', [])):
            config_conflicts.append(_conflict_issue('TBG-01', obj))
    for obj in decl_map.get('TBG-02', set()):
        if any(_entry_object(e) == obj for e in entries_by_seg.get('TBG-02', [])):
            config_conflicts.append(_conflict_issue('TBG-02', obj))
    for obj in decl_map.get('TBG-05', set()):
        if any(_entry_object(e) == obj for e in entries_by_seg.get('TBG-05', [])):
            config_conflicts.append(_conflict_issue('TBG-05', obj))
    if 'TBG-07' in selected:
        tbg07_issues = decl_issues + config_conflicts
        has_error = any(i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                        for i in tbg07_issues)
        checks_out.append(runtime.fail_check('TBG-07', tbg07_issues)
                          if has_error else runtime.pass_check('TBG-07', tbg07_issues))
    # 基线卫生/只减不增/stale 始终生效（即使只跑单规则也不能被伪基线绕过）
    extra.extend(baseline_meta)
    extra.extend(baseline_object_issues)
    extra.extend(growth_issues)
    extra.extend(stale_issues)

    evaluation_scope.update({
        'objects_in_scope': len([r for r in index.all() if tcfg.in_scope(r, cfg)]),
        'evaluated_objects': len(scope_records),
        'base': base,
        'base_check': growth_status.get('status'),
    })
    report = runtime.build_report(
        'transaction_meta_gate', root, checks_out,
        extra_issues=extra, changed_only=changed_only, strict=strict,
        evaluation_scope=evaluation_scope,
        summary_extra={
            'scope_objects': evaluation_scope['objects_in_scope'],
            'evaluated_objects': evaluation_scope['evaluated_objects'],
            'base_check': growth_status.get('status'),
        })
    report['baseline_check'] = growth_status
    return report


def _entry_object(entry: Any) -> str:
    if not isinstance(entry, dict):
        return ''
    parts = str(entry.get('key') or '').split('|')
    return parts[2] if len(parts) >= 3 else ''


def _baseline_object_issues(index: Any, cfg: Dict[str, Any],
                            entries_by_seg: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for segment, entries in entries_by_seg.items():
        for entry in entries:
            key = str(entry.get('key') or '') if isinstance(entry, dict) else ''
            parts = key.split('|')
            obj = parts[2] if len(parts) >= 3 else ''
            rec = index.get(obj) if obj else None
            if obj and rec is not None and tcfg.in_scope(rec, cfg):
                continue
            issues.append(runtime.make_issue(
                'TBG-07', '基线条目引用未知/交易范围外对象或 key 无效：%s' % (key or '<empty>'),
                check_id='TBG-07', file=tcfg.BASELINE_REL, object=obj or 'unknown',
                field=segment,
                fix_hint='删除无效基线条目或修正 rule|file|object|field key；基线只可引用交易范围内现存 schema',
                owner='platform-governance', spec_ref=_SPEC,
                baseline_key='TBG-07|%s|%s|unknown-object' % (tcfg.BASELINE_REL, key or 'empty')))
    return issues


def _conflict_issue(rule_id: str, obj: str) -> Dict[str, Any]:
    return runtime.make_issue(
        'TBG-07', '同一 rule+object 同时出现在声明与基线：%s/%s' % (rule_id, obj),
        check_id='TBG-07', file=_CONFIG_REL, object=obj,
        fix_hint='二选一：长期豁免放 declarations（需人工审批），历史冻结留 baseline 并在修复后删除',
        owner='platform-governance', spec_ref=_SPEC,
        baseline_key='TBG-07|%s|%s|conflict' % (_CONFIG_REL, obj))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='交易业务数据静态元数据契约门禁')
    parser.add_argument('--root', default='')
    parser.add_argument('--changed-only', action='store_true')
    parser.add_argument('--base', default='HEAD')
    parser.add_argument('--check', default='', help='逗号分隔检查 ID（TBG-01..TBG-07）')
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--emit-baseline', action='store_true')
    args = parser.parse_args(argv)
    checks = [c.strip() for c in args.check.split(',') if c.strip()] or None
    root = Path(args.root).resolve() if args.root else runtime.default_root()
    try:
        report = run_gate(
            root, changed_only=args.changed_only, base=args.base,
            checks=checks, strict=args.strict)
    except Exception as exc:  # noqa: BLE001 - 配置/运行异常固定 exit 2
        print('ERROR: transaction_meta_gate: %s' % exc, file=sys.stderr)
        return 2
    if args.emit_baseline:
        sys.stdout.write(_emit_baseline_yaml(report.get('checks') or []))
        return 0
    runtime.emit_report(report, args.json)
    if args.json != '-':
        runtime.print_report_lines(report)
    return runtime.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
