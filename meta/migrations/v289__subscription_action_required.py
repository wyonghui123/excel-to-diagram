# -*- coding: utf-8 -*-
"""v289 —— change_subscriptions.action_required（P1-g / FR-13）。

背景:
  FR-13：站内消息可声明「需处理」，命中后在通知收件箱插入的同时派生一条待办任务，
  任务表与收件箱互相引用（inbox.task_id / task.meta.inbox_id），站内与任务中心双视图。

内容:
  1. 新增 `action_required INTEGER NOT NULL DEFAULT 0`；
  2. 仅对 channel='in_app' 生效（由 API/服务层约束，避免外部通道产生任务）。

幂等: 已存在列时直接跳过；表不存在时返回 None，待建表后重试。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v289__subscription_action_required'

TABLE = 'change_subscriptions'
COLUMN = 'action_required'


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v289] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        columns = _columns(conn, TABLE)
        if not columns:
            print('[v289] SKIP: %s 不存在' % TABLE)
            return None
        if COLUMN in columns:
            print('[v289] SKIP: 已迁移')
            return True

        conn.execute('BEGIN')
        conn.execute(
            'ALTER TABLE %s ADD COLUMN %s INTEGER NOT NULL DEFAULT 0'
            % (TABLE, COLUMN)
        )
        conn.commit()
        print('[v289] 完成: %s.%s' % (TABLE, COLUMN))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


#: 部分历史迁移以 `upgrade()` 命名；保留别名便于手工调用。
upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v289 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        columns = _columns(conn, TABLE)
        if not columns:
            print('[v289 verify] SKIP: 表不存在')
            return True
        if COLUMN not in columns:
            print('[v289 verify] FAIL: 缺列 %s.%s' % (TABLE, COLUMN))
            return False
        return True
    finally:
        conn.close()
