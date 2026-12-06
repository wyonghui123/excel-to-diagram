# -*- coding: utf-8 -*-
"""P1-1 技能域 / 分类复核 / 回国计划测试种子（DML 集中于此）。

仅创建测试所需的最小列子集；真实建表语句见 ``generated_schema.sql``。
覆盖: ``external_workers`` / ``tasks`` / ``global_assignments`` /
``repatriation_plans`` / ``event_outbox``。
"""
from typing import Any, Dict, List, Optional

from meta.tests.factories.person_credential_fixture import create_outbox

EXTERNAL_WORKER_DDL = """
CREATE TABLE IF NOT EXISTS external_workers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    external_worker_no VARCHAR(40) NOT NULL,
    person_id INTEGER,
    engagement_id INTEGER,
    worker_category VARCHAR(32),
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    classification_status VARCHAR(32),
    classification_review_date DATETIME,
    updated_at DATETIME
);
"""

TASKS_DDL = """
CREATE TABLE IF NOT EXISTS tasks (
    id VARCHAR(64) PRIMARY KEY,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    title VARCHAR(200) NOT NULL,
    description TEXT,
    type VARCHAR(32) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    priority VARCHAR(8) NOT NULL DEFAULT 'P2',
    executor_type VARCHAR(20) NOT NULL,
    assign_policy VARCHAR(20),
    due_at DATETIME,
    inputs TEXT,
    doc_ref VARCHAR(200),
    doc_ref_type VARCHAR(40),
    doc_ref_id INTEGER,
    created_by VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME
);
"""

GLOBAL_ASSIGNMENT_DDL = """
CREATE TABLE IF NOT EXISTS global_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    person_id INTEGER NOT NULL,
    home_employment_id INTEGER NOT NULL,
    host_employment_id INTEGER,
    assignment_type VARCHAR(32) NOT NULL DEFAULT 'long_term',
    host_legal_entity_id INTEGER NOT NULL,
    host_country VARCHAR(3) NOT NULL,
    host_org_id INTEGER,
    host_position_id INTEGER,
    start_date DATETIME NOT NULL,
    expected_end_date DATETIME,
    actual_end_date DATETIME,
    status VARCHAR(32) NOT NULL DEFAULT 'draft',
    headcount_treatment VARCHAR(20) NOT NULL DEFAULT 'home_only',
    is_keep_home_payroll INTEGER DEFAULT 1,
    updated_at DATETIME
);
"""

REPATRIATION_PLAN_DDL = """
CREATE TABLE IF NOT EXISTS repatriation_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    global_assignment_id INTEGER NOT NULL,
    planned_return_date DATETIME,
    target_position_id INTEGER,
    placement_mode VARCHAR(16) NOT NULL DEFAULT 'same_position',
    non_compete_end_date DATETIME,
    confidentiality_end_date DATETIME,
    created_at DATETIME,
    updated_at DATETIME
);
"""


def create_schema(conn) -> None:
    conn.executescript(
        EXTERNAL_WORKER_DDL + TASKS_DDL + GLOBAL_ASSIGNMENT_DDL
        + REPATRIATION_PLAN_DDL)


def seed_external_worker(conn, **overrides: Any) -> int:
    data = {
        'tenant_id': 1,
        'external_worker_no': 'EW-%s' % id(overrides),
        'person_id': 2001,
        'engagement_id': 3001,
        'worker_category': 'contractor',
        'status': 'active',
        'classification_status': 'classified',
        'classification_review_date': None,
        'updated_at': None,
    }
    data.update(overrides)
    columns = ', '.join(data.keys())
    placeholders = ', '.join(['?'] * len(data))
    cursor = conn.execute(
        'INSERT INTO external_workers (%s) VALUES (%s)'
        % (columns, placeholders),
        list(data.values()))
    return int(cursor.lastrowid)


def get_external_worker(conn, worker_id: int) -> Dict[str, Any]:
    cursor = conn.execute(
        'SELECT * FROM external_workers WHERE id = ?', [worker_id])
    columns = [desc[0] for desc in cursor.description]
    row = cursor.fetchone()
    return dict(zip(columns, row)) if row else {}


def seed_global_assignment(conn, **overrides: Any) -> int:
    data = {
        'tenant_id': 1,
        'person_id': 4001,
        'home_employment_id': 5001,
        'host_employment_id': 5002,
        'assignment_type': 'long_term',
        'host_legal_entity_id': 7001,
        'host_country': 'SGP',
        'start_date': '2025-01-01',
        'expected_end_date': '2026-12-31',
        'actual_end_date': None,
        'status': 'active',
        'headcount_treatment': 'host_only',
        'is_keep_home_payroll': 1,
        'updated_at': None,
    }
    data.update(overrides)
    columns = ', '.join(data.keys())
    placeholders = ', '.join(['?'] * len(data))
    cursor = conn.execute(
        'INSERT INTO global_assignments (%s) VALUES (%s)'
        % (columns, placeholders),
        list(data.values()))
    return int(cursor.lastrowid)


def get_global_assignment(conn, assignment_id: int) -> Dict[str, Any]:
    cursor = conn.execute(
        'SELECT * FROM global_assignments WHERE id = ?', [assignment_id])
    columns = [desc[0] for desc in cursor.description]
    row = cursor.fetchone()
    return dict(zip(columns, row)) if row else {}


def seed_repatriation_plan(conn, **overrides: Any) -> int:
    data = {
        'tenant_id': 1,
        'global_assignment_id': 0,
        'planned_return_date': '2026-12-01',
        'target_position_id': None,
        'placement_mode': 'same_position',
        'created_at': None,
        'updated_at': None,
    }
    data.update(overrides)
    columns = ', '.join(data.keys())
    placeholders = ', '.join(['?'] * len(data))
    cursor = conn.execute(
        'INSERT INTO repatriation_plans (%s) VALUES (%s)'
        % (columns, placeholders),
        list(data.values()))
    return int(cursor.lastrowid)


def fetch_tasks(conn, doc_ref_id: Optional[int] = None) -> List[Dict[str, Any]]:
    if doc_ref_id is None:
        cursor = conn.execute('SELECT * FROM tasks ORDER BY created_at, id')
    else:
        cursor = conn.execute(
            'SELECT * FROM tasks WHERE doc_ref_id = ? ORDER BY created_at, id',
            [doc_ref_id])
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def fetch_outbox(conn, event_name: Optional[str] = None) -> List[Dict[str, Any]]:
    if event_name is None:
        cursor = conn.execute('SELECT * FROM event_outbox ORDER BY id')
    else:
        cursor = conn.execute(
            'SELECT * FROM event_outbox WHERE event_name = ? ORDER BY id',
            [event_name])
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


__all__ = [
    'create_schema',
    'create_outbox',
    'seed_external_worker',
    'get_external_worker',
    'seed_global_assignment',
    'get_global_assignment',
    'seed_repatriation_plan',
    'fetch_tasks',
    'fetch_outbox',
]