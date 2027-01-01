# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移仅做 additive 列扩展与索引创建（无数据改写、无列语义变更）。
# [ALLOW_DESTRUCTIVE] rollback 仅删除本迁移创建的 3 个索引（不动列，生产不执行 down）。
"""v677 — 边表单一事实结构化身份列 + 逆向/指标索引（S9 A2）。

additive:
  1. doc_flow_edges 增列 biz_ref_type / biz_ref_id（TEXT NOT NULL DEFAULT ''，存量走 legacy 兼容）；
  2. CREATE INDEX IF NOT EXISTS：
     · idx_doc_flow_edges_biz_ref(tenant_id, biz_ref_type, biz_ref_id, status, edge_kind)
     · idx_doc_flow_edges_reverses(tenant_id, reverses_edge_id, edge_kind, status)
     · idx_doc_flow_edge_metrics(tenant_id, source_bo, source_id, source_item, pool, status, quantity_sign)

幂等: 列存在则跳过；索引 IF NOT EXISTS。
回滚: 只删索引不动列（SQLite 删列不安全，列值由旧版本忽略）。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List

from meta.migrations._migration_schema import table_columns

MIGRATION_NAME = 'v677__doc_flow_edge_identity_and_indexes'
TABLE = 'doc_flow_edges'

COLUMNS = (
    ('biz_ref_type', "TEXT NOT NULL DEFAULT ''"),
    ('biz_ref_id', "TEXT NOT NULL DEFAULT ''"),
)

INDEXES: Dict[str, str] = {
    'idx_doc_flow_edges_biz_ref': (
        "CREATE INDEX IF NOT EXISTS idx_doc_flow_edges_biz_ref "
        "ON doc_flow_edges(tenant_id, biz_ref_type, biz_ref_id, status, edge_kind)"
    ),
    'idx_doc_flow_edges_reverses': (
        "CREATE INDEX IF NOT EXISTS idx_doc_flow_edges_reverses "
        "ON doc_flow_edges(tenant_id, reverses_edge_id, edge_kind, status)"
    ),
    'idx_doc_flow_edge_metrics': (
        "CREATE INDEX IF NOT EXISTS idx_doc_flow_edge_metrics "
        "ON doc_flow_edges(tenant_id, source_bo, source_id, source_item, "
        "pool, status, quantity_sign)"
    ),
}


def requires_tables() -> list:
    return [TABLE]


def prerequisites() -> list:
    return []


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
    try:
        return set(table_columns(conn, TABLE))
    except Exception:  # noqa: BLE001
        existing = set()
        for name, _ in COLUMNS:
            try:
                conn.execute('SELECT %s FROM %s LIMIT 1' % (name, TABLE))
                existing.add(name)
            except Exception:  # noqa: BLE001
                continue
        return existing


def _existing_indexes(conn) -> set:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=?",
        (TABLE,)).fetchall()
    return {str(row[0]) for row in rows}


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
    for sql in INDEXES.values():
        conn.execute(sql)
    return {'added': added}


def _verify_conn(conn) -> bool:
    if not _table_exists(conn):
        print('[v677 verify] FAIL: 缺表 %s' % TABLE)
        return False
    existing = _existing_columns(conn)
    missing = [name for name, _ in COLUMNS if name not in existing]
    if missing:
        print('[v677 verify] FAIL: 缺列 %s' % missing)
        return False
    indexes = _existing_indexes(conn)
    missing_idx = [name for name in INDEXES if name not in indexes]
    if missing_idx:
        print('[v677 verify] FAIL: 缺索引 %s' % missing_idx)
        return False
    bad = conn.execute(
        "SELECT COUNT(*) FROM %s WHERE biz_ref_type IS NULL OR biz_ref_id IS NULL"
        % TABLE).fetchone()[0]
    if bad:
        print('[v677 verify] FAIL: %d 行 biz_ref 为 NULL' % bad)
        return False
    print('[v677 verify] PASS')
    return True


def migrate_conn(conn) -> bool:
    """在已打开连接上增列建索引（双后端 / 测试复用，本函数负责提交）。"""
    result = _apply(conn)
    conn.commit()
    print('[v677] 完成: 新增列 %s，索引 %d 个'
          % (result['added'] or '无（已存在）', len(INDEXES)))
    return True


def verify_conn(conn) -> bool:
    return _verify_conn(conn)


def rollback_conn(conn) -> bool:
    """仅删除本迁移索引（列保留）。"""
    for name in INDEXES:
        conn.execute('DROP INDEX IF EXISTS %s' % name)
    conn.commit()
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v677 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v677] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        result = _apply(conn)
        conn.commit()
        print('[v677] 完成: 新增列 %s，索引 %d 个'
              % (result['added'] or '无（已存在）', len(INDEXES)))
        return True
    except Exception as error:
        conn.rollback()
        print('[v677] 失败: %s' % error)
        raise
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """additive 列保留（旧版本忽略新列），仅删除本迁移索引。"""
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        for name in INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print('[v677 rollback] 失败: %s' % error)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    try:
        for name, ddl in COLUMNS:
            data_source.execute(
                'ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s %s'
                % (TABLE, name, ddl))
        for sql in INDEXES.values():
            data_source.execute(sql)
        return True
    except Exception as error:
        print('[v677 pg] 失败: %s' % error)
        return False


downgrade = rollback
