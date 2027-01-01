# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移创建 doc_flow_rule_revision 表/索引并回填既有 effective 规则基线版本（L25 S4）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移结构（生产不执行 down migration）。
"""v673 — doc_flow_rule_revision 版本表与基线回填（L25 S4-01 / S4-04）。

内容:
  1. 创建 doc_flow_rule_revision（tenant_id/rule_id/version_no/status/snapshot_json...）；
  2. 唯一索引 (tenant_id, rule_id, version_no) 与状态索引；
  3. 为既有 doc_flow_rule effective 行回填 version_no=1 published 快照（幂等）；
  4. 与 meta/schemas/doc_flow_rule_revision.yaml 元数据声明一致。

幂等: CREATE TABLE/INDEX IF NOT EXISTS；回填按唯一键逐条判存。
回滚: 删除版本表与索引（effective 规则表不受影响）。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

from meta.migrations._migration_schema import (
    index_names,
    table_columns,
    has_table,
)

MIGRATION_NAME = 'v673__doc_flow_rule_revision'
TABLE = 'doc_flow_rule_revision'
RULE_TABLE = 'doc_flow_rule'

COLUMNS: Tuple[str, ...] = (
    'id', 'tenant_id', 'rule_id', 'version_no', 'status', 'snapshot_json',
    'change_summary', 'created_by', 'created_at', 'published_by',
    'published_at', 'based_on_version',
)

EXPECTED_INDEXES: Tuple[str, ...] = (
    'uq_doc_flow_rule_revision_version',
    'idx_doc_flow_rule_revision_status',
)

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS doc_flow_rule_revision (
    id                INTEGER PRIMARY KEY,
    tenant_id         INTEGER NOT NULL DEFAULT 0,
    rule_id           TEXT NOT NULL,
    version_no        INTEGER NOT NULL DEFAULT 1,
    status            TEXT NOT NULL DEFAULT 'draft',
    snapshot_json     TEXT NOT NULL DEFAULT '{}',
    change_summary    TEXT,
    created_by        TEXT,
    created_at        TEXT,
    published_by      TEXT,
    published_at      TEXT,
    based_on_version  INTEGER
)
"""

_CREATE_PG_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS doc_flow_rule_revision (
    id                BIGSERIAL PRIMARY KEY,
    tenant_id         INTEGER NOT NULL DEFAULT 0,
    rule_id           TEXT NOT NULL,
    version_no        INTEGER NOT NULL DEFAULT 1,
    status            TEXT NOT NULL DEFAULT 'draft',
    snapshot_json     TEXT NOT NULL DEFAULT '{}',
    change_summary    TEXT,
    created_by        TEXT,
    created_at        TEXT,
    published_by      TEXT,
    published_at      TEXT,
    based_on_version  INTEGER
)
"""

_UQ_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_doc_flow_rule_revision_version "
    "ON doc_flow_rule_revision(tenant_id, rule_id, version_no)")
_STATUS_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_doc_flow_rule_revision_status "
    "ON doc_flow_rule_revision(tenant_id, rule_id, status)")


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return ['v621__doc_flow_rule_tenant_overrides.py']


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def ensure_table(data_source) -> None:
    """幂等建表/补索引（sqlite 连接或平台 data_source 均可调用）。"""
    data_source.execute(_CREATE_TABLE_SQL)
    data_source.execute(_UQ_INDEX_SQL)
    data_source.execute(_STATUS_INDEX_SQL)


def _rows_as_dicts(conn, sql: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    columns = [item[0] for item in (cursor.description or [])]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _backfill_baseline(conn) -> int:
    """为既有 doc_flow_rule effective 行生成 version_no=1 published 快照（幂等）。"""
    if not has_table(conn, RULE_TABLE):
        return 0
    try:
        from meta.core.doc_conversion_contract import (
            RULE_DECLARATION_FIELDS, normalize_rule_declaration,
        )
    except Exception:  # noqa: BLE001 - 极端环境下跳过回填，不阻断建表
        return 0
    select_cols = ', '.join(
        ['tenant_id', 'rule_id'] + list(RULE_DECLARATION_FIELDS))
    try:
        rows = _rows_as_dicts(
            conn, "SELECT %s FROM %s ORDER BY tenant_id, rule_id" % (
                select_cols, RULE_TABLE))
    except Exception:  # noqa: BLE001 - 旧库缺列时跳过
        return 0
    inserted = 0
    now = _now()
    for row in rows:
        tenant_id = int(row.get('tenant_id') or 0)
        rule_id = str(row.get('rule_id') or '')
        if not rule_id:
            continue
        exists = conn.execute(
            "SELECT 1 FROM %s WHERE tenant_id = ? AND rule_id = ? "
            "AND version_no = 1 LIMIT 1" % TABLE,
            (tenant_id, rule_id),
        ).fetchone()
        if exists:
            continue
        snapshot = normalize_rule_declaration(row)
        conn.execute(
            "INSERT INTO %s (tenant_id, rule_id, version_no, status, "
            "snapshot_json, change_summary, created_by, created_at, "
            "published_by, published_at, based_on_version) "
            "VALUES (?, ?, 1, 'published', ?, ?, ?, ?, ?, ?, NULL)" % TABLE,
            (
                tenant_id, rule_id,
                json.dumps(snapshot, ensure_ascii=False, sort_keys=True),
                'baseline backfill (v673)', 'migration:v673', now,
                'migration:v673', now,
            ),
        )
        inserted += 1
    return inserted


def migrate_conn(conn) -> bool:
    ensure_table(conn)
    _backfill_baseline(conn)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v673] DB 不存在: %s' % path)
        return False
    conn = _connect(path)
    try:
        print('[v673] 开始: doc_flow_rule_revision 版本表与基线回填')
        migrate_conn(conn)
        conn.commit()
        print('[v673] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not has_table(conn, TABLE):
        print('[v673 verify] FAIL: 表不存在')
        return False
    columns = set(table_columns(conn, TABLE))
    missing_cols = [col for col in COLUMNS if col not in columns]
    if missing_cols:
        print('[v673 verify] FAIL: 缺列 %s' % missing_cols)
        return False
    indexes = set(index_names(conn, TABLE))
    missing_idx = [idx for idx in EXPECTED_INDEXES if idx not in indexes]
    if missing_idx:
        print('[v673 verify] FAIL: 缺索引 %s' % missing_idx)
        return False
    if has_table(conn, RULE_TABLE):
        missing = conn.execute(
            "SELECT COUNT(*) FROM %s r WHERE NOT EXISTS ("
            " SELECT 1 FROM %s rev WHERE rev.tenant_id = r.tenant_id"
            " AND rev.rule_id = r.rule_id AND rev.version_no = 1)" % (
                RULE_TABLE, TABLE)
        ).fetchone()[0]
        if missing:
            print('[v673 verify] FAIL: %d 条规则缺 v1 基线版本' % missing)
            return False
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v673 verify] FAIL: DB 不存在')
        return False
    conn = _connect(path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        conn.execute("DROP INDEX IF EXISTS idx_doc_flow_rule_revision_status")
        conn.execute("DROP INDEX IF EXISTS uq_doc_flow_rule_revision_version")
        conn.execute("DROP TABLE IF EXISTS doc_flow_rule_revision")
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = _connect(path)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建表/索引 + 回填基线版本。"""
    data_source.execute(_CREATE_PG_TABLE_SQL)
    data_source.execute(_UQ_INDEX_SQL)
    data_source.execute(_STATUS_INDEX_SQL)
    try:
        from meta.core.doc_conversion_contract import (
            RULE_DECLARATION_FIELDS, normalize_rule_declaration,
        )
    except Exception:  # noqa: BLE001
        return True
    select_cols = ', '.join(
        ['tenant_id', 'rule_id'] + list(RULE_DECLARATION_FIELDS))
    try:
        cursor = data_source.execute(
            "SELECT %s FROM %s ORDER BY tenant_id, rule_id" % (
                select_cols, RULE_TABLE))
        columns = [item[0] for item in (cursor.description or [])]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
    except Exception:  # noqa: BLE001
        return True
    now = _now()
    for row in rows:
        tenant_id = int(row.get('tenant_id') or 0)
        rule_id = str(row.get('rule_id') or '')
        if not rule_id:
            continue
        snapshot = normalize_rule_declaration(row)
        try:
            data_source.execute(
                "INSERT INTO %s (tenant_id, rule_id, version_no, status, "
                "snapshot_json, change_summary, created_by, created_at, "
                "published_by, published_at, based_on_version) "
                "VALUES (?, ?, 1, 'published', ?, ?, ?, ?, ?, ?, NULL) "
                "ON CONFLICT (tenant_id, rule_id, version_no) DO NOTHING" % TABLE,
                (
                    tenant_id, rule_id,
                    json.dumps(snapshot, ensure_ascii=False, sort_keys=True),
                    'baseline backfill (v673)', 'migration:v673', now,
                    'migration:v673', now,
                ),
            )
        except Exception:  # noqa: BLE001 - 并发幂等
            pass
    return True


downgrade = rollback
