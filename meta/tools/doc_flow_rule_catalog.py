# -*- coding: utf-8 -*-
"""[DTBO-06 2026-12-24] 转单规则目录 → 生成常量（meta/generated/doc_flow_rules.py）。

唯一真源 = ``meta/config/doc_flow_rules/*.yaml``（经 doc_conversion_contract 校验
归一）。本工具生成规则 ID 常量 / 定义快照 / 目录摘要，并校验：

- 生成物与源目录零漂移；
- schema 内 ``rule_id`` / ``rule_ids`` 引用（档位 edges、face args 等）全部
  存在于规则目录（防悬空引用）。

用法：
  python -m meta.tools.doc_flow_rule_catalog --check [--root .] [--json]
  python -m meta.tools.doc_flow_rule_catalog --write [--root .] [--json]
退出码：0 通过/生成成功；1 漂移或悬空引用；2 运行异常。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core import yaml_compat as yaml
from meta.core.doc_conversion_contract import load_declared_rule_catalog

RULES_REL = 'meta/generated/doc_flow_rules.py'
CATALOG_DIR_REL = 'meta/config/doc_flow_rules'
SCHEMA_DIR_REL = 'meta/schemas'


def _repo_root(root: Any = None) -> Path:
    if root:
        return Path(root)
    return Path(__file__).resolve().parents[2]


def _catalog_path(root: Any = None) -> Path:
    return _repo_root(root) / CATALOG_DIR_REL


def load_rules(root: Any = None) -> List[Dict[str, Any]]:
    """加载并排序声明规则（按 rule_id 稳定排序）。"""
    rules = load_declared_rule_catalog(_catalog_path(root))
    return sorted(rules, key=lambda item: str(item.get('rule_id') or ''))


def catalog_digest(rules: Sequence[Mapping[str, Any]]) -> str:
    canonical = json.dumps(
        list(rules), ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


_CONST_NAME_RE = re.compile(r'[^A-Za-z0-9]+')


def constant_name(rule_id: str) -> str:
    token = _CONST_NAME_RE.sub('_', str(rule_id)).upper().strip('_')
    if not token or token[0].isdigit():
        token = '_' + token
    return 'RULE_ID_' + token


def _literal(value: Any, indent: int = 0) -> str:
    pad = '    ' * indent
    inner = '    ' * (indent + 1)
    if value is None:
        return 'None'
    if isinstance(value, bool):
        return 'True' if value else 'False'
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, Mapping):
        if not value:
            return '{}'
        items = []
        for key in sorted(value, key=str):
            items.append('%s%s: %s' % (
                inner, json.dumps(str(key), ensure_ascii=False),
                _literal(value[key], indent + 1)))
        return '{\n%s\n%s}' % (',\n'.join(items), pad)
    if isinstance(value, (list, tuple)):
        if not value:
            return '[]'
        items = [inner + _literal(item, indent + 1) for item in value]
        return '[\n%s\n%s]' % (',\n'.join(items), pad)
    return json.dumps(str(value), ensure_ascii=False)


def render_rules_file(root: Any = None) -> str:
    """按规则目录重算生成的常量模块文本。"""
    rules = load_rules(root)
    digest = catalog_digest(rules)
    lines: List[str] = [
        '# -*- coding: utf-8 -*-',
        '"""由 meta.tools.doc_flow_rule_catalog --write 生成，勿手改。',
        '',
        '真源：meta/config/doc_flow_rules/*.yaml（经 doc_conversion_contract 归一校验）。',
        '"""',
        'from' + ' __future__ import annotations',
        '',
        'import copy',
        'from' + ' typing import Any, Dict, FrozenSet',
        '',
        "CATALOG_DIGEST = %s" % json.dumps(digest, ensure_ascii=False),
        '',
    ]
    for rule in rules:
        rule_id = str(rule.get('rule_id') or '')
        lines.append('%s = %s' % (constant_name(rule_id), json.dumps(rule_id, ensure_ascii=False)))
    lines.append('')
    ids_literal = _literal(sorted(str(rule.get('rule_id') or '') for rule in rules), 0)
    lines.append('RULE_IDS: FrozenSet[str] = frozenset(%s)' % ids_literal)
    lines.append('')
    lines.append('RULE_DEFINITIONS: Dict[str, Dict[str, Any]] = {')
    for rule in rules:
        rule_id = str(rule.get('rule_id') or '')
        lines.append('    %s: %s,' % (
            json.dumps(rule_id, ensure_ascii=False), _literal(dict(rule), 1)))
    lines.append('}')
    lines.append('')
    lines.append('')
    lines.append('def get_rule(rule_id: str) -> Dict[str, Any]:')
    lines.append('    """按 rule_id 取规范化规则定义（返回深拷贝；未登记抛 KeyError）。"""')
    lines.append('    key = str(rule_id)')
    lines.append('    if key not in RULE_DEFINITIONS:')
    lines.append('        raise KeyError("未登记的转单规则: %s" % rule_id)')
    lines.append('    return copy.deepcopy(RULE_DEFINITIONS[key])')
    lines.append('')
    return '\n'.join(lines)


def rules_drift(root: Any = None) -> Tuple[bool, str, List[str]]:
    """返回 (是否漂移, 期望文本, 计算得到的 rule_id 列表)。"""
    rules = load_rules(root)
    expected = render_rules_file(root)
    path = _repo_root(root) / RULES_REL
    if not path.exists():
        return True, expected, [str(r.get('rule_id') or '') for r in rules]
    actual = path.read_text(encoding='utf-8')
    return actual != expected, expected, [str(r.get('rule_id') or '') for r in rules]


def _collect_rule_refs(node: Any, path: str, out: List[Tuple[str, str]]) -> None:
    if isinstance(node, Mapping):
        for key, value in node.items():
            child = '%s.%s' % (path, key) if path else str(key)
            if key in ('rule_id', 'rule_ids'):
                if isinstance(value, str) and value:
                    out.append((child, value))
                elif isinstance(value, (list, tuple)):
                    for index, item in enumerate(value):
                        if isinstance(item, str) and item:
                            out.append(('%s[%d]' % (child, index), item))
                continue
            _collect_rule_refs(value, child, out)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _collect_rule_refs(item, '%s[%d]' % (path, index), out)


def schema_rule_refs(root: Any = None,
                     known_rule_ids: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    """扫描 schema 内 rule_id/rule_ids 引用，返回不在目录中的悬空项。"""
    known = set(known_rule_ids or [str(r.get('rule_id') or '') for r in load_rules(root)])
    schema_dir = _repo_root(root) / SCHEMA_DIR_REL
    unknown: List[Dict[str, Any]] = []
    if not schema_dir.is_dir():
        return unknown
    for path in sorted(schema_dir.glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        try:
            raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(raw, Mapping) or not raw.get('id'):
            continue
        refs: List[Tuple[str, str]] = []
        _collect_rule_refs(raw, '', refs)
        for ref_path, rule_id in refs:
            if rule_id not in known:
                unknown.append({
                    'file': 'meta/schemas/%s' % path.name,
                    'object': str(raw.get('id')),
                    'path': ref_path,
                    'rule_id': rule_id,
                })
    return unknown


def check(root: Any = None) -> Dict[str, Any]:
    drift, _expected, rule_ids = rules_drift(root)
    unknown_refs = schema_rule_refs(root, rule_ids)
    errors: List[str] = []
    if drift:
        errors.append('%s 与规则目录重算结果不一致（缺失或漂移）' % RULES_REL)
    for item in unknown_refs:
        errors.append(
            '%s %s: %s 引用未登记 rule_id=%r' % (
                item['file'], item['object'], item['path'], item['rule_id']))
    return {
        'mode': 'check',
        'ok': not errors,
        'rule_count': len(rule_ids),
        'drift': drift,
        'unknown_refs': unknown_refs,
        'errors': errors,
    }


def write(root: Any = None) -> Dict[str, Any]:
    path = _repo_root(root) / RULES_REL
    expected = render_rules_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(expected, encoding='utf-8')
    drift, _text, rule_ids = rules_drift(root)
    return {
        'mode': 'write',
        'ok': not drift,
        'file': RULES_REL,
        'rule_count': len(rule_ids),
        'errors': [] if not drift else ['生成物回读漂移'],
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='转单规则目录生成/校验器')
    parser.add_argument('--root', default='', help='仓库根目录（默认当前仓库）')
    parser.add_argument('--check', action='store_true', help='只校验生成物与引用（默认）')
    parser.add_argument('--write', action='store_true', help='生成 meta/generated/doc_flow_rules.py')
    parser.add_argument('--json', nargs='?', const='-', default='', help='JSON 输出到文件或 stdout')
    args = parser.parse_args(argv)
    if args.check and args.write:
        print('--check 与 --write 只能选一个', file=sys.stderr)
        return 2
    root = Path(args.root).resolve() if args.root else None
    try:
        result = write(root) if args.write else check(root)
    except Exception as exc:  # noqa: BLE001
        print('doc_flow_rule_catalog 运行异常: %s' % exc, file=sys.stderr)
        return 2
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.json:
        if args.json == '-':
            print(text)
        else:
            Path(args.json).write_text(text + '\n', encoding='utf-8')
    else:
        if result['ok']:
            print('doc_flow_rule_catalog: OK (%s, rules=%d)' % (
                result['mode'], result.get('rule_count', 0)))
        else:
            for error in result.get('errors') or []:
                print('ERROR: %s' % error, file=sys.stderr)
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
