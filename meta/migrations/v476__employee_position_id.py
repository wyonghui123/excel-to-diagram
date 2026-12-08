# -*- coding: utf-8 -*-
"""[v476 2026-12-08] employees.position_id 投影列（Q11 M2-1b）

依据:
  docs/specs/tasks-hcm-permission-projection-2026-12-08.md §3 M2-1b
  docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md §11.7

范围:
  · employees 新增 position_id（INTEGER，可空）
  · 语义：主职 assignment 的岗位投影；由
    meta/services/org_membership_projection_service.py 在同一事务内刷新
  · 不建外键：投影列允许短暂领先/滞后于 position 主数据，读取侧以 position 表为准

幂等:
  · 加列前查 PRAGMA table_info；已存在跳过

回滚:
  · SQLite >= 3.35 直接 DROP COLUMN（当前运行环境 3.50）；
    低于 3.35 时打印明确错误并返回 False，不改数据
"""
import sqlite3
import sys
from pathlib import Path

TABLE = 'employees'
COLUMN = 'position_id'
COLUMN_DDL = 'INTEGER'


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table).fetchall()}


def migrate(db_path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v476] DB 不存在: %s' % db_path)
        return False

    print('[v476] 开始: employees.position_id 投影列')
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('  - [SKIP] 缺表 %s' % TABLE)
            return True
        if COLUMN in _columns(conn, TABLE):
            print('  - [SKIP] %s.%s 已存在' % (TABLE, COLUMN))
            return True
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (TABLE, COLUMN, COLUMN_DDL))
        conn.commit()
        print('  - [NEW] %s.%s' % (TABLE, COLUMN))
        print('[v476] 迁移完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v476] 加列失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v476 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v476 verify] FAIL: 缺表 %s' % TABLE)
            return False
        if COLUMN not in _columns(conn, TABLE):
            print('[v476 verify] FAIL: 缺列 %s.%s' % (TABLE, COLUMN))
            return False
        print('[v476 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v476 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TABLE) or COLUMN not in _columns(conn, TABLE):
            print('[v476 rollback] SKIP: 列不存在')
            return True
        major, minor = (int(x) for x in sqlite3.sqlite_version.split('.')[:2])
        if (major, minor) < (3, 35):
            print('[v476 rollback] FAIL: SQLite %s 不支持 DROP COLUMN，请手工重建表'
                  % sqlite3.sqlite_version)
            return False
        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (TABLE, COLUMN))
        conn.commit()
        print('[v476 rollback] 完成（已删除 %s.%s）' % (TABLE, COLUMN))
        return True
    except Exception as exc:
        conn.rollback()
        print('[v476 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)

    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    elif '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    else:
        sys.exit(0 if migrate(db, skip_backup=True) else 1)