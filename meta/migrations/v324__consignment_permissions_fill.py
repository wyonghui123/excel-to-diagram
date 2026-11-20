"""[v324 2026-11-20] 补齐寄售动作权限码（v323 漏种 3 条）

依据: docs/specs/spec-supplier-consignment-2026-11-20.md §5
      v323 只种了 confirm / reverse / issue / close / reverse 五条，
      与实际注册的 8 个 action 相比缺 create / generate / confirm_supplier，
      缺码会让对应按钮静默不显示（permissions 表单段式 `{bo}:{action}`）。

范围（幂等）:
  1. permissions 表补 3 条：consignment_consumption:create /
     consignment_settlement:generate / consignment_settlement:confirm_supplier
  2. 不改表结构、不改既有权限行。

回滚: 删除这 3 条权限码（谨慎：仅开发库使用）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v324__consignment_permissions_fill'

PERM_TABLE = 'permissions'

#: (code, name, action)
PERMISSIONS = (
    ('consignment_consumption:create', '寄售消耗创建', 'create'),
    ('consignment_settlement:generate', '寄售结算生成', 'generate'),
    ('consignment_settlement:confirm_supplier', '寄售结算供应商确认', 'confirm_supplier'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, PERM_TABLE):
        print('  - [SKIP] 表 %s 不存在' % PERM_TABLE)
        return
    for code, name, action in PERMISSIONS:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERM_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限码 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)' % PERM_TABLE,
            (code, name, code.split(':')[0], action))
        print('  + [NEW] 权限码 %s' % code)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v324] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v324] 开始: 补齐寄售动作权限码')
        conn.execute('BEGIN IMMEDIATE')
        _do_permissions(conn)
        conn.commit()
        print('[v324] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v324] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v324 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, PERM_TABLE):
            print('[v324 verify] FAIL: 表 %s 不存在' % PERM_TABLE)
            return False
        for code, _, _ in PERMISSIONS:
            if not conn.execute('SELECT 1 FROM %s WHERE code=?' % PERM_TABLE,
                                (code,)).fetchone():
                print('[v324 verify] FAIL: 缺权限码 %s' % code)
                return False
        print('[v324 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if _table_exists(conn, PERM_TABLE):
            for code, _, _ in PERMISSIONS:
                conn.execute('DELETE FROM %s WHERE code=?' % PERM_TABLE, (code,))
        conn.commit()
        print('[v324 rollback] 已删除寄售补充权限码')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v324 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()
