# -*- coding: utf-8 -*-
"""MG-07 无硬编码扫描（HD-01/HD-02/HD-03/HD-04，MGI spec §4.5）。

规则：
  HD-01 ERROR  AQL/抽样标准数值表字面量出现在 meta/services（应只在迁移种子）
  HD-02 ERROR  控制参数默认值字面量硬编码（如 'full,fixed,percentage'）
  HD-03 WARN   服务内枚举值集合与 schema enum_values 完全重复
  HD-04 ERROR  手拼编号（f-string 内含 strftime/%Y%m）绕过 NumberSequenceEngine

用法：
  python -m meta.tools.masterdata_hardcode_scan [--root .] [--json out.json] [--strict]
退出码：0 无 ERROR；1 存在 ERROR；2 运行异常。
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from meta.tools import masterdata_common as common

_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §4.5 MG-07'
_AQL_MILESTONES = {0.65, 1.0, 1.5, 2.5, 4.0}
_HARDCODED_DEFAULTS = frozenset({'full,fixed,percentage', 'full,fixed,percentage,aql'})
_TABLE_NAME_RE = re.compile(r'(?i)(aql|sampling).*(table|baseline|rows)')
_ENUM_NAME_RE = re.compile(r'(?i)(enum|status|state).*(values|codes|set)$')
_STRFTIME_RE = re.compile(
    r"f['\"][A-Z][A-Z0-9_]*-\{[^}]*(?:strftime|%Y%m|%Y|%m)[^}]*\}[^'\"]*['\"]")


def _literal(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001
        return None


def _schema_enum_sets(root: Path) -> Set[frozenset]:
    result: Set[frozenset] = set()
    schema_dir = root / 'meta' / 'schemas'
    if not schema_dir.exists():
        return result
    for path in sorted(schema_dir.glob('*.yaml')):
        try:
            data = common.load_yaml_file(path)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict):
            continue
        for field in data.get('fields') or ():
            if not isinstance(field, dict):
                continue
            codes = set()
            for item in field.get('enum_values') or ():
                if isinstance(item, str):
                    codes.add(item)
                elif isinstance(item, dict):
                    value = item.get('value')
                    if value is None:
                        value = item.get('code')
                    if value is not None:
                        codes.add(str(value))
            if len(codes) >= 3:
                result.add(frozenset(codes))
    return result


def _numeric_milestones(node: ast.AST) -> Tuple[int, bool]:
    """返回 (aql 里程碑数字出现数, 是否存在 >=3 行数值表形状)。"""
    milestones = 0
    table_rows = 0
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, (int, float)) \
                and not isinstance(child.value, bool):
            if float(child.value) in _AQL_MILESTONES:
                milestones += 1
        if isinstance(child, (ast.Tuple, ast.List)):
            values = child.elts
            if len(values) >= 3 and sum(
                    1 for v in values if isinstance(v, ast.Constant)
                    and isinstance(v.value, (int, float))
                    and not isinstance(v.value, bool)) >= 2:
                table_rows += 1
    return milestones, table_rows >= 3


def _scan_service_file(path: Path, rel: str, enum_sets: Set[frozenset],
                       issues: List[Dict[str, Any]]) -> None:
    text = path.read_text(encoding='utf-8', errors='replace')
    lines = text.splitlines()
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        issues.append(common.make_issue(
            'HD-01', '服务文件无法解析 AST：%s' % exc, check_id='MG-07',
            file=rel, line=getattr(exc, 'lineno', 0) or 0, object=path.stem,
            fix_hint='修正 Python 语法后重新运行扫描', spec_ref=_SPEC,
            baseline_key='HD-01|%s|syntax' % rel))
        return
    for node in tree.body:
        name = ''
        value_node = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            name, value_node = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name, value_node = node.target.id, node.value
        if value_node is None:
            continue
        data = _literal(value_node)
        line = getattr(node, 'lineno', 0)
        if data is not None and _TABLE_NAME_RE.search(name):
            milestones, _rows = _numeric_milestones(value_node)
            if milestones >= 3:
                issues.append(common.make_issue(
                    'HD-01', '服务常量 %s 内嵌 AQL/抽样标准数值表（应读取迁移种子/服务单源）'
                    % name, check_id='MG-07', file=rel, line=line, object=name,
                    fix_hint='删除服务内数值表，改为查询 sampling_plans/标准种子表',
                    spec_ref=_SPEC, baseline_key='HD-01|%s|%s' % (rel, name)))
        if data is not None and isinstance(data, (tuple, list, set, frozenset)):
            items = {str(x) for x in data if isinstance(x, str)}
            if len(items) >= 3 and _ENUM_NAME_RE.search(name) and frozenset(items) in enum_sets:
                issues.append(common.make_issue(
                    'HD-03', '服务常量 %s 复制了 schema 枚举值集合' % name,
                    severity='WARN', check_id='MG-07', file=rel, line=line,
                    object=name, status='warn',
                    fix_hint='删除副本，改读 schema/UD 枚举或 value_help 元数据',
                    spec_ref=_SPEC, baseline_key='HD-03|%s|%s' % (rel, name)))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and node.value in _HARDCODED_DEFAULTS:
            line = getattr(node, 'lineno', 0)
            source_line = lines[line - 1] if 0 < line <= len(lines) else ''
            if 'fixture fallback' in source_line:
                continue
            issues.append(common.make_issue(
                'HD-02', '控制参数默认值字面量 %r 硬编码在服务中' % node.value,
                check_id='MG-07', file=rel, line=line, object=path.stem,
                fix_hint='改读 control_parameter_defs/parameter_reader；'
                         'fixture fallback 需加注释 # fixture fallback 并登记基线',
                spec_ref=_SPEC, baseline_key='HD-02|%s|%s' % (rel, path.stem)))
    for match in _STRFTIME_RE.finditer(text):
        line = text.count('\n', 0, match.start()) + 1
        issues.append(common.make_issue(
            'HD-04', '手拼编号格式（f-string 内含 strftime/年月）疑似绕过 NumberSequenceEngine',
            check_id='MG-07', file=rel, line=line, object=path.stem,
            fix_hint='改用 NumberSequenceEngine.next_code 生成业务编号',
            spec_ref=_SPEC, baseline_key='HD-04|%s|%s' % (rel, path.stem)))


def scan_hardcode(
        root: Optional[Path] = None,
        *,
        changed_files: Optional[Sequence[str]] = None,
        strict: bool = False,
) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    services_dir = root / 'meta' / 'services'
    enum_sets = _schema_enum_sets(root)
    issues: List[Dict[str, Any]] = []
    wanted = {str(x).replace('\\', '/') for x in changed_files} \
        if changed_files is not None else None
    scanned = 0
    if services_dir.exists():
        for path in sorted(services_dir.rglob('*.py')):
            if '__pycache__' in path.parts or path.name.startswith('test_'):
                continue
            rel = path.relative_to(root).as_posix()
            if wanted is not None and rel not in wanted:
                continue
            scanned += 1
            _scan_service_file(path, rel, enum_sets, issues)
    baselines = common.load_baselines(root)
    entries = baselines.get('hardcode') or []
    flagged, matched = common.apply_baseline(issues, entries)
    extra = common.baseline_meta_issues(baselines)
    extra.extend(common.stale_baseline_issues(entries, matched, segment='hardcode'))
    has_error = any(i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                    for i in flagged)
    checks = [common.fail_check('MG-07', flagged) if has_error
              else common.pass_check('MG-07', flagged)]
    return common.build_report(
        'masterdata_hardcode_scan', root, checks, extra_issues=extra,
        strict=strict, summary_extra={'scanned_files': scanned})


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='MG-07 无硬编码扫描')
    parser.add_argument('--root', default='')
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve() if args.root else common.default_root()
        report = scan_hardcode(root, strict=args.strict)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: masterdata_hardcode_scan 运行异常: %s' % exc, file=sys.stderr)
        return 2
    common.emit_report(report, args.json)
    if args.json != '-':
        common.print_report_lines(report)
    return common.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
