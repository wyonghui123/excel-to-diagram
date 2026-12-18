# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 新建 BO 表按平台既有迁移口径直写 DDL + 索引，与 generated_schema.sql 逐字一致。
"""v606 — 命名决策与显式依赖两表（spec-rule-model-evolution §9.5 / FR-006 / M5）。

覆盖:
  1. decision_definitions（命名决策定义）；
  2. decision_dependencies（显式依赖子表，decision_id 外键级联）。

幂等: CREATE TABLE/INDEX IF NOT EXISTS。
回滚: 仅当两表均为空时删除。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, Tuple

TABLES: Tuple[str, ...] = ('decision_definitions', 'decision_dependencies')

TABLE_DDL: Dict[str, str] = {
    'decision_definitions': """
CREATE TABLE IF NOT EXISTS decision_definitions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key VARCHAR(120) NOT NULL,
    name VARCHAR(120) NOT NULL,
    source_kind VARCHAR(24) NOT NULL,
    source_table_code VARCHAR(64),
    source_object_id VARCHAR(64),
    source_rule_type VARCHAR(40),
    source_rule_key_prefix VARCHAR(120),
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    version VARCHAR(40),
    effective_from DATETIME,
    effective_to DATETIME,
    owner VARCHAR(100),
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)""",
    'decision_dependencies': """
CREATE TABLE IF NOT EXISTS decision_dependencies (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER NOT NULL,
    depends_on_key VARCHAR(120) NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (decision_id) REFERENCES decision_definitions(id)
)""",
}

INDEX_SQLS: Tuple[str, ...] = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_decision_definition_active "
    "ON decision_definitions(tenant_id, key) WHERE status = 'active'",
    "CREATE INDEX IF NOT EXISTS idx_decision_definition_table "
    "ON decision_definitions(source_table_code)",
    "CREATE INDEX IF NOT EXISTS idx_decision_definition_rule_set "
    "ON decision_definitions(source_object_id, source_rule_type)",
    "CREATE INDEX IF NOT EXISTS idx_decision_definitions_tenant "
    "ON decision_definitions(tenant_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uidx_decision_dependency_pair "
    "ON decision_dependencies(tenant_id, decision_id, depends_on_key)",
    "CREATE INDEX IF NOT EXISTS idx_decision_dependency_reverse "
    "ON decision_dependencies(depends_on_key)",
    "CREATE INDEX IF NOT EXISTS idx_decision_dependencies_seq "
    "ON decision_dependencies(seq)",
    "CREATE INDEX IF NOT EXISTS idx_decision_dependencies_tenant "
    "ON decision_dependencies(tenant_id)",
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v606] DB 不存在: {0}'.format(db_path))
        return False
    conn = _connect(db_path)
    try:
        conn.execute('PRAGMA foreign_keys=OFF')
        for table in TABLES:
            conn.execute(TABLE_DDL[table])
        for sql in INDEX_SQLS:
            conn.execute(sql)
        conn.commit()
        print('[v606] 完成: {0}'.format(', '.join(TABLES)))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v606 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        existing = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in TABLES:
            if table not in existing:
                print('[v606 verify] FAIL: 缺表 {0}'.format(table))
                return False
            columns = [row[1] for row in conn.execute(
                'PRAGMA table_info("{0}")'.format(table))]
            if 'tenant_id' not in columns:
                print('[v606 verify] FAIL: {0} 缺 tenant_id'.format(table))
                return False
        print('[v606 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = _connect(db_path)
    try:
        for table in TABLES:
            row = conn.execute(
                'SELECT COUNT(*) FROM "{0}"'.format(table)).fetchone()
            if row and int(row[0] or 0) > 0:
                print('[v606 rollback] SKIP: {0} 非空'.format(table))
                return False
        for sql in reversed(INDEX_SQLS):
            name = sql.split('INDEX IF NOT EXISTS ', 1)[1].split(' ', 1)[0]
            conn.execute('DROP INDEX IF EXISTS "{0}"'.format(name))
        conn.execute('DROP TABLE IF EXISTS decision_dependencies')
        conn.execute('DROP TABLE IF EXISTS decision_definitions')
        conn.commit()
        print('[v606 rollback] 完成')
        return True
    finally:
        conn.close()


downgrade = rollback
