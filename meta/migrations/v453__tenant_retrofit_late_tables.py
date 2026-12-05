# -*- coding: utf-8 -*-
"""v453 —— 租户隔离列补齐（v286 之后由迁移新建的表）

依据:
  meta/core/tenancy.py（TENANT_SCOPED_TABLES，schema 声明为真源）
  meta/schemas/generated_schema.sql（tenant 表统一追加 tenant_id INTEGER NOT NULL DEFAULT 1）
  meta/migrations/v286__tenant_foundation.py（同一口径的先例）

背景:
  v286 只覆盖了当时已存在的租户表；v411 之后由迁移直接 CREATE TABLE 的
  19 张表（asset_tasks / equipment / wave_lines 等）漏了 tenant_id，
  sync_schema --execute 因表已存在不会补列，--check 持续报列缺失。

做什么:
  遍历 TENANT_SCOPED_TABLES，对「物理表已存在但缺 tenant_id」的表：
    - ALTER TABLE ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1
    - CREATE INDEX IF NOT EXISTS idx_<table>_tenant ON <table>(tenant_id)

幂等: 列/索引均先探测后创建，重复执行打印 [SKIP]，DB 终态不变。
回滚: 加列不做物理回滚（SQLite 旧版不支持 DROP COLUMN）；恢复迁移前备份。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.core.tenancy import DEFAULT_TENANT_ID, TENANT_SCOPED_TABLES


def _quote(name: str) -> str:
    return '"{0}"'.format(name.replace('"', '""'))


def _physical_tables(conn: sqlite3.Connection) -> set:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {row[0] for row in rows}


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute(
        'PRAGMA table_info({0})'.format(_quote(table)))}


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v453] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        existing = _physical_tables(conn)
        added = 0
        for table in sorted(TENANT_SCOPED_TABLES):
            if table not in existing:
                continue
            if 'tenant_id' not in _columns(conn, table):
                conn.execute(
                    'ALTER TABLE {0} ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT {1}'
                    .format(_quote(table), DEFAULT_TENANT_ID))
                added += 1
                print('[v453] [COLUMN] {0}.tenant_id'.format(table))
            index_name = 'idx_{0}_tenant'.format(table)
            conn.execute(
                'CREATE INDEX IF NOT EXISTS {0} ON {1}(tenant_id)'
                .format(_quote(index_name), _quote(table)))
        conn.commit()
        print('[v453] 完成：补齐 {0} 张表'.format(added))
        return True
    except Exception as e:
        conn.rollback()
        print('[v453] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v453 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        existing = _physical_tables(conn)
        missing = [t for t in sorted(TENANT_SCOPED_TABLES)
                   if t in existing and 'tenant_id' not in _columns(conn, t)]
        if missing:
            print('[v453 verify] FAIL: 仍缺 tenant_id: {0}'.format(', '.join(missing)))
            return False
        print('[v453 verify] PASS')
        return True
    finally:
        conn.close()