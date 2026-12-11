# -*- coding: utf-8 -*-
"""[P4-3 2026-11-23] 状态迁移一致性测试生成器（spec-bo-generalization-p4 §5 G6）。

「元数据即测试」：不靠人写用例，直接按 YAML `transitions:` 生成两类用例：

  · 成功边 —— 每条声明边在 from 状态下执行 action，dry_run 必须得到声明的 to；
  · 非边   —— 状态枚举 × 动作集合中未声明的组合，必须被拒绝
              （E_TRANSITION_NOT_ALLOWED）。

用法::

    python -m meta.tools.transition_conformance
    python -m meta.tools.transition_conformance --object sales_order --json

默认对全部声明了 transitions 的对象运行；退出码 1 表示存在不一致。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

# [TEST-EFF 2026-12-11] C 实现 libyaml：默认对全部声明 transitions 的对象逐个解析。
from meta.core import yaml_compat as yaml

from meta.core import concurrency_policy
from meta.core.state_action import apply_state
from meta.core.transition_engine import SCHEMA_DIR, Transition, load_transitions
from meta.core.transition_service import TransitionConflict

#: 非边被拒绝时的期望错误码
EXPECTED_REJECT_CODE = 'E_TRANSITION_NOT_ALLOWED'

#: 一致性测试使用的内存表名（不进入任何真实库）
TABLE = 'conformance_demo'


def _status_values(schema_dir: Path) -> Dict[str, List[str]]:
    """读取 `meta/schemas` 中 status 枚举，供生成非边用例。"""
    result: Dict[str, List[str]] = {}
    for path in sorted(Path(schema_dir).glob('*.yaml'), key=lambda p: p.name):
        if path.name.startswith('_'):
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001 - 解析失败由 schema 检查负责
            continue
        if not isinstance(data, dict) or not data.get('id'):
            continue
        for field in data.get('fields') or []:
            if isinstance(field, dict) and field.get('id') == 'status':
                values = [
                    str(item.get('value'))
                    for item in (field.get('enum_values') or [])
                    if isinstance(item, dict) and item.get('value') not in (None, '')
                ]
                if values:
                    result[str(data['id'])] = values
                break
    return result


def _seed_value(condition: Dict[str, Any]) -> Any:
    """为 gate 条件造一个满足值（成功边不应被门控挡住）。"""
    op = condition['op']
    value = condition['value']
    if op == 'is_null':
        return None
    if op == 'not_null':
        return 'conformance'
    if op == 'in':
        return (value or ['conformance'])[0]
    if op == 'not_in':
        forbidden = set(value or ())
        return next((item for item in ('conformance', 'x', 'draft')
                     if item not in forbidden), 'conformance')
    return value


def _needed_columns(transition: Transition,
                    object_type: Optional[str] = None) -> Dict[str, Any]:
    """成功边执行所需的列与种子值（含 applies_when 判别字段 / 版本列）。"""
    seeds: Dict[str, Any] = {}
    for condition in transition.gate:
        seeds[condition['field']] = _seed_value(condition)
    # [P4-5c] 变体：构造满足谓词的最小记录，确保成功边命中该变体
    for condition in transition.applies_when:
        seeds[condition['field']] = _seed_value(condition)
    for item in transition.determinations:
        for name in item['inputs']:
            seeds.setdefault(name, 1)
    for condition in transition.validations:
        seeds.setdefault(condition['field'], 1)
    # [P4-5a] 并发策略启用的对象：状态动作会读取版本列，内存表必须有该列
    policy = concurrency_policy.get_policy(object_type) if object_type else None
    if policy and policy.enabled:
        seeds.setdefault(policy.field, 1)
    seeds['updated_at'] = '2026-01-01 00:00:00'
    return seeds


def _open_table(seeds: Dict[str, Any]) -> sqlite3.Connection:
    connection = sqlite3.connect(':memory:')
    columns = ['id INTEGER PRIMARY KEY', 'status TEXT', 'updated_at TEXT']
    columns.extend('{0} TEXT'.format(name) for name in seeds if name != 'updated_at')
    connection.execute('CREATE TABLE {0} ({1})'.format(TABLE, ', '.join(columns)))
    return connection


def _predicate_seeds(transitions: Sequence[Transition],
                     value: str = '__conformance_miss__') -> Dict[str, Any]:
    """[P4-5c] 非边用例需要谓词列存在但不命中任何变体。"""
    seeds: Dict[str, Any] = {}
    for transition in transitions:
        for condition in transition.applies_when:
            seeds.setdefault(condition['field'], value)
    return seeds


def _seed_row(connection: sqlite3.Connection, from_state: str,
              seeds: Dict[str, Any]) -> None:
    data = {'id': 1, 'status': from_state, 'updated_at': seeds.get('updated_at')}
    data.update({key: value for key, value in seeds.items() if key != 'updated_at'})
    names = list(data)
    connection.execute(
        'INSERT INTO {0} ({1}) VALUES ({2})'.format(
            TABLE, ', '.join(names), ', '.join('?' for _ in names)),
        [data[name] for name in names])


def build_cases(object_id: str, transitions: Sequence[Transition],
                status_values: Optional[Iterable[str]] = None
                ) -> Dict[str, List[Dict[str, Any]]]:
    """按声明生成成功边 / 非边用例（纯数据，便于测试与 JSON 输出）。"""
    success: List[Dict[str, Any]] = []
    for transition in transitions:
        for from_state in transition.from_states:
            success.append({
                'object_type': object_id,
                'action': transition.action,
                'from_state': from_state,
                'to_state': transition.to_state,
                'transition': transition,
            })

    reject: List[Dict[str, Any]] = []
    values = list(status_values or ())
    if values:
        actions = sorted({transition.action for transition in transitions})
        declared = {(transition.action, state)
                    for transition in transitions
                    for state in transition.from_states}
        for state in values:
            for action in actions:
                if (action, state) not in declared:
                    reject.append({
                        'object_type': object_id,
                        'action': action,
                        'from_state': state,
                    })
    return {'success': success, 'reject': reject}


def run_success_case(case: Dict[str, Any],
                     transitions: Sequence[Transition]) -> List[str]:
    """执行一条成功边；返回问题列表（空 = 通过）。"""
    transition = case['transition']
    seeds = _needed_columns(transition, case['object_type'])
    connection = _open_table(seeds)
    try:
        _seed_row(connection, case['from_state'], seeds)
        reason = (transition.reason_codes[0]
                  if transition.reason_codes else 'CONFORMANCE')
        try:
            plan = apply_state(
                connection, case['object_type'], TABLE, case['action'], 1,
                dry_run=True, reason_code=reason, transitions=transitions)
        except TransitionConflict as exc:
            return ['声明边被拒绝: {0} --{1}--> {2}（{3}: {4}）'.format(
                case['from_state'], case['action'], case['to_state'],
                exc.code, exc)]
        problems = []
        if plan.get('to_state') != case['to_state']:
            problems.append('声明目标 {0} 与实际 {1} 不一致'.format(
                case['to_state'], plan.get('to_state')))
        status = connection.execute(
            'SELECT status FROM {0} WHERE id = 1'.format(TABLE)).fetchone()[0]
        if status != case['from_state']:
            problems.append('dry_run 修改了状态: {0} → {1}'.format(
                case['from_state'], status))
        return problems
    finally:
        connection.close()


def _case_seeds(object_type: str,
                transitions: Sequence[Transition]) -> Dict[str, Any]:
    """非边用例所需列：谓词列（不命中）+ 版本列（并发策略启用时）。"""
    seeds = _predicate_seeds(transitions)
    policy = concurrency_policy.get_policy(object_type)
    if policy and policy.enabled:
        seeds.setdefault(policy.field, 1)
    return seeds


def run_reject_case(case: Dict[str, Any],
                    transitions: Sequence[Transition]) -> List[str]:
    """执行一条非边；必须被拒绝（变体对象用谓词外的值构造记录）。"""
    seeds = _case_seeds(case['object_type'], transitions)
    connection = _open_table(seeds)
    try:
        _seed_row(connection, case['from_state'], seeds)
        try:
            apply_state(connection, case['object_type'], TABLE, case['action'], 1,
                        dry_run=True, transitions=transitions)
        except TransitionConflict as exc:
            if exc.code != EXPECTED_REJECT_CODE:
                return ['非边拒绝错误码异常: {0}（期望 {1}）'.format(
                    exc.code, EXPECTED_REJECT_CODE)]
            return []
        return ['非法组合未被拒绝: {0} --{1}-->'.format(
            case['from_state'], case['action'])]
    finally:
        connection.close()


def run_object(object_id: str, transitions: Sequence[Transition],
               status_values: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """对单个对象跑全部生成用例，返回统计与失败明细。"""
    cases = build_cases(object_id, transitions, status_values)
    failures: List[str] = []
    for case in cases['success']:
        failures.extend(run_success_case(case, transitions))
    for case in cases['reject']:
        failures.extend(run_reject_case(case, transitions))
    return {
        'object': object_id,
        'success_cases': len(cases['success']),
        'reject_cases': len(cases['reject']),
        'failures': failures,
    }


def run_all(object_ids: Optional[Iterable[str]] = None, *,
            schema_dir: Optional[Path] = None) -> Dict[str, Any]:
    """对全部（或指定）对象运行一致性测试。"""
    base = Path(schema_dir) if schema_dir else SCHEMA_DIR
    declared = load_transitions(base)
    status_values = _status_values(base)
    selected = sorted(declared) if not object_ids else list(object_ids)

    results: List[Dict[str, Any]] = []
    for object_id in selected:
        transitions = declared.get(object_id) or []
        if not transitions:
            results.append({'object': object_id, 'success_cases': 0,
                            'reject_cases': 0,
                            'failures': ['对象未声明 transitions']})
            continue
        results.append(run_object(object_id, transitions,
                                  status_values.get(object_id)))
    failures = [item for item in results if item['failures']]
    return {
        'objects': len(results),
        'success_cases': sum(item['success_cases'] for item in results),
        'reject_cases': sum(item['reject_cases'] for item in results),
        'failed_objects': len(failures),
        'results': results,
    }


def _parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='按 transitions 声明生成并运行一致性用例')
    parser.add_argument('--object', action='append', default=None,
                        help='只校验指定对象（可重复）')
    parser.add_argument('--schema-dir', default=None, help='对象 YAML 目录（测试用）')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = _parse_args(argv)
    summary = run_all(args.object,
                      schema_dir=Path(args.schema_dir) if args.schema_dir else None)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for item in summary['results']:
            mark = 'OK' if not item['failures'] else 'FAIL'
            print('[{0}] {1}: 成功边 {2}，非边 {3}'.format(
                mark, item['object'], item['success_cases'],
                item['reject_cases']))
            for failure in item['failures']:
                print('       {0}'.format(failure))
        print('对象 {0} 个；成功边 {1}；非边 {2}；失败对象 {3}'.format(
            summary['objects'], summary['success_cases'],
            summary['reject_cases'], summary['failed_objects']))
    return 1 if summary['failed_objects'] else 0


if __name__ == '__main__':
    sys.exit(main())
