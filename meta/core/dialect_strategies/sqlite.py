# -*- coding: utf-8 -*-
"""SQLite 方言策略（Phase 1.6 WP9.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.2 N4

职责:
- 实现 ``DialectStrategy``：SQLite 无额外翻译（恒等）、无禁用规则；
- 类型映射委托 ``SchemaDDLProvider`` 的唯一类型表；
- introspection 走 ``PRAGMA table_info`` 并归一为 ``ColumnInfo``。
"""

from __future__ import annotations

from typing import Any, Mapping, Tuple

from meta.core.backend_contracts import (
    BACKEND_SQLITE,
    ColumnInfo,
    ForbiddenSqlPattern,
    select_forbidden_patterns,
)
from meta.core.schema_ddl import SQLITE_TYPE_MAPPING

__all__ = ['SqliteDialectStrategy', 'create_provider']


class SqliteDialectStrategy:
    """SQLite 方言策略：保持旧 ``SQLiteAdapter`` 行为不变。"""

    backend = BACKEND_SQLITE

    def __init__(self) -> None:
        self._rules: Tuple[ForbiddenSqlPattern, ...] = ()

    def normalize_sql(self, sql: str, has_params: bool = True) -> str:
        return sql

    def translate_statement(self, sql: str, has_params: bool = True) -> str:
        return sql

    def forbidden_patterns(
        self, scope: str = 'both'
    ) -> Tuple[ForbiddenSqlPattern, ...]:
        return select_forbidden_patterns(self._rules, scope)

    def type_mapping(self) -> Mapping[Any, str]:
        return SQLITE_TYPE_MAPPING

    def introspect_columns(self, conn: Any, table: str) -> Tuple[ColumnInfo, ...]:
        cur = conn.cursor()
        try:
            cur.execute('PRAGMA table_info("%s")' % str(table).replace('"', '""'))
            rows = cur.fetchall()
        finally:
            close = getattr(cur, 'close', None)
            if callable(close):
                close()
        return tuple(
            ColumnInfo(
                cid=int(row[0]),
                name=str(row[1]),
                type=str(row[2] or ''),
                notnull=int(row[3] or 0),
                dflt_value=row[4] if len(row) > 4 else None,
                pk=int(row[5] or 0) if len(row) > 5 else 0,
            )
            for row in rows
        )


_SINGLETON = SqliteDialectStrategy()


def create_provider() -> SqliteDialectStrategy:
    """profile provider 工厂（meta.core.dialect_strategies.sqlite:create_provider）。"""
    return _SINGLETON
