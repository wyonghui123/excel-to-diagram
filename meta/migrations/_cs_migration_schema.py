# -*- coding: utf-8 -*-
"""客服工作台迁移专用 schema 探测助手（SQLite / PG 双后端）。

与 `_migration_schema.py` 同口径：文件名以下划线开头，不参与迁移执行与
PG 兼容静态扫描，把 SQLite 专有查询（sqlite_master 等）集中于此。
"""
from __future__ import annotations


def _is_pg(conn) -> bool:
    return bool(getattr(conn, 'is_pg_shim', False))


def has_view(conn, name: str) -> bool:
    if _is_pg(conn):
        try:
            return bool(conn.ds.query(
                'SELECT 1 AS ok FROM information_schema.views '
                "WHERE table_name = %s", (name,)))
        except Exception:  # noqa: BLE001
            return False
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='view' AND name=?",
        (name,)).fetchone())


def view_sql(conn, name: str) -> str:
    if _is_pg(conn):
        return ''
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
        (name,)).fetchone()
    return str(row[0]) if row and row[0] else ''
