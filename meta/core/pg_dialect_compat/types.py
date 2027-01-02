# -*- coding: utf-8 -*-
"""PG 列类型族判定与布尔字面量集合（纯常量/纯函数）。"""
from __future__ import annotations

from typing import Optional

BOOL_TRUE_LITERALS = frozenset({'1', 'true', 't', 'yes', 'on', 'y'})
BOOL_FALSE_LITERALS = frozenset({'0', 'false', 'f', 'no', 'off', 'n'})

BOOL_TYPES = ('BOOLEAN', 'BOOL')
INT_TYPES = ('INTEGER', 'BIGINT', 'SMALLINT')
NUMERIC_TYPES = ('NUMERIC', 'DECIMAL', 'REAL', 'DOUBLE PRECISION')
DATE_TYPES = (
    'DATE', 'TIMESTAMP', 'TIMESTAMPTZ',
    'TIMESTAMP WITHOUT TIME ZONE', 'TIMESTAMP WITH TIME ZONE',
)
TEXT_TYPES = (
    'VARCHAR', 'TEXT', 'CHAR', 'CHARACTER VARYING', 'CHARACTER', 'CLOB', 'UUID',
)
JSON_TYPES = ('JSON', 'JSONB')


def _normalize(type_name: Optional[str]) -> str:
    raw = str(type_name or '').strip().lower()
    if not raw:
        return ''
    # 去掉长度/精度修饰，如 varchar(50) / numeric(10,2)
    base = raw.split('(', 1)[0].strip()
    return base


def type_family(type_name: Optional[str]) -> str:
    """把 PG 或 information_schema 类型名归入类型族。"""
    base = _normalize(type_name)
    if not base:
        return 'other'
    if base in ('boolean', 'bool'):
        return 'bool'
    if base in ('integer', 'bigint', 'smallint', 'int', 'int2', 'int4', 'int8'):
        return 'int'
    if base in ('numeric', 'decimal', 'real', 'double precision', 'float4', 'float8'):
        return 'numeric'
    if base.startswith('timestamp') or base in ('date', 'timestamptz'):
        return 'date'
    if base in ('text', 'character varying', 'character', 'varchar', 'char',
                'clob', 'uuid'):
        return 'text'
    if base in ('json', 'jsonb'):
        return 'json'
    return 'other'


def is_bool_type(type_name: Optional[str]) -> bool:
    return type_family(type_name) == 'bool'


def parse_bool_literal(text: Optional[str]) -> Optional[bool]:
    """解析布尔字面量文本；无法识别返回 None。"""
    if text is None:
        return None
    low = str(text).strip().lower()
    if low in BOOL_TRUE_LITERALS:
        return True
    if low in BOOL_FALSE_LITERALS:
        return False
    return None
