# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 物化列补齐与历史回填迁移按平台既有口径直写 ALTER / UPDATE。
"""v602 —— 审计物化列 updated_at 双后端补齐与回填。

背景:
  updated_at 是 audit_logs 的派生字段（action='UPDATE' 的 MAX(created_at)），
  audit_callback 表（users / enum_types / enum_values）额外维护物化列。
  历史 SQLite 库由 v007_51 建列并回填；旧 PostgreSQL 库未重放该 legacy 迁移，
  新基线通过 schema_generator 已含该列。本迁移兜底：
    1) 缺失列时按方言补 updated_at（SQLite TEXT / PostgreSQL TIMESTAMPTZ）；
    2) 按 audit_logs 中 action='UPDATE' 的 MAX(created_at) 幂等回填。

幂等: 列按存在性跳过；回填按最新 UPDATE 时间覆写，可重复执行。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

MIGRATION_NAME = 'v602__audit_materialized_updated_at_backfill'
AUDIT_LOGS = 'audit_logs'

#: (object_type, table_name) —— 与 meta/schemas/_audit_materialization.yaml
#: 的 audit_callback 策略保持一致。
DEFAULT_AUDIT_CALLBACK_TABLES = (
    ('user', 'users'),
    ('enum_type', 'enum_types'),
    ('enum_value', 'enum_values'),
)


def _is_pg(conn) -> bool:
    dialect = str(getattr(conn, 'dialect', '') or '').lower()
    return bool(getattr(conn, 'is_pg_shim', False)) or dialect in (
        'pg', 'postgres', 'postgresql')


def _callback_tables():
    """优先取运行时注册表；不可用时回退静态表清单。"""
    try:
        from meta.core.audit_materialization import get_audit_callback_table_map
        mapping = get_audit_callback_table_map()
        rows = tuple((obj_type, table) for obj_type, table in mapping.items())
        if rows:
            return rows
    except Exception:  # noqa: BLE001 - 迁移在最小依赖环境也要可执行
        pass
    return DEFAULT_AUDIT_CALLBACK_TABLES


def _ensure_columns(conn) -> None:
    col_type = 'TIMESTAMPTZ' if _is_pg(conn) else 'TEXT'
    for _object_type, table in _callback_tables():
        if not _ms_has_table(conn, table):
            print('  - [SKIP] 表不存在: %s' % table)
            continue
        existing = {c.lower() for c in _ms_table_columns(conn, table)}
        if 'updated_at' in existing:
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN updated_at %s' % (table, col_type))
        print('  + ALTER TABLE %s ADD COLUMN updated_at %s' % (table, col_type))


def _backfill(conn) -> None:
    if not _ms_has_table(conn, AUDIT_LOGS):
        print('  - [SKIP] %s 不存在，跳过回填' % AUDIT_LOGS)
        return
    for object_type, table in _callback_tables():
        if not _ms_has_table(conn, table):
            continue
        rows = conn.execute(
            'SELECT object_id, MAX(created_at) FROM %s '
            "WHERE object_type = ? AND action = 'UPDATE' GROUP BY object_id"
            % AUDIT_LOGS,
            (object_type,),
        ).fetchall()
        updated = 0
        for row in rows or []:
            object_id, latest_ts = row[0], row[1]
            if object_id in (None, '') or not latest_ts:
                continue
            try:
                target_id = int(object_id)
            except (TypeError, ValueError):
                target_id = object_id
            conn.execute(
                'UPDATE %s SET updated_at = ? WHERE id = ?' % table,
                (latest_ts, target_id),
            )
            updated += 1
        if updated:
            print('  + 回填 %s.updated_at: %d 行' % (table, updated))


def migrate_conn(conn) -> bool:
    """在已打开连接上补列并回填（SQLite / PG 共用；事务由调用方控制）。"""
    _ensure_columns(conn)
    _backfill(conn)
    return True


def migrate(db_path, skip_backup=False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v602] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v602] 开始: audit_callback 物化列 updated_at 补齐与回填')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v602] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems = []
        for _object_type, table in _callback_tables():
            if not _ms_has_table(conn, table):
                continue
            existing = {c.lower() for c in _ms_table_columns(conn, table)}
            if 'updated_at' not in existing:
                problems.append('缺列: %s.updated_at' % table)
        if problems:
            print('[v602 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v602 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """物化列可能承载既有数据，不做破坏性 DROP；仅提示保留列。"""
    print('[v602 rollback] 保留 updated_at 物化列（不做破坏性 DROP）')
    return True


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
