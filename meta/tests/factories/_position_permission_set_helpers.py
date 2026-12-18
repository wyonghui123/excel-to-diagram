# -*- coding: utf-8 -*-
"""position_permission_sets（M3-2a 席位绑定表）测试夹具。

raw SQL 集中在本目录，避免业务测试文件被 conftest 的 raw-SQL 守卫跳过。
"""
from __future__ import annotations

import sqlite3

from meta.tests.shared.schema_subset import create_tables


def new_db() -> sqlite3.Connection:
    """空库上按 generated_schema.sql 建表（含索引）。"""
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.factories._position_permission_set_helpers')
    conn = sqlite3.connect(':memory:')
    create_tables(conn, ['position_permission_sets'], with_indexes=True)
    return conn


def insert_pair(conn: sqlite3.Connection,
                position_id: int,
                permission_set_id: int,
                tenant_id: int = 1) -> None:
    """插入一条 (position, permission_set) 绑定。"""
    conn.execute(
        'INSERT INTO position_permission_sets'
        ' (tenant_id, position_id, permission_set_id) VALUES (?, ?, ?)',
        (tenant_id, position_id, permission_set_id),
    )