# -*- coding: utf-8 -*-
"""[DTBO-03/04 2026-12-24] BO YAML 顶层 ``states`` 目录补齐与状态常量生成器。

唯一真源 = 各 BO YAML 顶层 ``states`` 目录（code / label / category / seq）。
本工具以 transitions / rules[state_transition] 的 from/to 并集为候选、
``status`` 字段 enum_values（如有）为补充，生成缺失的 states 条目草稿：

  --check      只检查缺失目录 / from-to 未落 states / 终态标注 / status 枚举对齐
  --write      仅补缺失 states 条目（不覆盖既有 label/seq/category 与业务语义）
  --write-codes 生成 meta/generated/state_codes.py（STATE_CODES / TERMINAL_STATES）
  --check-codes 只校验生成物与当前 states 目录零漂移（供 artifact_registry 使用）

用法：
  python -m meta.tools.sync_state_catalog --check [--object <id>] [--json]
  python -m meta.tools.sync_state_catalog --write [--object <id>] [--json]
  python -m meta.tools.sync_state_catalog --write-codes [--json]
退出码：0 零差异/写入成功；1 存在差异或需人工处理；2 运行异常。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core import state_machine_contract as contract
from meta.core import yaml_compat as yaml

STATE_CODES_REL = 'meta/generated/state_codes.py'

_SIMPLE_SCALAR = re.compile(r'^[A-Za-z_][A-Za-z0-9_.\-]*$')
_RESERVED_SCALARS = frozenset({
    'true', 'false', 'null', 'yes', 'no', 'on', 'off', '~',
})


def _load_docs(root: Optional[Path] = None) -> List[Dict[str, Any]]:
    schema_dir = (Path(root) / 'meta' / 'schemas') if root else (
        Path(__file__).resolve().parents[1] / 'schemas')
    documents: List[Dict[str, Any]] = []
    for path in sorted(schema_dir.glob('*.yaml'), key=lambda p: p.name):
        if path.name.startswith('_'):
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001 - 解析失败由 schema 门禁报错
            continue
        if isinstance(data, dict) and data.get('id'):
            documents.append({'id': str(data['id']), 'path': path, 'raw': data})
    return documents


def status_field_id(raw_doc: Mapping[str, Any]) -> str:
    field = contract.doc_state_field(raw_doc)
    return field or contract.DEFAULT_STATE_FIELD


def status_enum_entries(raw_doc: Mapping[str, Any],
                        state_field: Optional[str] = None) -> List[Tuple[str, str]]:
    """返回 status 字段 enum_values 的 (value, label) 列表（保序、去重）。"""
    field = state_field or status_field_id(raw_doc)
    for item in raw_doc.get('fields') or []:
        if not isinstance(item, Mapping):
            continue
        if str(item.get('id') or '') != field:
            continue
        result: List[Tuple[str, str]] = []
        seen = set()
        for entry in item.get('enum_values') or []:
            if isinstance(entry, Mapping):
                value = entry.get('value')
                if value is None:
                    continue
                code = str(value)
                label = str(entry.get('label') or code)
            else:
                code = str(entry)
                label = code
            if code in seen:
                continue
            seen.add(code)
            result.append((code, label))
        return result
    return []


def status_enum_codes(raw_doc: Mapping[str, Any],
                      state_field: Optional[str] = None) -> List[str]:
    return [code for code, _label in status_enum_entries(raw_doc, state_field)]


def _edge_pairs(raw_doc: Mapping[str, Any]) -> Tuple[List[Tuple[str, str]], List[str]]:
    """返回 (边列表[(from_state, to_state)], 顺序出现的状态码)。"""
    field = status_field_id(raw_doc)
    pairs: List[Tuple[str, str]] = []
    order: List[str] = []

    def _push(code: str) -> None:
        if code and code != '*' and code not in order:
            order.append(code)

    edges, _ = contract.normalize_transitions(raw_doc.get('transitions'))
    for edge in edges:
        if str(edge.get('state_field') or field) not in ('', field):
            continue
        for from_state in edge.get('from_states') or ():
            _push(str(from_state))
            pairs.append((str(from_state), str(edge.get('to_state') or '')))
        _push(str(edge.get('to_state') or ''))
    if not edges:
        for rule in contract.state_transition_rules(raw_doc, state_field=field):
            to_state = str(rule.get('to_state') or '')
            for from_state in rule.get('from_states') or ():
                _push(str(from_state))
                pairs.append((str(from_state), to_state))
            _push(to_state)
    return pairs, order


def candidate_states(raw_doc: Mapping[str, Any]) -> List[str]:
    """候选状态码：status 枚举顺序优先，其后追加 transitions/rules 边中出现的状态。"""
    order: List[str] = []
    for code in status_enum_codes(raw_doc):
        if code not in order:
            order.append(code)
    _pairs, edge_order = _edge_pairs(raw_doc)
    for code in edge_order:
        if code not in order:
            order.append(code)
    return order


def _outgoing_states(raw_doc: Mapping[str, Any]) -> set:
    pairs, _order = _edge_pairs(raw_doc)
    return {from_state for from_state, _to in pairs if from_state and from_state != '*'}


def _draft_item(code: str, seq: int, outgoing: set, incoming: set,
                label: str, has_edges: bool) -> Dict[str, Any]:
    if has_edges and code not in outgoing:
        category = 'terminal'
    elif has_edges and code not in incoming:
        category = 'initial'
    else:
        category = 'normal'
    return {'code': code, 'label': label or code, 'category': category, 'seq': seq}


def _draft_items(raw_doc: Mapping[str, Any], codes: Sequence[str],
                 start_seq: int = 1) -> List[Dict[str, Any]]:
    pairs, _order = _edge_pairs(raw_doc)
    has_edges = bool(pairs)
    outgoing = {from_state for from_state, _to in pairs if from_state}
    incoming = {to_state for _frm, to_state in pairs if to_state}
    labels = dict(status_enum_entries(raw_doc))
    return [
        _draft_item(code, start_seq + offset, outgoing, incoming,
                    labels.get(code, code), has_edges)
        for offset, code in enumerate(codes)
    ]


def analyze_document(record: Dict[str, Any]) -> Dict[str, Any]:
    """单对象目录差异（供 --check / --write 使用）。"""
    raw = record['raw']
    states_raw = [item for item in (raw.get('states') or []) if isinstance(item, Mapping)]
    declared = [str(item.get('code')) for item in states_raw if item.get('code')]
    candidates = candidate_states(raw)
    enum_codes = status_enum_codes(raw)
    pairs, _order = _edge_pairs(raw)
    edge_states: List[str] = []
    for from_state, to_state in pairs:
        for code in (from_state, to_state):
            if code and code != '*' and code not in edge_states:
                edge_states.append(code)

    missing_states = [code for code in candidates if code not in declared]
    from_to_unknown: List[str] = []
    if states_raw:
        from_to_unknown = [code for code in edge_states if code not in declared]
    has_edges = bool(pairs)
    outgoing = {from_state for from_state, _to in pairs if from_state}
    missing_terminal: List[str] = []
    if states_raw and has_edges:
        for item in states_raw:
            code = str(item.get('code') or '')
            category = str(item.get('category') or 'normal')
            if code and code not in outgoing and category not in ('terminal', 'system'):
                missing_terminal.append(code)
    only_states: List[str] = []
    only_enum: List[str] = []
    if states_raw and enum_codes:
        only_states = sorted(set(declared) - set(enum_codes))
        only_enum = sorted(set(enum_codes) - set(declared))
    return {
        'object': record['id'],
        'file': str(record['path']),
        'state_codes': declared,
        'candidate_states': candidates,
        'missing_states': missing_states,
        'from_to_unknown': from_to_unknown,
        'missing_terminal': missing_terminal,
        'status_enum_diff': {'only_states': only_states, 'only_enum': only_enum},
    }


def _has_diff(entry: Mapping[str, Any]) -> bool:
    diff = entry.get('status_enum_diff') or {}
    return bool(entry.get('missing_states') or entry.get('from_to_unknown')
                or entry.get('missing_terminal') or diff.get('only_states')
                or diff.get('only_enum'))


def _blocking_diff(entry: Mapping[str, Any]) -> bool:
    """必须修复的目录差异（missing_terminal 为域 owner 待确认的 warning，不阻断）。"""
    diff = entry.get('status_enum_diff') or {}
    return bool(entry.get('missing_states') or entry.get('from_to_unknown')
                or diff.get('only_states') or diff.get('only_enum'))


def _scalar(value: Any) -> str:
    text = str(value)
    if text and _SIMPLE_SCALAR.match(text) and text.lower() not in _RESERVED_SCALARS:
        return text
    return json.dumps(text, ensure_ascii=False)


def _item_lines(items: Sequence[Mapping[str, Any]], indent: str = '  ') -> List[str]:
    lines: List[str] = []
    for item in items:
        lines.append('%s- code: %s' % (indent, _scalar(item['code'])))
        lines.append('%s  label: %s' % (indent, _scalar(item.get('label') or item['code'])))
        lines.append('%s  category: %s' % (indent, item.get('category') or 'normal'))
        lines.append('%s  seq: %d' % (indent, int(item.get('seq') or 0)))
    return lines


def _find_top_level(lines: Sequence[str], key: str) -> Optional[int]:
    pattern = re.compile(r'^%s\s*:' % re.escape(key))
    for index, line in enumerate(lines):
        if pattern.match(line):
            return index
    return None


def _find_block_end(lines: Sequence[str], start: int) -> int:
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if not line.strip() or line.startswith((' ', '\t')):
            continue
        if line.startswith('#'):
            continue
        if line.startswith('-'):
            continue
        end = index
        break
    while end > start + 1:
        previous = lines[end - 1]
        if not previous.strip() or previous.startswith('#'):
            end -= 1
            continue
        break
    return end


def _insert_states_text(text: str, record: Dict[str, Any],
                        missing: Sequence[Mapping[str, Any]]) -> str:
    lines = text.splitlines()
    trailing_newline = text.endswith('\n')
    raw = record['raw']
    if not (raw.get('states') or []):
        index = _find_top_level(lines, 'transitions')
        if index is None:
            raise ValueError(
                '%s: 缺少顶层 transitions: 块，无法自动插入 states' % record['id'])
        block = ['states:'] + _item_lines(missing, indent='  ') + ['']
        new_lines = lines[:index] + block + lines[index:]
        result = '\n'.join(new_lines)
        return result + ('\n' if trailing_newline else '')
    start = _find_top_level(lines, 'states')
    if start is None:
        raise ValueError('%s: 无法定位既有 states: 块' % record['id'])
    end = _find_block_end(lines, start)
    new_lines = lines[:end] + _item_lines(missing, indent='  ') + lines[end:]
    result = '\n'.join(new_lines)
    return result + ('\n' if trailing_newline else '')


def _sync_states(root: Optional[Path], write: bool,
                 objects: Optional[Sequence[str]]) -> Dict[str, Any]:
    wanted = {str(item) for item in (objects or []) if str(item)}
    entries: List[Dict[str, Any]] = []
    errors: List[str] = []
    written: List[str] = []
    for record in _load_docs(root):
        if wanted and record['id'] not in wanted:
            continue
        raw = record['raw']
        if not raw.get('transitions') and not raw.get('states'):
            continue
        analyzed = analyze_document(record)
        if not analyzed['missing_states'] and not _blocking_diff(analyzed):
            # 仅 missing_terminal（warning）不在本工具改写既有 category
            continue
        entry = dict(analyzed)
        entry['resolved'] = False
        generated: List[Dict[str, Any]] = []
        if analyzed['missing_states']:
            declared = analyzed['state_codes']
            start_seq = (len(declared) + 1) if declared else 1
            generated = _draft_items(raw, analyzed['missing_states'], start_seq=start_seq)
            entry['generated'] = generated
        if write:
            if analyzed['from_to_unknown'] or (analyzed['status_enum_diff']['only_states']):
                errors.append(
                    '%s: 存在无法自动修复项（from_to_unknown / states 多出枚举），需人工处理'
                    % record['id'])
            elif generated:
                path = Path(record['path'])
                original = path.read_text(encoding='utf-8')
                try:
                    updated = _insert_states_text(original, record, generated)
                    path.write_text(updated, encoding='utf-8')
                    reloaded = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
                    verify = analyze_document({
                        'id': record['id'], 'path': path, 'raw': reloaded})
                    if _blocking_diff(verify):
                        errors.append('%s: --write 后仍存在目录差异' % record['id'])
                    else:
                        entry['resolved'] = True
                        written.append(record['id'])
                except Exception as exc:  # noqa: BLE001
                    errors.append('%s: --write 失败: %s' % (record['id'], exc))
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


def check(root: Optional[Path] = None,
          objects: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    wanted = {str(item) for item in (objects or []) if str(item)}
    entries: List[Dict[str, Any]] = []
    for record in _load_docs(root):
        if wanted and record['id'] not in wanted:
            continue
        raw = record['raw']
        if not raw.get('transitions') and not raw.get('states'):
            continue
        analyzed = analyze_document(record)
        if _has_diff(analyzed):
            entries.append(analyzed)
    return {
        'mode': 'check',
        'ok': not any(_blocking_diff(entry) for entry in entries),
        'objects_with_diff': len(entries),
        'entries': entries,
        'state_codes_rel': STATE_CODES_REL,
        'errors': [],
    }


def write_states(root: Optional[Path] = None,
                 objects: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    return _sync_states(root, True, objects)


def _quoted(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _tuple_literal(values: Sequence[str]) -> str:
    items = [_quoted(value) for value in values]
    if not items:
        return '()'
    if len(items) == 1:
        return '(%s,)' % items[0]
    return '(%s)' % ', '.join(items)


def render_state_codes(root: Optional[Path] = None) -> str:
    """按当前 schema states 目录重算 meta/generated/state_codes.py 文本。"""
    state_codes: Dict[str, List[str]] = {}
    terminal_states: Dict[str, List[str]] = {}
    for record in _load_docs(root):
        raw = record['raw']
        items = [item for item in (raw.get('states') or []) if isinstance(item, Mapping)]
        if not items:
            continue
        codes: List[str] = []
        terminals: List[str] = []
        for item in items:
            code = str(item.get('code') or '')
            if not code or code in codes:
                continue
            codes.append(code)
            if str(item.get('category') or '') == 'terminal':
                terminals.append(code)
        state_codes[record['id']] = codes
        terminal_states[record['id']] = terminals

    lines: List[str] = [
        '# -*- coding: utf-8 -*-',
        '"""由 meta.tools.sync_state_catalog --write-codes 生成，勿手改。',
        '',
        '真源：meta/schemas/*.yaml 顶层 ``states`` 目录（code 顺序 / category=terminal）。',
        '"""',
        'from' + ' __future__ import annotations',
        '',
        'from' + ' typing import Dict, Tuple',
        '',
        'STATE_CODES: Dict[str, Tuple[str, ...]] = {',
    ]
    for object_id in sorted(state_codes):
        lines.append('    %s: %s,' % (_quoted(object_id), _tuple_literal(state_codes[object_id])))
    lines.append('}')
    lines.append('')
    lines.append('TERMINAL_STATES: Dict[str, Tuple[str, ...]] = {')
    for object_id in sorted(terminal_states):
        lines.append('    %s: %s,' % (_quoted(object_id), _tuple_literal(terminal_states[object_id])))
    lines.append('}')
    lines.append('')
    lines.append('')
    lines.append('def states_of(obj_id: str) -> Tuple[str, ...]:')
    lines.append('    """返回对象 states 目录声明的状态码（声明顺序；未声明返回空元组）。"""')
    lines.append('    return STATE_CODES.get(str(obj_id), ())')
    lines.append('')
    lines.append('')
    lines.append('def terminal_states_of(obj_id: str) -> Tuple[str, ...]:')
    lines.append('    """返回对象 states 目录中 category=terminal 的状态码元组。"""')
    lines.append('    return TERMINAL_STATES.get(str(obj_id), ())')
    lines.append('')
    return '\n'.join(lines)


def state_codes_drift(root: Optional[Path] = None) -> Tuple[bool, str]:
    """返回 (是否漂移, 期望文本)；生成物缺失视为漂移。"""
    expected = render_state_codes(root)
    base = Path(root) if root else Path(__file__).resolve().parents[2]
    path = base / STATE_CODES_REL
    if not path.exists():
        return True, expected
    return path.read_text(encoding='utf-8') != expected, expected


def write_codes(root: Optional[Path] = None) -> Dict[str, Any]:
    base = Path(root) if root else Path(__file__).resolve().parents[2]
    path = base / STATE_CODES_REL
    expected = render_state_codes(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(expected, encoding='utf-8')
    drift, _ = state_codes_drift(root)
    return {
        'mode': 'write-codes',
        'ok': not drift,
        'file': STATE_CODES_REL,
        'written': STATE_CODES_REL,
        'objects': expected.count(': ('),
        'errors': [] if not drift else ['state_codes 回读漂移'],
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='states 目录同步与状态常量生成器')
    parser.add_argument('--root', default='', help='仓库根目录（默认当前仓库）')
    parser.add_argument('--check', action='store_true', help='只检查差异（默认）')
    parser.add_argument('--write', action='store_true', help='补齐缺失 states 条目')
    parser.add_argument('--write-codes', action='store_true', help='生成状态常量文件')
    parser.add_argument('--check-codes', action='store_true', help='只校验生成常量零漂移')
    parser.add_argument('--object', action='append', default=[], help='限定对象 id（可重复）')
    parser.add_argument('--json', nargs='?', const='-', default='', help='JSON 输出到文件或 stdout')
    args = parser.parse_args(argv)
    modes = [flag for flag in (
        args.check, args.write, args.write_codes, args.check_codes) if flag]
    if len(modes) > 1:
        print('--check / --write / --write-codes / --check-codes 只能选一个',
              file=sys.stderr)
        return 2
    root = Path(args.root).resolve() if args.root else None
    try:
        if args.check_codes:
            drift, _expected = state_codes_drift(root)
            result = {
                'mode': 'check-codes', 'ok': not drift,
                'file': STATE_CODES_REL,
                'errors': ['state_codes 生成物缺失或漂移'] if drift else [],
            }
        elif args.write_codes:
            result = write_codes(root)
        elif args.write:
            result = write_states(root, args.object)
        else:
            result = check(root, args.object)
    except Exception as exc:  # noqa: BLE001
        print('sync_state_catalog 运行异常: %s' % exc, file=sys.stderr)
        return 2
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.json:
        if args.json == '-':
            print(text)
        else:
            Path(args.json).write_text(text + '\n', encoding='utf-8')
    else:
        if result['ok']:
            print('sync_state_catalog: 零差异 (%s)' % result['mode'])
        else:
            for entry in result.get('entries') or []:
                print('[%s] %s missing_states=%s from_to_unknown=%s missing_terminal=%s enum_diff=%s' % (
                    result['mode'], entry.get('object'),
                    entry.get('missing_states'), entry.get('from_to_unknown'),
                    entry.get('missing_terminal'), entry.get('status_enum_diff')))
            for error in result.get('errors') or []:
                print('ERROR: %s' % error, file=sys.stderr)
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
