# -*- coding: utf-8 -*-
"""P0-1 人员证件到期测试种子（DML 集中于此）。

仅创建测试所需的最小列子集；真实建表语句见 generated_schema.sql。
"""
import hashlib
from typing import Any, Dict, List, Optional

from meta.core.event_outbox import OUTBOX_DDL

IDENTIFICATION_DDL = """
CREATE TABLE IF NOT EXISTS person_identifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL,
    id_type VARCHAR(32) NOT NULL,
    id_number_encrypted TEXT,
    id_number_hash CHAR(64),
    issuing_country CHAR(3),
    issue_date DATE,
    expiry_date DATE,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
"""


def create_schema(conn) -> None:
    conn.executescript(IDENTIFICATION_DDL)


def create_outbox(conn) -> None:
    conn.executescript(OUTBOX_DDL)


def seed_identification(conn, **overrides: Any) -> int:
    """插入一条证件记录并返回 id。"""
    data = {
        'tenant_id': 1,
        'person_id': 1001,
        'id_type': 'passport',
        'id_number_encrypted': 'enc',
        'issuing_country': 'CHN',
        'issue_date': '2020-01-01',
        'expiry_date': None,
        'status': 'active',
    }
    data.update(overrides)
    id_number = overrides.get('id_number') or 'ID-%s' % id(data)
    data['id_number_hash'] = overrides.get(
        'id_number_hash',
        hashlib.sha256(str(id_number).encode('utf-8')).hexdigest())
    data.pop('id_number', None)
    columns = ', '.join(data.keys())
    placeholders = ', '.join(['?'] * len(data))
    cursor = conn.execute(
        'INSERT INTO person_identifications (%s) VALUES (%s)'
        % (columns, placeholders),
        list(data.values()))
    return int(cursor.lastrowid)


def set_status(conn, identification_id: int, status: str) -> None:
    conn.execute(
        'UPDATE person_identifications SET status = ? WHERE id = ?',
        [status, identification_id])


def fetch_identifications(conn, tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    if tenant_id is None:
        cursor = conn.execute('SELECT * FROM person_identifications ORDER BY id')
    else:
        cursor = conn.execute(
            'SELECT * FROM person_identifications WHERE tenant_id = ? ORDER BY id',
            [tenant_id])
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]