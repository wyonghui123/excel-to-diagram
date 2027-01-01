# -*- coding: utf-8 -*-
"""v300 —— 将历史 FAILED 迁移记录标记为 SUPERSEDED。

背景:
  开发库 `schema_migrations` 残留 6 条 FAILED 记录，每次 runner 都会重试并
  再次失败/刷日志。经 2026-11-19 复核，这些脚本或已人工回滚无残留、或为
  一次性事故脚本（详见 `meta/migrations/superseded.txt`）。

语义:
  · `SUPERSEDED` ≠ `SUCCESS`：不参与"已执行"判断，跳过由 superseded.txt 决定；
  · 保留原 FAILED 记录与 error_message，便于追溯；
  · 幂等：仅更新仍为 FAILED 的行。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v300__mark_superseded_migrations'

SUPERSEDED = (
    '2026_06_28_bug_v031_sm_domain_id_trigger.sql',
    'fix_and_migrate.py',
    'v227__purchase_return_object.py',
    'v231__work_order_mts.py',
    'v259__vendor_invoice_adjustment.py',
    'v264__vendor_invoice_charge_line_seed.py',
)


def migrate_conn(conn) -> bool:
    try:
        cols = {r[1] for r in conn.execute('PRAGMA table_info(schema_migrations)')}
        if 'status' not in cols:
            print('[v300] SKIP: schema_migrations 无 status 列')
            return False
        updated = 0
        for name in SUPERSEDED:
            cur = conn.execute(
                "UPDATE schema_migrations SET status='SUPERSEDED' "
                "WHERE migration_name=? AND status='FAILED'", [name])
            updated += cur.rowcount or 0
        conn.commit()
        print('[v300] 完成: %d 条 FAILED → SUPERSEDED' % updated)
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=True) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v300] SKIP: database not found: %s' % path)
        return False

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    rows = conn.execute(
        "SELECT migration_name FROM schema_migrations "
        "WHERE status='FAILED' AND migration_name IN (%s)"
        % ','.join('?' * len(SUPERSEDED)), list(SUPERSEDED)).fetchall()
    if rows:
        print('[v300 verify] FAIL: 仍为 FAILED %s' % [r[0] for r in rows])
        return False
    print('[v300 verify] OK: 6 条历史失败已标记 SUPERSEDED')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v300 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


upgrade = migrate
