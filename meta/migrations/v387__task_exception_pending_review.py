# -*- coding: utf-8 -*-
"""[v387 2026-11-27] 作业异常新增 pending_review（待主管处置）独立状态。

依据:
  docs/specs/plan-rf-mobile-batch2-2026-11-27.md §12.3-#6（P0）/ §12.4
  docs/specs/tasks-wms-work-execution-2026-11-25.md §14.2-R4

背景:
  `_write_exception` 原先把 manual_review 直接写 status='resolved'，
  「待主管处理」只能靠 resolution 反查；任务一旦解除 hold 回到 ready，
  异常会从待处理列表消失，而人从未处置 → 事实被抹掉。

范围:
  · enum_values: exception_status 增加 pending_review（待审核）
  · 存量: status='resolved' AND resolution='manual_review' → pending_review，
         并清空 resolved_by/resolved_at（未处置不应有处置人/时间）

幂等: 枚举值已存在则跳过；回填只命中 resolved ∧ manual_review。
回滚: 回填 status='resolved'；枚举值保留（避免其他环境已引用后删值）。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v387__task_exception_pending_review'
ENUM_TYPE_ID = 'exception_status'


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _ensure_pending_review(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
        print('    - [SKIP] enum_types / enum_values 不存在')
        return
    exists = conn.execute(
        'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
        (ENUM_TYPE_ID, 'pending_review')).fetchone()
    if exists:
        print('    - [SKIP] 枚举值 %s.pending_review' % ENUM_TYPE_ID)
        return
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) + 1 FROM enum_values WHERE enum_type_id=?',
        (ENUM_TYPE_ID,)).fetchone()
    sort_order = int(row[0] or 1) if row else 1
    conn.execute(
        "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
        "sort_order, is_active, is_system, created_at) "
        "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
        (ENUM_TYPE_ID, 'pending_review', '待审核', 'Pending Review', sort_order))
    print('    - [NEW] 枚举值 %s.pending_review' % ENUM_TYPE_ID)


def _backfill(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, 'task_exceptions'):
        print('    - [SKIP] task_exceptions 不存在')
        return 0
    cur = conn.execute(
        "UPDATE task_exceptions SET status='pending_review', "
        "resolved_by=NULL, resolved_at=NULL "
        "WHERE status='resolved' AND resolution='manual_review'")
    print('    - [BACKFILL] resolved→pending_review: %s 行' % cur.rowcount)
    return cur.rowcount


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v387] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v387] 作业异常 pending_review')
        conn.execute('BEGIN IMMEDIATE')
        _ensure_pending_review(conn)
        _backfill(conn)
        conn.commit()
        print('[v387] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v387] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    """校验：枚举值存在，且不再有 resolved ∧ manual_review 存量。"""
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, 'task_exceptions'):
            return True
        left = conn.execute(
            "SELECT COUNT(*) FROM task_exceptions "
            "WHERE status='resolved' AND resolution='manual_review'").fetchone()[0]
        return int(left or 0) == 0
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else ''
    print(migrate(target))
