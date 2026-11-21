# -*- coding: utf-8 -*-
"""存量 ``source_doc_no`` 归一为来源 uid（S3）。

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §4.4 来源引用口径 / §13 S3 步骤 2

口径（v1.2）：``source_doc_type`` + ``source_doc_id`` 指向本地来源单据，
``source_doc_no`` **存来源单据的 uid**（可解析、跨实例唯一），不再存业务单号。

只处理「同时具备 source_doc_type / source_doc_id / source_doc_no 三列」的表：
- 已是合法 uid → 跳过；
- 能按 (type, id) 解析到来源 uid → 改写；
- 解析不到（未知对象 / 行不存在 / 无 uid）→ 原值保留，计入 unresolved。

用法：
    python tools/backfill_source_uids.py --check
    python tools/backfill_source_uids.py --apply
    python tools/backfill_source_uids.py --apply --db path/to.db --batch 500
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

REQUIRED_COLUMNS = {"source_doc_type", "source_doc_id", "source_doc_no"}


def resolve_db_path(explicit: str) -> str:
    if explicit:
        return explicit
    from meta.core.sql_config import DatabaseConfig

    return DatabaseConfig.from_env().db_path or str(DEFAULT_DB)


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info("%s")' % table).fetchall()}


def reference_tables(conn: sqlite3.Connection):
    """返回 (可归一表列表, 仅 source_doc_no 无 type/id 的表列表)。"""
    names = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    full, partial = [], []
    for name in names:
        if "_backup" in name:  # 迁移备份表不参与归一
            continue
        columns = _columns(conn, name)
        if "source_doc_no" not in columns:
            continue
        if REQUIRED_COLUMNS <= columns:
            full.append(name)
        else:
            partial.append(name)
    return full, partial


def _resolve(conn, object_type, object_id):
    """按 (object_type, object_id) 取来源 uid；无法解析返回 None。"""
    from meta.core.collab_ref import table_for_object

    table = table_for_object(object_type)
    if not table:
        return None
    try:
        row = conn.execute('SELECT uid FROM "%s" WHERE id = ?' % table,
                           (int(object_id),)).fetchone()
    except sqlite3.Error:
        return None
    return str(row[0]) if row and row[0] else None


def run(conn: sqlite3.Connection, batch: int, apply: bool) -> int:
    from meta.core.uid import is_valid_uid

    tables, partial = reference_tables(conn)
    mode = "apply" if apply else "check"
    print("[backfill_source_uids] %s: 可归一表 %d" % (mode, len(tables)))
    if partial:
        print("  跳过（缺 source_doc_type/source_doc_id）: %s" % ", ".join(partial))

    total_rewritten = total_kept_uid = total_unresolved = 0
    for table in tables:
        rewritten = kept_uid = unresolved = 0
        last_id = 0
        while True:
            rows = conn.execute(
                'SELECT id, source_doc_type, source_doc_id, source_doc_no FROM "%s" '
                "WHERE id > ? AND source_doc_no IS NOT NULL AND source_doc_no <> '' "
                "ORDER BY id LIMIT %d" % (table, int(batch)),
                (last_id,),
            ).fetchall()
            if not rows:
                break
            last_id = rows[-1][0]
            for row_id, type_value, id_value, current in rows:
                if is_valid_uid(str(current)):
                    kept_uid += 1
                    continue
                uid = _resolve(conn, type_value, id_value)
                if not uid:
                    unresolved += 1
                    continue
                if apply:
                    conn.execute(
                        'UPDATE "%s" SET source_doc_no = ? WHERE id = ? AND source_doc_no = ?'
                        % table,
                        (uid, row_id, current),
                    )
                rewritten += 1
            if apply:
                conn.commit()
        print(
            "  %-40s 改写 %d，已是 uid %d，无法解析 %d"
            % (table, rewritten, kept_uid, unresolved)
        )
        total_rewritten += rewritten
        total_kept_uid += kept_uid
        total_unresolved += unresolved

    print(
        "[backfill_source_uids] 合计：改写 %d，已是 uid %d，无法解析 %d"
        % (total_rewritten, total_kept_uid, total_unresolved)
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="存量 source_doc_no 归一为来源 uid")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="只统计不写")
    group.add_argument("--apply", action="store_true", help="改写 source_doc_no")
    parser.add_argument("--db", default="", help="SQLite 库路径（默认取 DATABASE_PATH）")
    parser.add_argument("--batch", type=int, default=DEFAULT_BATCH, help="每批行数")
    args = parser.parse_args()

    db_path = resolve_db_path(args.db)
    if not Path(db_path).is_file():
        print("[backfill_source_uids] 数据库不存在: %s" % db_path)
        return 2

    conn = sqlite3.connect(db_path, timeout=10)
    try:
        return run(conn, args.batch, apply=args.apply)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
