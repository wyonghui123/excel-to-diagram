# -*- coding: utf-8 -*-
"""[P1-4 / P0-11] 从当前测试后端的 schema 快照派生测试用表结构

背景：各测试文件手搓 ``CREATE TABLE``，与生成物快照双维护；列名/列缺失只能等到
集成环境才暴露（Wave B 曾为此补 ``get_table_columns`` 桩）。

用法（只取被请求的表本身，不跟随外键）：

    from meta.tests.shared.schema_subset import create_tables
    create_tables(conn, ['vendor_invoices', 'vendor_invoice_lines'])

多后端（P0-11）：
- 快照路径由 ``meta/core/db_backends.py::BackendProfile.schema_snapshot_name`` 声明
  （sqlite → generated_schema.sql；pg → generated_schema_pg.sql）；
- ``backend=None`` 时按当前测试后端解析；也可显式传入 ``backend`` 或由 ``conn``
  的 ``dialect`` 推断（``SQLDataSource`` 适配器）；
- 快照缺失 fail-fast（禁止静默回落 SQLite 快照）。

约束：
- 结构演进类测试（迁移/视图/FK 重构等）DDL 本身就是被测对象，**不得**改用本模块。
- 业务表夹具里的「外部引用表」（currencies / tax_codes 等）可按需保留最小
  DDL，避免为无关 NOT NULL 付代价。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from meta.core import db_backends as _db

SNAPSHOT_PATH = Path(__file__).resolve().parents[2] / 'schemas' / 'generated_schema.sql'

_CREATE_TABLE_RE = re.compile(
    r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["`\[]?(\w+)', re.IGNORECASE)
_CREATE_INDEX_RE = re.compile(
    r'CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?'
    r'["`\[]?(\w+)["`\]]?\s+ON\s+["`\[]?(\w+)', re.IGNORECASE)

# 适配器 dialect 名 → 契约后端名
_DIALECT_TO_BACKEND = {
    'postgresql': _db.BACKEND_PG,
    'postgres': _db.BACKEND_PG,
    'sqlite': _db.BACKEND_SQLITE,
}

_LOAD_CACHE: Dict[Tuple[str, int], Tuple[Dict[str, str], Dict[str, List[str]]]] = {}


def _resolve_backend(backend=None) -> str:
    if backend is None:
        return _db.resolve_test_backend()
    mapped = _DIALECT_TO_BACKEND.get(str(backend).strip().lower(), backend)
    return _db.normalize_backend_name(mapped)


def snapshot_path(backend=None) -> Path:
    """当前/指定后端的 schema 快照路径（缺失 fail-fast）。"""
    return _db.schema_snapshot_path(_resolve_backend(backend))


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


def _load(backend=None) -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    path = snapshot_path(backend)
    try:
        mtime = path.stat().st_mtime_ns
    except OSError as exc:
        raise FileNotFoundError('schema 快照不可读: %s' % path) from exc
    key = (str(path), mtime)
    cached = _LOAD_CACHE.get(key)
    if cached is not None:
        return cached
    text = path.read_text(encoding='utf-8')
    tables: Dict[str, str] = {}
    indexes: Dict[str, List[str]] = {}
    for match in _CREATE_TABLE_RE.finditer(text):
        end = _statement_end(text, match.start())
        tables[match.group(1)] = text[match.start():end].strip()
    for match in _CREATE_INDEX_RE.finditer(text):
        end = _statement_end(text, match.start())
        indexes.setdefault(match.group(2), []).append(
            text[match.start():end].strip())
    result = (tables, indexes)
    for stale in [k for k in _LOAD_CACHE if k[0] == key[0] and k != key]:
        _LOAD_CACHE.pop(stale, None)
    _LOAD_CACHE[key] = result
    return result


def available_tables(backend=None) -> List[str]:
    """快照中可用的表名（排序后返回）。"""
    return sorted(_load(backend)[0])


def table_ddl(table_name: str, backend=None) -> str:
    """返回该表的 CREATE TABLE 语句（含 IF NOT EXISTS，无结尾分号）。"""
    path = snapshot_path(backend)
    tables, _ = _load(backend)
    if table_name not in tables:
        raise KeyError('%s 中没有表 %r' % (path.name, table_name))
    return tables[table_name]


def _backend_for_conn(conn, backend):
    """解析 create_tables 的目标后端：显式 backend > conn.dialect > 当前测试后端。"""
    if backend is not None:
        return _resolve_backend(backend)
    dialect = getattr(conn, 'dialect', None)
    if dialect:
        return _resolve_backend(dialect)
    return _resolve_backend(None)


def create_tables(conn, tables: Iterable[str], *, with_indexes: bool = False,
                  backend=None) -> None:
    """在 conn 上创建指定表；只取这些表本身，不自动跟随外键。

    conn 可为 sqlite3 连接或 ``SQLDataSource`` 适配器（如 PostgreSQLAdapter）；
    with_indexes=True 时同时创建 ON 这些表的索引。
    """
    names = list(tables)
    resolved = _backend_for_conn(conn, backend)
    path = snapshot_path(resolved)
    ddl_map, index_map = _load(resolved)
    missing = [name for name in names if name not in ddl_map]
    if missing:
        raise KeyError('%s 中缺少表: %s' % (path.name, missing))
    for name in names:
        conn.execute(ddl_map[name])
    if with_indexes:
        for name in names:
            for statement in index_map.get(name, []):
                conn.execute(statement)
