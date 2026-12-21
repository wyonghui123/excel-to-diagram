# -*- coding: utf-8 -*-
"""M10c 规则运营测试夹具（DDL/DML 集中在 factories，测试文件不写裸 SQL）。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping

from meta.migrations import v619__rule_custom_field_table as v619

_DDL = """
CREATE TABLE IF NOT EXISTS decision_tables (
    created_at DATETIME, created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL, name VARCHAR(120) NOT NULL,
    object_id VARCHAR(64) NOT NULL, decision_type VARCHAR(40) NOT NULL,
    hit_policy VARCHAR(16) NOT NULL DEFAULT 'first',
    status VARCHAR(16) NOT NULL DEFAULT 'draft', version VARCHAR(40),
    effective_from DATETIME, effective_to DATETIME,
    previous_ids TEXT, description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS decision_table_entries (
    created_at DATETIME, created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    table_id INTEGER NOT NULL, seq INTEGER NOT NULL DEFAULT 1,
    condition_json TEXT NOT NULL, output_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    effective_from DATETIME, effective_to DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS decision_definitions (
    created_at DATETIME, created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key VARCHAR(120) NOT NULL, name VARCHAR(120) NOT NULL,
    source_kind VARCHAR(24) NOT NULL, source_table_code VARCHAR(64),
    source_object_id VARCHAR(64), source_rule_type VARCHAR(40),
    source_rule_key_prefix VARCHAR(120),
    status VARCHAR(16) NOT NULL DEFAULT 'draft', version VARCHAR(40),
    effective_from DATETIME, effective_to DATETIME,
    owner VARCHAR(100), previous_ids TEXT, description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS decision_dependencies (
    created_at DATETIME, created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER NOT NULL, depends_on_key VARCHAR(120) NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1, tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS decision_variants (
    created_at DATETIME, created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL, name VARCHAR(120) NOT NULL,
    target_type VARCHAR(32) NOT NULL, base_key VARCHAR(64) NOT NULL,
    variant_key VARCHAR(64) NOT NULL,
    scope_org_id VARCHAR(64), scope_document_type VARCHAR(64),
    scope_role_code VARCHAR(64), priority INTEGER NOT NULL DEFAULT 0,
    effective_from DATETIME, effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'draft', version VARCHAR(40),
    previous_ids TEXT, tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS approval_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL, name VARCHAR(120),
    status VARCHAR(16) NOT NULL DEFAULT 'active', version VARCHAR(40),
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS approval_policy_conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER NOT NULL, field_id VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


_PG_DS_CACHE = {}


def _is_pg_backend():
    from meta.core import db_backends as _db
    return _db.resolve_test_backend() != _db.BACKEND_SQLITE


def init_rule_ops_db(db_path: Path) -> sqlite3.Connection:
    if _is_pg_backend():
        from meta.tests import test_db_support as _tds
        conn = _tds.new_compat_conn('rule_ops.db')
        adapter = getattr(conn, '_adapter', conn)
        v619.migrate_pg(adapter)
        conn.executescript(_DDL)
        conn.commit()
        _PG_DS_CACHE[str(db_path)] = adapter
        return conn
    db_path = Path(db_path)
    sqlite3.connect(str(db_path)).close()
    v619.migrate(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.executescript(_DDL)
    conn.commit()
    return conn


def make_sqlite_data_source(db_path: Path):
    if _is_pg_backend():
        adapter = _PG_DS_CACHE.get(str(db_path))
        if adapter is None:
            from meta.tests import test_db_support as _tds
            adapter = _tds.make_ds(Path(db_path).parent, Path(db_path).name)
        return adapter
    from meta.core.datasource import get_data_source
    return get_data_source('sqlite', database=str(db_path))


def insert_decision_table(
        conn: sqlite3.Connection, *,
        table_id: int = 1, code: str = 'expense_limit_check',
        status: str = 'active', version: str = 'v1',
        decision_type: str = 'validation', hit_policy: str = 'first',
        object_id: str = 'sales_order', tenant_id: int = 1,
        entries: Iterable[Mapping[str, Any]] = ()) -> None:
    conn.execute(
        "INSERT INTO decision_tables (id, code, name, object_id, decision_type, "
        "hit_policy, status, version, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (table_id, code, code, object_id, decision_type, hit_policy, status,
         version, tenant_id))
    for index, entry in enumerate(entries, start=1):
        conn.execute(
            "INSERT INTO decision_table_entries (id, table_id, seq, condition_json, "
            "output_json, enabled, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (table_id * 100 + index, table_id, entry.get('seq', index),
             json.dumps(entry.get('condition', {}), ensure_ascii=False),
             json.dumps(entry.get('output', {}), ensure_ascii=False),
             entry.get('enabled', 1), tenant_id))
    conn.commit()


def insert_custom_field(conn: sqlite3.Connection, *,
                        tenant_id: int = 1, object_id: str = 'sales_order',
                        field_id: str = 'cf_cost', label: str = '成本',
                        data_type: str = 'number', status: str = 'active',
                        previous_ids: Iterable[str] = ()) -> None:
    conn.execute(
        "INSERT INTO rule_custom_fields "
        "(tenant_id, object_id, field_id, label, data_type, status, previous_ids) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (tenant_id, object_id, field_id, label, data_type, status,
         json.dumps(list(previous_ids or []), ensure_ascii=False)))
    conn.commit()


def insert_decision_definition(conn: sqlite3.Connection, *,
                               def_id: int, key: str, name: str,
                               source_kind: str = 'decision_table',
                               source_table_code: str = 'cost_check',
                               source_object_id: str = 'sales_order',
                               status: str = 'active', version: str = 'v1',
                               tenant_id: int = 1) -> None:
    conn.execute(
        "INSERT INTO decision_definitions "
        "(id, key, name, source_kind, source_table_code, source_object_id, "
        "status, version, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (def_id, key, name, source_kind, source_table_code, source_object_id,
         status, version, tenant_id))
    conn.commit()


def insert_decision_dependency(conn: sqlite3.Connection, *,
                               decision_id: int, depends_on_key: str,
                               seq: int = 1, tenant_id: int = 1) -> None:
    conn.execute(
        "INSERT INTO decision_dependencies "
        "(decision_id, depends_on_key, seq, tenant_id) VALUES (?, ?, ?, ?)",
        (decision_id, depends_on_key, seq, tenant_id))
    conn.commit()


def insert_decision_variant(conn: sqlite3.Connection, *,
                            code: str, name: str,
                            target_type: str = 'decision_table',
                            base_key: str = 'cost_check',
                            variant_key: str = 'cost_check',
                            status: str = 'active', version: str = 'v1',
                            tenant_id: int = 1) -> None:
    conn.execute(
        "INSERT INTO decision_variants "
        "(code, name, target_type, base_key, variant_key, status, version, tenant_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (code, name, target_type, base_key, variant_key, status, version, tenant_id))
    conn.commit()


def insert_approval_policy_ref(conn: sqlite3.Connection, *,
                               policy_id: int = 1, code: str = 'AP_COST',
                               name: str = '成本审批', field_id: str = 'cf_cost',
                               status: str = 'active', version: str = 'v1',
                               tenant_id: int = 1) -> None:
    conn.execute(
        "INSERT INTO approval_policies "
        "(id, code, name, status, version, tenant_id) VALUES (?, ?, ?, ?, ?, ?)",
        (policy_id, code, name, status, version, tenant_id))
    conn.execute(
        "INSERT INTO approval_policy_conditions "
        "(policy_id, field_id, tenant_id) VALUES (?, ?, ?)",
        (policy_id, field_id, tenant_id))
    conn.commit()


def status_counts(conn: sqlite3.Connection, code: str) -> Dict[str, int]:
    rows = conn.execute(
        "SELECT status, COUNT(*) FROM decision_tables WHERE code = ? "
        "GROUP BY status", (code,)).fetchall()
    return {str(status): int(count) for status, count in rows}


def entry_output(conn: sqlite3.Connection, table_id: int) -> str:
    row = conn.execute(
        "SELECT output_json FROM decision_table_entries WHERE table_id = ? "
        "ORDER BY seq, id LIMIT 1", (table_id,)).fetchone()
    return str(row[0]) if row else ''


def draft_table_id(conn: sqlite3.Connection, code: str) -> Any:
    row = conn.execute(
        "SELECT id FROM decision_tables WHERE code = ? AND status = 'draft' "
        "ORDER BY id DESC LIMIT 1", (code,)).fetchone()
    return row[0] if row else None
