# -*- coding: utf-8 -*-
"""HCM 测试工厂（raw SQL 白名单目录）。

测试文件不得内联建表 / 造数 SQL，统一经此模块执行。
表名与 spec-hcm-core-master-data-hire-transfer-exit-2026-12-08 §3 保持一致
（单数表名：org_unit / employment / assignment / position）。
"""
import sqlite3
from typing import Any, Dict, Iterable, List, Sequence


def connect(db_path: str = ':memory:') -> sqlite3.Connection:
    return sqlite3.connect(db_path)


def close(conn: sqlite3.Connection) -> None:
    conn.close()


def create_org_unit_schema(conn: sqlite3.Connection, *,
                           with_tenant: bool = False) -> None:
    tenant_col = ', tenant_id INTEGER' if with_tenant else ''
    conn.executescript(
        f'''
        CREATE TABLE orgs (
            id INTEGER PRIMARY KEY,
            code TEXT,
            name TEXT
        );
        CREATE TABLE org_unit (
            id INTEGER PRIMARY KEY,
            code TEXT,
            name TEXT,
            security_org_id INTEGER{tenant_col}
        );
        '''
    )


def create_hcm_core_schema(conn: sqlite3.Connection, *,
                           with_tenant: bool = False) -> None:
    """org_unit / position / employment / assignment 最小列集（M1-1 对账用）。"""
    tenant_col = ', tenant_id INTEGER' if with_tenant else ''
    conn.executescript(
        f'''
        CREATE TABLE orgs (
            id INTEGER PRIMARY KEY,
            code TEXT,
            name TEXT
        );
        CREATE TABLE org_unit (
            id INTEGER PRIMARY KEY,
            code TEXT,
            name TEXT,
            security_org_id INTEGER{tenant_col}
        );
        CREATE TABLE position (
            id INTEGER PRIMARY KEY,
            code TEXT,
            title TEXT,
            org_unit_id INTEGER,
            status TEXT{tenant_col}
        );
        CREATE TABLE employment (
            id INTEGER PRIMARY KEY,
            person_id INTEGER,
            employee_id INTEGER,
            legal_entity_id INTEGER,
            employment_type TEXT,
            service_start_date TEXT,
            status TEXT{tenant_col}
        );
        CREATE TABLE assignment (
            id INTEGER PRIMARY KEY,
            employment_id INTEGER,
            position_id INTEGER,
            org_unit_id INTEGER,
            is_primary INTEGER,
            status TEXT,
            effective_start_date TEXT,
            effective_end_date TEXT{tenant_col}
        );
        CREATE TABLE employees (
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            org_id INTEGER,
            position_id INTEGER,
            status TEXT{tenant_col}
        );
        CREATE TABLE org_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            org_id INTEGER NOT NULL,
            is_manager INTEGER DEFAULT 0,
            joined_at DATETIME,
            source TEXT NOT NULL DEFAULT 'manual',
            source_assignment_id INTEGER,
            effective_from DATE,
            effective_to DATE,
            access_mode TEXT NOT NULL DEFAULT 'write'{tenant_col}
        );
        '''
    )
    tenant_index = 'tenant_id, ' if with_tenant else ''
    conn.executescript(
        f'''
        CREATE UNIQUE INDEX idx_org_member_source_unique
            ON org_members({tenant_index}user_id, org_id, source);
        '''
    )


def create_membership_projection_schema(conn: sqlite3.Connection, *,
                                        with_tenant: bool = False) -> None:
    """M2-1b 投影测试：HCM 主数据 + org_members(M2-1a) + 安全成员例外。"""
    create_hcm_core_schema(conn, with_tenant=with_tenant)
    tenant_col = ', tenant_id INTEGER' if with_tenant else ''
    conn.executescript(
        f'''
        CREATE TABLE security_member_exception (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            org_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_by TEXT{tenant_col}
        );
        '''
    )


def create_legacy_org_member_schema(conn: sqlite3.Connection) -> None:
    """v473 之前的 org_members 形态（旧唯一索引 + 无来源列），迁移测试用。"""
    conn.executescript(
        '''
        CREATE TABLE org_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            org_id INTEGER NOT NULL,
            is_manager INTEGER DEFAULT 0,
            joined_at DATETIME,
            tenant_id INTEGER NOT NULL DEFAULT 1
        );
        CREATE UNIQUE INDEX idx_org_member_unique ON org_members(tenant_id, user_id, org_id);
        CREATE INDEX idx_org_member_org ON org_members(org_id);
        CREATE INDEX idx_org_member_user ON org_members(user_id);
        CREATE INDEX idx_org_members_tenant ON org_members(tenant_id);
        '''
    )


def create_security_exception_schema(conn: sqlite3.Connection, *,
                                     with_tenant: bool = True) -> None:
    """users / orgs / security_member_exception 最小列集（M1-2 例外服务用）。

    orgs 是平台表，不加 tenant_id；其余两表按需求带租户列。
    """
    tenant_col = ', tenant_id INTEGER' if with_tenant else ''
    conn.executescript(
        f'''
        CREATE TABLE orgs (
            id INTEGER PRIMARY KEY,
            code TEXT,
            name TEXT
        );
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username TEXT,
            status TEXT{tenant_col}
        );
        CREATE TABLE security_member_exception (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            org_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT,
            updated_at TEXT,
            created_by TEXT,
            updated_by TEXT{tenant_col}
        );
        '''
    )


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


def update_row(conn: sqlite3.Connection, table: str,
               values: Dict[str, Any], where: Dict[str, Any]) -> None:
    """按键值条件更新一行（测试内禁止内联 UPDATE，统一走工厂）。"""
    set_sql = ', '.join(f'{col} = ?' for col in values)
    where_sql = ' AND '.join(f'{col} = ?' for col in where)
    conn.execute(
        f'UPDATE {table} SET {set_sql} WHERE {where_sql}',
        list(values.values()) + list(where.values()))