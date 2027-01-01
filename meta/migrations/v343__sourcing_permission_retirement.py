# -*- coding: utf-8 -*-
"""[TP-33 2026-11-21] 存量寻源双段权限码退役（第二阶段）

前置：v342 已补单段权限并归一菜单。本迁移把"双段权限码"从库中彻底移除：
  1. 兜底确保 8 条单段权限存在；
  2. 兜底归一 menus / menu_permissions（防止跳版执行）；
  3. 把角色授权 / 权限集授权 / 权限包文本中的双段码映射到单段码；
  4. 删除 10 条双段权限行。

删除前已核查：生产代码无字面引用，菜单在 v342/本迁移内归一，授权引用
在此映射。v107 保留不动（历史迁移，新库初始化时会先建双段，再由本迁移删除）。
"""
import sqlite3
from pathlib import Path

from meta.migrations.v342__sourcing_permission_single_segment import (
    MENU_CODES, SINGLE_PERMISSIONS, _normalize_menu_table)

#: 双段码 → 单段码（list 并入 read）
LEGACY_PAIRS = (
    ('sourcing_rule:sourcing_rule_create', 'sourcing_rule:create'),
    ('sourcing_rule:sourcing_rule_read', 'sourcing_rule:read'),
    ('sourcing_rule:sourcing_rule_update', 'sourcing_rule:update'),
    ('sourcing_rule:sourcing_rule_delete', 'sourcing_rule:delete'),
    ('sourcing_rule:sourcing_rule_list', 'sourcing_rule:read'),
    ('sourcing_mode_policy:sourcing_mode_policy_create', 'sourcing_mode_policy:create'),
    ('sourcing_mode_policy:sourcing_mode_policy_read', 'sourcing_mode_policy:read'),
    ('sourcing_mode_policy:sourcing_mode_policy_update', 'sourcing_mode_policy:update'),
    ('sourcing_mode_policy:sourcing_mode_policy_delete', 'sourcing_mode_policy:delete'),
    ('sourcing_mode_policy:sourcing_mode_policy_list', 'sourcing_mode_policy:read'),
)

LEGACY_CODES = tuple(pair[0] for pair in LEGACY_PAIRS)


def _table_exists(conn, name):
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _id_of(conn, code):
    row = conn.execute('SELECT id FROM permissions WHERE code=?', (code,)).fetchone()
    return row[0] if row else None


def _ensure_single_permissions(conn):
    for code, name, resource_type, action in SINGLE_PERMISSIONS:
        cur = conn.execute(
            "INSERT OR IGNORE INTO permissions (code, name, resource_type, action) "
            "VALUES (?, ?, ?, ?)", (code, name, resource_type, action))
        if cur.rowcount:
            print('  + [NEW] 单段权限 {0}'.format(code))


def _remap_grants(conn, legacy_id, new_id):
    """角色授权 / 权限集授权：把 legacy 行复制到 new 后删除。"""
    for table, owner in (('role_permissions', 'role_id'),
                         ('permission_set_permissions', 'permission_set_id')):
        if not _table_exists(conn, table):
            continue
        conn.execute(
            'INSERT OR IGNORE INTO {0} ({1}, permission_id, granted, created_at) '
            'SELECT {1}, ?, granted, created_at FROM {0} WHERE permission_id=?'
            .format(table, owner), (new_id, legacy_id))
        conn.execute('DELETE FROM {0} WHERE permission_id=?'.format(table),
                     (legacy_id,))


def _remap_bundles(conn):
    """权限包里的文本清单：逐个替换双段码。"""
    if not _table_exists(conn, 'permission_bundles'):
        return
    for legacy, single in LEGACY_PAIRS:
        conn.execute(
            'UPDATE permission_bundles SET function_permissions='
            'REPLACE(function_permissions, ?, ?) '
            'WHERE function_permissions LIKE ?', (legacy, single, '%' + legacy + '%'))


def _purge_dangling_grants(conn):
    """[FIX 2026-11-22] 清理指向不存在权限的授权行。

    历史环境的授权表可能存在早于本迁移的悬空引用（权限已被删除），
    与双段码退役无关但会让 verify 永久失败；这里一并收敛。
    """
    for table in ('role_permissions', 'permission_set_permissions'):
        if not _table_exists(conn, table):
            continue
        cur = conn.execute(
            'DELETE FROM {0} WHERE permission_id NOT IN '
            '(SELECT id FROM permissions)'.format(table))
        if cur.rowcount:
            print('  - [PURGE] {0} 清理 {1} 条悬空授权'.format(table, cur.rowcount))


def _apply_conn(conn) -> bool:
    print('[v343] 开始: 双段权限码退役')
    if not _table_exists(conn, 'permissions'):
        print('  - permissions 表不存在, 跳过')
        return True
    _ensure_single_permissions(conn)
    for table in ('menus', 'menu_permissions'):
        if _table_exists(conn, table):
            _normalize_menu_table(conn, table)
    _remap_bundles(conn)
    for legacy, single in LEGACY_PAIRS:
        legacy_id = _id_of(conn, legacy)
        new_id = _id_of(conn, single)
        if legacy_id is None:
            continue
        if new_id is None:
            raise ValueError('单段权限缺失: {0}'.format(single))
        _remap_grants(conn, legacy_id, new_id)
        conn.execute('DELETE FROM permissions WHERE id=?', (legacy_id,))
        print('  - [RETIRED] {0} -> {1}'.format(legacy, single))
    _purge_dangling_grants(conn)
    return True


def migrate_conn(conn) -> bool:
    """在已打开连接上执行双段权限码退役（双后端 / 测试复用，本函数负责提交）。"""
    try:
        result = _apply_conn(conn)
        conn.commit()
        return result
    except Exception as exc:
        conn.rollback()
        print('[v343] migrate 失败: {0}'.format(exc))
        raise


def verify_conn(conn) -> bool:
    placeholders = ', '.join('?' * len(LEGACY_CODES))
    left = conn.execute(
        'SELECT code FROM permissions WHERE code IN ({0})'.format(placeholders),
        LEGACY_CODES).fetchall()
    if left:
        print('[v343 verify] FAIL: 双段码仍存在 {0}'.format([row[0] for row in left]))
        return False
    missing = [code for code, _n, _r, _a in SINGLE_PERMISSIONS
               if _id_of(conn, code) is None]
    if missing:
        print('[v343 verify] FAIL: 缺失单段权限 {0}'.format(missing))
        return False
    for table, owner in (('role_permissions', 'role_id'),
                         ('permission_set_permissions', 'permission_set_id')):
        if not _table_exists(conn, table):
            continue
        dangling = conn.execute(
            'SELECT COUNT(*) FROM {0} x LEFT JOIN permissions p '
            'ON p.id = x.permission_id WHERE p.id IS NULL'.format(table)
        ).fetchone()[0]
        if dangling:
            print('[v343 verify] FAIL: {0} 有 {1} 条悬空授权'.format(table, dangling))
            return False
    print('[v343 verify] OK: 双段码已清零, 8 条单段权限存在, 无悬空授权')
    return True


def migrate(db_path, skip_backup=False):
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v343] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify(db_path):
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()
