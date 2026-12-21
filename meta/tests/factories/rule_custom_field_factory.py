# -*- coding: utf-8 -*-
"""M9b 自定义字段测试夹具（DDL/DML 集中在 factories，测试文件不写裸 SQL）。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional

from meta.migrations import v619__rule_custom_field_table as v619


_PG_DS_CACHE = {}


def _is_pg_backend():
    from meta.core import db_backends as _db
    return _db.resolve_test_backend() != _db.BACKEND_SQLITE


def init_rule_custom_field_db(db_path: Path) -> sqlite3.Connection:
    """应用 v619 迁移，并创建引用扫描所需的最小 decision_tables/entries 表。"""
    if _is_pg_backend():
        from meta.tests import test_db_support as _tds
        conn = _tds.new_compat_conn('rule_custom_field.db')
        adapter = getattr(conn, '_adapter', conn)
        v619.migrate_pg(adapter)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS decision_tables (
                id INTEGER PRIMARY KEY,
                code VARCHAR(64) NOT NULL,
                name VARCHAR(120) NOT NULL,
                object_id VARCHAR(64) NOT NULL,
                status VARCHAR(16) NOT NULL DEFAULT 'draft',
                version VARCHAR(40),
                tenant_id INTEGER NOT NULL DEFAULT 1
            )
            """)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS decision_table_entries (
                id INTEGER PRIMARY KEY,
                table_id INTEGER NOT NULL,
                seq INTEGER NOT NULL DEFAULT 1,
                condition_json TEXT,
                output_json TEXT,
                tenant_id INTEGER NOT NULL DEFAULT 1
            )
            """)
        conn.commit()
        _PG_DS_CACHE[str(db_path)] = adapter
        return conn
    db_path = Path(db_path)
    sqlite3.connect(str(db_path)).close()
    v619.migrate(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS decision_tables (
            id INTEGER PRIMARY KEY,
            code VARCHAR(64) NOT NULL,
            name VARCHAR(120) NOT NULL,
            object_id VARCHAR(64) NOT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'draft',
            version VARCHAR(40),
            tenant_id INTEGER NOT NULL DEFAULT 1
        )
        """)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS decision_table_entries (
            id INTEGER PRIMARY KEY,
            table_id INTEGER NOT NULL,
            seq INTEGER NOT NULL DEFAULT 1,
            condition_json TEXT,
            output_json TEXT,
            tenant_id INTEGER NOT NULL DEFAULT 1
        )
        """)
    conn.commit()
    return conn


def insert_decision_table(
        conn: sqlite3.Connection,
        *,
        table_id: int,
        code: str,
        object_id: str = 'sales_order',
        status: str = 'active',
        version: str = 'v1',
        entries: Iterable[Mapping[str, Any]] = (),
) -> None:
    conn.execute(
        "INSERT INTO decision_tables "
        "(id, code, name, object_id, status, version, tenant_id) "
        "VALUES (?, ?, ?, ?, ?, ?, 1) "
        "ON CONFLICT(id) DO UPDATE SET code=excluded.code, name=excluded.name, "
        "object_id=excluded.object_id, status=excluded.status, "
        "version=excluded.version, tenant_id=excluded.tenant_id",
        (table_id, code, code, object_id, status, version))
    for index, entry in enumerate(entries, start=1):
        condition = entry.get('condition', {})
        output = entry.get('output', {})
        conn.execute(
            "INSERT INTO decision_table_entries "
            "(id, table_id, seq, condition_json, output_json, tenant_id) "
            "VALUES (?, ?, ?, ?, ?, 1) "
            "ON CONFLICT(id) DO UPDATE SET table_id=excluded.table_id, "
            "seq=excluded.seq, condition_json=excluded.condition_json, "
            "output_json=excluded.output_json, tenant_id=excluded.tenant_id",
            (table_id * 100 + index, table_id, index,
             json.dumps(condition, ensure_ascii=False),
             json.dumps(output, ensure_ascii=False)))
    conn.commit()


def make_sqlite_data_source(db_path: Path):
    if _is_pg_backend():
        adapter = _PG_DS_CACHE.get(str(db_path))
        if adapter is None:
            from meta.tests import test_db_support as _tds
            adapter = _tds.make_ds(Path(db_path).parent, Path(db_path).name)
        return adapter
    from meta.core.datasource import get_data_source
    return get_data_source('sqlite', database=str(db_path))
