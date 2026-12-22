# -*- coding: utf-8 -*-
"""Party 合并引用注册表（MD-IDR 2026-12-22）。

从 schema ``relations[]``（target = party / party_relation / person_profile）
派生合并引用表，供 ``meta.core.master_data_merge`` 与门禁消费。

约束：
  - 注册表不是手写清单，唯一数据源是 schema YAML；
  - ``meta/generated/party_merge_registry.json`` 由
    ``python -m meta.tools.party_merge_registry --generate`` 生成；
  - schema 变更后未重新生成由 ``--check`` / pre-commit / agent_done 拦截。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

PARTY_TARGETS = frozenset({'party', 'party_relation', 'person_profile'})
KNOWN_POLICIES = frozenset({
    'redirect', 'account_relation', 'relation_dedupe', 'person_extension',
    'role_via_subject', 'preserve_history', 'exempt',
})
REGISTRY_PATH = (Path(__file__).resolve().parents[1]
                 / 'generated' / 'party_merge_registry.json')


def _schema_dir(root: Path) -> Path:
    candidate = Path(root) / 'meta' / 'schemas'
    if candidate.exists():
        return candidate
    return Path(root) / 'schemas'


def load_schemas(root: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    base = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    schemas: Dict[str, Dict[str, Any]] = {}
    for path in sorted(_schema_dir(base).glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        try:
            data = yaml.load(path.read_text(encoding='utf-8'),
                             Loader=_YAML_LOADER) or {}
        except Exception:  # noqa: BLE001 - 语法错误由 schema_lint/sync_schema 报告
            continue
        if isinstance(data, dict):
            schemas[str(data.get('id') or path.stem)] = data
    return schemas


def build_registry(root: Optional[Path] = None) -> Dict[str, Any]:
    """扫描 schema relations，生成 party merge 引用注册表。"""
    schemas = load_schemas(root)
    entries: List[Dict[str, Any]] = []
    for object_id, schema in sorted(schemas.items()):
        table = str(schema.get('table_name') or '').strip()
        for relation in (schema.get('relations') or []):
            if not isinstance(relation, dict):
                continue
            target = str(relation.get('target')
                         or relation.get('target_object') or '')
            if target not in PARTY_TARGETS:
                continue
            source_field = str(relation.get('source_field') or '').strip()
            if not source_field:
                continue
            entry: Dict[str, Any] = {
                'object_id': object_id,
                'table': table,
                'source_field': source_field,
                'target': target,
                'target_field': str(relation.get('target_field') or 'id'),
                'enforcement': str(relation.get('enforcement') or 'database'),
                'policy': str(relation.get('merge_policy') or ''),
                'exempt_reason': str(relation.get('merge_exempt_reason') or ''),
                'relation_id': str(relation.get('id') or ''),
            }
            if relation.get('role_constraint'):
                entry['role_constraint'] = dict(relation['role_constraint'])
            entries.append(entry)
    entries.sort(key=lambda item: (
        item['table'], item['source_field'], item['target'], item['object_id']))
    return {
        'schema_version': 1,
        'entry_count': len(entries),
        'entries': entries,
    }


def render_registry(registry: Dict[str, Any]) -> str:
    return json.dumps(registry, ensure_ascii=False, indent=2) + '\n'


def write_registry(registry: Optional[Dict[str, Any]] = None,
                   path: Optional[Path] = None,
                   root: Optional[Path] = None) -> Dict[str, Any]:
    data = registry if registry is not None else build_registry(root)
    target = Path(path) if path is not None else REGISTRY_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_registry(data), encoding='utf-8', newline='\n')
    return data


def load_registry(path: Optional[Path] = None) -> Dict[str, Any]:
    target = Path(path) if path is not None else REGISTRY_PATH
    return json.loads(target.read_text(encoding='utf-8'))


def get_entries(policy: Optional[str] = None,
                target: Optional[str] = None,
                path: Optional[Path] = None) -> List[Dict[str, Any]]:
    entries = load_registry(path).get('entries') or []
    if policy is not None:
        entries = [e for e in entries if e.get('policy') == policy]
    if target is not None:
        entries = [e for e in entries if e.get('target') == target]
    return entries


def check_registry(root: Optional[Path] = None,
                   path: Optional[Path] = None) -> List[str]:
    problems: List[str] = []
    target = Path(path) if path is not None else REGISTRY_PATH
    fresh = build_registry(root)
    fresh_text = render_registry(fresh)
    if not target.is_file():
        problems.append('party_merge_registry 不存在: %s' % target)
    else:
        actual = target.read_text(encoding='utf-8').replace('\r\n', '\n')
        if actual != fresh_text:
            problems.append(
                'party_merge_registry 与 schema 声明漂移: %s' % target)
    for entry in fresh.get('entries') or []:
        policy = entry.get('policy') or ''
        if not policy and not entry.get('exempt_reason'):
            problems.append(
                '%s.%s -> %s 缺少 merge_policy / merge_exempt_reason'
                % (entry.get('table'), entry.get('source_field'),
                   entry.get('target')))
        elif policy and policy not in KNOWN_POLICIES:
            problems.append(
                '%s.%s merge_policy 非法: %s'
                % (entry.get('table'), entry.get('source_field'), policy))
    return problems
