# -*- coding: utf-8 -*-
"""MG-08 待确认台账门禁与视图生成（MGI spec §6，唯一实现）。

真源：docs/masterdata/open-confirmations.yaml
派生视图：docs/masterdata/open-confirmations.md（只读，禁止手改）

用法：
  python -m meta.tools.masterdata_confirmations --check
  python -m meta.tools.masterdata_confirmations --generate
  python -m meta.tools.masterdata_confirmations --check --strict-overdue --json out.json
退出码：0 通过；1 ERROR；2 配置/运行异常。
"""
from __future__ import annotations

import argparse
import ast
import datetime as _dt
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.tools import masterdata_common as common

_RULE = 'MG-08'
_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §6'
_LEDGER_REL = 'docs/masterdata/open-confirmations.yaml'
_VIEW_REL = 'docs/masterdata/open-confirmations.md'
_ID_RE = re.compile(r'^MDC-\d{3}$')
_STATUSES = ('open', 'confirmed', 'deferred', 'rejected', 'superseded')
_REQUIRED = (
    'id', 'domain', 'topic', 'question', 'default_policy', 'owner',
    'backup_owner', 'due_date', 'blocking_gate', 'status', 'last_reviewed',
)
_PLACEHOLDER_MARKS = ('待任命', '待替换', '启动前替换', 'TBD', 'TODO')


def _parse_date(raw: Any) -> Optional[_dt.date]:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return _dt.date.fromisoformat(raw)
    except ValueError:
        return None


def ledger_path(root: Path) -> Path:
    return Path(root) / _LEDGER_REL


def view_path(root: Path) -> Path:
    return Path(root) / _VIEW_REL


def load_ledger(root: Path) -> Tuple[Dict[str, Any], str]:
    path = ledger_path(root)
    if not path.exists():
        return {}, 'missing'
    try:
        data = common.load_yaml_file(path)
    except Exception as exc:  # noqa: BLE001
        return {}, 'parse_error:%s' % exc
    if not isinstance(data, dict):
        return {}, 'root_not_mapping'
    return data, ''


def resolve_param_default(root: Path, key: str) -> Optional[str]:
    """静态解析迁移 PARAM_DEFS 字面量中的默认值；无法解析返回 None。"""
    mig_dir = Path(root) / 'meta' / 'migrations'
    if not mig_dir.exists():
        return None
    for path in sorted(mig_dir.glob('v*.py')):
        text = path.read_text(encoding='utf-8', errors='replace')
        if key not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Tuple, ast.List)) or len(node.elts) < 4:
                continue
            first = node.elts[0]
            if not (isinstance(first, ast.Constant) and first.value == key):
                continue
            default_node = node.elts[3]
            if isinstance(default_node, ast.Constant):
                return str(default_node.value)
    return None


def _param_mentioned(root: Path, key: str) -> bool:
    mig_dir = Path(root) / 'meta' / 'migrations'
    if not mig_dir.exists():
        return False
    for path in mig_dir.glob('v*.py'):
        if key in path.read_text(encoding='utf-8', errors='replace'):
            return True
    return False


def _is_enabled_default(value: str) -> bool:
    raw = (value or '').strip().lower()
    if raw in ('', 'false', '0', 'off', 'no', 'none', 'null'):
        return False
    return True


def render_markdown(data: Dict[str, Any]) -> str:
    items = data.get('items') or []
    lines = [
        '# 主数据业务待确认清单',
        '',
        '> 本文件由 `python -m meta.tools.masterdata_confirmations --generate` 生成，**禁止手改**。',
        '> 唯一真源：`%s`；修改后必须重新生成并提交。' % _LEDGER_REL,
        '',
        '## 汇总',
        '',
        '| 状态 | 数量 |',
        '|---|---|',
    ]
    counts: Dict[str, int] = {}
    for item in items:
        key = str(item.get('status') or 'unknown')
        counts[key] = counts.get(key, 0) + 1
    for status in _STATUSES:
        lines.append('| %s | %d |' % (status, counts.get(status, 0)))
    lines.extend([
        '',
        '## 明细',
        '',
        '| ID | 领域 | 主题 | Owner | Approver | due_date | status | blocking_gate | 默认策略 | decision_ref |',
        '|---|---|---|---|---|---|---|---|---|---|',
    ])
    for item in items:
        cols = [
            str(item.get('id') or ''),
            str(item.get('domain') or ''),
            str(item.get('topic') or ''),
            str(item.get('owner') or ''),
            str(item.get('approver') or ''),
            str(item.get('due_date') or ''),
            str(item.get('status') or ''),
            str(item.get('blocking_gate') or ''),
            str(item.get('default_policy') or ''),
            str(item.get('decision_ref') or ''),
        ]
        lines.append('| ' + ' | '.join(col.replace('|', '\\|') for col in cols) + ' |')
    open_items = [item for item in items if item.get('status') == 'open']
    lines.extend(['', '## open 项（需推动确认）', ''])
    if not open_items:
        lines.append('- （无）')
    for item in open_items:
        lines.append('- **%s** %s｜owner=%s｜due=%s｜阻断条件：%s' % (
            item.get('id'), item.get('topic'), item.get('owner'),
            item.get('due_date'), item.get('blocking_gate')))
    confirmed = [item for item in items if item.get('status') == 'confirmed']
    lines.extend(['', '## confirmed 项', ''])
    if not confirmed:
        lines.append('- （无）')
    for item in confirmed:
        lines.append('- **%s** %s｜approver=%s｜decision_ref=%s｜recertify_on=%s' % (
            item.get('id'), item.get('topic'), item.get('approver'),
            item.get('decision_ref'), item.get('recertify_on')))
    lines.append('')
    return '\n'.join(lines)


def run_confirmations(
        root: Optional[Path] = None,
        *,
        strict_overdue: bool = False,
        enforce_placeholders: bool = False,
        check_view: bool = False,
        today: Optional[_dt.date] = None,
) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    today = today or _dt.date.today()
    issues: List[Dict[str, Any]] = []
    data, error = load_ledger(root)
    if error == 'missing':
        issues.append(common.make_issue(
            _RULE, '缺少待确认台账 %s' % _LEDGER_REL, check_id=_RULE,
            file=_LEDGER_REL, fix_hint='创建 open-confirmations.yaml 并登记 MDC 条目',
            spec_ref=_SPEC, baseline_key='MG-08|ledger|missing|'))
    elif error:
        issues.append(common.make_issue(
            _RULE, '台账加载失败：%s' % error, check_id=_RULE, file=_LEDGER_REL,
            fix_hint='修正 YAML 语法/根节点 mapping', spec_ref=_SPEC,
            baseline_key='MG-08|ledger|parse|'))
    items = data.get('items') if isinstance(data, dict) else None
    if data and not isinstance(items, list):
        issues.append(common.make_issue(
            _RULE, '台账 items 必须是列表', check_id=_RULE, file=_LEDGER_REL,
            fix_hint='items: [ {id: MDC-001, ...} ]', spec_ref=_SPEC,
            baseline_key='MG-08|ledger|items|'))
        items = []
    seen_ids: Dict[str, int] = {}
    for index, item in enumerate(items or []):
        label = 'items[%d]' % index
        if not isinstance(item, dict):
            issues.append(common.make_issue(
                _RULE, '%s 必须是 mapping' % label, check_id=_RULE, file=_LEDGER_REL,
                object=label, fix_hint='改为完整台账条目结构', spec_ref=_SPEC,
                baseline_key='MG-08|%s|shape|' % label))
            continue
        item_id = str(item.get('id') or '').strip()
        label = item_id or label
        for field in _REQUIRED:
            value = item.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                issues.append(common.make_issue(
                    _RULE, '台账条目 %s 缺必填字段 %s' % (label, field), check_id=_RULE,
                    file=_LEDGER_REL, object=label, field=field,
                    fix_hint='补齐 %s（owner/备份/截止/阻断条件/状态/复核日期）' % field,
                    spec_ref=_SPEC, baseline_key='MG-08|%s|%s|required' % (label, field)))
        if item_id and not _ID_RE.match(item_id):
            issues.append(common.make_issue(
                _RULE, '台账条目 id=%s 不符合 MDC-\\d{3}' % item_id, check_id=_RULE,
                file=_LEDGER_REL, object=label, field='id',
                fix_hint='使用 MDC-001 形式编号', spec_ref=_SPEC,
                baseline_key='MG-08|%s|id|format' % label))
        if item_id:
            if item_id in seen_ids:
                issues.append(common.make_issue(
                    _RULE, '台账 id 重复：%s（items[%d] 与 items[%d]）' % (
                        item_id, seen_ids[item_id], index), check_id=_RULE,
                    file=_LEDGER_REL, object=label, field='id',
                    fix_hint='删除重复条目，保留唯一 MDC ID', spec_ref=_SPEC,
                    baseline_key='MG-08|%s|id|dup' % label))
            else:
                seen_ids[item_id] = index
        status = str(item.get('status') or '').strip()
        if status and status not in _STATUSES:
            issues.append(common.make_issue(
                _RULE, '台账 %s 的 status=%s 非法（允许：%s）' % (
                    label, status, '/'.join(_STATUSES)), check_id=_RULE,
                file=_LEDGER_REL, object=label, field='status',
                fix_hint='改为 open/confirmed/deferred/rejected/superseded 之一',
                spec_ref=_SPEC, baseline_key='MG-08|%s|status|enum' % label))
        due = _parse_date(item.get('due_date'))
        if item.get('due_date') and due is None:
            issues.append(common.make_issue(
                _RULE, '台账 %s due_date 非 ISO 日期（YYYY-MM-DD）' % label, check_id=_RULE,
                file=_LEDGER_REL, object=label, field='due_date',
                fix_hint='改为 YYYY-MM-DD', spec_ref=_SPEC,
                baseline_key='MG-08|%s|due_date|format' % label))
        if item.get('last_reviewed') and _parse_date(item.get('last_reviewed')) is None:
            issues.append(common.make_issue(
                _RULE, '台账 %s last_reviewed 非 ISO 日期' % label, check_id=_RULE,
                file=_LEDGER_REL, object=label, field='last_reviewed',
                fix_hint='改为 YYYY-MM-DD', spec_ref=_SPEC,
                baseline_key='MG-08|%s|last_reviewed|format' % label))
        if status == 'confirmed':
            if not str(item.get('decision_ref') or '').strip():
                issues.append(common.make_issue(
                    _RULE, '台账 %s status=confirmed 但缺 decision_ref' % label,
                    check_id=_RULE, file=_LEDGER_REL, object=label, field='decision_ref',
                    fix_hint='填写人类 approver 的确认依据/日期/文档引用（N-6）',
                    spec_ref=_SPEC, baseline_key='MG-08|%s|decision_ref|confirmed' % label))
            if not str(item.get('recertify_on') or '').strip():
                issues.append(common.make_issue(
                    _RULE, '台账 %s status=confirmed 但缺 recertify_on（确认不是永久豁免）'
                    % label, check_id=_RULE, file=_LEDGER_REL, object=label,
                    field='recertify_on',
                    fix_hint='填写触发重新确认的条件（标准版本/开关启用/模型变更等）',
                    spec_ref=_SPEC, baseline_key='MG-08|%s|recertify_on|confirmed' % label))
        if status in ('deferred', 'rejected') \
                and not str(item.get('decision_ref') or '').strip():
            issues.append(common.make_issue(
                _RULE, '台账 %s status=%s 但缺 decision_ref 说明' % (label, status),
                check_id=_RULE, file=_LEDGER_REL, object=label, field='decision_ref',
                fix_hint='填写延期/拒绝原因与决策引用', spec_ref=_SPEC,
                baseline_key='MG-08|%s|decision_ref|%s' % (label, status)))
        for owner_field in ('owner', 'backup_owner'):
            owner_value = str(item.get(owner_field) or '')
            if any(mark in owner_value for mark in _PLACEHOLDER_MARKS):
                severity = 'ERROR' if enforce_placeholders else 'WARN'
                issues.append(common.make_issue(
                    _RULE, '台账 %s 的 %s 仍是占位值：%r' % (label, owner_field, owner_value),
                    severity=severity, check_id=_RULE, file=_LEDGER_REL, object=label,
                    field=owner_field, status='fail' if severity == 'ERROR' else 'warn',
                    fix_hint='替换为实际业务责任人；开启阻断 gate 前必须完成（--enforce-placeholders）',
                    spec_ref=_SPEC,
                    baseline_key='MG-08|%s|%s|placeholder' % (label, owner_field)))
        if status == 'open' and due is not None and due < today:
            severity = 'ERROR' if strict_overdue else 'WARN'
            issues.append(common.make_issue(
                _RULE, '台账 %s 已过期（due_date=%s）仍为 open' % (
                    label, due.isoformat()), severity=severity, check_id=_RULE,
                file=_LEDGER_REL, object=label, field='due_date',
                status='fail' if severity == 'ERROR' else 'warn',
                fix_hint='推动业务确认并更新 status/decision_ref，或评审后更新 due_date',
                spec_ref=_SPEC, baseline_key='MG-08|%s|due_date|overdue' % label))
        param_key = str(item.get('linked_flag_or_param') or '').strip()
        if param_key:
            default_value = resolve_param_default(root, param_key)
            if default_value is None:
                if not _param_mentioned(root, param_key):
                    issues.append(common.make_issue(
                        _RULE, '台账 %s 关联参数 %s 无法在迁移中解析（未出现）' % (
                            label, param_key), check_id=_RULE, file=_LEDGER_REL,
                        object=label, field='linked_flag_or_param',
                        fix_hint='修正关联 key 为 control_parameter_defs 真实键，'
                                 '或在迁移 PARAM_DEFS 中声明默认值',
                        spec_ref=_SPEC,
                        baseline_key='MG-08|%s|flag|unresolved' % label))
                # 出现过但为动态 UPDATE（静态默认不可判定）时退化为不误报；记录 INFO
                continue
            if _is_enabled_default(default_value) and status != 'confirmed':
                issues.append(common.make_issue(
                    _RULE, '台账 %s 仍为 %s，但关联参数 %s 默认值已启用（%s）' % (
                        label, status or '空', param_key, default_value),
                    check_id=_RULE, file=_LEDGER_REL, object=label,
                    field='linked_flag_or_param',
                    fix_hint='保持开关默认关闭，或先由人类 approver 确认并将台账改为 confirmed + decision_ref',
                    spec_ref=_SPEC, baseline_key='MG-08|%s|flag|enabled' % label))

    if check_view:
        expected = render_markdown(data) if data else ''
        vpath = view_path(root)
        actual = vpath.read_text(encoding='utf-8') if vpath.exists() else ''
        if expected and actual != expected:
            issues.append(common.make_issue(
                _RULE, '派生视图 %s 与台账 YAML 不一致（缺失或被手改）' % _VIEW_REL,
                check_id=_RULE, file=_VIEW_REL,
                fix_hint='python -m meta.tools.masterdata_confirmations --generate 后提交派生视图',
                spec_ref=_SPEC, baseline_key='MG-08|view|drift|'))

    has_error = any(i.get('severity') == 'ERROR' for i in issues)
    checks = [common.fail_check(_RULE, issues) if has_error
              else common.pass_check(_RULE, issues)]
    return common.build_report(
        'masterdata_confirmations', root, checks, strict=strict_overdue or False,
        summary_extra={
            'open_count': sum(1 for it in (items or [])
                              if isinstance(it, dict) and it.get('status') == 'open'),
            'total_count': len(items or []),
        })


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='MG-08 待确认台账校验/视图生成')
    parser.add_argument('--root', default='')
    parser.add_argument('--check', action='store_true', help='校验台账并校验 md 视图无漂移')
    parser.add_argument('--generate', action='store_true', help='由 YAML 生成 md 视图')
    parser.add_argument('--strict-overdue', action='store_true',
                        help='open 且已过期按 ERROR 阻断（发版前 job 使用）')
    parser.add_argument('--enforce-placeholders', action='store_true',
                        help='owner/backup_owner 占位按 ERROR 阻断（开启阻断 gate 前使用）')
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve() if args.root else common.default_root()
        if args.generate:
            data, error = load_ledger(root)
            if error:
                print('ERROR: 无法生成视图：%s' % error, file=sys.stderr)
                return 2
            target = view_path(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(render_markdown(data), encoding='utf-8')
            print('已生成 %s' % _VIEW_REL)
            return 0
        report = run_confirmations(
            root, strict_overdue=args.strict_overdue or args.strict,
            enforce_placeholders=args.enforce_placeholders,
            check_view=args.check)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: masterdata_confirmations 运行异常: %s' % exc, file=sys.stderr)
        return 2
    common.emit_report(report, args.json)
    if args.json != '-':
        common.print_report_lines(report)
    return common.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
