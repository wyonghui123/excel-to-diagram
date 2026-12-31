# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 权限码迁移按平台既有口径直写 permissions 表。
"""[B5-T10] 福利动作权限码：参保终止 + 福利缴费生成。

依据: docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T10
  · meta/schemas/benefit_enrollment.yaml transitions.terminate 与
    ui_view_config.detail.actions 声明 benefit_enrollment:terminate；
  · meta/schemas/attendance_payroll_input.yaml detail action generate_benefits
    声明 benefit_contribution:generate。
v546 只登记 15 条基础权限码（read/create/update/delete + 参保流转 + 缴费冲销），
本迁移补登上述两条动作态权限码，避免运行时权限检查 403。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import List, Tuple

PERMISSION_TABLE = 'permissions'

PERMISSION_CODES: Tuple[Tuple[str, str], ...] = (
    ('benefit_enrollment:terminate', '参保终止'),
    ('benefit_contribution:generate', '福利缴费生成'),
)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone())


def migrate_conn(conn: sqlite3.Connection) -> bool:
    """在已打开连接上登记权限码（幂等）。"""
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] %s 不存在（最小夹具）' % PERMISSION_TABLE)
        return True
    for code, name in PERMISSION_CODES:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            continue
        conn.execute('INSERT INTO %s (code, name) VALUES (?, ?)' % PERMISSION_TABLE,
                     (code, name))
    return True


def migrate(db_path, skip_backup=False) -> bool:
    # skip_backup: MigrationRunner 已统一备份
    path = Path(db_path)
    if not path.exists():
        print('[v547] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v547] 开始: 福利动作权限码登记')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v547] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _has_table(conn, PERMISSION_TABLE):
        print('[v547 verify] [SKIP] %s 不存在（快照库走 schema 建表）'
              % PERMISSION_TABLE)
        return True
    codes = {row[0] for row in conn.execute(
        'SELECT code FROM %s' % PERMISSION_TABLE)}
    missing: List[str] = [code for code, _name in PERMISSION_CODES
                          if code not in codes]
    if missing:
        print('[v547 verify] 失败: 缺权限码 %s' % ', '.join(missing))
        return False
    print('[v547 verify] 通过')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        print('[v547 rollback] 撤销福利动作权限码')
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, PERMISSION_TABLE):
            codes = [code for code, _name in PERMISSION_CODES]
            placeholders = ', '.join('?' for _ in codes)
            conn.execute('DELETE FROM %s WHERE code IN (%s)'
                         % (PERMISSION_TABLE, placeholders), codes)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v547 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()