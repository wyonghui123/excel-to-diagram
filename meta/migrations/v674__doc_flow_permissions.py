# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移以数据种子方式补齐 DocFlow 规则/码表权限与默认权限集授权（零 DDL）。
"""v674 — DocFlow 规则/码表权限种子（L25 S4-05）。

内容（零 DDL，幂等）:
  1. 新增显式权限：
     · doc_flow_rule:read / doc_flow_rule:manage
     · doc_flow_lookup:read / doc_flow_lookup:manage
  2. 默认权限集对齐：
     · 查看者 + doc_flow_rule:read、doc_flow_lookup:read
     · 编辑者 + 上述 read + doc_flow_rule:manage、doc_flow_lookup:manage

回滚：删除默认集授权与 4 条权限行。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

VIEWER_SET_NAME = '查看者'
EDITOR_SET_NAME = '编辑者'

PERMISSIONS: Tuple[Tuple[str, str], ...] = (
    ('doc_flow_rule:read', '单据流规则查看'),
    ('doc_flow_rule:manage', '单据流规则管理'),
    ('doc_flow_lookup:read', '单据流码表查看'),
    ('doc_flow_lookup:manage', '单据流码表管理'),
)

VIEWER_GRANTS: Tuple[str, ...] = (
    'doc_flow_rule:read', 'doc_flow_lookup:read',
)
EDITOR_GRANTS: Tuple[str, ...] = (
    'doc_flow_rule:read', 'doc_flow_rule:manage',
    'doc_flow_lookup:read', 'doc_flow_lookup:manage',
)

_REQUIRED_TABLES = ('permissions', 'permission_sets', 'permission_set_permissions')


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v621__doc_flow_rule_tenant_overrides.py']


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(' ')


def _table_exists(conn, table: str) -> bool:
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(table))
    from meta.migrations._migration_schema import has_table
    return has_table(conn, table)


def _rows(conn, sql: str, params: Sequence[Any] = ()) -> List[tuple]:
    cur = conn.execute(sql, tuple(params))
    return list(cur.fetchall() or [])


def _one(conn, sql: str, params: Sequence[Any] = ()) -> Optional[tuple]:
    rows = _rows(conn, sql, params)
    return rows[0] if rows else None


def _set_id(conn, name: str) -> Optional[int]:
    row = _one(conn, 'SELECT id FROM permission_sets WHERE name=? '
                     'AND is_active=1 ORDER BY id LIMIT 1', (name,))
    return int(row[0]) if row else None


def _grant(conn, set_id: int, permission_id: int) -> None:
    row = _one(conn,
               'SELECT id, granted FROM permission_set_permissions '
               'WHERE permission_set_id=? AND permission_id=? ORDER BY id LIMIT 1',
               (set_id, permission_id))
    if row is None:
        conn.execute(
            'INSERT INTO permission_set_permissions '
            '(permission_set_id, permission_id, granted, created_at) '
            'VALUES (?, ?, 1, ?)', (set_id, permission_id, _now()))
    elif int(row[1] or 0) != 1:
        conn.execute(
            'UPDATE permission_set_permissions SET granted=1 WHERE id=?',
            (int(row[0]),))


def _apply(conn) -> Dict[str, Any]:
    missing = [t for t in _REQUIRED_TABLES if not _table_exists(conn, t)]
    if missing:
        raise RuntimeError('缺少前置表: %s' % ', '.join(missing))
    for code, name in PERMISSIONS:
        if not _one(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,)):
            conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)',
                         (code, name))
    found = {
        str(row[0]): int(row[1])
        for row in _rows(conn, 'SELECT code, id FROM permissions WHERE code LIKE ?',
                         ('doc_flow_%',))
    }
    lacking = [code for code, _name in PERMISSIONS if code not in found]
    if lacking:
        raise RuntimeError('权限行写入失败: %s' % ', '.join(lacking))
    set_ids: Dict[str, int] = {}
    for name in (VIEWER_SET_NAME, EDITOR_SET_NAME):
        set_id = _set_id(conn, name)
        if set_id is not None:
            set_ids[name] = set_id
    for name, codes in ((VIEWER_SET_NAME, VIEWER_GRANTS),
                        (EDITOR_SET_NAME, EDITOR_GRANTS)):
        set_id = set_ids.get(name)
        if set_id is None:
            print('[v674] 跳过缺失内置权限集授权: %s' % name)
            continue
        for code in codes:
            _grant(conn, set_id, found[code])
    return {'set_ids': set_ids}


def _verify_conn(conn) -> bool:
    problems: List[str] = []
    for table in _REQUIRED_TABLES:
        if not _table_exists(conn, table):
            problems.append('缺表 %s' % table)
    if problems:
        print('[v674 verify] FAIL: %s' % '; '.join(problems))
        return False
    found = {
        str(row[0]): int(row[1])
        for row in _rows(conn, 'SELECT code, id FROM permissions WHERE code LIKE ?',
                         ('doc_flow_%',))
    }
    lacking = [code for code, _name in PERMISSIONS if code not in found]
    if lacking:
        problems.append('缺权限 %s' % ','.join(lacking))
    for name, expected in ((VIEWER_SET_NAME, VIEWER_GRANTS),
                           (EDITOR_SET_NAME, EDITOR_GRANTS)):
        set_id = _set_id(conn, name)
        if set_id is None:
            problems.append('缺权限集 %s' % name)
            continue
        rows = _rows(
            conn,
            'SELECT p.code FROM permission_set_permissions psp '
            'JOIN permissions p ON p.id=psp.permission_id '
            'WHERE psp.permission_set_id=? AND psp.granted=1', (set_id,))
        codes = {str(row[0]) for row in rows}
        missing = [code for code in expected if code not in codes]
        if missing:
            problems.append('%s 缺授权 %s' % (name, ','.join(missing)))
    if problems:
        print('[v674 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v674 verify] PASS')
    return True


def verify_conn(conn) -> bool:
    return _verify_conn(conn)


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v674 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def migrate_conn(conn) -> bool:
    result = _apply(conn)
    conn.commit()
    print('[v674] 完成: 权限=%d 权限集=%s'
          % (len(PERMISSIONS), sorted(result['set_ids'])))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v674] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        result = _apply(conn)
        conn.commit()
        print('[v674] 完成: 权限=%d 权限集=%s'
              % (len(PERMISSIONS), sorted(result['set_ids'])))
        return True
    except Exception as error:
        conn.rollback()
        print('[v674] 失败: %s' % error)
        raise
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        for code, _name in PERMISSIONS:
            row = _one(conn, 'SELECT id FROM permissions WHERE code=?', (code,))
            if not row:
                continue
            permission_id = int(row[0])
            conn.execute(
                'DELETE FROM permission_set_permissions WHERE permission_id=?',
                (permission_id,))
            conn.execute('DELETE FROM permissions WHERE id=?', (permission_id,))
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print('[v674 rollback] 失败: %s' % error)
        return False


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        _apply(conn)
        return True
    except Exception as error:
        print('[v674 pg] 失败: %s' % error)
        return False


downgrade = rollback
