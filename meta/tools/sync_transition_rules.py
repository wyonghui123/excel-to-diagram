# -*- coding: utf-8 -*-
"""[DTBO-01 2026-12-24] 由 BO YAML 顶层 transitions 机械派生 rules[state_transition]。

唯一动作级真源 = transitions；rules[type=state_transition] 仅保留展示/触发字段
（id/name/triggers/ui_hints）与派生边字段（from_states/to_state/state_field/
action_ref）。本工具只增补缺失边（--write），不触碰其它声明与注释。

用法：
  python -m meta.tools.sync_transition_rules --check [--object <id>] [--tracked-only] [--json]
  python -m meta.tools.sync_transition_rules --write [--object <id>] [--tracked-only] [--json]
退出码：0 零差异/写入成功；1 存在差异或需人工处理；2 运行异常。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from meta.core import yaml_compat as yaml
from meta.core import state_machine_contract as contract
from meta.core.transition_engine import SCHEMA_DIR


def _tracked_schema_names(root: Optional[Path]) -> Optional[set]:
    """返回 git 索引中的 meta/schemas 文件名集合；非 git/异常返回 None（不过滤）。"""
    base = Path(root) if root else SCHEMA_DIR.parents[1]
    if not base.is_dir():
        return None
    import subprocess

    try:
        proc = subprocess.run(
            ['git', '-C', str(base), 'ls-files', 'meta/schemas'],
            capture_output=True, text=True, timeout=30)
    except Exception:  # noqa: BLE001 - 非 git 环境降级为不过滤
        return None
    if proc.returncode != 0:
        return None
    return {
        Path(line.strip()).name for line in proc.stdout.splitlines()
        if line.strip().endswith(('.yaml', '.yml'))
    }


def _load_docs(root: Optional[Path] = None, *,
               tracked_only: bool = False) -> List[Dict[str, Any]]:
    schema_dir = (Path(root) / 'meta' / 'schemas') if root else SCHEMA_DIR
    tracked = _tracked_schema_names(root) if tracked_only else None
    documents: List[Dict[str, Any]] = []
    for path in sorted(schema_dir.glob('*.yaml'), key=lambda p: p.name):
        if path.name.startswith('_'):
            continue
        if tracked is not None and path.name not in tracked:
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001 - 解析失败由 schema 门禁报错
            continue
        if isinstance(data, dict) and data.get('id'):
            documents.append({'id': str(data['id']), 'path': path, 'raw': data})
    return documents


def _rule_id_for_edge(obj_id: str, action: str) -> str:
    if obj_id and action.startswith(obj_id + '_'):
        return action
    return '%s_%s' % (action, obj_id) if obj_id else action


def build_rule_for_edge(obj_id: str, edge: Dict[str, Any]) -> Dict[str, Any]:
    """由派生边生成一条完整 rules[state_transition] 声明（确定性顺序）。"""
    action = str(edge.get('action') or '')
    to_state = str(edge.get('to_state') or '')
    from_states = [str(state) for state in (edge.get('from_states') or [])]
    action_ref = str(edge.get('action_ref') or '')
    return {
        'id': _rule_id_for_edge(obj_id, action),
        'name': '%s → %s' % (action, to_state),
        'type': 'state_transition',
        'action_ref': action_ref,
        'state_field': str(edge.get('state_field') or contract.DEFAULT_STATE_FIELD),
        'from_states': from_states,
        'to_state': to_state,
        'triggers': ['before_update'],
        'ui_hints': {'label': action},
    }


def _insert_rules_into_text(text: str, rules: Sequence[Dict[str, Any]],
                            source_label: str = '<schema>') -> str:
    """在顶层 rules: 块末尾插入规则文本（保留既有注释与格式）。"""
    lines = text.splitlines()
    rules_index = None
    for index, line in enumerate(lines):
        if line.rstrip() == 'rules:' or line.startswith('rules:'):
            rules_index = index
            break
    if rules_index is None:
        raise ValueError('%s: 未找到顶层 rules: 块，无法 --write 插入派生规则' % source_label)
    insert_at = len(lines)
    for index in range(rules_index + 1, len(lines)):
        line = lines[index]
        if line and not line[0].isspace() and not line.startswith('#'):
            insert_at = index
            break
    # 回退到块尾：跳过分隔空行与属于下一节（顶格注释）的注释行
    while insert_at > rules_index + 1:
        previous = lines[insert_at - 1]
        if not previous.strip():
            insert_at -= 1
            continue
        if previous.startswith('#'):
            insert_at -= 1
            continue
        break
    import yaml as _yaml_dump

    snippet = _yaml_dump.safe_dump(list(rules), allow_unicode=True, sort_keys=False,
                                   default_flow_style=False).rstrip('\n')
    indented = ['  ' + item for item in snippet.splitlines()]
    new_lines = lines[:insert_at] + indented + lines[insert_at:]
    return '\n'.join(new_lines) + ('\n' if text.endswith('\n') else '')


def sync(root: Optional[Path] = None, *, write: bool = False,
         objects: Optional[Sequence[str]] = None,
         tracked_only: bool = False) -> Dict[str, Any]:
    wanted = {str(item) for item in (objects or []) if str(item)}
    docs = _load_docs(root, tracked_only=tracked_only)
    entries: List[Dict[str, Any]] = []
    errors: List[str] = []
    written: List[str] = []
    for record in docs:
        obj_id = record['id']
        if wanted and obj_id not in wanted:
            continue
        raw = record['raw']
        if not raw.get('transitions') and not contract.state_transition_rules(raw):
            continue
        comparison = contract.compare_rule_edges(obj_id, raw)
        legacy_only = bool(comparison.get('legacy_rules_only'))
        if not (comparison['missing'] or comparison['extra']
                or comparison['edge_changed'] or legacy_only):
            continue
        entry: Dict[str, Any] = {
            'object': obj_id,
            'file': str(record['path']),
            'missing': comparison['missing'],
            'extra': comparison['extra'],
            'edge_changed': comparison['edge_changed'],
            'legacy_rules_only': legacy_only,
            'resolved': False,
        }
        generated = [build_rule_for_edge(obj_id, edge) for edge in comparison['missing']]
        entry['generated'] = [rule['id'] for rule in generated]
        if write:
            if comparison['extra'] or comparison['edge_changed'] or legacy_only:
                errors.append('%s: 存在无法自动修复项（extra/edge_changed/legacy_rules_only），需人工处理' % obj_id)
            elif generated:
                path = Path(record['path'])
                original = path.read_text(encoding='utf-8')
                updated = _insert_rules_into_text(original, generated, source_label=str(path))
                path.write_text(updated, encoding='utf-8')
                # 写后回读验证零差异（L5：写入后验证副作用）
                try:
                    reloaded = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
                    verify = contract.compare_rule_edges(obj_id, reloaded)
                    if verify['missing'] or verify['extra'] or verify['edge_changed']:
                        errors.append('%s: --write 后仍存在派生差异' % obj_id)
                    else:
                        entry['resolved'] = True
                        written.append(obj_id)
                except Exception as exc:  # noqa: BLE001
                    errors.append('%s: --write 回读校验失败: %s' % (obj_id, exc))
        entries.append(entry)
    unresolved = [entry for entry in entries if not entry.get('resolved')]
    return {
        'mode': 'write' if write else 'check',
        'ok': not errors and not unresolved,
        'objects_with_diff': len(entries),
        'written': written,
        'errors': errors,
        'entries': entries,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='transitions → rules[state_transition] 派生同步器')
    parser.add_argument('--root', default='', help='仓库根目录（默认当前仓库）')
    parser.add_argument('--check', action='store_true', help='只检查差异（默认）')
    parser.add_argument('--write', action='store_true', help='补齐缺失派生规则')
    parser.add_argument('--object', action='append', default=[], help='限定对象 id（可重复）')
    parser.add_argument('--tracked-only', action='store_true',
                        help='只扫描 git 索引内的 schema 文件（忽略未跟踪文件）')
    parser.add_argument('--json', nargs='?', const='-', default='', help='JSON 输出到文件或 stdout')
    args = parser.parse_args(argv)
    if args.check and args.write:
        print('--check 与 --write 不能同时使用', file=sys.stderr)
        return 2
    root = Path(args.root).resolve() if args.root else None
    try:
        result = sync(root, write=args.write, objects=args.object,
                      tracked_only=args.tracked_only)
    except Exception as exc:  # noqa: BLE001
        print('sync_transition_rules 运行异常: %s' % exc, file=sys.stderr)
        return 2
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json:
        if args.json == '-':
            print(text)
        else:
            Path(args.json).write_text(text + '\n', encoding='utf-8')
    else:
        if result['ok']:
            print('sync_transition_rules: 零差异 (%s)' % result['mode'])
        else:
            for entry in result['entries']:
                print('[%s] %s  missing=%d extra=%d changed=%d legacy_only=%s' % (
                    result['mode'], entry['object'], len(entry['missing']),
                    len(entry['extra']), len(entry['edge_changed']),
                    entry['legacy_rules_only']))
            for error in result['errors']:
                print('ERROR: %s' % error, file=sys.stderr)
    if result['ok']:
        return 0
    return 1 if result['entries'] or result['errors'] else 0


if __name__ == '__main__':
    sys.exit(main())
