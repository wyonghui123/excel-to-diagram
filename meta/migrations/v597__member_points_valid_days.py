# -*- coding: utf-8 -*-
"""v597 —— 会员积分默认有效期控制参数（MP-T1 / MP-T9）。

依据: docs/specs/spec-member-points-and-membership-2026-12-16.md §3.3（2026-12-17 增补）

内容:
  · 控制参数 member.points_valid_days（domain='sales'，默认 '0' = 不过期）
  · 仅播定义；不建表、不改 schema / 枚举

幂等: 按 (tenant_id, code) 判重，存在则对齐定义。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

TENANT_ID = 1
PARAM_TABLE = 'control_parameter_defs'
PARAM_VALUE_TABLE = 'control_parameter_values'

#: (code, name, domain, value_type, default_value, description)
PARAMS = (
    ('member.points_valid_days', '积分默认有效期（天）', 'sales', 'int', '0',
     '入账未显式带 expires_at 时的默认有效期天数；0 = 不过期'),
)


def _has_table(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone()
    return bool(row)


def _do_params(conn):
    if not _has_table(conn, PARAM_TABLE):
        print('  - [SKIP] %s 不存在，跳过参数播种' % PARAM_TABLE)
        return
    for code, name, domain, value_type, default_value, description in PARAMS:
        row = conn.execute(
            'SELECT id FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
            (TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE %s SET name=?, domain=?, value_type=?, default_value=?, '
                "status='active', description=? WHERE id=?" % PARAM_TABLE,
                (name, domain, value_type, default_value, description, row[0]))
            print('  - [SKIP] 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, default_value, '
            "status, description, tenant_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))"
            % PARAM_TABLE,
            (code, name, domain, value_type, default_value, description,
             TENANT_ID))
        print('  + INSERT 参数 %s' % code)


def migrate_conn(conn):
    _do_params(conn)
    return True


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v597] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v597] 开始: 会员积分默认有效期控制参数')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v597] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    if not _has_table(conn, PARAM_TABLE):
        return False
    for code, *_ in PARAMS:
        row = conn.execute(
            'SELECT id FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
            (TENANT_ID, code)).fetchone()
        if not row:
            return False
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    try:
        if _has_table(conn, PARAM_VALUE_TABLE):
            for code, *_ in PARAMS:
                conn.execute(
                    'DELETE FROM %s WHERE tenant_id=? AND control_parameter_id IN '
                    '(SELECT id FROM %s WHERE tenant_id=? AND code=?)'
                    % (PARAM_VALUE_TABLE, PARAM_TABLE),
                    (TENANT_ID, TENANT_ID, code))
        if _has_table(conn, PARAM_TABLE):
            for code, *_ in PARAMS:
                conn.execute(
                    'DELETE FROM %s WHERE tenant_id=? AND code=?'
                    % PARAM_TABLE, (TENANT_ID, code))
        conn.commit()
        print('[v597 rollback] 已回滚 member.points_valid_days')
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v597 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        return rollback_conn(conn)
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    if len(sys.argv) > 1:
        migrate(sys.argv[1])
