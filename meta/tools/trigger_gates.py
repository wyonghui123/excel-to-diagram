# -*- coding: utf-8 -*-
"""L23 F 23.20–23.22 受控待办 trigger_gate 机器可判定评估（单一入口）。

唯一配置 owner：``meta/config/trigger_gates.yaml``。
口径：条件满足只表示“触发/需要人类立项确认”，绝不自动实现；输出包含 owner、
条件表达式/查询、当前值、阈值、最近评估时间、证据引用与决策记录。

用法::

    python -m meta.tools.trigger_gates --json
    python -m meta.tools.trigger_gates --gate TG-23.20-rule-model-m9c --json
    python -m meta.tools.trigger_gates --db /tmp/meta.db --record --json
    python -m meta.tools.trigger_gates --fail-on-trigger --json

退出码：0 评估完成（无论是否触发）；1 配置/评估错误；2 运行异常。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.tools import masterdata_common as common

TOOL = 'trigger_gates'
_CONFIG_REL = 'meta/config/trigger_gates.yaml'
_SPEC = 'docs/specs/spec-governance-agent-native-execution-2026-12-21.md §6.5'
_GATE_REQUIRED = ('gate_id', 'task_ref', 'title', 'owner', 'spec_ref', 'stage', 'condition')
_PREDICATE_TYPES = ('manual_decision', 'sql_threshold')
_OPERATORS = ('>=', '>', '<=', '<', '==', '!=')
_FORBIDDEN_SQL = ('insert', 'update', 'delete', 'drop', 'alter', 'attach',
                  'detach', 'pragma', 'vacuum', 'create', 'replace')


class TriggerGateConfigError(ValueError):
    """配置/参数错误（退出码 2）。"""


def load_trigger_config(root: Optional[Path] = None) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    path = root / _CONFIG_REL
    if not path.exists():
        raise TriggerGateConfigError('缺少触发门禁配置: %s' % _CONFIG_REL)
    try:
        data = common.load_yaml_file(path)
    except Exception as exc:  # noqa: BLE001
        raise TriggerGateConfigError('触发门禁配置解析失败: %s' % exc) from exc
    if not isinstance(data, dict):
        raise TriggerGateConfigError('trigger_gates 配置根节点必须是 mapping')
    gates = data.get('gates')
    if not isinstance(gates, list) or not gates:
        raise TriggerGateConfigError('trigger_gates.gates 必须是非空列表')
    return data


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _issue(rule_id: str, check_id: str, message: str, *, fix_hint: str,
           owner: str = 'platform-governance', **extra: Any) -> Dict[str, Any]:
    return common.make_issue(
        rule_id, message, check_id=check_id, file=_CONFIG_REL, owner=owner,
        spec_ref=_SPEC, fix_hint=fix_hint, **extra)


def _validate_sql(query: str) -> str:
    text = str(query or '').strip()
    if not text:
        raise ValueError('sql_threshold 缺 query')
    lowered = text.lower()
    if not lowered.startswith('select ') and not lowered.startswith('with '):
        raise ValueError('仅允许只读 SELECT 查询')
    if ';' in text.rstrip(';'):
        raise ValueError('仅允许单条只读查询（禁止多语句）')
    tokens = set(lowered.replace('(', ' ').replace(')', ' ').split())
    bad = sorted(tokens & set(_FORBIDDEN_SQL))
    if bad:
        raise ValueError('查询包含禁止关键字: %s' % ','.join(bad))
    return text


def _declaration_issues(root: Path, config: Mapping[str, Any]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    check_id = 'DECL'
    spec_ref = str(config.get('spec_ref') or '')
    if not spec_ref or not (root / spec_ref).exists():
        issues.append(_issue(
            'TG-CONFIG', check_id, '顶层 spec_ref 缺失或文件不存在: %r' % spec_ref,
            fix_hint='在 trigger_gates.yaml 顶层补充存在的 spec_ref'))
    if str(config.get('single_owner') or '') != _CONFIG_REL:
        issues.append(_issue(
            'TG-OWNER', check_id,
            'single_owner 必须为唯一配置 %s' % _CONFIG_REL,
            fix_hint='设置 single_owner: %s，禁止第二触发门禁文件' % _CONFIG_REL))
    seen = set()
    for index, gate in enumerate(config.get('gates') or ()):
        label = 'gates[%d]' % index
        if not isinstance(gate, Mapping):
            issues.append(_issue(
                'TG-CONFIG', check_id, '%s 必须是 mapping' % label,
                fix_hint='按 gate_id/task_ref/owner/spec_ref/stage/condition 声明'))
            continue
        gate_id = str(gate.get('gate_id') or '').strip()
        label = gate_id or label
        if gate_id and gate_id in seen:
            issues.append(_issue(
                'TG-CONFIG', check_id, '重复 gate_id: %s' % gate_id,
                fix_hint='合并/重命名重复门禁'))
        seen.add(gate_id)
        missing = [key for key in _GATE_REQUIRED
                   if gate.get(key) in (None, '', [], {})]
        if missing:
            issues.append(_issue(
                'TG-CONFIG', check_id,
                '%s 缺必填字段: %s' % (label, ','.join(missing)),
                fix_hint='补齐 trigger_gates.yaml 声明字段'))
            continue
        gate_spec = str(gate.get('spec_ref') or '')
        if not gate_spec or not (root / gate_spec).exists():
            issues.append(_issue(
                'TG-REF', check_id, '%s spec_ref 文件不存在: %r' % (label, gate_spec),
                fix_hint='改为存在的规格/ADR 路径'))
        condition = gate.get('condition')
        if not isinstance(condition, Mapping):
            issues.append(_issue(
                'TG-CONFIG', check_id, '%s condition 必须是 mapping' % label,
                fix_hint='声明 match(all|any) 与 predicates 列表'))
            continue
        if str(condition.get('match') or 'all') not in ('all', 'any'):
            issues.append(_issue(
                'TG-CONFIG', check_id, '%s condition.match 仅允许 all|any' % label,
                fix_hint='将 match 改为 all 或 any'))
        predicates = condition.get('predicates')
        if not isinstance(predicates, list) or not predicates:
            issues.append(_issue(
                'TG-CONFIG', check_id, '%s condition.predicates 必须非空列表' % label,
                fix_hint='至少声明一个机器可判定 predicate'))
            continue
        for p_index, predicate in enumerate(predicates):
            p_label = '%s.predicates[%d]' % (label, p_index)
            if not isinstance(predicate, Mapping):
                issues.append(_issue(
                    'TG-CONFIG', check_id, '%s 必须是 mapping' % p_label,
                    fix_hint='按 type/id/expression 等声明 predicate'))
                continue
            p_type = str(predicate.get('type') or '')
            if p_type not in _PREDICATE_TYPES:
                issues.append(_issue(
                    'TG-CONFIG', check_id,
                    '%s 未知 predicate.type: %r' % (p_label, p_type),
                    fix_hint='仅允许 %s' % ','.join(_PREDICATE_TYPES)))
                continue
            if not str(predicate.get('id') or '').strip():
                issues.append(_issue(
                    'TG-CONFIG', check_id, '%s 缺 id' % p_label,
                    fix_hint='补充唯一 predicate id'))
            if not str(predicate.get('expression') or '').strip():
                issues.append(_issue(
                    'TG-CONFIG', check_id, '%s 缺 expression（条件表达式说明）' % p_label,
                    fix_hint='补充人类可读条件表达式/口径'))
            if p_type == 'sql_threshold':
                try:
                    _validate_sql(str(predicate.get('query') or ''))
                except ValueError as exc:
                    issues.append(_issue(
                        'TG-SQL', check_id, '%s query 非法: %s' % (p_label, exc),
                        fix_hint='使用单条只读 SELECT 查询'))
                if str(predicate.get('operator') or '') not in _OPERATORS:
                    issues.append(_issue(
                        'TG-CONFIG', check_id,
                        '%s operator 非法（%r）' % (p_label, predicate.get('operator')),
                        fix_hint='operator 仅允许 %s' % ','.join(_OPERATORS)))
                if not isinstance(predicate.get('threshold'), (int, float)) \
                        or isinstance(predicate.get('threshold'), bool):
                    issues.append(_issue(
                        'TG-CONFIG', check_id,
                        '%s threshold 必须为数值' % p_label,
                        fix_hint='补充数值阈值'))
            else:
                if not str(predicate.get('decision_ref') or '').strip():
                    issues.append(_issue(
                        'TG-CONFIG', check_id,
                        '%s manual_decision 缺 decision_ref' % p_label,
                        fix_hint='补充人类决策记录引用'))
                if str(predicate.get('decision_status') or '') not in (
                        'approved', 'rejected', 'pending', ''):
                    issues.append(_issue(
                        'TG-CONFIG', check_id,
                        '%s decision_status 非法: %r' % (
                            p_label, predicate.get('decision_status')),
                        fix_hint='decision_status 仅允许 approved/rejected/pending'))
    return issues


def _compare(current: Any, operator: str, threshold: Any) -> bool:
    left = float(current or 0)
    right = float(threshold or 0)
    if operator == '>=':
        return left >= right
    if operator == '>':
        return left > right
    if operator == '<=':
        return left <= right
    if operator == '<':
        return left < right
    if operator == '==':
        return left == right
    if operator == '!=':
        return left != right
    raise ValueError('operator 非法: %s' % operator)


def _open_db(root: Path, db_arg: Optional[str]) -> sqlite3.Connection:
    db_path = db_arg
    if not db_path:
        from meta.core.db_path import get_meta_db_path
        db_path = str(get_meta_db_path())
    elif not Path(db_path).is_absolute():
        db_path = str(root / db_path)
    if not Path(db_path).exists():
        raise TriggerGateConfigError('数据库不存在: %s' % db_path)
    try:
        return sqlite3.connect(
            'file:%s?mode=ro' % Path(db_path).as_posix(), uri=True)
    except sqlite3.Error as exc:
        raise TriggerGateConfigError('数据库不可读: %s' % exc) from exc


def _evaluate_predicate(conn: sqlite3.Connection,
                        predicate: Mapping[str, Any]) -> Dict[str, Any]:
    p_type = str(predicate.get('type') or '')
    result: Dict[str, Any] = {
        'id': str(predicate.get('id') or ''),
        'type': p_type,
        'expression': str(predicate.get('expression') or ''),
        'satisfied': False,
    }
    if p_type == 'manual_decision':
        status = str(predicate.get('decision_status') or '').strip()
        ref = str(predicate.get('decision_ref') or '').strip()
        result.update({
            'decision_ref': ref,
            'decision_status': status,
            'decision_owner': predicate.get('decision_owner'),
            'decided_at': predicate.get('decided_at'),
            'satisfied': status == 'approved' and bool(ref),
        })
        return result
    query = _validate_sql(str(predicate.get('query') or ''))
    threshold = predicate.get('threshold')
    operator = str(predicate.get('operator') or '')
    result.update({
        'query': query, 'operator': operator, 'threshold': threshold,
        'current_value': None,
    })
    try:
        row = conn.execute(query).fetchone()
        current = row[0] if row else None
        result['current_value'] = current
        result['satisfied'] = _compare(current, operator, threshold)
    except sqlite3.Error as exc:
        result['error'] = str(exc)
        result['satisfied'] = False
    return result


def _evaluate_gate(conn: sqlite3.Connection, gate: Mapping[str, Any],
                   root: Path, now: str) -> Dict[str, Any]:
    condition = gate.get('condition') or {}
    match = str(condition.get('match') or 'all')
    predicates = [
        _evaluate_predicate(conn, item)
        for item in (condition.get('predicates') or ())
        if isinstance(item, Mapping)
    ]
    satisfied_flags = [bool(item.get('satisfied')) for item in predicates]
    condition_met = (
        all(satisfied_flags) if match == 'all' else any(satisfied_flags)
    ) if satisfied_flags else False
    errors = [item for item in predicates if item.get('error')]
    decision_record = gate.get('decision_record')
    approved_decision = (
        isinstance(decision_record, Mapping)
        and str(decision_record.get('decision_status') or '') == 'approved')
    if condition_met:
        next_action = (
            'human_implementation_planning_required' if approved_decision
            else 'human_approval_required')
    else:
        next_action = 'register_only'
    return {
        'gate_id': str(gate.get('gate_id') or ''),
        'task_ref': str(gate.get('task_ref') or ''),
        'title': gate.get('title'),
        'owner': gate.get('owner'),
        'spec_ref': gate.get('spec_ref'),
        'stage': gate.get('stage') or 'registered',
        'condition': {'match': match, 'predicates': predicates},
        'current_values': {
            item.get('id'): item.get('current_value')
            for item in predicates if item.get('type') == 'sql_threshold'
        },
        'thresholds': {
            item.get('id'): item.get('threshold')
            for item in predicates if item.get('type') == 'sql_threshold'
        },
        'condition_met': condition_met,
        'triggered': condition_met,
        'auto_implement': False,
        'human_decision_required': True,
        'next_action': next_action,
        'decision_record': decision_record if isinstance(decision_record, Mapping)
        else None,
        'last_evaluated_at': now,
        'evidence_ref': 'trigger_gate://%s?evaluated_at=%s' % (
            gate.get('gate_id'), now),
        'evaluation_errors': [item.get('error') for item in errors],
    }


def _write_evidence(root: Path, results: Sequence[Mapping[str, Any]],
                    now: str) -> str:
    safe_stamp = now.replace(':', '').replace('-', '').replace('+0000', 'Z')
    rel = 'var/trigger_gates/evidence/%s.json' % safe_stamp
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({'evaluated_at': now, 'gates': list(results)},
                   ensure_ascii=False, indent=2, sort_keys=True),
        encoding='utf-8')
    return rel


def run_trigger_gates(
        root: Optional[Path] = None, *,
        gate_id: Optional[str] = None,
        db_path: Optional[str] = None,
        record: bool = False,
        now: Optional[str] = None,
        conn=None,
) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    config = load_trigger_config(root)
    gates = [item for item in config.get('gates') or ()
             if isinstance(item, Mapping)]
    selected = gates
    if gate_id:
        selected = [item for item in gates
                    if str(item.get('gate_id')) == str(gate_id)]
        if not selected:
            raise TriggerGateConfigError('未知 gate_id: %s' % gate_id)
    declaration_issues = _declaration_issues(root, config)
    evaluation_time = str(now or _utc_now())
    checks: List[Dict[str, Any]] = []
    results: List[Dict[str, Any]] = []
    if declaration_issues:
        checks.append(common.fail_check(
            'TG-DECLARATION', declaration_issues, reason='declaration errors'))
    else:
        checks.append(common.pass_check('TG-DECLARATION'))
        if conn is None:
            conn = _open_db(root, db_path)
            own_conn = True
        else:
            own_conn = False
        try:
            for gate in selected:
                result = _evaluate_gate(conn, gate, root, evaluation_time)
                results.append(result)
                check_id = 'TRIGGER-%s' % str(gate.get('gate_id') or '').upper()
                issues: List[Dict[str, Any]] = []
                for error in result.get('evaluation_errors') or ():
                    issues.append(_issue(
                        'TG-EVAL', check_id,
                        'predicate 查询失败: %s' % error,
                        fix_hint='修正 query/DB 表结构后重跑 trigger_gates',
                        owner=str(gate.get('owner') or 'platform-governance')))
                checks.append(
                    common.fail_check(check_id, issues, reason='evaluation error')
                    if issues else common.pass_check(check_id))
        finally:
            if own_conn:
                conn.close()
    if record and results and not declaration_issues:
        evidence_rel = _write_evidence(root, results, evaluation_time)
        for result in results:
            result['evidence_ref'] = evidence_rel
    summary_extra = {
        'gates_total': len(selected),
        'triggered': sum(1 for item in results if item.get('triggered')),
        'registered_only': sum(1 for item in results if not item.get('triggered')),
        'auto_implement': False,
        'single_owner': config.get('single_owner'),
    }
    report = common.build_report(
        TOOL, root, checks, strict=False, summary_extra=summary_extra)
    report['config_owner'] = config.get('owner')
    report['spec_ref'] = config.get('spec_ref')
    report['single_owner'] = config.get('single_owner')
    report['evaluated_at'] = evaluation_time
    report['gates'] = results
    return report


def main(argv: Optional[Sequence[str]] = None, *, conn=None) -> int:
    parser = argparse.ArgumentParser(
        description='L23 F 受控待办 trigger_gate 机器可判定评估')
    parser.add_argument('--gate', default=None, help='仅评估指定 gate_id')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径')
    parser.add_argument('--root', default='')
    parser.add_argument('--record', action='store_true',
                        help='写入证据文件 var/trigger_gates/evidence/<timestamp>.json')
    parser.add_argument('--fail-on-trigger', action='store_true',
                        help='存在已触发 gate 时返回 1（默认仍返回 0）')
    parser.add_argument('--now', default=None, help='覆盖评估时间（测试/补录）')
    parser.add_argument('--json', nargs='?', const='-', default='')
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve() if args.root else common.default_root()
        report = run_trigger_gates(
            root, gate_id=args.gate, db_path=args.db, record=args.record,
            now=args.now, conn=conn)
    except TriggerGateConfigError as exc:
        print('ERROR: trigger_gates: %s' % exc, file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print('ERROR: trigger_gates 运行异常: %s' % exc, file=sys.stderr)
        return 2
    common.emit_report(report, args.json)
    if args.json != '-':
        common.print_report_lines(report)
    code = common.report_exit_code(report)
    if code == 0 and args.fail_on_trigger and any(
            item.get('triggered') for item in report.get('gates') or ()):
        return 1
    return code


if __name__ == '__main__':
    sys.exit(main())
