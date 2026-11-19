# -*- coding: utf-8 -*-
"""[P1-4] 从 generated_schema.sql 派生测试用表结构

背景：各测试文件手搓 ``CREATE TABLE``，与 ``meta/schemas/generated_schema.sql``
双维护；列名/列缺失只能等到集成环境才暴露（Wave B 曾为此补
``get_table_columns`` 桩）。

用法（只取被请求的表本身，不跟随外键）：

    from meta.tests.shared.schema_subset import create_tables
    create_tables(conn, ['vendor_invoices', 'vendor_invoice_lines'])

约束：
- 结构演进类测试（迁移/视图/FK 重构等）DDL 本身就是被测对象，**不得**改用本模块。
- 业务表夹具里的「外部引用表」（currencies / tax_codes 等）可按需保留最小
  DDL，避免为无关 NOT NULL 付代价。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

SNAPSHOT_PATH = Path(__file__).resolve().parents[2] / 'schemas' / 'generated_schema.sql'

_CREATE_TABLE_RE = re.compile(
    r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["`\[]?(\w+)', re.IGNORECASE)
_CREATE_INDEX_RE = re.compile(
    r'CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?'
    r'["`\[]?(\w+)["`\]]?\s+ON\s+["`\[]?(\w+)', re.IGNORECASE)


def _statement_end(text: str, start: int) -> int:
    """从 start 起的语句在括号配平处结束，返回结尾下标（含右括号）。

    快照里的 CREATE TABLE 不以分号结尾，因此按括号深度判断边界。
    """
    depth = 0
    quote = None
    i = text.find('(', start)
    if i < 0:
        return len(text)
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                if i + 1 < len(text) and text[i + 1] == quote:
                    i += 2
                    continue
                quote = None
        elif ch in ("'", '"', '`'):
            quote = ch
        elif ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def _load() -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    text = SNAPSHOT_PATH.read_text(encoding='utf-8')
    tables: Dict[str, str] = {}
    indexes: Dict[str, List[str]] = {}
    for match in _CREATE_TABLE_RE.finditer(text):
        end = _statement_end(text, match.start())
        tables[match.group(1)] = text[match.start():end].strip()
    for match in _CREATE_INDEX_RE.finditer(text):
        end = _statement_end(text, match.start())
        indexes.setdefault(match.group(2), []).append(
            text[match.start():end].strip())
    return tables, indexes


def available_tables() -> List[str]:
    """快照中可用的表名（排序后返回）。"""
    return sorted(_load()[0])


def table_ddl(table_name: str) -> str:
    """返回该表的 CREATE TABLE 语句（含 IF NOT EXISTS，无结尾分号）。"""
    tables, _ = _load()
    if table_name not in tables:
        raise KeyError('generated_schema.sql 中没有表 {0!r}'.format(table_name))
    return tables[table_name]


def create_tables(conn, tables: Iterable[str], *, with_indexes: bool = False) -> None:
    """在 conn 上创建指定表；只取这些表本身，不自动跟随外键。

    with_indexes=True 时同时创建 ON 这些表的索引（快照当前未导出索引）。
    """
    names = list(tables)
    ddl_map, index_map = _load()
    missing = [name for name in names if name not in ddl_map]
    if missing:
        raise KeyError('generated_schema.sql 中缺少表: {0}'.format(missing))
    for name in names:
        conn.execute(ddl_map[name])
    if with_indexes:
        for name in names:
            for statement in index_map.get(name, []):
                conn.execute(statement)
