# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 权限播种按平台既有口径直写 permissions 表。
"""v567 —— 零售 R3.1：促销审批入口权限。

依据:
  docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.7（A 审批 / B 动作三件套）
  · promotions 补「提交审批 / 审批通过」两个动作权限码；
  · 审批通道复用 `approval_policy` + `tasks(type='approval')`，不建审批表（D-R39）；
  · `retail:approve_promotion` 同时承载审批通过（approve）与驳回（reject）。

幂等: 权限按 code 判重。
回滚: 删本迁移新增权限码（无角色 / 权限集绑定时），有绑定时保留。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v567__retail_promotion_approval'

PERMISSION_TABLE = 'permissions'

#: 权限播种：(code, name, resource_type)
PERMISSION_SEED = (
    ('retail:submit_promotion', '提交促销审批', 'retail'),
    ('retail:approve_promotion', '促销审批决策', 'retail'),
)

_BINDING_TABLES = ('role_permissions', 'permission_set_permissions')


def _has_table(conn, table):
    return bool(conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info(%s)' % table).fetchall()]


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] %s 不存在，跳过权限播种' % PERMISSION_TABLE)
        return
    columns = set(_column_names(conn, PERMISSION_TABLE))
    for code, name, resource_type in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限 %s' % code)
            continue
        values = {'code': code, 'name': name, 'resource_type': resource_type,
                  'action': code.split(':', 1)[1]}
        insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                       if c in columns]
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (PERMISSION_TABLE, ', '.join(insert_cols),
               ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        print('  + INSERT 权限 %s' % code)


def migrate_conn(conn):
    _do_permissions(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v567] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v567] 开始: 零售 R3.1 促销审批权限')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v567] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('[v567 verify] SKIP: 缺 %s 表' % PERMISSION_TABLE)
        return True
    problems = [
        '缺权限码: %s' % code for code, _, _ in PERMISSION_SEED
        if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                            % PERMISSION_TABLE, (code,)).fetchone()
    ]
    if problems:
        print('[v567 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v567 verify] OK: 2 个促销审批权限码')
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
    conn.execute('BEGIN IMMEDIATE')
    try:
        if _has_table(conn, PERMISSION_TABLE):
            for code, _, _ in PERMISSION_SEED:
                row = conn.execute('SELECT id FROM %s WHERE code=?'
                                   % PERMISSION_TABLE, (code,)).fetchone()
                if not row:
                    continue
                bound = False
                for table in _BINDING_TABLES:
                    if not _has_table(conn, table):
                        continue
                    if conn.execute('SELECT 1 FROM %s WHERE permission_id=? '
                                    'LIMIT 1' % table, (row[0],)).fetchone():
                        bound = True
                        break
                if bound:
                    print('  - [KEEP] %s 已有角色绑定，保留' % code)
                    continue
                conn.execute('DELETE FROM %s WHERE id=?' % PERMISSION_TABLE,
                             (row[0],))
        conn.commit()
        print('[v567 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v567 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()
