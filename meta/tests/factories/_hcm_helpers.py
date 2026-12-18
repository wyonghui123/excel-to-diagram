# -*- coding: utf-8 -*-
"""HCM 测试工厂（raw SQL 白名单目录）。

测试文件不得内联建表 / 造数 SQL，统一经此模块执行。
表名与 spec-hcm-core-master-data-hire-transfer-exit-2026-12-08 §3 保持一致
（单数表名：org_unit / employment / assignment / position）。
"""
import sqlite3
from typing import Any, Dict, Iterable, List, Sequence


def connect(db_path: str = ':memory:') -> sqlite3.Connection:
    import tempfile
    from pathlib import Path

    from meta.tests import test_db_support as _tds
    from meta.tests.test_db_support import _AdapterCompatConnection

    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))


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
            parent_id INTEGER,
            legal_entity_id INTEGER,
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
            parent_id INTEGER,
            legal_entity_id INTEGER,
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
            service_end_date TEXT,
            status TEXT{tenant_col}
        );
        CREATE TABLE assignment (
            id INTEGER PRIMARY KEY,
            employment_id INTEGER,
            position_id INTEGER,
            org_unit_id INTEGER,
            manager_employee_id INTEGER,
            location_id INTEGER,
            fte REAL,
            assignment_type TEXT,
            is_primary INTEGER,
            status TEXT,
            probation_status TEXT,
            source TEXT,
            legacy_position_title TEXT,
            effective_start_date TEXT,
            effective_end_date TEXT,
            effective_sequence INTEGER{tenant_col}
        );
        CREATE TABLE employees (
            id INTEGER PRIMARY KEY,
            person_profile_id INTEGER,
            employee_no TEXT,
            name TEXT,
            user_id INTEGER,
            org_id INTEGER,
            location_id INTEGER,
            position TEXT,
            position_id INTEGER,
            employment_type TEXT,
            status TEXT,
            hire_date TEXT,
            termination_date TEXT{tenant_col}
        );
        CREATE TABLE person_profile (
            id INTEGER PRIMARY KEY,
            party_id INTEGER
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


def create_assignment_grant_schema(conn: sqlite3.Connection, *,
                                   with_tenant: bool = True) -> None:
    """assignment / permission_sets / assignment_permission_grant 最小列集（M3-2b）。"""
    tenant_col = ', tenant_id INTEGER' if with_tenant else ''
    conn.executescript(
        f'''
        CREATE TABLE assignment (
            id INTEGER PRIMARY KEY,
            is_primary INTEGER NOT NULL DEFAULT 0{tenant_col}
        );
        CREATE TABLE permission_sets (
            id INTEGER PRIMARY KEY,
            code TEXT,
            name TEXT{tenant_col}
        );
        CREATE TABLE assignment_permission_grant (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assignment_id INTEGER NOT NULL,
            permission_set_id INTEGER NOT NULL,
            expires_at TEXT NOT NULL,
            reason TEXT NOT NULL,
            approved_by TEXT NOT NULL,
            created_at TEXT,
            created_by TEXT,
            updated_by TEXT{tenant_col}
        );
        '''
    )


def create_lifecycle_schema(conn: sqlite3.Connection, *,
                            with_tenant: bool = True) -> None:
    """M2 入转调离测试库：HCM 主数据 + 流程 / 旅程 + 变更日志 + 事件箱 + 幂等账。"""
    from meta.core.event_outbox import OUTBOX_DDL

    tenant_col = ', tenant_id INTEGER' if with_tenant else ''
    conn.executescript(
        f'''
        CREATE TABLE orgs (
            id INTEGER PRIMARY KEY,
            code TEXT,
            name TEXT
        );
        CREATE TABLE parties (
            id INTEGER PRIMARY KEY,
            name TEXT
        );
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username TEXT,
            party_id INTEGER,
            status TEXT{tenant_col}
        );
        CREATE TABLE org_unit (
            id INTEGER PRIMARY KEY,
            code TEXT,
            name TEXT,
            parent_id INTEGER,
            legal_entity_id INTEGER,
            security_org_id INTEGER{tenant_col}
        );
        CREATE TABLE position (
            id INTEGER PRIMARY KEY,
            code TEXT,
            title TEXT,
            org_unit_id INTEGER,
            location_id INTEGER,
            fte_capacity REAL DEFAULT 1.0,
            headcount_limit INTEGER NOT NULL DEFAULT 1,
            hiring_status TEXT DEFAULT 'open',
            status TEXT DEFAULT 'active'{tenant_col}
        );
        CREATE TABLE employment (
            id INTEGER PRIMARY KEY,
            person_id INTEGER,
            employee_id INTEGER,
            legal_entity_id INTEGER,
            employment_type TEXT,
            service_start_date TEXT,
            service_end_date TEXT,
            status TEXT{tenant_col}
        );
        CREATE TABLE assignment (
            id INTEGER PRIMARY KEY,
            employment_id INTEGER NOT NULL,
            position_id INTEGER,
            org_unit_id INTEGER NOT NULL,
            manager_employee_id INTEGER,
            location_id INTEGER,
            fte REAL DEFAULT 1.0,
            assignment_type TEXT DEFAULT 'primary',
            is_primary INTEGER DEFAULT 0,
            status TEXT DEFAULT 'planned',
            probation_status TEXT DEFAULT 'none',
            source TEXT DEFAULT 'hire',
            legacy_position_title TEXT,
            effective_start_date TEXT NOT NULL,
            effective_end_date TEXT,
            effective_sequence INTEGER DEFAULT 1{tenant_col}
        );
        CREATE TABLE probation (
            id INTEGER PRIMARY KEY,
            assignment_id INTEGER NOT NULL,
            start_date TEXT,
            review_date TEXT,
            end_date TEXT,
            outcome TEXT DEFAULT 'pending',
            extended_count INTEGER DEFAULT 0,
            reviewer_employee_id INTEGER,
            process_instance_id INTEGER,
            effective_start_date TEXT NOT NULL,
            effective_sequence INTEGER DEFAULT 1{tenant_col}
        );
        CREATE TABLE employees (
            id INTEGER PRIMARY KEY,
            person_profile_id INTEGER,
            employee_no TEXT,
            name TEXT,
            user_id INTEGER,
            org_id INTEGER,
            location_id INTEGER,
            position TEXT,
            position_id INTEGER,
            employment_type TEXT,
            status TEXT,
            hire_date TEXT,
            termination_date TEXT{tenant_col}
        );
        CREATE TABLE person_profile (
            id INTEGER PRIMARY KEY,
            party_id INTEGER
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
        CREATE UNIQUE INDEX idx_org_member_source_unique
            ON org_members(user_id, org_id, source);
        CREATE TABLE object_change_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            entity_id INTEGER,
            change_type TEXT NOT NULL,
            field_name TEXT,
            before_value TEXT,
            after_value TEXT,
            effective_date TEXT NOT NULL,
            effective_sequence INTEGER DEFAULT 1,
            applied_at TEXT,
            actor TEXT,
            reason_code TEXT,
            process_instance_id INTEGER{tenant_col}
        );
        CREATE TABLE process_instances (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            process_no TEXT,
            process_type TEXT NOT NULL,
            title TEXT NOT NULL,
            subject_party_id INTEGER,
            state TEXT DEFAULT 'draft',
            effective_date TEXT,
            state_changed_at TEXT,
            remark TEXT,
            created_by TEXT,
            created_at TEXT,
            updated_at TEXT{tenant_col}
        );
        CREATE TABLE journeys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            journey_no TEXT NOT NULL,
            process_instance_id INTEGER NOT NULL,
            journey_type TEXT NOT NULL,
            subject_party_id INTEGER NOT NULL,
            owner_party_id INTEGER NOT NULL,
            status TEXT DEFAULT 'draft',
            due_date TEXT NOT NULL,
            remark TEXT,
            completed_at TEXT,
            created_by TEXT,
            created_at TEXT,
            updated_at TEXT,
            updated_by TEXT{tenant_col},
            UNIQUE(journey_no)
        );
        CREATE TABLE journey_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            journey_id INTEGER NOT NULL,
            task_code TEXT NOT NULL,
            task_name TEXT NOT NULL,
            assignee_role TEXT,
            due_date TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            is_blocking INTEGER DEFAULT 0,
            remark TEXT,
            completed_at TEXT,
            created_by TEXT,
            created_at TEXT,
            updated_at TEXT,
            updated_by TEXT{tenant_col}
        );
        CREATE TABLE task_idempotency (
            id TEXT PRIMARY KEY,
            idem_key TEXT NOT NULL UNIQUE,
            scope TEXT NOT NULL DEFAULT 'task_attempt',
            task_id TEXT,
            workflow_run_id TEXT,
            attempt INTEGER,
            status TEXT NOT NULL DEFAULT 'claimed',
            result TEXT,
            created_at TEXT,
            completed_at TEXT
        );
        '''
    )
    conn.executescript(OUTBOX_DDL)


def seed_lifecycle_base(conn: sqlite3.Connection, *, person_id: int = 1001,
                        user_id: int = 9001, org_unit_id: int = 10,
                        position_id: int = 100, legal_entity_id: int = 1,
                        headcount_limit: int = 1) -> None:
    """M2 基础造数：人员 + 用户 + 组织 + 岗位（租户 1）。"""
    seed(conn, 'parties', [{'id': person_id, 'name': '张三'}])
    seed(conn, 'users', [{'id': user_id, 'username': 'u%s' % user_id,
                          'party_id': person_id, 'status': 'active',
                          'tenant_id': 1}])
    seed(conn, 'org_unit', [{
        'id': org_unit_id, 'code': 'OU%s' % org_unit_id,
        'name': '组织%s' % org_unit_id,
        'legal_entity_id': legal_entity_id,
        'security_org_id': org_unit_id, 'tenant_id': 1,
    }])
    seed(conn, 'position', [{
        'id': position_id, 'code': 'P%s' % position_id,
        'title': '工程师', 'org_unit_id': org_unit_id,
        'fte_capacity': 1.0, 'headcount_limit': headcount_limit,
        'hiring_status': 'open', 'status': 'active', 'tenant_id': 1,
    }])


def add_org_position(conn: sqlite3.Connection, *, org_unit_id: int,
                     position_id: int, legal_entity_id: int = 1,
                     headcount_limit: int = 1) -> None:
    """追加一套组织 + 岗位（调动目标用）。"""
    seed(conn, 'org_unit', [{
        'id': org_unit_id, 'code': 'OU%s' % org_unit_id,
        'name': '组织%s' % org_unit_id,
        'legal_entity_id': legal_entity_id,
        'security_org_id': org_unit_id, 'tenant_id': 1,
    }])
    seed(conn, 'position', [{
        'id': position_id, 'code': 'P%s' % position_id,
        'title': '工程师', 'org_unit_id': org_unit_id,
        'fte_capacity': 1.0, 'headcount_limit': headcount_limit,
        'hiring_status': 'open', 'status': 'active', 'tenant_id': 1,
    }])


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