# -*- coding: utf-8 -*-
"""v291 —— notification_deliveries.status 增加终态 dead（spec P1-7）。

背景:
  P1-7 失败策略要求区分「可重试失败」与「终态放弃」：
  4xx 永久错误、退避次数耗尽、创建超过 24h 均不再自动重试。
  旧 CHECK 只有 pending/sending/delivered/failed/skipped，
  写入 dead 会被 SQLite 拒绝（投递状态回填失败）。

内容（原地重建投递表，不新建第二套投递表）:
  1. status CHECK 增加 'dead'；
  2. 现有列按交集整表拷贝（含 source_type / recipient_key 等扩展列）。

幂等: 表 SQL 已含 dead 时直接跳过；表不存在返回 None（待消息中心建表后重试）。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v291__notification_delivery_dead_status'

TABLE = 'notification_deliveries'
STAGING = 'notification_deliveries__v291'

DELIVERIES_DDL = """
CREATE TABLE IF NOT EXISTS %s (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type VARCHAR(20) NOT NULL DEFAULT 'event'
        CHECK (source_type IN ('event','message')),
    source_id INTEGER,
    event_id INTEGER,
    message_occurrence_id INTEGER,
    subscription_id INTEGER,
    recipient_key VARCHAR(120) NOT NULL,
    rule_id VARCHAR(120),
    user_id INTEGER,
    connection_id INTEGER,
    channel VARCHAR(20) NOT NULL
        CHECK (channel IN ('in_app','webhook','im','email','sms')),
    target VARCHAR(500),
    target_type VARCHAR(200),
    direction VARCHAR(200),
    template_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','sending','delivered','failed','dead','skipped')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    next_retry_at DATETIME,
    delivered_at DATETIME,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""" % STAGING

COLUMNS = (
    'id', 'source_type', 'source_id', 'event_id', 'message_occurrence_id',
    'subscription_id', 'recipient_key', 'rule_id', 'user_id', 'connection_id',
    'channel', 'target', 'target_type', 'direction', 'template_id', 'status',
    'attempts', 'last_error', 'next_retry_at', 'delivered_at', 'created_at',
    'tenant_id',
)

INDEXES = (
    ('uq_delivery_source_recipient_channel',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_source_recipient_channel '
     'ON notification_deliveries(source_type, source_id, recipient_key, channel)'),
    ('uq_delivery_event_recipient_channel',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_event_recipient_channel '
     'ON notification_deliveries(event_id, recipient_key, channel) '
     'WHERE event_id IS NOT NULL'),
    ('idx_delivery_status_retry',
     'CREATE INDEX IF NOT EXISTS idx_delivery_status_retry '
     'ON notification_deliveries(status, next_retry_at)'),
    ('idx_delivery_event',
     'CREATE INDEX IF NOT EXISTS idx_delivery_event '
     'ON notification_deliveries(event_id)'),
    ('idx_delivery_source',
     'CREATE INDEX IF NOT EXISTS idx_delivery_source '
     'ON notification_deliveries(source_type, source_id)'),
)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _table_sql(conn: sqlite3.Connection, table: str) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return (row[0] or '') if row else ''


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _rebuild(conn: sqlite3.Connection) -> bool:
    """重建表以扩 status CHECK；已含 dead 时返回 False（无需重建）。"""
    if not _table_exists(conn, TABLE):
        print('[v291] SKIP: %s 不存在（待消息中心建表）' % TABLE)
        return False
    if "'dead'" in _table_sql(conn, TABLE):
        print('[v291] SKIP: status CHECK 已含 dead')
        return False

    existing = _columns(conn, TABLE)
    copy_cols = [column for column in COLUMNS if column in existing]
    select_cols = list(copy_cols)
    if 'recipient_key' not in existing:
        # 老库（pre-v283）没有幂等键：按订阅行合成，位置紧跟 subscription_id
        if 'subscription_id' in existing:
            expression = (
                "CASE WHEN subscription_id IS NULL THEN 'legacy:' || id "
                "ELSE 'sub:' || subscription_id END"
            )
            position = copy_cols.index('subscription_id') + 1
        else:
            expression = "'legacy:' || id"
            position = len(copy_cols)
        copy_cols.insert(position, 'recipient_key')
        select_cols.insert(position, expression)

    conn.execute('DROP TABLE IF EXISTS %s' % STAGING)
    conn.execute(DELIVERIES_DDL)
    conn.execute(
        'INSERT INTO %s (%s) SELECT %s FROM %s'
        % (STAGING, ', '.join(copy_cols), ', '.join(select_cols), TABLE)
    )
    conn.execute('DROP TABLE %s' % TABLE)
    conn.execute('ALTER TABLE %s RENAME TO %s' % (STAGING, TABLE))
    for _name, sql in INDEXES:
        conn.execute(sql)
    print('[v291] 重建 %s 完成，拷贝列: %s' % (TABLE, ', '.join(copy_cols)))
    return True


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v291] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v291] SKIP: %s 不存在（待消息中心建表）' % TABLE)
            return None
        conn.execute('BEGIN')
        _rebuild(conn)
        conn.commit()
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
        print('[v291 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v291 verify] SKIP: 未启用消息中心')
            return True
        if "'dead'" not in _table_sql(conn, TABLE):
            print('[v291 verify] FAIL: status CHECK 缺 dead')
            return False
        actual = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'")
        }
        missing = [name for name, _sql in INDEXES if name not in actual]
        if missing:
            print('[v291 verify] FAIL: 缺索引 %s' % ', '.join(missing))
            return False
        return True
    finally:
        conn.close()
