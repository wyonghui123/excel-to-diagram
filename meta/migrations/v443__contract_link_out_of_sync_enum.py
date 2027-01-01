# -*- coding: utf-8 -*-
"""[v443 2026-12-03] 战略合同域：contract_sync_status 补 out_of_sync

依据:
  docs/specs/spec-strategic-contract-2026-12-03.md v1.4 §4.5 / §8.4（AC-05）
  meta/schemas/contract_link.yaml（sync_status 枚举引用 contract_sync_status）

背景:
  v440 种子只写了 pending / synced / failed；但修订（amendment / price_update）
  生效后需把相关挂接置 `out_of_sync`（AC-05），否则服务写入的值不在枚举字典中。

范围:
  enum_values 插入 contract_sync_status.out_of_sync（已存在则 SKIP，幂等）。

回滚:
  删除本迁移插入的枚举值（仅限无业务引用的环境）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v443__contract_link_out_of_sync_enum'

ENUM_TYPE_ID = 'contract_sync_status'
VALUE = ('out_of_sync', '待重新下发', 'Out Of Sync')


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [table]).fetchone() is not None


def migrate_conn(conn) -> bool:
    """在已打开连接上补 out_of_sync 枚举值（双后端 / 测试复用，本函数负责提交）。"""
    print('[v443] 开始: contract_sync_status 补 out_of_sync')
    if not (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        print('[v443] SKIP: enum_types / enum_values 不存在')
        return True

    code, name, name_en = VALUE
    if conn.execute(
            'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
            (ENUM_TYPE_ID, code)).fetchone():
        print('[v443] SKIP: %s.%s 已存在' % (ENUM_TYPE_ID, code))
    else:
        max_sort = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM enum_values '
            'WHERE enum_type_id=?', (ENUM_TYPE_ID,)).fetchone()[0]
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
            "sort_order, is_active, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
            (ENUM_TYPE_ID, code, name, name_en, int(max_sort or 0) + 1))
        print('[v443] NEW: %s.%s' % (ENUM_TYPE_ID, code))
    conn.commit()
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return migrate_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _table_exists(conn, 'enum_values'):
        return True
    row = conn.execute(
        'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
        (ENUM_TYPE_ID, VALUE[0])).fetchone()
    ok = row is not None
    print('[v443] verify: %s' % ('OK' if ok else 'MISSING out_of_sync'))
    return ok


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()