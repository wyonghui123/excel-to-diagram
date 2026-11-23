# -*- coding: utf-8 -*-
"""声明面只读审计（TP-05 前置）。

用途：在新增「未知键 / 悬空引用」闸门之前，先实测扫描 `meta/schemas/*.yaml`，
拿到真实在用的顶层键与嵌套键清单，避免凭记忆维护白名单导致大面积误报。

用法：

    python scripts/audit_declaration.py
    python scripts/audit_declaration.py --json .runtime/declaration_audit.json
    python scripts/audit_declaration.py --fail-on-new

输出：JSON（stdout 或文件），只读，不写库、不改任何 schema。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from meta.core import yaml_compat as yaml  # noqa: E402

SCHEMA_DIR = _ROOT / 'meta' / 'schemas'

#: 需要单独统计嵌套键的声明块（值形状决定统计口径）。
NESTED_BLOCKS = ('document', 'seeds', 'doc_effect', 'doc_flow', 'ui_view_config')


def _iter_yaml_files(directory: Path) -> Iterable[Path]:
    for path in sorted(directory.glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        yield path


def _add_keys(target: Dict[str, Dict[str, Any]], source: str, keys: Iterable[Any]) -> None:
    for key in keys:
        name = str(key)
        bucket = target.setdefault(name, {'count': 0, 'files': []})
        bucket['count'] += 1
        if source not in bucket['files']:
            bucket['files'].append(source)


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def audit(directory: Path = SCHEMA_DIR) -> Dict[str, Any]:
    top_level: Dict[str, Dict[str, Any]] = {}
    nested: Dict[str, Dict[str, Dict[str, Any]]] = {
        block: {} for block in NESTED_BLOCKS
    }
    nested['states_item'] = {}
    nested['seeds.type_item'] = {}
    nested['doc_effect.posting'] = {}
    nested['doc_effect.faces_item'] = {}
    nested['doc_effect.reversal'] = {}

    object_files: List[str] = []
    non_object_files: List[str] = []
    parse_errors: List[Dict[str, str]] = []
    seeds_files: List[str] = []
    doc_flow_pools: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {'pools': [], 'files': []})
    document_refs: List[Dict[str, Any]] = []
    posting_primitives: Dict[str, Dict[str, Any]] = {}
    ui_actions: Dict[str, Dict[str, Any]] = {}
    declaration_issues: List[Dict[str, Any]] = []
    fingerprints: List[str] = []

    from meta.core.declaration_schema import validate_declaration

    total = 0
    for path in _iter_yaml_files(directory):
        total += 1
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8'))
        except Exception as exc:  # noqa: BLE001 - 非法 YAML 由加载器负责
            parse_errors.append({'file': path.name, 'error': str(exc)})
            continue
        if not isinstance(data, dict):
            continue

        is_object = 'id' in data
        if not is_object:
            non_object_files.append(path.name)
            continue

        object_files.append(path.name)
        bo = str(data.get('id') or '')
        _add_keys(top_level, path.name, data.keys())

        for issue in validate_declaration(data, source=path.name):
            declaration_issues.append(issue.to_dict())
            fingerprints.append(issue.fingerprint())

        # document 块
        document = _as_dict(data.get('document'))
        if document:
            _add_keys(nested['document'], path.name, document.keys())
            document_refs.append({
                'bo': bo,
                'file': path.name,
                'line_object': document.get('line_object'),
                'line_parent_field': document.get('line_parent_field'),
                'state_field': document.get('state_field'),
                'number_field': document.get('number_field'),
                'snapshot_fields': list(_as_list(document.get('snapshot_fields'))),
                'posting_state': document.get('posting_state'),
                'reversal_profile': document.get('reversal_profile'),
            })

        # states 列表项
        for item in _as_list(data.get('states')):
            if isinstance(item, dict):
                _add_keys(nested['states_item'], path.name, item.keys())

        # seeds 块
        seeds = _as_dict(data.get('seeds'))
        if seeds:
            seeds_files.append(path.name)
            _add_keys(nested['seeds'], path.name, seeds.keys())
            for item in _as_list(seeds.get('types')):
                if isinstance(item, dict):
                    _add_keys(nested['seeds.type_item'], path.name, item.keys())

        # doc_effect 块（逆向声明；`posting` 是其子块，不是对象顶层键）
        doc_effect = _as_dict(data.get('doc_effect'))
        if doc_effect:
            _add_keys(nested['doc_effect'], path.name, doc_effect.keys())
            posting = _as_dict(doc_effect.get('posting'))
            if posting:
                _add_keys(nested['doc_effect.posting'], path.name, posting.keys())
            for item in _as_list(doc_effect.get('faces')):
                if isinstance(item, dict):
                    _add_keys(nested['doc_effect.faces_item'], path.name, item.keys())
                    if item.get('primitive'):
                        name = str(item['primitive'])
                        bucket = posting_primitives.setdefault(
                            name, {'count': 0, 'files': []})
                        bucket['count'] += 1
                        if path.name not in bucket['files']:
                            bucket['files'].append(path.name)
            reversal = _as_dict(doc_effect.get('reversal'))
            if reversal:
                _add_keys(nested['doc_effect.reversal'], path.name, reversal.keys())

        # doc_flow 块（BO 内联声明；seeds.doc_flow 由种子生成器消费）
        doc_flow = _as_dict(data.get('doc_flow'))
        if doc_flow:
            _add_keys(nested['doc_flow'], path.name, doc_flow.keys())
            pools = doc_flow.get('pools')
            bucket = doc_flow_pools[bo]
            if isinstance(pools, list):
                for item in pools:
                    if isinstance(item, dict) and item.get('pool'):
                        pool = str(item['pool'])
                        if pool not in bucket['pools']:
                            bucket['pools'].append(pool)
            elif isinstance(pools, str):
                if pools not in bucket['pools']:
                    bucket['pools'].append(pools)
            if path.name not in bucket['files']:
                bucket['files'].append(path.name)

        # ui_view_config 的 action 名（悬空引用的候选）
        for block_name in ('ui_view_config', 'ui_view_configs'):
            block = _as_dict(data.get(block_name))
            configs = [block] if block_name == 'ui_view_config' else \
                [v for v in _as_dict(block).values()]
            for config in configs:
                if not isinstance(config, dict):
                    continue
                _add_keys(nested['ui_view_config'], path.name, config.keys())
                for key in ('list', 'detail', 'form', 'tabs'):
                    section = _as_dict(config.get(key))
                    for action in _as_list(section.get('actions')):
                        if isinstance(action, dict) and action.get('action'):
                            name = str(action['action'])
                            bucket = ui_actions.setdefault(
                                name, {'count': 0, 'files': []})
                            bucket['count'] += 1
                            if path.name not in bucket['files']:
                                bucket['files'].append(path.name)

    unknown_top_level = {
        key: value['files'] for key, value in top_level.items()
        if key not in _known_object_keys()
    }

    # [Q1] 声明池 vs 常量池差集：仅报告，供人工核对拼写 / 废弃（不阻断加载）。
    from meta.core.doc_flow_schema import ALL_POOLS
    declared_pools = sorted({
        pool for bucket in doc_flow_pools.values() for pool in bucket['pools']
    })
    constant_pools = sorted(str(pool) for pool in ALL_POOLS)
    pool_audit = {
        'declared_pools': declared_pools,
        'constant_pools': constant_pools,
        'declared_not_in_constants': sorted(
            set(declared_pools) - set(constant_pools)),
        'constants_not_declared': sorted(
            set(constant_pools) - set(declared_pools)),
    }

    return {
        'generated_at': _dt.datetime.now().isoformat(timespec='seconds'),
        'schema_dir': str(directory),
        'total_files': total,
        'object_files': len(object_files),
        'non_object_files': non_object_files,
        'parse_errors': parse_errors,
        'top_level_keys': _sorted_buckets(top_level),
        'unknown_top_level_keys': unknown_top_level,
        'declaration_issues': declaration_issues,
        'fingerprints': sorted(set(fingerprints)),
        'nested_keys': {
            block: _sorted_buckets(keys) for block, keys in nested.items()
        },
        'seeds_files': seeds_files,
        'doc_flow_pools': {bo: dict(value) for bo, value in sorted(doc_flow_pools.items())},
        'doc_flow_pool_audit': pool_audit,
        'document_refs': document_refs,
        'posting_primitives': dict(sorted(posting_primitives.items())),
        'ui_actions': dict(sorted(ui_actions.items())),
    }


def _known_object_keys() -> frozenset:
    """复用解析器已有的顶层白名单，避免审计脚本成为第二写点。"""
    from meta.core.yaml_loader import _KNOWN_OBJECT_KEYS
    return _KNOWN_OBJECT_KEYS


def _sorted_buckets(buckets: Mapping[str, Mapping[str, Any]]) -> Dict[str, Any]:
    return {key: buckets[key] for key in sorted(buckets)}


def _load_baseline(path: Path) -> Dict[str, Any]:
    """读取基线；缺失/损坏时视为空（不阻断）。"""
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001 - 基线缺失/损坏时视为空
        return {}
    return data if isinstance(data, dict) else {}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='声明面只读审计')
    parser.add_argument('--json', dest='json_path', default='',
                        help='输出 JSON 路径（默认打印到 stdout）')
    parser.add_argument('--schema-dir', default='', help='schema 目录（默认 meta/schemas）')
    parser.add_argument('--baseline', default='meta/schemas/.declaration_baseline.json',
                        help='基线文件（配合 --fail-on-new）')
    parser.add_argument('--fail-on-new', action='store_true',
                        help='存在基线外未知顶层键时退出码 1')
    args = parser.parse_args(argv)

    directory = Path(args.schema_dir) if args.schema_dir else SCHEMA_DIR
    result = audit(directory)

    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json_path:
        out = Path(args.json_path)
        if not out.is_absolute():
            out = _ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload, encoding='utf-8')
        print('[audit] 已写入 {0}'.format(out))
    else:
        print(payload)

    if args.fail_on_new:
        baseline_path = (Path(args.baseline) if Path(args.baseline).is_absolute()
                         else _ROOT / args.baseline)
        baseline = _load_baseline(baseline_path)
        known_keys = set(baseline.get('unknown_top_level_keys') or ())
        known_fingerprints = set(baseline.get('fingerprints') or ())

        new_keys = sorted(key for key in result['unknown_top_level_keys']
                          if key not in known_keys)
        new_issues = sorted(fp for fp in result['fingerprints']
                            if fp not in known_fingerprints)
        if new_keys:
            print('[audit] 基线外未知顶层键: {0}'.format(new_keys))
        if new_issues:
            print('[audit] 基线外声明问题: {0}'.format(new_issues))
        if new_keys or new_issues:
            return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
