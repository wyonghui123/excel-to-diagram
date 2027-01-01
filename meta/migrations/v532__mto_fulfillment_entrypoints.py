# -*- coding: utf-8 -*-
"""[v532 2026-12-12] MTO 履约入口动作权限码（P2-c / P2-d 补口）

依据: docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §10（遗漏补全）

背景:
  · P2-c `ServiceInvoiceService.create_from_work_order` 此前无任何生产调用方；
  · P2-d 完工入库只做了关单门禁，无建单入口。
  两条动作已声明于 `meta/schemas/work_order.yaml` 的 `action_runtime:`，
  缺权限码时按钮与 API 调用会被静默拒绝（单段口径 `{bo}:{action}`）。

范围（幂等）:
  1. permissions 表补 2 条：work_order:invoice_service /
     work_order:create_completion_receipt
  2. 不建菜单、不改表结构、不改既有权限行。

回滚: 删除这 2 条权限码（谨慎：仅开发库使用）。
"""

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table as _ms_has_table

MIGRATION_NAME = 'v532__mto_fulfillment_entrypoints'

PERM_TABLE = 'permissions'

#: (code, name, action)
PERMISSIONS = (
    ('work_order:invoice_service', '工单服务开票（终算快照→发票草稿）', 'invoice_service'),
    ('work_order:create_completion_receipt', '生产工单完工收货（建草稿）',
     'create_completion_receipt'),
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
        print('[v532] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v532] 开始: MTO 履约入口动作权限码')
        conn.execute('BEGIN IMMEDIATE')
        _do_permissions(conn)
        conn.commit()
        print('[v532] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v532] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def migrate_conn(conn) -> bool:
    """兼容连接入口（SQLite / PG 均可）：幂等补 2 条动作权限码并提交。"""
    print('[v532] 开始: MTO 履约入口动作权限码')
    _do_permissions(conn)
    conn.commit()
    print('[v532] 完成')
    return True


upgrade = migrate


def verify_conn(conn) -> bool:
    if not _table_exists(conn, PERM_TABLE):
        print('[v532 verify] FAIL: 表 %s 不存在' % PERM_TABLE)
        return False
    for code, _, _ in PERMISSIONS:
        if not conn.execute('SELECT 1 FROM %s WHERE code=?' % PERM_TABLE,
                            (code,)).fetchone():
            print('[v532 verify] FAIL: 缺权限码 %s' % code)
            return False
    print('[v532 verify] PASS')
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v532 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, PERM_TABLE):
            print('[v532 verify] FAIL: 表 %s 不存在' % PERM_TABLE)
            return False
        for code, _, _ in PERMISSIONS:
            if not conn.execute('SELECT 1 FROM %s WHERE code=?' % PERM_TABLE,
                                (code,)).fetchone():
                print('[v532 verify] FAIL: 缺权限码 %s' % code)
                return False
        print('[v532 verify] PASS')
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
        print('[v532 rollback] 已删除 MTO 履约入口权限码')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v532 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()