# -*- coding: utf-8 -*-
"""v300 —— 补齐 `permission_set_intents` 表（Spec 16 遗留缺口）。

背景:
  Spec 16 Plan D 把 roles → permission_sets，`meta/core/intent_resolver.py`
  的 RoleIntentDAO 同步把表名/列名从 `role_intents(role_id)` 改成
  `permission_set_intents(permission_set_id)`；但 migration 侧：
    · v080 把 legacy `role_intents` 重命名为 `role_intents_pre_v080_backup`
    · v081 删除该 backup
    · add_role_intents_2026.py 已被 superseded.txt 冻结（建的是旧 role_intents）
  → 没有任何 migration 创建新表，DAO grant/deny/list/has_intent 全部
    "no such table" → 500。测试 `test_intent_api.py` 因而自认
    「200 或 500(DAO 初始化失败)」。

幂等:
  · CREATE TABLE IF NOT EXISTS + CREATE INDEX IF NOT EXISTS；
  · 表已存在时打印 SKIP。

表结构: 对齐 `meta/tests/service/test_merge_manual_intents.py` 权威 DDL
（该表无 tenant_id，租户归属由 permission_set_id 间接携带，与本域其他表一致）。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v300__create_permission_set_intents'

TABLE = 'permission_set_intents'

DDL = """
CREATE TABLE IF NOT EXISTS permission_set_intents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    bo_id VARCHAR(100) NOT NULL,
    action_name VARCHAR(100) NOT NULL,
    parameters_hash VARCHAR(64),
    granted INTEGER NOT NULL DEFAULT 1,
    source VARCHAR(50) DEFAULT 'manual',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (permission_set_id, bo_id, action_name, parameters_hash)
)
"""

INDEXES = (
    ('idx_permission_set_intents_permission_set',
     'CREATE INDEX IF NOT EXISTS idx_permission_set_intents_permission_set '
     'ON permission_set_intents (permission_set_id)'),
    ('idx_permission_set_intents_bo_action',
     'CREATE INDEX IF NOT EXISTS idx_permission_set_intents_bo_action '
     'ON permission_set_intents (bo_id, action_name)'),
)


def _table_exists(conn, table):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [table]).fetchone())


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v300] SKIP: database not found: %s' % path)
        return False

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        print('[v300] 开始: 补齐 permission_set_intents 表')
        if _table_exists(conn, TABLE):
            print('[v300] SKIP: %s 已存在' % TABLE)
            return True

        conn.execute(DDL)
        for _name, sql in INDEXES:
            conn.execute(sql)
        conn.commit()
        print('[v300] 完成: 创建 %s + 2 索引' % TABLE)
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
        print('[v300 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v300 verify] FAIL: %s 表不存在' % TABLE)
            return False
        cols = {r[1] for r in conn.execute('PRAGMA table_info(%s)' % TABLE)}
        required = {'permission_set_id', 'bo_id', 'action_name',
                    'parameters_hash', 'granted', 'source', 'updated_at'}
        missing = required - cols
        if missing:
            print('[v300 verify] FAIL: 缺列 %s' % sorted(missing))
            return False
        print('[v300 verify] OK: %s 表结构完整' % TABLE)
        return True
    finally:
        conn.close()
