# -*- coding: utf-8 -*-
"""PRAGMA 解析与 PG 等价 SQL（唯一 SQL 真源）。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

PRAGMA_KINDS = ('table_info', 'index_list', 'index_info', 'foreign_key_list')

_PRAGMA_PATTERNS = {
    'index_list': re.compile(
        r'^\s*PRAGMA\s+index_list\s*\(\s*["\'`]?([A-Za-z_][A-Za-z0-9_]*)'
        r'["\'`]?\s*\)\s*;?\s*$', re.I),
    'index_info': re.compile(
        r'^\s*PRAGMA\s+index_info\s*\(\s*["\'`]?([A-Za-z_][A-Za-z0-9_]*)'
        r'["\'`]?\s*\)\s*;?\s*$', re.I),
    'foreign_key_list': re.compile(
        r'^\s*PRAGMA\s+foreign_key_list\s*\(\s*["\'`]?([A-Za-z_][A-Za-z0-9_]*)'
        r'["\'`]?\s*\)\s*;?\s*$', re.I),
    'table_info': re.compile(
        r'^\s*PRAGMA\s+table_info\s*\(\s*["\'`]?([A-Za-z_][A-Za-z0-9_]*)'
        r'["\'`]?\s*\)\s*;?\s*$', re.I),
}

# 生产 pg_attribute + format_type 版本（输出 type 带长度，如 character varying(50)）
TABLE_INFO_SQL = (
    "SELECT (a.attnum - 1) AS cid, a.attname AS name, "
    "format_type(a.atttypid, a.atttypmod) AS type, "
    "CASE WHEN a.attnotnull THEN 1 ELSE 0 END AS notnull, "
    "pg_get_expr(d.adbin, d.adrelid) AS dflt_value, "
    "CASE WHEN pk.attnum IS NOT NULL THEN 1 ELSE 0 END AS pk "
    "FROM pg_attribute a "
    "JOIN pg_class c ON c.oid = a.attrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
    "LEFT JOIN (SELECT con.conrelid, unnest(con.conkey) AS attnum "
    "           FROM pg_constraint con WHERE con.contype = 'p') pk "
    "  ON pk.conrelid = a.attrelid AND pk.attnum = a.attnum "
    "WHERE n.nspname = current_schema() AND c.relname = %s "
    "AND a.attnum > 0 AND NOT a.attisdropped "
    "ORDER BY a.attnum"
)

# 过渡兼容：information_schema + data_type 版本（输出 type 不带长度；新代码勿用）
TABLE_INFO_DATA_TYPE_SQL = (
    "SELECT (c.ordinal_position - 1)::bigint AS cid, c.column_name AS name, "
    "c.data_type AS type, "
    "CASE WHEN c.is_nullable = 'NO' THEN 1 ELSE 0 END AS \"notnull\", "
    "c.column_default AS dflt_value, "
    "CASE WHEN EXISTS ("
    "  SELECT 1 FROM pg_index i "
    "  JOIN pg_class t ON t.oid = i.indrelid "
    "  JOIN pg_namespace n ON n.oid = t.relnamespace "
    "  JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(i.indkey) "
    "  WHERE i.indisprimary AND n.nspname = current_schema() "
    "    AND t.relname = c.table_name AND a.attname = c.column_name"
    ") THEN 1 ELSE 0 END AS pk "
    "FROM information_schema.columns c "
    "WHERE c.table_schema = current_schema() AND c.table_name = %s "
    "ORDER BY c.ordinal_position"
)

INDEX_LIST_SQL = (
    "SELECT (row_number() OVER (ORDER BY ic.relname) - 1)::bigint AS seq, "
    "ic.relname AS name, "
    "CASE WHEN i.indisunique THEN 1 ELSE 0 END AS \"unique\", "
    "'c' AS origin, 0 AS partial "
    "FROM pg_index i "
    "JOIN pg_class t ON t.oid = i.indrelid "
    "JOIN pg_class ic ON ic.oid = i.indexrelid "
    "WHERE t.relname = %s AND t.relnamespace = "
    "(SELECT oid FROM pg_namespace WHERE nspname = current_schema()) "
    "ORDER BY ic.relname"
)

INDEX_INFO_SQL = (
    "SELECT (array_position(i.indkey, a.attnum) - 1)::bigint AS seqno, "
    "a.attnum::bigint AS cid, a.attname AS name "
    "FROM pg_index i "
    "JOIN pg_class ic ON ic.oid = i.indexrelid "
    "JOIN pg_class t ON t.oid = i.indrelid "
    "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(i.indkey) "
    "JOIN pg_namespace n ON n.oid = t.relnamespace "
    "WHERE ic.relname = %s AND n.nspname = current_schema() "
    "ORDER BY array_position(i.indkey, a.attnum)"
)

FK_LIST_SQL = (
    "SELECT c.conname AS id, k.ord AS seq, rc.relname AS \"table\", "
    "a.attname AS \"from\", ra.attname AS \"to\", "
    "'NO ACTION' AS on_update, 'NO ACTION' AS on_delete, 'NONE' AS match "
    "FROM pg_constraint c "
    "JOIN pg_class t ON t.oid = c.conrelid "
    "JOIN pg_namespace n ON n.oid = t.relnamespace "
    "JOIN pg_class rc ON rc.oid = c.confrelid "
    "JOIN LATERAL unnest(c.conkey, c.confkey) WITH ORDINALITY "
    "  AS k(attnum, refattnum, ord) ON true "
    "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum "
    "JOIN pg_attribute ra ON ra.attrelid = rc.oid AND ra.attnum = k.refattnum "
    "WHERE c.contype = 'f' AND t.relname = %s "
    "AND n.nspname = current_schema() "
    "ORDER BY c.conname, k.ord"
)

_PRAGMA_SQL_BY_KIND = {
    'index_list': INDEX_LIST_SQL,
    'index_info': INDEX_INFO_SQL,
    'foreign_key_list': FK_LIST_SQL,
}


@dataclass(frozen=True)
class PragmaQuery:
    """解析后的 PRAGMA 查询。"""

    kind: str
    table: str


def parse_pragma(sql: Optional[str]) -> Optional[PragmaQuery]:
    """解析支持的 SQLite PRAGMA 写法；不支持返回 None。"""
    if not sql:
        return None
    for kind in PRAGMA_KINDS:
        m = _PRAGMA_PATTERNS[kind].match(sql)
        if m:
            return PragmaQuery(kind=kind, table=m.group(1))
    return None


def parse_table_info(sql: Optional[str]) -> Optional[str]:
    """仅解析 ``PRAGMA table_info(t)`` 的表名；否则 None。"""
    if not sql:
        return None
    m = _PRAGMA_PATTERNS['table_info'].match(sql)
    return m.group(1) if m else None


def build_pragma_sql(
    kind: str,
    table: str,
    *,
    type_format: str = 'format_type',
    inline: bool = False,
) -> Tuple[str, Optional[Tuple[Any, ...]]]:
    """返回 ``(sql, params)``；inline=True 时把表名内联为字符串字面量。"""
    if kind not in PRAGMA_KINDS:
        raise ValueError('不支持的 PRAGMA 类型: %r' % (kind,))
    if kind == 'table_info':
        template = (
            TABLE_INFO_DATA_TYPE_SQL if type_format == 'data_type'
            else TABLE_INFO_SQL
        )
    else:
        template = _PRAGMA_SQL_BY_KIND[kind]
    if inline:
        literal = "'" + str(table).replace("'", "''") + "'"
        return template.replace('%s', literal), None
    return template, (table,)


def translate_pragma_for_pg(
    sql: Optional[str],
    *,
    type_format: str = 'format_type',
    inline: bool = True,
) -> Optional[Tuple[str, Optional[Tuple[Any, ...]]]]:
    """SQLite PRAGMA → PG 等价查询；无法解析返回 None。

    默认 ``format_type``（底层真源）；``type_format='data_type'`` 仅作过渡兼容。
    """
    query = parse_pragma(sql)
    if query is None:
        return None
    return build_pragma_sql(
        query.kind, query.table, type_format=type_format, inline=inline)


def noop_pragma_sql(sql: Optional[str]) -> bool:
    """连接级 PRAGMA（如 ``PRAGMA foreign_keys = ON``）→ PG 下可安全忽略。"""
    if not sql:
        return False
    return bool(_NOOP_PRAGMA_RE.match(sql))


_NOOP_PRAGMA_RE = re.compile(
    r'^\s*PRAGMA\s+[A-Za-z_][A-Za-z0-9_]*\s*(?:=\s*[A-Za-z0-9_+-]+)?\s*;?\s*$',
    re.I)


def pragma_constants() -> Dict[str, str]:
    """导出共享 SQL 常量视图（供静态守卫/文档引用）。"""
    return {
        'TABLE_INFO_SQL': TABLE_INFO_SQL,
        'TABLE_INFO_DATA_TYPE_SQL': TABLE_INFO_DATA_TYPE_SQL,
        'INDEX_LIST_SQL': INDEX_LIST_SQL,
        'INDEX_INFO_SQL': INDEX_INFO_SQL,
        'FK_LIST_SQL': FK_LIST_SQL,
    }
