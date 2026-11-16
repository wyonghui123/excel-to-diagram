# -*- coding: utf-8 -*-
"""v284 —— 项目菜单权限码收敛为单段式 `{bo}:{action}`。

背景:
  `scripts/check_permission_consistency.py` 的 R5 报 `menu_permissions`
  中 `project-management` 仍持有 v249 之前的双段码 `project:project_*`。
  v249 已把 `permissions` 表收敛为单段码，这些双段码不再存在
  ⇒ 菜单/按钮点击在 strict 模式下必然 403。

  声明侧同步为单段码：
    · meta/schemas/project.yaml（action permission + category_config）
    · meta/scripts/init_menu_permissions.py（required_permissions）

  本迁移只修存量 DB 行，不改任何授予关系。

幂等: required_permissions 中已无双段码时为 no-op。
"""
import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v284__project_menu_permission_codes'

MENU_CODE = 'project-management'

CODE_MAP = {
    'project:project_create': 'project:create',
    'project:project_read': 'project:read',
    'project:project_update': 'project:update',
    'project:project_delete': 'project:delete',
}


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _read_codes(conn):
    row = conn.execute(
        'SELECT required_permissions FROM menu_permissions WHERE menu_code = ?',
        [MENU_CODE]).fetchone()
    if not row:
        return None
    try:
        codes = json.loads(row[0] or '[]')
    except ValueError:
        return None
    return codes if isinstance(codes, list) else None


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v284] 开始: 项目菜单权限码收敛为单段式')
        if not _has_table(conn, 'menu_permissions'):
            print('[v284] [SKIP] menu_permissions 表不存在')
            return True
        codes = _read_codes(conn)
        if codes is None:
            print('[v284] [SKIP] 菜单 %s 不存在或 required_permissions 非法' % MENU_CODE)
            return True

        replaced = 0
        new_codes = []
        for code in codes:
            mapped = CODE_MAP.get(code, code)
            if mapped != code:
                replaced += 1
            new_codes.append(mapped)

        if not replaced:
            print('[v284] [SKIP] 已是单段码')
            return True

        conn.execute('BEGIN')
        conn.execute(
            'UPDATE menu_permissions SET required_permissions = ? WHERE menu_code = ?',
            [json.dumps(new_codes, ensure_ascii=False), MENU_CODE])
        conn.commit()
        print('[v284] 完成: 替换 %d 条权限码（共 %d 条）' % (replaced, len(codes)))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v284 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        codes = _read_codes(conn)
        if codes is None:
            return True
        bad = [code for code in codes if code in CODE_MAP]
        if bad:
            print('[v284 verify] FAIL: 残留双段码: %s' % ', '.join(bad))
            return False
        return True
    finally:
        conn.close()
