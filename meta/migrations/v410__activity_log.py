# -*- coding: utf-8 -*-
"""[v410 2026-11-30] 单据留言与活动（CAP-27）

依据: docs/specs/spec-batch-f-platform-foundation-2026-11-29.md §4.3

范围:
  1. 新增 activity_log 单表：人工留言（note）/ 人工待办（activity）的唯一真源。
  2. kind 仅允许 note / activity，系统事件仍走 audit_logs / task_events（不双写）。
  3. visibility 仅 internal / customer（首期 customer 由 API 层拒绝，列保留）。
  4. status 是活动完成的唯一判据；due_reminded_at 是提醒投递水位。
  5. 软删 deleted_at / deleted_by，不提供硬删。

回滚:
  DROP TABLE IF EXISTS activity_log（索引随表删除）。

幂等:
  全部语句使用 IF NOT EXISTS，可重复执行。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v410__activity_log'

TABLE_NAME = 'activity_log'

# §4.3 原文 DDL（保持逐字一致，仅拆成可重复执行的语句列表）
ACTIVITY_LOG_DDL = (
    """
CREATE TABLE IF NOT EXISTS activity_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  object_type VARCHAR(64) NOT NULL,
  object_id INTEGER NOT NULL,
  kind VARCHAR(16) NOT NULL CHECK (kind IN ('note','activity')),
  visibility VARCHAR(16) NOT NULL DEFAULT 'internal'
      CHECK (visibility IN ('internal','customer')),
  subject VARCHAR(200),
  body TEXT,
  author_id VARCHAR(64) NOT NULL,
  assignee_id VARCHAR(64),
  mentions_json TEXT,
  due_at DATETIME,
  status VARCHAR(16) NOT NULL DEFAULT 'open'
      CHECK (status IN ('open','done')),
  done_at DATETIME,
  due_reminded_at DATETIME,
  deleted_at DATETIME,
  deleted_by VARCHAR(64),
  org_id INTEGER,
  tenant_id INTEGER NOT NULL DEFAULT 1,
  created_at DATETIME,
  updated_at DATETIME
)
""",
    """
CREATE INDEX IF NOT EXISTS idx_activity_log_object
  ON activity_log(object_type, object_id, id DESC)
""",
    """
CREATE INDEX IF NOT EXISTS idx_activity_log_due
  ON activity_log(kind, status, due_at)
""",
    """
CREATE INDEX IF NOT EXISTS idx_activity_log_tenant ON activity_log(tenant_id)
""",
)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v410] 开始: 单据留言与活动表 activity_log')
    conn = _connect(db_path)
    try:
        for statement in ACTIVITY_LOG_DDL:
            conn.execute(statement)
        conn.commit()
        print('[v410] 完成: activity_log + 3 索引')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        if not _table_exists(conn, TABLE_NAME):
            print('[v410] FAIL: 缺表 %s' % TABLE_NAME)
            return False
        columns = {row[1] for row in
                   conn.execute('PRAGMA table_info(%s)' % TABLE_NAME)}
        required = {
            'object_type', 'object_id', 'kind', 'visibility', 'subject', 'body',
            'author_id', 'assignee_id', 'mentions_json', 'due_at', 'status',
            'done_at', 'due_reminded_at', 'deleted_at', 'deleted_by', 'org_id',
            'tenant_id', 'created_at', 'updated_at',
        }
        missing = required - columns
        if missing:
            print('[v410] FAIL: 缺列 %s' % ', '.join(sorted(missing)))
            return False
        indexes = {row[1] for row in
                   conn.execute('PRAGMA index_list(%s)' % TABLE_NAME)}
        for index in ('idx_activity_log_object', 'idx_activity_log_due',
                      'idx_activity_log_tenant'):
            if index not in indexes:
                print('[v410] FAIL: 缺索引 %s' % index)
                return False
    finally:
        conn.close()
    print('[v410] PASS: activity_log 表 + 3 索引就绪')
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v410] 开始回滚: 删除 activity_log')
    conn = _connect(db_path)
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE_NAME)
        conn.commit()
        print('[v410] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v410] 回滚失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta.db')
    migrate(target)
    verify(target)