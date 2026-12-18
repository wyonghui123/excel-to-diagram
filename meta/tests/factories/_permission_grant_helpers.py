# -*- coding: utf-8 -*-
"""权限解析器测试工厂（raw SQL 白名单目录）。

测试文件不得内联建表 / 造数 SQL，统一经此模块执行。
"""
import sqlite3
from typing import Any, Dict, Iterable, List, Sequence


def connect(db_path: str = ':memory:') -> sqlite3.Connection:
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold(
        'meta.tests.factories._permission_grant_helpers::connect')
    return sqlite3.connect(db_path)


def close(conn: sqlite3.Connection) -> None:
    conn.close()


_BASE_DDL = """
CREATE TABLE orgs (id INTEGER PRIMARY KEY, name TEXT, parent_id INTEGER{org_tenant});
CREATE TABLE org_members (user_id INTEGER, org_id INTEGER{member_tenant});
CREATE TABLE org_permission_sets (org_id INTEGER, permission_set_id INTEGER);
CREATE TABLE user_permission_sets (user_id INTEGER, permission_set_id INTEGER);
CREATE TABLE permission_sets (id INTEGER PRIMARY KEY, code TEXT, name TEXT);
CREATE TABLE permissions (id INTEGER PRIMARY KEY, code TEXT);
CREATE TABLE permission_set_permissions (permission_set_id INTEGER, permission_id INTEGER);
CREATE TABLE users (id INTEGER PRIMARY KEY{user_tenant});
"""

_EMPLOYMENT_DDL = """
CREATE TABLE employees (id INTEGER PRIMARY KEY, user_id INTEGER);
CREATE TABLE employment (id INTEGER PRIMARY KEY, employee_id INTEGER, status TEXT);
CREATE TABLE assignment (
    id INTEGER PRIMARY KEY,
    employment_id INTEGER,
    position_id INTEGER,
    is_primary INTEGER,
    status TEXT,
    effective_start_date TEXT,
    effective_end_date TEXT
);
"""

_POSITION_DDL = """
CREATE TABLE position_permission_sets (position_id INTEGER, permission_set_id INTEGER);
"""

# 真实 schema（v479）：授权行挂 assignment_id，不再有 user_id
_ASSIGNMENT_GRANT_DDL = """
CREATE TABLE assignment_permission_grant (
    id INTEGER PRIMARY KEY,
    assignment_id INTEGER,
    permission_set_id INTEGER,
    expires_at TEXT{grant_tenant}
);
"""


def create_grant_schema(conn: sqlite3.Connection, *, with_position: bool = False,
                        with_assignment: bool = False,
                        with_tenant: bool = False) -> None:
    tenant_col = ', tenant_id INTEGER' if with_tenant else ''
    script = _BASE_DDL.format(
        org_tenant=tenant_col,
        member_tenant=tenant_col,
        user_tenant=tenant_col,
    )
    if with_position or with_assignment:
        script += _EMPLOYMENT_DDL
    if with_position:
        script += _POSITION_DDL
    if with_assignment:
        script += _ASSIGNMENT_GRANT_DDL.format(grant_tenant=tenant_col)
    conn.executescript(script)


def seed(conn: sqlite3.Connection, table: str,
         rows: Sequence[Dict[str, Any]]) -> None:
    """按 dict 键顺序插入；调用方保证同一批 rows 键一致。"""
    if not rows:
        return
    columns: List[str] = list(rows[0].keys())
    placeholders = ','.join('?' * len(columns))
    sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})"
    conn.executemany(sql, [[row.get(col) for col in columns] for row in rows])


def seed_many(conn: sqlite3.Connection, table: str,
              rows: Iterable[Dict[str, Any]]) -> None:
    seed(conn, table, list(rows))