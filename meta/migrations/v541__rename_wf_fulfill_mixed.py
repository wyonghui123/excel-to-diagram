# -*- coding: utf-8 -*-
"""v541 —— 履约编排 workflow_key 归一：`wf-fulfilled-mixed` → `wf-fulfill-mixed`。

依据:
  docs/specs/spec-fulfillment-orchestration-wiring-2026-12-12.md §12-2（决议）/ §13-M0

为什么是数据迁移而不是改历史迁移:
  · v164 的种子把 `wf-fulfilled-mixed` 写进了 `fulfillment_routing_rules`（priority 100 兜底），
    该拼写与 `workflows` / `task_templates` 里的 `workflow_key` 不一致，会命中空规则；
  · 历史迁移已发布，回改会让「已执行过 v164 的库」与「新库」分叉，故新增本迁移单向改名。

范围（严格限定）:
  · 只 UPDATE `fulfillment_routing_rules.workflow_key`；
  · 不删 `workflows` 里的旧 key 快照行（旧行无人引用即无害，删行属破坏性操作，不在本迁移）；
  · 不改表结构。

幂等: 改名前后各计数；已无旧 key 时打印 [SKIP] 并返回 True。
回滚: 反向 UPDATE（新 key → 旧 key），同样先计数。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v541__rename_wf_fulfill_mixed'

RULES_TABLE = 'fulfillment_routing_rules'
OLD_KEY = 'wf-fulfilled-mixed'
NEW_KEY = 'wf-fulfill-mixed'


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _count(conn, key):
    row = conn.execute(
        'SELECT COUNT(*) FROM "%s" WHERE workflow_key = ?' % RULES_TABLE, (key,)).fetchone()
    return int(row[0]) if row else 0


def migrate_conn(conn):
    """在已打开连接上改名（内存库 / 测试用；事务由调用方控制）。"""
    if not _has_table(conn, RULES_TABLE):
        print('  - [SKIP] %s 不存在' % RULES_TABLE)
        return True
    before = _count(conn, OLD_KEY)
    if before == 0:
        print('  - [SKIP] 无 %s 规则行（已归一）' % OLD_KEY)
        return True
    cur = conn.execute(
        'UPDATE "%s" SET workflow_key = ? WHERE workflow_key = ?' % RULES_TABLE,
        (NEW_KEY, OLD_KEY))
    print('  + UPDATE %s: %s → %s（%d 行）'
          % (RULES_TABLE, OLD_KEY, NEW_KEY, cur.rowcount))

    remaining = _count(conn, OLD_KEY)
    if remaining:
        raise RuntimeError('[v541] 改名后仍有 %d 行残留 %s' % (remaining, OLD_KEY))
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v541] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v541] 开始: 履约编排 workflow_key 归一')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v541] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    """在既有连接上校验 v541（不 close）。"""
    if not _has_table(conn, RULES_TABLE):
        print('[v541 verify] [SKIP] 表 %s 不存在（新库走 v164 建表）' % RULES_TABLE)
        return True
    remaining = _count(conn, OLD_KEY)
    if remaining:
        print('[v541 verify] FAIL: 仍有 %d 行 %s' % (remaining, OLD_KEY))
        return False
    print('[v541 verify] OK（%s 共 %d 行）' % (NEW_KEY, _count(conn, NEW_KEY)))
    return True


def rollback_conn(conn):
    """在既有连接上回滚 v541（不 commit / 不 close）。"""
    if _has_table(conn, RULES_TABLE):
        cur = conn.execute(
            'UPDATE "%s" SET workflow_key = ? WHERE workflow_key = ?' % RULES_TABLE,
            (OLD_KEY, NEW_KEY))
        print('  - UPDATE %s: %s → %s（%d 行）'
              % (RULES_TABLE, NEW_KEY, OLD_KEY, cur.rowcount))
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v541 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not _has_table(conn, RULES_TABLE):
            print('[v541 verify] [SKIP] 表 %s 不存在（新库走 v164 建表）' % RULES_TABLE)
            return True
        remaining = _count(conn, OLD_KEY)
        if remaining:
            print('[v541 verify] FAIL: 仍有 %d 行 %s' % (remaining, OLD_KEY))
            return False
        print('[v541 verify] OK（%s 共 %d 行）' % (NEW_KEY, _count(conn, NEW_KEY)))
        return True
    finally:
        conn.close()


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v541 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, RULES_TABLE):
            cur = conn.execute(
                'UPDATE "%s" SET workflow_key = ? WHERE workflow_key = ?' % RULES_TABLE,
                (OLD_KEY, NEW_KEY))
            print('  - UPDATE %s: %s → %s（%d 行）'
                  % (RULES_TABLE, NEW_KEY, OLD_KEY, cur.rowcount))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback