"""[v525 2026-12-12] 运费单动作权限码（P2-e）

依据: docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §6:288-292 / §7 D3
      v524 只建对象与序列、未种权限（运费单不做独立菜单）；本迁移补 5 条动作权限码，
      否则 yaml `action_runtime` 声明的按钮与 API 调用会被静默拒绝
      （permissions 口径 `{bo}:{action}`）。

范围（幂等）:
  1. permissions 表补 5 条：freight_order:create_from_delivery / rate /
     match_invoice / invoice / close
  2. 不建菜单、不改表结构、不改既有权限行。

回滚: 删除这 5 条权限码（谨慎：仅开发库使用）。
"""

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table as _ms_has_table

MIGRATION_NAME = 'v525__freight_order_permissions'

PERM_TABLE = 'permissions'

#: (code, name, action)
PERMISSIONS = (
    ('freight_order:create_from_delivery', '运费单生成（发运来源）', 'create_from_delivery'),
    ('freight_order:rate', '运费单计费', 'rate'),
    ('freight_order:match_invoice', '运费单发票匹配', 'match_invoice'),
    ('freight_order:invoice', '运费单开票', 'invoice'),
    ('freight_order:close', '运费单关闭', 'close'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_table(conn, name)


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


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v525] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v525] 开始: 运费单动作权限码')
        conn.execute('BEGIN IMMEDIATE')
        _do_permissions(conn)
        conn.commit()
        print('[v525] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v525] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def migrate_conn(conn) -> bool:
    """兼容连接入口（SQLite / PG 均可）：幂等补 5 条动作权限码并提交。"""
    print('[v525] 开始: 运费单动作权限码')
    _do_permissions(conn)
    conn.commit()
    print('[v525] 完成')
    return True


upgrade = migrate


def verify_conn(conn) -> bool:
    if not _table_exists(conn, PERM_TABLE):
        print('[v525 verify] FAIL: 表 %s 不存在' % PERM_TABLE)
        return False
    for code, _, _ in PERMISSIONS:
        if not conn.execute('SELECT 1 FROM %s WHERE code=?' % PERM_TABLE,
                            (code,)).fetchone():
            print('[v525 verify] FAIL: 缺权限码 %s' % code)
            return False
    print('[v525 verify] PASS')
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v525 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, PERM_TABLE):
            print('[v525 verify] FAIL: 表 %s 不存在' % PERM_TABLE)
            return False
        for code, _, _ in PERMISSIONS:
            if not conn.execute('SELECT 1 FROM %s WHERE code=?' % PERM_TABLE,
                                (code,)).fetchone():
                print('[v525 verify] FAIL: 缺权限码 %s' % code)
                return False
        print('[v525 verify] PASS')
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
        print('[v525 rollback] 已删除运费单动作权限码')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v525 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()