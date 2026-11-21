# -*- coding: utf-8 -*-
"""存量表 ``uid`` 迁移与回填（S1）。

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §6 回填与迁移 / §13 S1 步骤 4-5

分三步（可重复执行）：
1. ``--add-columns``：按注册表 ``meta/uid_type_codes.yaml`` 对现存表补 ``uid`` 列
   与唯一索引 ``ux_<table>_uid``（只改结构，不写数据）；
2. ``--apply``：只填空值（``WHERE uid IS NULL``），不覆盖已有值，按 ``id`` 升序分页；
3. ``--check``：只统计「有 uid 列的表 / 缺列的表 / 空值行」。

重建 ``NOT NULL`` 不在此脚本内（SQLite 需整表重建，见 spec §13 S1 步骤 5）。

用法：
    python tools/backfill_uids.py --add-columns
    python tools/backfill_uids.py --apply
    python tools/backfill_uids.py --check
    python tools/backfill_uids.py --apply --db path/to.db --batch 500

注意：``--apply`` 需要 ``INSTANCE_CODE`` 环境变量（由 ``meta/core/uid.py`` 校验）。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DEFAULT_DB = ROOT / "meta" / "architecture.db"
DEFAULT_BATCH = 500


def resolve_db_path(explicit: str) -> str:
    if explicit:
        return explicit
    from meta.core.sql_config import DatabaseConfig

    return DatabaseConfig.from_env().db_path or str(DEFAULT_DB)


def _columns(conn: sqlite3.Connection, table: str) -> set:
    rows = conn.execute('PRAGMA table_info("%s")' % table).fetchall()
    return {row[1] for row in rows}


def uid_tables(conn: sqlite3.Connection):
    """返回 (有 uid 列的表列表, 全部用户表数量)。"""
    names = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    with_uid = [name for name in names if "uid" in _columns(conn, name)]
    return with_uid, len(names)


def count_empty(conn: sqlite3.Connection, table: str) -> int:
    row = conn.execute('SELECT COUNT(*) FROM "%s" WHERE uid IS NULL' % table).fetchone()
    return int(row[0] if row else 0)


def _table_names(conn: sqlite3.Connection) -> set:
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    }


def _registry_tables() -> list:
    """注册表里需要 uid 的表（与 schema_generator 同一真源）。"""
    import yaml

    path = ROOT / "meta" / "uid_type_codes.yaml"
    if not path.is_file():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return sorted(str(name) for name in data)


def run_add_columns(conn: sqlite3.Connection) -> int:
    """为现存且登记在册的表补 ``uid`` 列与唯一索引（幂等，无数据写入）。"""
    existing = _table_names(conn)
    tables = [name for name in _registry_tables() if name in existing]
    added = 0
    indexed = 0
    for table in tables:
        if "uid" not in _columns(conn, table):
            conn.execute('ALTER TABLE "%s" ADD COLUMN uid TEXT(40)' % table)
            added += 1
        conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS "ux_%s_uid" ON "%s"(uid)' % (table, table)
        )
        indexed += 1
    conn.commit()
    print(
        "[backfill_uids] add-columns: 目标表 %d（注册表 %d），新增列 %d，建索引 %d"
        % (len(tables), len(_registry_tables()), added, indexed)
    )
    return 0


def run_check(conn: sqlite3.Connection) -> int:
    with_uid, total = uid_tables(conn)
    registry = set(_registry_tables())
    existing = _table_names(conn)
    missing = sorted((registry & existing) - set(with_uid))
    empty_total = 0
    for table in with_uid:
        empty = count_empty(conn, table)
        empty_total += empty
        print("  %-40s uid 空值行: %d" % (table, empty))
    print(
        "[backfill_uids] check: 有 uid 列的表 %d / 总表 %d；缺列 %d；uid 空值行 %d"
        % (len(with_uid), total, len(missing), empty_total)
    )
    if missing:
        print("  缺列: %s" % ", ".join(missing[:20]))
    return 0


def run_apply(conn: sqlite3.Connection, batch: int) -> int:
    from meta.core.uid import UidError, new_uid, type_code_for_table

    with_uid, total = uid_tables(conn)
    print("[backfill_uids] apply: 有 uid 列的表 %d / 总表 %d" % (len(with_uid), total))
    errors = 0
    for table in with_uid:
        try:
            type_code = type_code_for_table(table)
        except UidError as e:
            print("  [SKIP] %s: %s" % (table, e))
            errors += 1
            continue
        filled = 0
        while True:
            ids = [
                row[0]
                for row in conn.execute(
                    'SELECT id FROM "%s" WHERE uid IS NULL ORDER BY id LIMIT %d'
                    % (table, int(batch))
                ).fetchall()
            ]
            if not ids:
                break
            for id_value in ids:
                conn.execute(
                    'UPDATE "%s" SET uid = ? WHERE id = ? AND uid IS NULL' % table,
                    (new_uid(type_code), id_value),
                )
            conn.commit()
            filled += len(ids)
        remaining = count_empty(conn, table)
        print("  %-40s 回填 %d，剩余空值 %d" % (table, filled, remaining))
    if errors:
        print("[backfill_uids] 完成，但有 %d 张表因类型码未登记被跳过" % errors)
        return 1
    print("[backfill_uids] 完成")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="存量表 uid 回填（只加值，不改结构）")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="只统计不写")
    group.add_argument("--apply", action="store_true", help="逐表回填")
    group.add_argument("--add-columns", action="store_true",
                       help="按注册表补 uid 列与唯一索引（只改结构）")
    parser.add_argument("--db", default="", help="SQLite 库路径（默认取 DATABASE_PATH）")
    parser.add_argument("--batch", type=int, default=DEFAULT_BATCH, help="每批行数")
    args = parser.parse_args()

    db_path = resolve_db_path(args.db)
    if not Path(db_path).is_file():
        print("[backfill_uids] 数据库不存在: %s" % db_path)
        return 2

    conn = sqlite3.connect(db_path)
    try:
        if args.check:
            return run_check(conn)
        if args.add_columns:
            return run_add_columns(conn)
        return run_apply(conn, args.batch)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
