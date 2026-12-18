# -*- coding: utf-8 -*-
"""从费控 BO YAML 生成前端元数据产物（PF-17）。

产物：`src/generated/expenseViewMetadata.json`
内容：ui_view_config、字段中文名、枚举标签、action_runtime 权限映射。
前端定制页只读取本产物，不再手工维护列/标签/权限副本；
`meta/tests/service/expense/test_platformization_p1.py` 校验产物与 YAML 一致。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / 'meta' / 'schemas'
OUT_PATH = ROOT / 'src' / 'generated' / 'expenseViewMetadata.json'


def build_metadata() -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for path in sorted(SCHEMA_DIR.glob('expense_*.yaml')):
        doc = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        object_id = doc.get('id')
        if not object_id:
            continue
        field_labels: Dict[str, str] = {}
        enum_options: Dict[str, Dict[str, str]] = {}
        for field in doc.get('fields') or []:
            field_id = field.get('id')
            if not field_id:
                continue
            if field.get('name'):
                field_labels[field_id] = field['name']
            values = field.get('enum_values') or []
            if values:
                options: Dict[str, str] = {}
                for item in values:
                    value = item.get('value', item.get('code'))
                    if value is not None:
                        options[str(value)] = item.get('label') or str(value)
                enum_options[field_id] = options
        action_permissions = {
            item.get('action_ref'): item.get('permission')
            for item in (doc.get('action_runtime') or [])
            if item.get('action_ref')
        }
        result[object_id] = {
            'name': doc.get('name'),
            'ui_view_config': doc.get('ui_view_config') or {},
            'field_labels': field_labels,
            'enum_options': enum_options,
            'action_permissions': action_permissions,
        }
    return result


def main() -> int:
    payload = build_metadata()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
        encoding='utf-8')
    print('generated %s (%d objects)' % (OUT_PATH, len(payload)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
