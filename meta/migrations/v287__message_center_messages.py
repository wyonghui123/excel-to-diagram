# -*- coding: utf-8 -*-
"""v287 —— 消息中心：消息类型（E/W/I/S）与单一事实约束（spec v2.2 §8）。

内容:
  1. 新建 `message_occurrences`：消息历史唯一真源（消息号 / 类型 / 渲染快照）；
  2. 重建 `notification_deliveries`：来源键改为 `(source_type, source_id)`，
     `event_id` 放宽为可空，新增 `message_occurrence_id`，唯一键覆盖 event 与 message；
  3. 重建 `notification_inbox`：`event_id` 放宽为可空，新增消息字段，明确其为 delivery 投影；
  4. `change_events` 新增派发租约列 `dispatch_claimed_at / dispatch_claim_token`。

幂等: 各步骤先检查列/表是否存在；重复执行安全。
表不存在（尚未启用消息中心）时跳过对应步骤。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v287__message_center_messages'

DELIVERIES = 'notification_deliveries'
DELIVERIES_STAGING = 'notification_deliveries__v287'
INBOX = 'notification_inbox'
INBOX_STAGING = 'notification_inbox__v287'
EVENTS = 'change_events'
OCCURRENCES = 'message_occurrences'

MESSAGE_OCCURRENCES_DDL = """
CREATE TABLE IF NOT EXISTS message_occurrences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id VARCHAR(100) NOT NULL,
    message_code VARCHAR(40) NOT NULL,
    message_type VARCHAR(1) NOT NULL
        CHECK (message_type IN ('E','W','I','S')),
    message_kind VARCHAR(20) NOT NULL DEFAULT 'feedback'
        CHECK (message_kind IN ('feedback','processing','confirmation','info')),
    disposition VARCHAR(20) NOT NULL DEFAULT 'info'
        CHECK (disposition IN ('block','warn_ack','info','success','abort')),
    error_code VARCHAR(40),
    text VARCHAR(2000) NOT NULL,
    params_json TEXT,
    object_type VARCHAR(100),
    object_id INTEGER,
    field_id VARCHAR(100),
    user_id INTEGER,
    source VARCHAR(20) NOT NULL
        CHECK (source IN ('validation','rule','import','integration','system','action')),
    event_id INTEGER,
    audit_log_id INTEGER,
    acknowledged_at TIMESTAMP,
    resolved_at TIMESTAMP,
    expires_at TIMESTAMP,
    dedupe_key VARCHAR(200),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

MESSAGE_OCCURRENCE_INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_occurrence_transaction '
    'ON message_occurrences(transaction_id)',
    'CREATE INDEX IF NOT EXISTS idx_occurrence_dedupe '
    'ON message_occurrences(dedupe_key)',
    'CREATE INDEX IF NOT EXISTS idx_occurrence_code_time '
    'ON message_occurrences(message_code, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_occurrence_expires '
    'ON message_occurrences(expires_at)',
)

DELIVERIES_DDL = """
CREATE TABLE notification_deliveries__v287 (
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
        CHECK (status IN ('pending','sending','delivered','failed','skipped')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    next_retry_at DATETIME,
    delivered_at DATETIME,
    created_at DATETIME NOT NULL
)
"""

DELIVERY_INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_source_recipient_channel '
    'ON notification_deliveries(source_type, source_id, recipient_key, channel)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_event_recipient_channel '
    'ON notification_deliveries(event_id, recipient_key, channel) '
    'WHERE event_id IS NOT NULL',
    'CREATE INDEX IF NOT EXISTS idx_delivery_status_retry '
    'ON notification_deliveries(status, next_retry_at)',
    'CREATE INDEX IF NOT EXISTS idx_delivery_event '
    'ON notification_deliveries(event_id)',
    'CREATE INDEX IF NOT EXISTS idx_delivery_source '
    'ON notification_deliveries(source_type, source_id)',
)

DELIVERY_COPY_COLUMNS = (
    'id', 'event_id', 'subscription_id', 'rule_id', 'user_id', 'connection_id',
    'channel', 'target', 'target_type', 'direction', 'template_id', 'status',
    'attempts', 'last_error', 'next_retry_at', 'delivered_at', 'created_at',
)

INBOX_DDL = """
CREATE TABLE notification_inbox__v287 (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    delivery_id INTEGER NOT NULL,
    event_id INTEGER,
    message_occurrence_id INTEGER,
    message_code VARCHAR(40),
    message_type VARCHAR(1)
        CHECK (message_type IN ('E','W','I','S')),
    message_kind VARCHAR(20),
    object_type VARCHAR(100) NOT NULL,
    object_id INTEGER NOT NULL,
    event_type VARCHAR(50),
    title VARCHAR(250) NOT NULL,
    body VARCHAR(2000),
    link VARCHAR(500),
    target_id VARCHAR(200),
    target_page VARCHAR(200),
    task_id VARCHAR(64),
    read_at TIMESTAMP,
    dismissed_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    retention_until TIMESTAMP,
    UNIQUE(user_id, delivery_id)
)
"""

INBOX_INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_inbox_user_unread '
    'ON notification_inbox(user_id, read_at, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_inbox_task '
    'ON notification_inbox(task_id) WHERE task_id IS NOT NULL',
    'CREATE INDEX IF NOT EXISTS idx_inbox_message_type '
    'ON notification_inbox(message_type, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_inbox_occurrence '
    'ON notification_inbox(message_occurrence_id)',
)

INBOX_COPY_COLUMNS = (
    'id', 'user_id', 'delivery_id', 'event_id', 'object_type', 'object_id',
    'event_type', 'title', 'body', 'link', 'task_id', 'read_at',
    'dismissed_at', 'created_at', 'retention_until',
)


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (table,)
    ).fetchone()
    return row is not None


def _migrate_deliveries(conn: sqlite3.Connection) -> bool:
    columns = _columns(conn, DELIVERIES)
    if not columns:
        return False
    if {'source_type', 'source_id', 'message_occurrence_id'} <= columns:
        for sql in DELIVERY_INDEXES:
            conn.execute(sql)
        return True

    conn.execute('DROP TABLE IF EXISTS %s' % DELIVERIES_STAGING)
    conn.execute(DELIVERIES_DDL)

    targets = ['source_type', 'source_id', 'message_occurrence_id']
    expressions = ["'event'", 'event_id', 'NULL']
    for column in DELIVERY_COPY_COLUMNS:
        if column in columns:
            targets.append(column)
            expressions.append(column)
    if 'recipient_key' in columns:
        targets.append('recipient_key')
        expressions.append('recipient_key')
    else:
        targets.append('recipient_key')
        expressions.append(
            "CASE WHEN subscription_id IS NULL THEN 'legacy:' || id "
            "ELSE 'sub:' || subscription_id END"
        )

    conn.execute(
        'INSERT OR IGNORE INTO %s (%s) SELECT %s FROM %s'
        % (DELIVERIES_STAGING, ', '.join(targets), ', '.join(expressions), DELIVERIES)
    )
    conn.execute('DROP TABLE %s' % DELIVERIES)
    conn.execute('ALTER TABLE %s RENAME TO %s' % (DELIVERIES_STAGING, DELIVERIES))
    for sql in DELIVERY_INDEXES:
        conn.execute(sql)
    return True


def _migrate_inbox(conn: sqlite3.Connection) -> bool:
    columns = _columns(conn, INBOX)
    if not columns:
        return False
    if 'message_occurrence_id' in columns:
        for sql in INBOX_INDEXES:
            conn.execute(sql)
        return True

    conn.execute('DROP TABLE IF EXISTS %s' % INBOX_STAGING)
    conn.execute(INBOX_DDL)
    targets = [
        'message_occurrence_id', 'message_code', 'message_type',
        'message_kind', 'target_id', 'target_page',
    ]
    expressions = ['NULL', 'NULL', 'NULL', 'NULL', 'NULL', 'NULL']
    for column in INBOX_COPY_COLUMNS:
        if column in columns:
            targets.append(column)
            expressions.append(column)

    conn.execute(
        'INSERT OR IGNORE INTO %s (%s) SELECT %s FROM %s'
        % (INBOX_STAGING, ', '.join(targets), ', '.join(expressions), INBOX)
    )
    conn.execute('DROP TABLE %s' % INBOX)
    conn.execute('ALTER TABLE %s RENAME TO %s' % (INBOX_STAGING, INBOX))
    for sql in INBOX_INDEXES:
        conn.execute(sql)
    return True


def _migrate_events(conn: sqlite3.Connection) -> bool:
    columns = _columns(conn, EVENTS)
    if not columns:
        return False
    for column, ddl in (
        ('dispatch_claimed_at', 'ALTER TABLE %s ADD COLUMN dispatch_claimed_at DATETIME' % EVENTS),
        ('dispatch_claim_token', 'ALTER TABLE %s ADD COLUMN dispatch_claim_token VARCHAR(64)' % EVENTS),
    ):
        if column not in columns:
            conn.execute(ddl)
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_change_events_dispatch_claim '
        'ON change_events(status, dispatch_claimed_at)'
    )
    return True


def migrate_conn(conn: sqlite3.Connection) -> bool:
    print('[v287] 开始: 消息类型与单一事实约束')
    conn.execute(MESSAGE_OCCURRENCES_DDL)
    for sql in MESSAGE_OCCURRENCE_INDEXES:
        conn.execute(sql)
    deliveries_migrated = _migrate_deliveries(conn)
    inbox_migrated = _migrate_inbox(conn)
    events_migrated = _migrate_events(conn)
    conn.commit()
    print('[v287] 完成 (deliveries=%s inbox=%s events=%s)'
          % (deliveries_migrated, inbox_migrated, events_migrated))
    return True


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v287] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return migrate_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    ok = _table_exists(conn, OCCURRENCES)
    if not ok:
        print('[v287 verify] FAIL: 缺少 message_occurrences')
        return False
    for table, required in (
        (DELIVERIES, {'source_type', 'source_id', 'message_occurrence_id'}),
        (INBOX, {'message_occurrence_id', 'message_type'}),
        (EVENTS, {'dispatch_claimed_at', 'dispatch_claim_token'}),
    ):
        if not _table_exists(conn, table):
            continue
        missing = required - _columns(conn, table)
        if missing:
            print('[v287 verify] FAIL: %s 缺少 %s' % (table, ', '.join(sorted(missing))))
            ok = False
    print('[v287 verify] %s' % ('OK' if ok else 'FAIL'))
    return ok


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v287 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()
