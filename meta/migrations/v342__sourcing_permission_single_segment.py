# -*- coding: utf-8 -*-
"""[TP-31 2026-11-21] 存量寻源菜单权限单段归一（additive）

背景：
  v107 手写权限与菜单使用双段码 `sourcing_rule:sourcing_rule_create`；
  平台新口径（`MenuBOLinker._permission_code`）为单段 `sourcing_rule:create`，
  且 `list/query/view` 归一为 `read`。真实库当前只有双段码，没有单段码。

本迁移只做两件事，不删除任何行：
  1. 兜底补齐 8 条单段权限（与 v340/v341 生成迁移重复也无害）；
  2. 把两个存量菜单在 `menus` 与 `menu_permissions` 的 `required_permissions`
     从双段映射为单段并去重（5 → 4，`list` 并入 `read`）。

角色授权不在本迁移处理：`init_menu_permissions` 会在服务启动时按菜单的
单段 `required_permissions` 补齐授权；双段权限与既有授权保留到退役阶段。
"""
import json
import re
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table as _ms_has_table

# 单段权限声明: (code, name, resource_type, action)
SINGLE_PERMISSIONS = (
    ('sourcing_rule:create', '新建供应来源规则', 'sourcing_rule', 'create'),
    ('sourcing_rule:read', '查看供应来源规则', 'sourcing_rule', 'read'),
    ('sourcing_rule:update', '修改供应来源规则', 'sourcing_rule', 'update'),
    ('sourcing_rule:delete', '删除供应来源规则', 'sourcing_rule', 'delete'),
    ('sourcing_mode_policy:create', '新建供应方式策略', 'sourcing_mode_policy', 'create'),
    ('sourcing_mode_policy:read', '查看供应方式策略', 'sourcing_mode_policy', 'read'),
    ('sourcing_mode_policy:update', '修改供应方式策略', 'sourcing_mode_policy', 'update'),
    ('sourcing_mode_policy:delete', '删除供应方式策略', 'sourcing_mode_policy', 'delete'),
)

MENU_CODES = (
    'sourcing-rule-management',
    'sourcing-mode-policy-management',
)

_READ_ALIASES = {'list': 'read', 'query': 'read', 'view': 'read'}
#: 与 seed_declaration 的 C4 守卫同口径：`bo:bo_action`
_DOUBLE_SEGMENT = re.compile(r'^([a-z0-9_]+):\1_(.+)$')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_table(conn, name)


def normalize_code(code: str) -> str:
    """双段码 → 单段码；非双段码原样返回（幂等）。"""
    matched = _DOUBLE_SEGMENT.match(str(code))
    if not matched:
        return str(code)
    suffix = _READ_ALIASES.get(matched.group(2), matched.group(2))
    return '{0}:{1}'.format(matched.group(1), suffix)


def normalize_required_permissions(value):
    """归一 JSON 字符串或列表；保持顺序并去重。返回与入参同类型。"""
    as_json = isinstance(value, str)
    if as_json:
        try:
            items = json.loads(value or '[]')
        except ValueError:
            return value
    else:
        items = list(value or [])
    if not isinstance(items, list):
        return value
    normalized = []
    for item in items:
        code = normalize_code(item)
        if code not in normalized:
            normalized.append(code)
    return json.dumps(normalized, ensure_ascii=False) if as_json else normalized


def _do_permissions(conn: sqlite3.Connection) -> None:
    """兜底写入单段权限；已存在则忽略。"""
    for code, name, resource_type, action in SINGLE_PERMISSIONS:
        cur = conn.execute(
            "INSERT OR IGNORE INTO permissions (code, name, resource_type, action) "
            "VALUES (?, ?, ?, ?)",
            (code, name, resource_type, action),
        )
        if cur.rowcount:
            print('  + [NEW] 单段权限 {0}'.format(code))


def _normalize_menu_table(conn: sqlite3.Connection, table: str) -> int:
    """归一菜单表的 required_permissions，返回实际更新的行数。"""
    changed = 0
    placeholders = ', '.join('?' * len(MENU_CODES))
    rows = conn.execute(
        'SELECT menu_code, required_permissions FROM {0} WHERE menu_code IN ({1})'
        .format(table, placeholders), MENU_CODES).fetchall()
    for menu_code, raw in rows:
        if raw is None:
            continue
        normalized = normalize_required_permissions(raw)
        if normalized == raw:
            continue
        conn.execute(
            'UPDATE {0} SET required_permissions=? WHERE menu_code=?'.format(table),
            (normalized, menu_code))
        changed += 1
        print('  ~ {0} {1}: {2}'.format(table, menu_code, normalized))
    return changed


def migrate_conn(conn: sqlite3.Connection) -> bool:
    print('[v342] 开始: 寻源菜单权限单段归一')
    if _table_exists(conn, 'permissions'):
        _do_permissions(conn)
    for table in ('menus', 'menu_permissions'):
        if not _table_exists(conn, table):
            print('  - {0} 表不存在, 跳过'.format(table))
            continue
        _normalize_menu_table(conn, table)
    conn.commit()
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v342] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return migrate_conn(conn)
    except Exception as exc:
        conn.rollback()
        print('[v342] migrate 失败: {0}'.format(exc))
        raise
    finally:
        conn.close()


def verify_conn(conn: sqlite3.Connection) -> bool:
    for table in ('menus', 'menu_permissions'):
        if not _table_exists(conn, table):
            continue
        placeholders = ', '.join('?' * len(MENU_CODES))
        rows = conn.execute(
            'SELECT menu_code, required_permissions FROM {0} '
            'WHERE menu_code IN ({1})'.format(table, placeholders),
            MENU_CODES).fetchall()
        for menu_code, raw in rows:
            codes = json.loads(raw or '[]')
            bad = [code for code in codes if _DOUBLE_SEGMENT.match(str(code))]
            if bad:
                print('[v342 verify] FAIL: {0}.{1} 仍含双段码 {2}'.format(
                    table, menu_code, bad))
                return False
    missing = [code for code, _n, _r, _a in SINGLE_PERMISSIONS
               if not conn.execute('SELECT 1 FROM permissions WHERE code=?',
                                   (code,)).fetchone()]
    if missing:
        print('[v342 verify] FAIL: 缺失单段权限 {0}'.format(missing))
        return False
    print('[v342 verify] OK: 8 条单段权限存在，菜单权限无重复双段码')
    return True


def verify(db_path) -> bool:
    """两个菜单的权限全部为单段码，且 8 条单段权限存在。"""
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()
