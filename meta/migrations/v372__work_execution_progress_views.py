# -*- coding: utf-8 -*-
"""[v372 2026-11-25] 作业层读时进度视图（A9 / AC-08）。

依据:
  docs/specs/tasks-wms-work-execution-2026-11-25.md §A9（读时视图）
  docs/specs/spec-wms-work-execution-impl-2026-11-23.md §10.2（视图口径）

口径:
  · 进度一律读时聚合，不落 `task_group` / `wave` 的累计字段（SOT-E3 / SOT-E8）。
  · `qty_confirmed` 只算「未被冲销的 out 腿」（与 SOT-E13 任务实际量同口径，
    不能用 out − in：成对分录相减恒为 0）。
  · 不新增表、不改既有列。

回滚:
  DROP VIEW 两个视图（不动表与数据）。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v372__work_execution_progress_views'

GROUP_VIEW = 'v_task_group_progress'
WAVE_VIEW = 'v_wave_progress'

GROUP_DDL = """
CREATE VIEW IF NOT EXISTS v_task_group_progress AS
SELECT
    g.id      AS group_id,
    g.group_no AS group_no,
    COUNT(t.id) AS task_total,
    SUM(CASE WHEN t.status = 'done' THEN 1 ELSE 0 END) AS task_done,
    SUM(CASE WHEN t.status IN ('pending', 'ready', 'claimed', 'in_progress',
                               'blocked', 'waiting_approval')
             THEN 1 ELSE 0 END) AS task_open,
    SUM(CASE WHEN t.status = 'failed' THEN 1 ELSE 0 END) AS task_failed,
    SUM(CASE WHEN t.status = 'blocked' THEN 1 ELSE 0 END) AS task_blocked,
    CASE WHEN COUNT(t.id) = 0 THEN 0
         ELSE ROUND(100.0 * SUM(CASE WHEN t.status = 'done' THEN 1 ELSE 0 END)
                    / COUNT(t.id), 1)
    END AS progress_pct
FROM task_groups g
LEFT JOIN tasks t ON t.group_id = g.id
GROUP BY g.id, g.group_no
"""

WAVE_DDL = """
CREATE VIEW IF NOT EXISTS v_wave_progress AS
SELECT
    w.id      AS wave_id,
    w.wave_no AS wave_no,
    (SELECT COUNT(*) FROM wave_lines l WHERE l.wave_id = w.id) AS line_count,
    (SELECT COALESCE(SUM(l.qty_requested), 0) FROM wave_lines l
      WHERE l.wave_id = w.id) AS qty_requested,
    (SELECT COALESCE(SUM(r.qty_reserved), 0)
       FROM inventory_reservations r
       JOIN wave_lines l ON l.id = r.wave_line_id
      WHERE l.wave_id = w.id) AS qty_reserved,
    (SELECT COALESCE(SUM(t.qty), 0)
       FROM inventory_transactions t
       JOIN warehouse_tasks wt ON wt.task_id = t.source_doc_id
       JOIN wave_lines l ON l.id = wt.wave_line_id
      WHERE l.wave_id = w.id
        AND t.source_doc_type = 'warehouse_task'
        AND t.direction = 'out'
        AND t.reversal_of_transaction_id IS NULL
        AND t.id NOT IN (SELECT reversal_of_transaction_id
                           FROM inventory_transactions
                          WHERE reversal_of_transaction_id IS NOT NULL)
    ) AS qty_confirmed,
    (SELECT COUNT(*)
       FROM warehouse_tasks wt
       JOIN wave_lines l ON l.id = wt.wave_line_id
      WHERE l.wave_id = w.id) AS task_count,
    (SELECT COUNT(*)
       FROM warehouse_tasks wt
       JOIN wave_lines l ON l.id = wt.wave_line_id
       JOIN tasks tk ON tk.id = wt.task_id
      WHERE l.wave_id = w.id AND tk.status = 'done') AS task_done
FROM waves w
"""

#: 视图 -> (DDL, 依赖的 (表, 列))
VIEW_SPECS = (
    (GROUP_VIEW, GROUP_DDL,
     (('task_groups', 'id'), ('task_groups', 'group_no'),
      ('tasks', 'id'), ('tasks', 'group_id'), ('tasks', 'status'))),
    (WAVE_VIEW, WAVE_DDL,
     (('waves', 'id'), ('waves', 'wave_no'),
      ('wave_lines', 'id'), ('wave_lines', 'wave_id'),
      ('wave_lines', 'qty_requested'),
      ('inventory_reservations', 'wave_line_id'),
      ('inventory_reservations', 'qty_reserved'),
      ('warehouse_tasks', 'task_id'), ('warehouse_tasks', 'wave_line_id'),
      ('inventory_transactions', 'source_doc_type'),
      ('inventory_transactions', 'source_doc_id'),
      ('inventory_transactions', 'direction'), ('inventory_transactions', 'qty'),
      ('inventory_transactions', 'reversal_of_transaction_id'))),
)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone() is not None


def _column_exists(conn, table, column) -> bool:
    return any(row[1] == column for row in conn.execute(
        'PRAGMA table_info(%s)' % table))


def _view_exists(conn, view) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'view' AND name = ?",
        [view]).fetchone() is not None


def _missing_deps(conn, deps):
    return ['%s.%s' % (table, column) for table, column in deps
            if not _table_exists(conn, table)
            or not _column_exists(conn, table, column)]


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v372] DB 不存在: %s' % db_path)
        return False
    print('[v372] 开始: 作业层读时进度视图')
    conn = _connect(db_path)
    try:
        ok = True
        for view, ddl, deps in VIEW_SPECS:
            missing = _missing_deps(conn, deps)
            if missing:
                print('[v372] SKIP %s（缺依赖 %s）' % (view, ', '.join(missing)))
                ok = False
                continue
            conn.execute(ddl)
            print('[v372] CREATE VIEW: %s' % view)
        conn.commit()
        return ok
    except Exception:  # noqa: BLE001
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v372 verify] FAIL: DB 不存在')
        return False
    problems = []
    conn = _connect(db_path)
    try:
        for view, _ddl, _deps in VIEW_SPECS:
            if not _view_exists(conn, view):
                problems.append('缺少视图 %s' % view)
    finally:
        conn.close()
    for problem in problems:
        print('[v372 verify] FAIL: %s' % problem)
    print('[v372 verify]', 'PASS' if not problems else 'FAIL')
    return not problems


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    print('[v372 rollback] 开始: 删除两个视图')
    conn = _connect(db_path)
    try:
        for view, _ddl, _deps in VIEW_SPECS:
            conn.execute('DROP VIEW IF EXISTS %s' % view)
            print('[v372 rollback] DROP VIEW: %s' % view)
        conn.commit()
        return True
    except Exception:  # noqa: BLE001
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse
    import sys

    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v372 作业层读时进度视图')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
