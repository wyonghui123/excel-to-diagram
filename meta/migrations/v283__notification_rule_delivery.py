# -*- coding: utf-8 -*-
"""v283 —— notification_deliveries 支持规则收件人投递（spec §13.6 / M8-3）。

背景:
  通知规则命中后收件人由规则决定，不存在 change_subscriptions 行；
  旧表 `subscription_id NOT NULL` + UNIQUE(event_id, subscription_id, channel)
  无法记录「规则收件人」投递，规则命中时消息会静默丢失。

内容（原地重建投递表，不新建第二套投递表）:
  1. `subscription_id` 放宽为可空；
  2. 新增 `recipient_key`（幂等键：订阅 sub:<id> / 规则收件人 user:<id>）
     与 `rule_id`（命中的通知规则）；
  3. 唯一约束改为 UNIQUE(event_id, recipient_key, channel)；
  4. 历史行回填 recipient_key = 'sub:<subscription_id>'（空订阅行用 legacy:<id>）。

幂等: 已存在 recipient_key 列时直接跳过；表不存在（尚未执行消息中心建表脚本）
时返回 None（不记录成功），待建表后重试。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v283__notification_rule_delivery'

TABLE = 'notification_deliveries'
STAGING = 'notification_deliveries__v283'

NEW_TABLE_DDL = """
CREATE TABLE notification_deliveries__v283 (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL,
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
        CHECK (status IN ('pending','sending','delivered','failed','skipped')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    next_retry_at DATETIME,
    delivered_at DATETIME,
    created_at DATETIME NOT NULL
)
"""

INDEXES = (
    ('uq_delivery_event_recipient_channel',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_event_recipient_channel '
     'ON notification_deliveries(event_id, recipient_key, channel)'),
    ('idx_delivery_status_retry',
     'CREATE INDEX IF NOT EXISTS idx_delivery_status_retry '
     'ON notification_deliveries(status, next_retry_at)'),
    ('idx_delivery_event',
     'CREATE INDEX IF NOT EXISTS idx_delivery_event '
     'ON notification_deliveries(event_id)'),
)

#: 新旧表都有的列（缺失列自动跳过，兼容历史库）
COPY_COLUMNS = (
    'id', 'event_id', 'subscription_id', 'user_id', 'connection_id', 'channel',
    'target', 'target_type', 'direction', 'template_id', 'status', 'attempts',
    'last_error', 'next_retry_at', 'delivered_at', 'created_at',
)


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _has_index(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def migrate_conn(conn) -> bool:
    """在既有连接上执行 v283（不 commit / 不 close）。"""
    try:
        columns = _columns(conn, TABLE)
        if not columns:
            # 未建表：返回 None 表示「暂不适用」，不写入迁移记录，建表后可重试
            print('[v283] SKIP: %s 不存在（待消息中心建表）' % TABLE)
            return None
        if 'recipient_key' in columns:
            # 已迁移：仍确保唯一键 / 索引存在（fresh install 由 generated_schema 建表）
            conn.execute('BEGIN')
            for _name, sql in INDEXES:
                conn.execute(sql)
            print('[v283] SKIP: 已迁移')
            return True

        print('[v283] 开始: 投递表支持规则收件人')
        conn.execute('BEGIN')
        conn.execute('DROP TABLE IF EXISTS %s' % STAGING)
        conn.execute(NEW_TABLE_DDL)
        common = [column for column in COPY_COLUMNS if column in columns]
        target_columns = ', '.join(['recipient_key'] + common)
        expressions = ', '.join([
            "CASE WHEN subscription_id IS NULL THEN 'legacy:' || id "
            "ELSE 'sub:' || subscription_id END",
        ] + common)
        conn.execute(
            'INSERT OR IGNORE INTO %s (%s) SELECT %s FROM %s'
            % (STAGING, target_columns, expressions, TABLE)
        )
        conn.execute('DROP TABLE %s' % TABLE)
        conn.execute('ALTER TABLE %s RENAME TO %s' % (STAGING, TABLE))
        for _name, sql in INDEXES:
            conn.execute(sql)
        print('[v283] 完成')
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v283] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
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
    """在既有连接上校验 v283（不 close）。"""
    columns = _columns(conn, TABLE)
    if not columns:
        print('[v283 verify] SKIP: 未启用消息中心')
        return True
    ok = True
    for column in ('recipient_key', 'rule_id'):
        if column not in columns:
            print('[v283 verify] FAIL: 缺列 %s.%s' % (TABLE, column))
            ok = False
    for name, _sql in INDEXES:
        if not _has_index(conn, name):
            print('[v283 verify] FAIL: 缺索引 %s' % name)
            ok = False
    return ok


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v283 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()
