# -*- coding: utf-8 -*-
"""v290 —— 消息平台 P2 索引补强（P2-1 / P2-2）。

背景:
  P2-1：change_subscriptions 缺 UNIQUE(user_id, object_type, channel)，同一用户可建
        多条相同订阅 → 同一事件重复投递。
  P2-2：change_events 只有单列索引，事件列表按 (object_type, created_at) /
        (status, created_at) 分页时走不到组合索引。

内容:
  1. 去重 change_subscriptions（保留最新一行，合并 event_types / enabled / action_required），
     再建唯一索引 uq_change_subscriptions_user_object_channel；
  2. change_events 建组合索引 idx_change_events_type_created / idx_change_events_status_created。

幂等: 索引全部 IF NOT EXISTS；去重循环对已无重复的数据为空操作。
表不存在时返回 None（等建表后重启再执行）。
"""
import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v290__notification_p2_indexes'

SUBSCRIPTIONS_TABLE = 'change_subscriptions'
EVENTS_TABLE = 'change_events'

UNIQUE_INDEX_SQL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_change_subscriptions_user_object_channel '
    'ON change_subscriptions(user_id, object_type, channel)'
)
EVENT_INDEXES = (
    ('idx_change_events_type_created',
     'CREATE INDEX IF NOT EXISTS idx_change_events_type_created '
     'ON change_events(object_type, created_at)'),
    ('idx_change_events_status_created',
     'CREATE INDEX IF NOT EXISTS idx_change_events_status_created '
     'ON change_events(status, created_at)'),
)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _load_event_types(raw):
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            value = json.loads(raw)
            return value if isinstance(value, list) else [raw]
        except ValueError:
            return [part.strip() for part in raw.split(',') if part.strip()]
    return []


def _dedupe_subscriptions(conn: sqlite3.Connection) -> int:
    """同 (user_id, object_type, channel) 只保留最新一行，合并布尔标记与事件类型。"""
    columns = _columns(conn, SUBSCRIPTIONS_TABLE)
    select_columns = ['id', 'user_id', 'object_type', 'channel', 'event_types']
    for optional in ('enabled', 'action_required'):
        if optional in columns:
            select_columns.append(optional)
    rows = conn.execute(
        'SELECT %s FROM %s ORDER BY id' % (', '.join(select_columns), SUBSCRIPTIONS_TABLE)
    ).fetchall()

    groups = {}
    col_idx = {name: i for i, name in enumerate(select_columns)}
    for row in rows:
        key = (row[col_idx['user_id']], row[col_idx['object_type']],
               row[col_idx['channel']])
        groups.setdefault(key, []).append(row)

    set_clauses = ['event_types=?']
    removed = 0
    for group in groups.values():
        if len(group) < 2:
            continue
        keep = group[-1]
        event_types = []
        for row in group:
            for item in _load_event_types(row[col_idx['event_types']]):
                if item not in event_types:
                    event_types.append(item)
        values = [json.dumps(event_types)]
        for optional in ('enabled', 'action_required'):
            if optional in columns:
                set_clauses.append('%s=?' % optional)
                values.append(1 if any(row[col_idx[optional]] for row in group) else 0)
        values.append(keep[col_idx['id']])
        conn.execute(
            'UPDATE %s SET %s WHERE id=?' % (SUBSCRIPTIONS_TABLE, ', '.join(set_clauses)),
            values)
        stale = [row[col_idx['id']] for row in group
                 if row[col_idx['id']] != keep[col_idx['id']]]
        placeholders = ','.join('?' * len(stale))
        conn.execute(
            'DELETE FROM %s WHERE id IN (%s)' % (SUBSCRIPTIONS_TABLE, placeholders),
            stale)
        removed += len(stale)
    return removed


def migrate_conn(conn) -> bool:
    """在既有连接上执行 v290（不 commit / 不 close）。"""
    try:
        has_subscriptions = _table_exists(conn, SUBSCRIPTIONS_TABLE)
        has_events = _table_exists(conn, EVENTS_TABLE)
        if not has_subscriptions and not has_events:
            print('[v290] SKIP: 相关表均不存在')
            return None

        removed = 0
        if has_subscriptions:
            removed = _dedupe_subscriptions(conn)
            conn.execute(UNIQUE_INDEX_SQL)
        if has_events:
            for _, sql in EVENT_INDEXES:
                conn.execute(sql)
        print('[v290] 完成: 去重 %d 条，索引已就绪' % removed)
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v290] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        result = migrate_conn(conn)
        if result is None:
            return None
        conn.commit()
        return True
    finally:
        conn.close()


#: 部分历史迁移以 `upgrade()` 命名；保留别名便于手工调用。
upgrade = migrate


def verify_conn(conn) -> bool:
    """在既有连接上校验 v290（不 close）。"""
    expected = []
    if _table_exists(conn, SUBSCRIPTIONS_TABLE):
        expected.append('uq_change_subscriptions_user_object_channel')
    if _table_exists(conn, EVENTS_TABLE):
        expected.extend(name for name, _ in EVENT_INDEXES)
    actual = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")
    }
    missing = [name for name in expected if name not in actual]
    if missing:
        print('[v290 verify] FAIL: 缺索引 %s' % ', '.join(missing))
        return False
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v290 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()
