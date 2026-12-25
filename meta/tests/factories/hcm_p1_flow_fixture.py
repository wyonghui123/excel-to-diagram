# -*- coding: utf-8 -*-
"""P1-2 流程四态 / 人员旅程 / 编制校验测试种子（DML 集中于此）。

仅创建测试所需的最小列子集；真实建表语句见 generated_schema.sql。
"""
from typing import Any, Dict, List, Optional

from meta.core.event_outbox import OUTBOX_DDL
from meta.tests.factories.person_credential_fixture import create_outbox  # noqa: F401

FLOW_DDL = """
CREATE TABLE IF NOT EXISTS process_instances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    process_no VARCHAR(64) NOT NULL,
    process_type VARCHAR(32) NOT NULL,
    title VARCHAR(300) NOT NULL,
    subject_party_id INTEGER,
    state VARCHAR(24) NOT NULL DEFAULT 'draft',
    effective_date DATE,
    state_changed_at DATETIME,
    failed_step VARCHAR(64),
    is_retryable BOOLEAN DEFAULT 0,
    completed_at DATETIME,
    remark VARCHAR(1000),
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS journeys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    journey_no VARCHAR(64) NOT NULL,
    process_instance_id INTEGER NOT NULL,
    journey_type VARCHAR(24) NOT NULL,
    subject_party_id INTEGER NOT NULL,
    owner_party_id INTEGER NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'draft',
    due_date DATE NOT NULL,
    completed_at DATETIME,
    remark VARCHAR(1000),
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS journey_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    journey_id INTEGER NOT NULL,
    task_code VARCHAR(64) NOT NULL,
    task_name VARCHAR(300) NOT NULL,
    assignee_role VARCHAR(64) NOT NULL,
    due_date DATE NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    is_blocking BOOLEAN NOT NULL DEFAULT 0,
    completed_at DATETIME,
    remark VARCHAR(1000),
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_no VARCHAR(64),
    name VARCHAR(200),
    org_id INTEGER,
    position VARCHAR(200),
    status VARCHAR(24) NOT NULL DEFAULT 'active',
    hire_date DATE,
    termination_date DATE
);

CREATE TABLE IF NOT EXISTS global_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    home_employment_id INTEGER NOT NULL,
    host_org_id INTEGER,
    headcount_treatment VARCHAR(16) NOT NULL DEFAULT 'home_only',
    status VARCHAR(24) NOT NULL DEFAULT 'active',
    start_date DATE,
    expected_end_date DATE,
    actual_end_date DATE
);
"""


#: 旅程模板配置表（仅模板读取用例按需创建；默认不建表 → load_template 走冻结种子）
JOURNEY_TEMPLATE_DDL = """
CREATE TABLE IF NOT EXISTS journey_template_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    journey_type VARCHAR(20) NOT NULL,
    task_code VARCHAR(64) NOT NULL,
    assignee_role VARCHAR(40),
    due_days INTEGER,
    is_blocking INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 10,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL
);
"""


#: 审计流水最小列子集（PTOM J4 force 完成审计用例按需创建；真实 DDL 见 generated_schema.sql）
AUDIT_LOG_DDL = """
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER,
    object_type VARCHAR(100),
    object_id VARCHAR(100),
    action VARCHAR(100),
    field_name VARCHAR(100),
    old_value TEXT,
    new_value TEXT,
    user_id VARCHAR(100),
    user_name VARCHAR(100),
    ip_address VARCHAR(64),
    user_agent VARCHAR(300),
    created_at DATETIME,
    trace_id VARCHAR(64),
    transaction_id VARCHAR(100),
    change_set_id VARCHAR(100),
    reason_code VARCHAR(100),
    agent_id VARCHAR(100),
    agent_session_id VARCHAR(100),
    tool_call_id VARCHAR(100),
    agent_reasoning TEXT,
    status VARCHAR(32),
    error_message TEXT,
    extra_data TEXT,
    parent_object_type VARCHAR(100),
    parent_object_id VARCHAR(100),
    log_category VARCHAR(32),
    log_level VARCHAR(16),
    outcome VARCHAR(32),
    retention_until DATETIME,
    cascade_root_id VARCHAR(100),
    cascade_root_action VARCHAR(64)
);
"""


def create_flow_schema(conn) -> None:
    conn.executescript(FLOW_DDL)


def create_audit_schema(conn) -> None:
    conn.executescript(AUDIT_LOG_DDL)


def create_journey_template_schema(conn) -> None:
    conn.executescript(JOURNEY_TEMPLATE_DDL)


def _insert(conn, table: str, data: Dict[str, Any]) -> int:
    columns = ', '.join(data.keys())
    placeholders = ', '.join(['?'] * len(data))
    cursor = conn.execute(
        'INSERT INTO %s (%s) VALUES (%s)' % (table, columns, placeholders),
        list(data.values()))
    return int(cursor.lastrowid)


def seed_process_instance(conn, **overrides: Any) -> int:
    data = {
        'tenant_id': 1,
        'process_no': 'PI-TEST-%s' % id(object()),
        'process_type': 'onboarding',
        'title': '入职流程',
        'subject_party_id': 9001,
        'state': 'draft',
        'created_by': 'tester',
        'created_at': '2026-12-06T09:00:00',
        'updated_at': '2026-12-06T09:00:00',
    }
    data.update(overrides)
    return _insert(conn, 'process_instances', data)


def seed_employee(conn, **overrides: Any) -> int:
    data = {
        'tenant_id': 1,
        'employee_no': 'E-%s' % id(object()),
        'name': '测试员工',
        'org_id': 100,
        'position': '工程师',
        'status': 'active',
        'hire_date': '2025-01-01',
        'termination_date': None,
    }
    data.update(overrides)
    return _insert(conn, 'employees', data)


def seed_journey_template_item(conn, **overrides: Any) -> int:
    data = {
        'tenant_id': 1,
        'journey_type': 'onboarding',
        'task_code': 'training',
        'assignee_role': 'hr',
        'due_days': 0,
        'is_blocking': 0,
        'sort_order': 10,
        'is_enabled': 1,
        'created_at': '2026-12-25T09:00:00',
    }
    data.update(overrides)
    return _insert(conn, 'journey_template_items', data)


def seed_assignment(conn, **overrides: Any) -> int:
    data = {
        'tenant_id': 1,
        'home_employment_id': 1,
        'host_org_id': 200,
        'headcount_treatment': 'home_only',
        'status': 'active',
        'start_date': '2026-01-01',
        'expected_end_date': '2026-12-31',
        'actual_end_date': None,
    }
    data.update(overrides)
    return _insert(conn, 'global_assignments', data)


def fetch_rows(conn, table: str, where: Optional[str] = None,
               params: Optional[List[Any]] = None) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s' % table
    if where:
        sql += ' WHERE %s' % where
    cursor = conn.execute(sql, params or [])
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def fetch_outbox(conn, event_name: Optional[str] = None) -> List[Dict[str, Any]]:
    if event_name is None:
        return fetch_rows(conn, 'event_outbox', None, None)
    return fetch_rows(conn, 'event_outbox', 'event_name = ?', [event_name])