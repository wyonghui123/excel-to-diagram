# -*- coding: utf-8 -*-
"""v230 - 平台通用件 M2（outbox 可靠性 + 通知模板 + 投递模板回链）

背景:
  spec-platform-common-capabilities §6.5.7 ~ §6.5.10（M2）
  - D-PC-11：outbox 增业务幂等键 dedupe_key（唯一索引，历史 NULL 不受影响）
  - D-PC-12：失败指数退避 next_retry_at、死信时间 dead_at、积压可观测
  - D-PC-04：通知模板独立成表 notification_templates（5 条平台种子）
  - 投递记录回链模板 id（notification_deliveries.template_id，可空）

幂等:
  列存在性守卫 / CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS /
  种子 INSERT OR IGNORE（event_name 唯一）。
"""

from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v230__platform_common_capabilities'

OUTBOX = 'event_outbox'
DELIVERIES = 'notification_deliveries'
TEMPLATES = 'notification_templates'

OUTBOX_COLUMNS = (
    ('dedupe_key', 'TEXT'),
    ('next_retry_at', 'TEXT'),
    ('dead_at', 'TEXT'),
)

TEMPLATE_DDL = """
CREATE TABLE IF NOT EXISTS notification_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_name VARCHAR(80) NOT NULL UNIQUE,
    subject VARCHAR(200) NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    channels TEXT NOT NULL DEFAULT '["in_app"]',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

#: 平台模板种子（event_name, subject, body, channels）—— 与
#: meta/services/notification_template_service.py 的 SEED_TEMPLATES 保持一致
TEMPLATE_SEEDS = (
    ('approval.pending', '待审批：{title}',
     '单据 {title}（{doc_no}）等待你审批。发起人：{applicant}',
     '["in_app","email"]'),
    ('approval.approved', '审批通过：{title}',
     '单据 {title}（{doc_no}）已通过审批。审批人：{approver}',
     '["in_app","email"]'),
    ('approval.rejected', '审批驳回：{title}',
     '单据 {title}（{doc_no}）被驳回。审批人：{approver}；意见：{comment}',
     '["in_app","email"]'),
    ('import.committed', '导入完成：{title}',
     '导入作业 {title} 已提交，成功 {success} 行，失败 {failed} 行。',
     '["in_app"]'),
    ('export.generated', '导出完成：{title}',
     '导出作业 {title} 已生成，文件：{file_name}。',
     '["in_app"]'),
)


def _table_exists(conn, name):
    from meta.migrations import _migration_schema as _ms
    return _ms.has_table(conn, name)


def _columns(conn, table):
    from meta.migrations import _migration_schema as _ms
    return set(_ms.table_columns(conn, table))


def migrate_conn(conn, skip_backup=False):
    print('[v230] 平台通用件 M2（outbox 可靠性 / 通知模板）')
    try:
        # 1. outbox 新列与索引（只有发布过事件的环境才有该表）
        if _table_exists(conn, OUTBOX):
            columns = _columns(conn, OUTBOX)
            for name, column_type in OUTBOX_COLUMNS:
                if name in columns:
                    print('  - [SKIP] 列 %s.%s 已存在' % (OUTBOX, name))
                    continue
                conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                             % (OUTBOX, name, column_type))
                print('  - [ALTER] 列 %s.%s' % (OUTBOX, name))
            conn.execute(
                'CREATE UNIQUE INDEX IF NOT EXISTS ux_outbox_dedupe '
                'ON %s (dedupe_key) WHERE dedupe_key IS NOT NULL' % OUTBOX)
            # ix_outbox_pending 依赖 status 列（异常/极旧表缺列时跳过，不阻断部署）
            if 'status' in _columns(conn, OUTBOX):
                conn.execute(
                    'CREATE INDEX IF NOT EXISTS ix_outbox_pending '
                    'ON %s (status, next_retry_at)' % OUTBOX)
            print('  - [INDEX] ux_outbox_dedupe / ix_outbox_pending')
        else:
            print('  - [SKIP] 缺表 %s，跳过 outbox 列' % OUTBOX)

        # 2. 通知模板表 + 种子
        conn.execute(TEMPLATE_DDL)
        print('  - [OK] 表 %s' % TEMPLATES)
        inserted = 0
        for event_name, subject, body, channels in TEMPLATE_SEEDS:
            cur = conn.execute(
                'INSERT OR IGNORE INTO %s '
                '(event_name, subject, body, channels, enabled, created_at, updated_at) '
                "VALUES (?, ?, ?, ?, 1, datetime('now'), datetime('now'))"
                % TEMPLATES,
                (event_name, subject, body, channels))
            inserted += cur.rowcount
        print('  - [SEED] %s 新增 %d 条（共 %d 条种子）'
              % (TEMPLATES, inserted, len(TEMPLATE_SEEDS)))

        # 3. 投递记录回链模板（可空，历史投递无模板）
        if _table_exists(conn, DELIVERIES):
            if 'template_id' not in _columns(conn, DELIVERIES):
                conn.execute('ALTER TABLE %s ADD COLUMN template_id INTEGER'
                             % DELIVERIES)
                print('  - [ALTER] 列 %s.template_id' % DELIVERIES)
            else:
                print('  - [SKIP] 列 %s.template_id 已存在' % DELIVERIES)
        else:
            print('  - [SKIP] 缺表 %s，跳过 template_id' % DELIVERIES)

        conn.commit()
        print('[v230] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        print('[v230] 失败，已回滚')
        raise


def migrate(db_path, skip_backup=False):
    if hasattr(db_path, 'exists') and callable(getattr(db_path, 'exists')):
        exists = db_path.exists()
    else:
        exists = os.path.exists(str(db_path))
    if not exists:
        print('[v230] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return migrate_conn(conn, skip_backup=skip_backup)
    finally:
        conn.close()


def verify_conn(conn):
    if not _table_exists(conn, TEMPLATES):
        return {'ok': False, 'error': 'missing table %s' % TEMPLATES}
    count = conn.execute(
        'SELECT COUNT(*) FROM %s' % TEMPLATES).fetchone()[0]
    if count < len(TEMPLATE_SEEDS):
        return {'ok': False,
                'error': 'notification_templates 种子不足: %d' % count}
    return {'ok': True, 'templates': count}


def verify(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    """回滚：删除模板表；outbox 新列保留（避免破坏已写入的幂等键）。"""
    conn.execute('DROP TABLE IF EXISTS %s' % TEMPLATES)
    conn.execute('DROP INDEX IF EXISTS ux_outbox_dedupe')
    conn.execute('DROP INDEX IF EXISTS ix_outbox_pending')
    conn.commit()
    print('[v230] 回滚完成（outbox 新列保留）')


def rollback(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        rollback_conn(conn)
    finally:
        conn.close()
