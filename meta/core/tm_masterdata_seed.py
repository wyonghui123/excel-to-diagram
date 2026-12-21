# -*- coding: utf-8 -*-
"""TM 主数据基础种子清单加载器（单一事实源）。

依据：docs/specs/spec-tm-masterdata-followup-2026-12-18.md MD-T1
清单：meta/seeds/tm_masterdata.yaml
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import yaml

DECLARATION_PATH = Path(__file__).resolve().parents[1] / 'seeds' / 'tm_masterdata.yaml'
DOMAIN = 'tm_masterdata'
TENANT_ID = 1

#: BO 对象 → 物理表
TABLE_BY_OBJECT = {
    'transport_mode': 'transport_modes',
}

#: BO 对象 → schema YAML 文件名
SCHEMA_PATH_BY_OBJECT = {
    'transport_mode': 'transport_mode.yaml',
}


def load_tm_masterdata_seed(path: Path | None = None) -> Dict[str, Any]:
    source = Path(path) if path else DECLARATION_PATH
    with source.open('r', encoding='utf-8') as handle:
        data = yaml.safe_load(handle) or {}
    if data.get('domain') != DOMAIN:
        raise ValueError('种子清单 domain 必须为 %s' % DOMAIN)
    records = data.get('records') or {}
    if not isinstance(records, dict):
        raise ValueError('种子清单 records 必须为映射')
    return data


def get_records(object_name: str, path: Path | None = None) -> List[Dict[str, Any]]:
    if object_name not in TABLE_BY_OBJECT:
        raise KeyError(object_name)
    data = load_tm_masterdata_seed(path)
    rows = (data.get('records') or {}).get(object_name) or []
    if not isinstance(rows, list):
        raise ValueError('records.%s 必须为列表' % object_name)
    for row in rows:
        if not isinstance(row, dict) or not row.get('code'):
            raise ValueError('records.%s 每行必须含 code' % object_name)
    return [dict(row) for row in rows]


def get_tenant_id(path: Path | None = None) -> int:
    data = load_tm_masterdata_seed(path)
    return int(data.get('tenant_id') or TENANT_ID)


def validate_seed_against_schemas(
        schema_dir: Path | None = None,
        path: Path | None = None) -> List[str]:
    """校验种子清单字段/枚举值均命中对应 BO YAML 声明（MD-T1 verify）。

    返回问题列表（空 = 通过）。清单字段不存在或枚举值不在 enum_values 内均报错。
    """
    base = Path(schema_dir) if schema_dir else (
        Path(__file__).resolve().parents[1] / 'schemas')
    problems: List[str] = []
    for object_name, schema_file in SCHEMA_PATH_BY_OBJECT.items():
        schema_path = base / schema_file
        if not schema_path.exists():
            problems.append('缺少 BO schema: %s' % schema_file)
            continue
        schema = yaml.safe_load(schema_path.read_text(encoding='utf-8')) or {}
        fields = {str(item.get('id')): item
                  for item in (schema.get('fields') or [])
                  if isinstance(item, dict)}
        rows = get_records(object_name, path)
        if not rows:
            problems.append('%s: 种子清单为空' % object_name)
        seen_codes = set()
        for row in rows:
            code = str(row.get('code') or '')
            if not code:
                problems.append('%s: 存在空 code 行' % object_name)
            elif code in seen_codes:
                problems.append('%s[%s]: code 重复' % (object_name, code))
            seen_codes.add(code)
            for key, value in row.items():
                field = fields.get(key)
                if field is None:
                    problems.append(
                        '%s[%s]: 字段 %s 未在 %s 声明'
                        % (object_name, code, key, schema_file))
                    continue
                if value is None:
                    if field.get('nullable') is not True \
                            and field.get('required') is True:
                        problems.append(
                            '%s[%s].%s 为必填，不能为 null'
                            % (object_name, code, key))
                    continue
                enum_values = [item.get('value') for item in
                               (field.get('enum_values') or [])
                               if isinstance(item, dict)]
                if enum_values and str(value) not in [str(v) for v in enum_values]:
                    problems.append(
                        '%s[%s].%s=%r 不在枚举 %s 内'
                        % (object_name, code, key, value, enum_values))
                field_type = str(field.get('type') or '')
                if field_type == 'boolean' and str(value) not in (
                        '0', '1', 'true', 'false', 'True', 'False'):
                    problems.append(
                        '%s[%s].%s=%r 不是合法布尔值'
                        % (object_name, code, key, value))
    return problems
