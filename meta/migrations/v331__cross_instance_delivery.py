# -*- coding: utf-8 -*-
"""[v331 2026-11-21] 跨实例投递：notification_deliveries 扩列

依据:
  docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
  §12.3 两层幂等 / §12.5 送达凭证 / §13 S4

内容（不重建表、不新建第二套投递表）:
  1. 追加 7 列：message_id / payload_hash / business_state / receipt_type /
     receipt_payload / signed / received_at；
  2. 部分唯一索引 ``uq_delivery_message(tenant_id, message_id)``
     WHERE message_id IS NOT NULL（传输级幂等）；
  3. 普通索引 ``idx_delivery_business_state``（按业务受理结论筛选）。

幂等: 列或索引已存在时跳过；表不存在返回 None（待消息中心建表后重试）。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v331__cross_instance_delivery'

TABLE = 'notification_deliveries'

COLUMNS = (
    ('message_id', 'VARCHAR(64)'),
    ('payload_hash', 'VARCHAR(64)'),
    ('business_state', "VARCHAR(20) DEFAULT 'none' CHECK "
                       "(business_state IN ('none', 'accepted', 'disputed', "
                       "'rejected', 'in_progress'))"),
    ('receipt_type', "VARCHAR(20) DEFAULT 'none' CHECK "
                     "(receipt_type IN ('none', 'transport', 'business', 'signed'))"),
    ('receipt_payload', 'TEXT'),
    ('signed', 'INTEGER DEFAULT 0'),
    ('received_at', 'DATETIME'),
)

INDEXES = (
    ('uq_delivery_message',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_message '
     'ON notification_deliveries(tenant_id, message_id) '
     'WHERE message_id IS NOT NULL'),
    ('idx_delivery_business_state',
     'CREATE INDEX IF NOT EXISTS idx_delivery_business_state '
     'ON notification_deliveries(business_state)'),
)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % TABLE)}


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v331] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v331] SKIP: %s 不存在（待消息中心建表）' % TABLE)
            return None
        existing = _columns(conn)
        conn.execute('BEGIN')
        added = []
        for name, ddl in COLUMNS:
            if name in existing:
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (TABLE, name, ddl))
            added.append(name)
        for _name, sql in INDEXES:
            conn.execute(sql)
        conn.commit()
        print('[v331] 完成，新增列: %s' % (', '.join(added) or '无（已存在）'))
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
        print('[v331 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v331 verify] SKIP: 未启用消息中心')
            return True
        existing = _columns(conn)
        missing = [name for name, _ddl in COLUMNS if name not in existing]
        if missing:
            print('[v331 verify] FAIL: 缺列 %s' % ', '.join(missing))
            return False
        actual = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'")
        }
        missing_indexes = [name for name, _sql in INDEXES if name not in actual]
        if missing_indexes:
            print('[v331 verify] FAIL: 缺索引 %s' % ', '.join(missing_indexes))
            return False
        return True
    finally:
        conn.close()
