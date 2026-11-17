# -*- coding: utf-8 -*-
"""v288 —— 订阅渠道词表收敛（spec FR-7）。

内容:
  1. 重建 `change_subscriptions`：`chk_channel` 扩为
     `('in_app','webhook','im','email','sms')`（SQLite 无法修改 CHECK）；
  2. 兼容 v1 老数据：`channel='websocket'` → `'in_app'`；
  3. 飞书 IM 归一：`channel='webhook' AND webhook_url LIKE 'feishu://%'|'lark://%'` → `'im'`。

幂等: 建表 SQL 已含 `'im'` 时跳过重建，仅执行归一 UPDATE；列按 PRAGMA 交集拷贝，
兼容未执行 v280（无 connection_id）的旧库。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v288__subscription_channel_vocabulary'

SUBSCRIPTIONS = 'change_subscriptions'
STAGING = 'change_subscriptions__v288'

SUBSCRIPTIONS_DDL = """
CREATE TABLE IF NOT EXISTS %s (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    object_type VARCHAR(200) NOT NULL,
    event_types TEXT,
    channel VARCHAR(200) NOT NULL DEFAULT 'in_app'
        CHECK (channel IN ('in_app', 'webhook', 'im', 'email', 'sms')),
    filter_condition TEXT,
    webhook_url VARCHAR(200),
    webhook_secret VARCHAR(200),
    connection_id INTEGER,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN ('1', '0')),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (connection_id) REFERENCES integration_connection(id)
)
""" % STAGING

INDEXES = (
    ('idx_change_subscriptions_user_id',
     'CREATE INDEX IF NOT EXISTS idx_change_subscriptions_user_id '
     'ON change_subscriptions(user_id)', ()),
    ('idx_change_subscriptions_object_type',
     'CREATE INDEX IF NOT EXISTS idx_change_subscriptions_object_type '
     'ON change_subscriptions(object_type)', ()),
    ('idx_change_subscriptions_enabled',
     'CREATE INDEX IF NOT EXISTS idx_change_subscriptions_enabled '
     'ON change_subscriptions(enabled)', ()),
    ('idx_change_subscriptions_connection_id',
     'CREATE INDEX IF NOT EXISTS idx_change_subscriptions_connection_id '
     'ON change_subscriptions(connection_id)', ('connection_id',)),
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


def _channel_expr(has_url: bool = True) -> str:
    """拷贝时归一 channel，避免老值（websocket/未知）撞新 CHECK。"""
    feishu = (
        "WHEN LOWER(COALESCE(webhook_url, '')) LIKE 'feishu://%' "
        "  OR LOWER(COALESCE(webhook_url, '')) LIKE 'lark://%' THEN 'im' "
        if has_url else ''
    )
    return (
        "CASE " + feishu +
        "WHEN LOWER(COALESCE(channel, '')) IN ('websocket', 'sse', 'inapp') THEN 'in_app' "
        "WHEN LOWER(COALESCE(channel, '')) IN "
        "  ('in_app', 'webhook', 'im', 'email', 'sms') THEN LOWER(channel) "
        "ELSE 'in_app' END"
    )


def _rebuild(conn: sqlite3.Connection) -> bool:
    """重建表以扩 CHECK；已含 im 时返回 False（无需重建）。"""
    if not _table_exists(conn, SUBSCRIPTIONS):
        print('[v288] SKIP: 缺少 change_subscriptions')
        return False
    if "'im'" in _table_sql(conn, SUBSCRIPTIONS):
        print('[v288] SKIP: chk_channel 已含 im')
        return False

    existing = _columns(conn, SUBSCRIPTIONS)
    target = _columns_from_ddl()
    copy_cols = [c for c in target if c in existing]
    select_cols = ', '.join(
        _channel_expr('webhook_url' in existing) if c == 'channel' else c
        for c in copy_cols
    )

    conn.execute('DROP TABLE IF EXISTS %s' % STAGING)
    conn.execute(SUBSCRIPTIONS_DDL)
    conn.execute(
        'INSERT INTO %s (%s) SELECT %s FROM %s'
        % (STAGING, ', '.join(copy_cols), select_cols, SUBSCRIPTIONS)
    )
    conn.execute('DROP TABLE %s' % SUBSCRIPTIONS)
    conn.execute('ALTER TABLE %s RENAME TO %s' % (STAGING, SUBSCRIPTIONS))
    for _name, sql, required in INDEXES:
        if set(required) - existing:
            continue
        conn.execute(sql)
    print('[v288] 重建 change_subscriptions 完成，拷贝列: %s' % ', '.join(copy_cols))
    return True


def _columns_from_ddl() -> list:
    """staging DDL 的列顺序（用于按交集拷贝）。"""
    return [
        'id', 'user_id', 'object_type', 'event_types', 'channel',
        'filter_condition', 'webhook_url', 'webhook_secret', 'connection_id',
        'enabled', 'created_at', 'tenant_id',
    ]


def _normalize_channels(conn: sqlite3.Connection) -> None:
    """v1 websocket → in_app；飞书 IM 目标 webhook → im。"""
    if not _table_exists(conn, SUBSCRIPTIONS):
        return
    cur = conn.execute(
        "UPDATE %s SET channel = 'in_app' WHERE channel = 'websocket'" % SUBSCRIPTIONS
    )
    if cur.rowcount:
        print('[v288] websocket → in_app: %d 行' % cur.rowcount)
    cur = conn.execute(
        "UPDATE %s SET channel = 'im' WHERE channel = 'webhook' "
        "AND (LOWER(webhook_url) LIKE 'feishu://%%' OR LOWER(webhook_url) LIKE 'lark://%%')"
        % SUBSCRIPTIONS
    )
    if cur.rowcount:
        print('[v288] webhook+feishu → im: %d 行' % cur.rowcount)


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v288] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        print('[v288] 开始: 订阅渠道词表收敛')
        conn.execute('BEGIN')
        rebuilt = _rebuild(conn)
        _normalize_channels(conn)
        conn.commit()
        print('[v288] 完成 (rebuilt=%s)' % rebuilt)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v288 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, SUBSCRIPTIONS):
            print('[v288 verify] SKIP: 缺少 change_subscriptions')
            return True
        sql = _table_sql(conn, SUBSCRIPTIONS)
        if "'im'" not in sql and '"im"' not in sql:
            print('[v288 verify] FAIL: chk_channel 未包含 im')
            return False
        row = conn.execute(
            "SELECT COUNT(*) FROM %s WHERE channel NOT IN "
            "('in_app','webhook','im','email','sms')" % SUBSCRIPTIONS
        ).fetchone()
        if row and row[0]:
            print('[v288 verify] FAIL: 仍有 %d 行非法 channel' % row[0])
            return False
        print('[v288 verify] OK')
        return True
    finally:
        conn.close()
