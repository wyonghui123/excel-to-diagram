# -*- coding: utf-8 -*-
"""[P4-4 2026-11-23] 声明版本与迁移注册表（spec-bo-generalization-p4 §9 T8）。

解决的问题：`transitions` 一改，库里处于旧状态的在途单据可能「无处可去」。
做法：
  · 每个对象的 transitions 声明做稳定指纹，登记到 `meta/migrations/registry.yaml`；
  · 指纹变化 = 声明演进，必须 bump `declaration_version` 并评估在途数据；
  · 配套 `deprecated_from` / `deprecated_until` 宽限期（见 transition_engine），
    宽限期内旧边仍可用且 platform_check 报 WARN，到期后 ERROR。

用法::

    python -m meta.tools.migration_registry --check
    python -m meta.tools.migration_registry --register
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import yaml

from meta.core.transition_engine import SCHEMA_DIR, Transition, load_transitions

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = PROJECT_ROOT / 'meta' / 'migrations' / 'registry.yaml'


def transitions_fingerprint(transitions: Iterable[Transition]) -> str:
    """声明指纹：只包含执行语义，不含描述/来源等文档字段。"""
    payload: List[Dict[str, Any]] = []
    for transition in transitions:
        payload.append({
            'action': transition.action,
            'from': sorted(transition.from_states),
            'to': transition.to_state,
            'effects': list(transition.effects),
            'extra_fields': list(transition.extra_fields),
            'gate': list(transition.gate),
            'validations': list(transition.validations),
            'determinations': list(transition.determinations),
            'reason_codes': list(transition.reason_codes),
            'reason_required': transition.reason_required,
            'deprecated_from': list(transition.deprecated_from),
            'deprecated_until': transition.deprecated_until,
        })
    payload.sort(key=lambda item: (item['action'], item['from'], item['to']))
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(blob).hexdigest()[:16]


def load_registry(path: Optional[Path] = None) -> Dict[str, Any]:
    target = Path(path) if path else REGISTRY_PATH
    if not target.exists():
        return {'version': 1, 'objects': {}}
    data = yaml.safe_load(target.read_text(encoding='utf-8')) or {}
    if not isinstance(data, dict):
        raise ValueError('迁移注册表必须是映射: {0}'.format(target))
    data.setdefault('version', 1)
    data.setdefault('objects', {})
    return data


def save_registry(registry: Dict[str, Any], path: Optional[Path] = None) -> Path:
    target = Path(path) if path else REGISTRY_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(registry, allow_unicode=True, sort_keys=True)
    target.write_text(text, encoding='utf-8')
    return target


def register(declared: Optional[Dict[str, List[Transition]]] = None, *,
             object_ids: Optional[Iterable[str]] = None,
             path: Optional[Path] = None,
             today: Optional[date] = None) -> Dict[str, Any]:
    """登记 / 更新声明指纹；指纹变化时自动 bump declaration_version。"""
    transitions_by_object = declared if declared is not None else load_transitions()
    registry = load_registry(path)
    objects = registry.setdefault('objects', {})
    stamp = (today or date.today()).isoformat()

    selected = list(object_ids) if object_ids else sorted(transitions_by_object)
    changed: List[str] = []
    for object_id in selected:
        transitions = transitions_by_object.get(object_id) or []
        if not transitions:
            continue
        fingerprint = transitions_fingerprint(transitions)
        entry = objects.get(object_id) or {}
        if entry.get('transitions_hash') == fingerprint:
            continue
        version = int(entry.get('declaration_version') or 0) + 1
        objects[object_id] = {
            'declaration_version': version,
            'transitions_hash': fingerprint,
            'updated_at': stamp,
            'migrations': entry.get('migrations') or [],
        }
        changed.append(object_id)
    if changed:
        save_registry(registry, path)
    return {'changed': changed, 'registered': len(selected)}


def check(declared: Optional[Dict[str, List[Transition]]] = None,
          path: Optional[Path] = None) -> List[str]:
    """返回登记不一致问题（空 = 通过）。"""
    transitions_by_object = declared if declared is not None else load_transitions()
    registry = load_registry(path)
    objects = registry.get('objects') or {}

    issues: List[str] = []
    for object_id in sorted(transitions_by_object):
        transitions = transitions_by_object.get(object_id) or []
        if not transitions:
            continue
        entry = objects.get(object_id)
        if not entry:
            issues.append('{0}: 未登记声明指纹（请运行 --register）'.format(object_id))
            continue
        fingerprint = transitions_fingerprint(transitions)
        if entry.get('transitions_hash') != fingerprint:
            issues.append(
                '{0}: transitions 已变更（登记 {1} / 当前 {2}），请评估在途数据后 --register'.format(
                    object_id, entry.get('transitions_hash'), fingerprint))
    for object_id in sorted(set(objects) - set(transitions_by_object)):
        issues.append('{0}: 已登记但当前无 transitions，请清理登记'.format(object_id))
    return issues


def _parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='声明版本与迁移注册表')
    parser.add_argument('--check', action='store_true', help='校验指纹与登记一致')
    parser.add_argument('--register', action='store_true', help='登记 / 更新指纹')
    parser.add_argument('--object', action='append', default=None,
                        help='只处理指定对象（可重复）')
    parser.add_argument('--schema-dir', default=None, help='对象 YAML 目录（测试用）')
    parser.add_argument('--registry', default=None, help='注册表路径（测试用）')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = _parse_args(argv)
    declared = load_transitions(
        Path(args.schema_dir) if args.schema_dir else SCHEMA_DIR)
    path = Path(args.registry) if args.registry else None

    if args.register:
        result = register(declared, object_ids=args.object, path=path)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print('已登记 {0} 个对象，指纹变化 {1} 个'.format(
                result['registered'], len(result['changed'])))
            for object_id in result['changed']:
                print('  updated {0}'.format(object_id))
        return 0

    issues = check(declared, path)
    if args.json:
        print(json.dumps({'issues': issues}, ensure_ascii=False, indent=2))
    else:
        for issue in issues:
            print('FAIL {0}'.format(issue))
        print('对象 {0} 个；问题 {1} 条'.format(len(declared), len(issues)))
    return 1 if issues else 0


if __name__ == '__main__':
    sys.exit(main())
