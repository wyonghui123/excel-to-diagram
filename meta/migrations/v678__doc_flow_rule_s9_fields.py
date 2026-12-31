# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移仅做 additive 列扩展（无数据改写、无 DDL 重写）。
"""v678 — S9-2a 规则声明 additive 字段（edge_kind/reversal_anchor/
idem_key_fields/origin_ref_fields/return_base_field）。

回滚：additive 列不删除（保留列值由旧版本忽略），返回 True 表示可安全回滚。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List

MIGRATION_NAME = 'v678__doc_flow_rule_s9_fields'
TABLE = 'doc_flow_rule'

COLUMNS = (
    ('edge_kind', "TEXT NOT NULL DEFAULT 'normal'"),
    ('reversal_anchor', "TEXT NOT NULL DEFAULT 'auto'"),
    ('idem_key_fields', "TEXT NOT NULL DEFAULT '[]'"),
    ('origin_ref_fields', "TEXT NOT NULL DEFAULT '{}'"),
    ('return_base_field', "TEXT NOT NULL DEFAULT ''"),
)


def requires_tables() -> list:
    return [TABLE]


def prerequisites() -> list:
    return ['v621__doc_flow_rule_tenant_overrides.py']


def _table_exists(conn) -> bool:
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(TABLE))
    try:
        conn.execute('SELECT 1 FROM %s LIMIT 1' % TABLE)
        return True
    except Exception:  # noqa: BLE001 - 表缺失
        return False


def _existing_columns(conn) -> set:
    existing = set()
    for name, _ in COLUMNS:
        try:
            conn.execute('SELECT %s FROM %s LIMIT 1' % (name, TABLE))
            existing.add(name)
        except Exception:  # noqa: BLE001 - 列缺失
            continue
    return existing


def _apply(conn) -> Dict[str, Any]:
    if not _table_exists(conn):
        raise RuntimeError('缺少前置表: %s' % TABLE)
    existing = _existing_columns(conn)
    added: List[str] = []
    for name, ddl in COLUMNS:
        if name in existing:
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (TABLE, name, ddl))
        added.append(name)
    return {'added': added}


def _verify_conn(conn) -> bool:
    if not _table_exists(conn):
        print('[v678 verify] FAIL: 缺表 %s' % TABLE)
        return False
    existing = _existing_columns(conn)
    missing = [name for name, _ in COLUMNS if name not in existing]
    if missing:
        print('[v678 verify] FAIL: 缺列 %s' % missing)
        return False
    print('[v678 verify] PASS')
    return True


def verify_conn(conn) -> bool:
    return _verify_conn(conn)


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v678 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def migrate_conn(conn) -> bool:
    result = _apply(conn)
    print('[v678] 完成: 新增列 %s' % (result['added'] or '无（已存在）'))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v678] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print('[v678] 失败: %s' % error)
        raise
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    """additive 列保留（旧版本忽略新列），无数据破坏。"""
    return True


def rollback(db_path) -> bool:
    """additive 列保留（旧版本忽略新列），无数据破坏。"""
    return Path(db_path).exists()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        for name, ddl in COLUMNS:
            conn.execute(
                'ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s %s'
                % (TABLE, name, ddl))
        return True
    except Exception as error:
        print('[v678 pg] 失败: %s' % error)
        return False


downgrade = rollback
