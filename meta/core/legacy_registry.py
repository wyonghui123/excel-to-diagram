# -*- coding: utf-8 -*-
"""[SSOT-G1 2026-12-22] 退场注册表唯一真源与生成器核心。

来源: 各域配置（org_domain.yaml / identity_domain.yaml）的 legacy_fields + legacy_tables。
产物: meta/generated/legacy_registry.json（唯一消费产物，禁止手改）。

用法:
  python -m meta.tools.legacy_registry --generate
  python -m meta.tools.legacy_registry --check
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from meta.core import yaml_compat as yaml
from meta.core.declaration_schema import KNOWN_KEYS, LEGACY_MODES

CONFIG_REL = 'meta/config/org_domain.yaml'
CONFIG_RELS = (
    'meta/config/org_domain.yaml',
    'meta/config/identity_domain.yaml',
)
REGISTRY_REL = 'meta/generated/legacy_registry.json'

_ENTRY_KEYS = (
    'object', 'field', 'table', 'column', 'fields', 'canonical',
    'mode', 'removal_gate', 'owner', 'note',
)


def _repo_root(root: Optional[Any] = None) -> Path:
    if root is not None:
        return Path(root).resolve()
    return Path(__file__).resolve().parents[2]


def config_path(root: Optional[Any] = None) -> Path:
    return _repo_root(root) / CONFIG_REL


def registry_path(root: Optional[Any] = None) -> Path:
    return _repo_root(root) / REGISTRY_REL


def load_domain_config(root: Optional[Any] = None,
                       rel: str = CONFIG_REL) -> Dict[str, Any]:
    path = _repo_root(root) / rel
    if not path.exists():
        return {}
    with open(path, 'r', encoding='utf-8') as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError('%s 顶层必须是映射' % rel)
    return data


def _merged_entries(root: Optional[Any] = None) -> tuple:
    fields: List[Any] = []
    tables: List[Any] = []
    for rel in CONFIG_RELS:
        cfg = load_domain_config(root, rel)
        fields.extend(cfg.get('legacy_fields') or ())
        tables.extend(cfg.get('legacy_tables') or ())
    return fields, tables


def _schema_fields(root: Path, object_id: str) -> Optional[set]:
    path = root / 'meta' / 'schemas' / ('%s.yaml' % object_id)
    if not path.exists():
        return None
    with open(path, 'r', encoding='utf-8') as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        return None
    fields = set()
    for item in data.get('fields') or ():
        if isinstance(item, dict) and item.get('id'):
            fields.add(str(item['id']))
    return fields


def _normalize(item: Dict[str, Any], kind: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {'kind': kind}
    for key in _ENTRY_KEYS:
        if key in item and item[key] not in (None, ''):
            out[key] = item[key]
    return out


def validate_entries(root: Optional[Any], fields: Sequence[Dict[str, Any]],
                     tables: Sequence[Dict[str, Any]]) -> List[str]:
    """注册表条目结构、枚举、唯一性与 schema 存在性 fail-closed 校验。"""
    base = _repo_root(root)
    problems: List[str] = []
    allowed = set(KNOWN_KEYS['legacy_registry'])
    if not isinstance(fields, list) or not fields:
        problems.append('legacy_fields 必须是非空列表')
        fields = []
    if not isinstance(tables, list) or not tables:
        problems.append('legacy_tables 必须是非空列表')
        tables = []
    seen_fields = set()
    for index, item in enumerate(fields):
        where = 'legacy_fields[%d]' % index
        if not isinstance(item, dict):
            problems.append('%s 必须是映射' % where)
            continue
        extra = sorted(set(item) - allowed)
        if extra:
            problems.append('%s 未知键: %s' % (where, extra))
        for key in ('object', 'field', 'canonical', 'mode', 'removal_gate'):
            value = item.get(key)
            if not isinstance(value, str) or not value.strip():
                problems.append('%s 缺少非空字符串 %s' % (where, key))
        mode = item.get('mode')
        if mode is not None and mode not in LEGACY_MODES:
            problems.append('%s.mode 非法: %r' % (where, mode))
        object_id = item.get('object')
        field_id = item.get('field')
        if isinstance(object_id, str) and isinstance(field_id, str):
            pair = (object_id, field_id)
            if pair in seen_fields:
                problems.append('legacy_fields 重复条目: %s.%s' % pair)
            seen_fields.add(pair)
            schema_fields = _schema_fields(base, object_id)
            if schema_fields is None:
                problems.append('%s 引用了未声明对象: %s' % (where, object_id))
            elif field_id not in schema_fields:
                problems.append('%s 引用了未声明字段: %s.%s' % (
                    where, object_id, field_id))
    seen_tables = set()
    for index, item in enumerate(tables):
        where = 'legacy_tables[%d]' % index
        if not isinstance(item, dict):
            problems.append('%s 必须是映射' % where)
            continue
        extra = sorted(set(item) - allowed)
        if extra:
            problems.append('%s 未知键: %s' % (where, extra))
        for key in ('table', 'mode', 'removal_gate'):
            value = item.get(key)
            if not isinstance(value, str) or not value.strip():
                problems.append('%s 缺少非空字符串 %s' % (where, key))
        mode = item.get('mode')
        if mode is not None and mode not in LEGACY_MODES:
            problems.append('%s.mode 非法: %r' % (where, mode))
        table = item.get('table')
        if isinstance(table, str):
            fingerprint = (table, str(item.get('fields') or item.get('column') or ''))
            if fingerprint in seen_tables:
                problems.append('legacy_tables 重复条目: %s(%s)' % fingerprint)
            seen_tables.add(fingerprint)
    return problems


def build_registry(root: Optional[Any] = None) -> Dict[str, Any]:
    """合并 legacy_fields + legacy_tables 为稳定排序的注册表字典。"""
    base = _repo_root(root)
    raw_fields, raw_tables = _merged_entries(base)
    fields = [_normalize(item, 'field')
              for item in raw_fields if isinstance(item, dict)]
    tables = [_normalize(item, 'table')
              for item in raw_tables if isinstance(item, dict)]
    fields.sort(key=lambda item: (
        str(item.get('object') or ''), str(item.get('field') or '')))
    tables.sort(key=lambda item: (
        str(item.get('table') or ''), str(item.get('fields') or item.get('column') or ''),
        str(item.get('mode') or '')))
    return {
        'schema_version': 1,
        'source': ', '.join(CONFIG_RELS),
        'entry_count': len(fields) + len(tables),
        'legacy_fields': fields,
        'legacy_tables': tables,
    }


def collect_registry(root: Optional[Any] = None) -> Dict[str, Any]:
    """消费者入口：收集并校验后的退场注册表（declaration_consumers 登记）。"""
    raw_fields, raw_tables = _merged_entries(root)
    problems = validate_entries(root, raw_fields, raw_tables)
    if problems:
        raise ValueError('; '.join(problems))
    return build_registry(root)


def render_registry(registry: Dict[str, Any]) -> str:
    return json.dumps(registry, ensure_ascii=False, indent=2) + '\n'


def write_registry(root: Optional[Any] = None) -> Path:
    base = _repo_root(root)
    raw_fields, raw_tables = _merged_entries(base)
    problems = validate_entries(base, raw_fields, raw_tables)
    if problems:
        raise ValueError('; '.join(problems))
    path = registry_path(base)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_registry(build_registry(base)), encoding='utf-8')
    return path


def check_registry(root: Optional[Any] = None) -> List[str]:
    base = _repo_root(root)
    raw_fields, raw_tables = _merged_entries(base)
    problems = validate_entries(base, raw_fields, raw_tables)
    path = registry_path(base)
    if not path.exists():
        problems.append('注册文件缺失: %s' % REGISTRY_REL)
        return problems
    expected = render_registry(build_registry(base))
    actual = path.read_text(encoding='utf-8')
    if actual != expected:
        problems.append('注册文件已漂移（请运行 --generate）: %s' % REGISTRY_REL)
    return problems
