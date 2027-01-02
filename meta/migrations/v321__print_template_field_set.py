# -*- coding: utf-8 -*-
"""[v321 2026-11-20] 打印模板按字段集收窄变量白名单。

依据: docs/specs/spec-print-fieldset-2026-11-20/spec.md §4 / §5
范围: `print_templates` 增加 1 列 field_set（空串 = 全量白名单，历史模板行为不变）。

幂等: 表不存在 / 列已存在均 [SKIP] 不阻断。
回滚: SQLite >= 3.35 直接 DROP COLUMN；更旧版本需手工重建表（列留存不影响渲染）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v321__print_template_field_set'

TEMPLATE_TABLE = 'print_templates'
COLUMN = 'field_set'
ALTER_SQL = ("ALTER TABLE %s ADD COLUMN field_set VARCHAR(200) NOT NULL DEFAULT ''"
             % TEMPLATE_TABLE)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


def migrate_conn(conn) -> bool:
    """在已打开的连接上执行迁移（双后端入口；不 commit/close）。"""
    print('[v321] 开始: 打印模板 field_set 列')
    if not _table_exists(conn, TEMPLATE_TABLE):
        print('  - [SKIP] 表 %s 不存在' % TEMPLATE_TABLE)
        return True
    if _column_exists(conn, TEMPLATE_TABLE, COLUMN):
        print('  - [SKIP] 列 %s.%s 已存在' % (TEMPLATE_TABLE, COLUMN))
        return True
    conn.execute(ALTER_SQL)
    print('  - [ADD] %s.%s（默认空串 = 全量白名单）' % (TEMPLATE_TABLE, COLUMN))
    print('[v321] 迁移提交完成')
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v321] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        result = migrate_conn(conn)
        conn.commit()
        return result
    except Exception as e:
        conn.rollback()
        print('[v321] 失败: %s' % e)
        raise
    finally:
        conn.close()


def verify_conn(conn) -> dict:
    if not _table_exists(conn, TEMPLATE_TABLE):
        return {'ok': True, 'error': None,
                'note': '表 %s 不存在，迁移按 SKIP 处理' % TEMPLATE_TABLE}
    if not _column_exists(conn, TEMPLATE_TABLE, COLUMN):
        return {'ok': False, 'error': '缺列 %s.%s' % (TEMPLATE_TABLE, COLUMN)}
    return {'ok': True, 'error': None}


def verify(db_path: Path) -> dict:
    db_path = Path(db_path)
    if not db_path.exists():
        return {'ok': False, 'error': 'DB 不存在: %s' % db_path}
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    if not _table_exists(conn, TEMPLATE_TABLE) or not _column_exists(
            conn, TEMPLATE_TABLE, COLUMN):
        print('[v321] 回滚跳过（表或列不存在）')
        return True
    try:
        conn.execute('ALTER TABLE %s DROP COLUMN %s'
                     % (TEMPLATE_TABLE, COLUMN))
    except Exception as e:
        print('[v321] 当前 SQLite 不支持 DROP COLUMN（%s），保留列不影响渲染' % e)
        return False
    print('[v321] 回滚完成（删除列 %s.%s）' % (TEMPLATE_TABLE, COLUMN))
    return True


def rollback(db_path: Path) -> None:
    db_path = Path(db_path)
    if not db_path.exists():
        return
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if rollback_conn(conn):
            conn.commit()
    except Exception as e:
        conn.rollback()
        print('[v321] 回滚失败: %s' % e)
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys
    from meta.core.db_path import get_meta_db_path
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else get_meta_db_path()
    print('DB: %s' % target)
    print('migrate -> %s' % migrate(target))
    print('verify  -> %s' % verify(target))
