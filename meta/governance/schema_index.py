# -*- coding: utf-8 -*-
"""共享 schema 索引（T-00）：单次加载 meta/schemas/*.yaml，避免各工具重复解析与键漂移。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from meta.governance import runtime


def _build_record(path: Path, data: Dict[str, Any]) -> Dict[str, Any]:
    object_id = str(data.get('id') or path.stem)
    table = str(data.get('table_name') or object_id)
    fields = [f for f in (data.get('fields') or ()) if isinstance(f, dict)]
    field_ids = {str(f.get('id')) for f in fields if f.get('id')}
    db_columns = {str(f.get('db_column')) for f in fields if f.get('db_column')}
    semantics = data.get('semantics') if isinstance(data.get('semantics'), dict) else {}
    return {
        'id': object_id,
        'object_id': object_id,
        'table': table,
        'table_name': table,
        'label': 'meta/schemas/%s' % path.name,
        'filename': path.name,
        'raw': data,
        'fields': field_ids,
        'db_columns': db_columns,
        'all_columns': field_ids | db_columns,
        'field_map': {str(f.get('id')): f for f in fields if f.get('id')},
        'category': str(semantics.get('category') or ''),
        'semantics': semantics,
        'states': data.get('states') or (),
        'transitions': data.get('transitions') or (),
    }


class SchemaIndex:
    """一次构建的只读 schema 索引；同时支持按 id 与 table 查找。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.records: List[Dict[str, Any]] = []
        self._by_key: Dict[str, Dict[str, Any]] = {}
        self.errors: List[Dict[str, Any]] = []
        schema_dir = self.root / 'meta' / 'schemas'
        if not schema_dir.exists():
            return
        for path in sorted(schema_dir.glob('*.yaml')):
            if path.name.startswith('_'):
                continue
            try:
                data = runtime.load_yaml_file(path)
            except Exception as exc:  # noqa: BLE001 - 坏 YAML 由 declaration/schema_lint 报错
                self.errors.append({'file': path.as_posix(), 'error': str(exc)})
                continue
            if not isinstance(data, dict):
                continue
            record = _build_record(path, data)
            self.records.append(record)
            self._by_key[record['object_id']] = record
            if record['table'] != record['object_id']:
                self._by_key.setdefault(record['table'], record)

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        return self._by_key.get(str(key))

    def __contains__(self, key: str) -> bool:
        return str(key) in self._by_key

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        return iter(self.records)

    def all(self) -> List[Dict[str, Any]]:
        return list(self.records)

    def for_categories(self, categories) -> List[Dict[str, Any]]:
        wanted = set(categories or ())
        return [r for r in self.records if r.get('category') in wanted]


def load_schema_index(root: Optional[Path] = None) -> SchemaIndex:
    return SchemaIndex(Path(root or runtime.default_root()))
