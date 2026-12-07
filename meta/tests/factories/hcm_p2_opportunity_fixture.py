# -*- coding: utf-8 -*-
"""P2 内部机会 / Gig 承接测试种子（DML 集中于此）。

仅创建测试所需的最小列子集；真实建表语句见 generated_schema.sql。
技能 / 资质表按 SS9 口径只保留匹配所需列（holder_party_id + 状态 + 到期）。
"""
from typing import Any, Dict, List, Optional

from meta.tests.factories.hcm_p1_flow_fixture import (  # noqa: F401
    create_outbox,
    fetch_outbox,
    fetch_rows,
)

P2_DDL = """
CREATE TABLE IF NOT EXISTS internal_opportunities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    opportunity_no VARCHAR(64) NOT NULL,
    title VARCHAR(300) NOT NULL,
    opportunity_type VARCHAR(16) NOT NULL DEFAULT 'gig',
    owner_party_id INTEGER NOT NULL,
    required_skills TEXT,
    required_qualifications TEXT,
    slots INTEGER NOT NULL DEFAULT 1,
    start_date DATE,
    end_date DATE,
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    published_at DATETIME,
    closed_at DATETIME,
    remark TEXT,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS gig_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    assignment_no VARCHAR(64) NOT NULL,
    opportunity_id INTEGER NOT NULL,
    assignee_party_id INTEGER NOT NULL,
    assignee_ref_id INTEGER,
    match_score INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    start_date DATE,
    end_date DATE,
    completed_at DATETIME,
    cancelled_at DATETIME,
    remark TEXT,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS person_skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    holder_party_id INTEGER NOT NULL,
    holder_ref_id INTEGER,
    skill_id INTEGER NOT NULL,
    level INTEGER DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'unverified',
    verification_status VARCHAR(16) DEFAULT 'not_verified',
    expiry_date DATE
);

CREATE TABLE IF NOT EXISTS qualification_holdings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    holder_party_id INTEGER NOT NULL,
    holder_ref_id INTEGER,
    qualification_code VARCHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'unverified',
    verification_status VARCHAR(16) DEFAULT 'not_verified',
    expiry_date DATE
);
"""


def create_p2_schema(conn) -> None:
    conn.executescript(P2_DDL)


def _insert(conn, table: str, data: Dict[str, Any]) -> int:
    columns = ', '.join(data.keys())
    placeholders = ', '.join(['?'] * len(data))
    cursor = conn.execute(
        'INSERT INTO %s (%s) VALUES (%s)' % (table, columns, placeholders),
        list(data.values()))
    return int(cursor.lastrowid)


def seed_person_skill(conn, holder_party_id: int, skill_id: int, *,
                      level: int = 3,
                      status: str = 'valid',
                      expiry_date: Optional[str] = None,
                      holder_ref_id: Optional[int] = None) -> int:
    return _insert(conn, 'person_skills', {
        'tenant_id': 1,
        'holder_party_id': holder_party_id,
        'holder_ref_id': holder_ref_id,
        'skill_id': skill_id,
        'level': level,
        'status': status,
        'verification_status': 'verified',
        'expiry_date': expiry_date,
    })


def seed_qualification(conn, holder_party_id: int, qualification_code: str, *,
                       status: str = 'valid',
                       expiry_date: Optional[str] = None,
                       holder_ref_id: Optional[int] = None) -> int:
    return _insert(conn, 'qualification_holdings', {
        'tenant_id': 1,
        'holder_party_id': holder_party_id,
        'holder_ref_id': holder_ref_id,
        'qualification_code': qualification_code,
        'status': status,
        'verification_status': 'verified',
        'expiry_date': expiry_date,
    })