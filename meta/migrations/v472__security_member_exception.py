# -*- coding: utf-8 -*-
"""[v472 2026-12-08] 安全成员例外（Q11 M1-2a）权限码

依据:
  docs/specs/tasks-hcm-permission-projection-2026-12-08.md §3 M1-2a
  docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md §11.7

范围:
  在 permissions 种子 4 条 security_member_exception 动作权限码。

平台口径:
  v249 起权限码统一为单段 `{bo}:{suffix}`；规格中的 `security:member:exception`
  是逻辑名称，落库按 BO 名展开为 security_member_exception:{create,read,update,delete}，
  与 permission_sync_service 的 `_parse_code` 口径一致。

授权:
  管理员沿用 `*`；非管理员按需显式授予，因此本迁移不写 permission_set_permissions。

幂等:
  INSERT OR IGNORE；重复执行不新增。

回滚:
  删除 4 条权限码（先删授权引用，再删权限本体）。
"""
import sqlite3
import sys
from pathlib import Path

PERMISSION_TABLE = 'permissions'
PERMISSION_SET_PERMISSION_TABLE = 'permission_set_permissions'
SCOPE_BO = 'security_member_exception'

#: (code, name, resource_type, action)
PERMISSIONS = (
    ('security_member_exception:create', '安全成员例外新增', SCOPE_BO, 'create'),
    ('security_member_exception:read', '安全成员例外查看', SCOPE_BO, 'read'),
    ('security_member_exception:update', '安全成员例外修改', SCOPE_BO, 'update'),
    ('security_member_exception:delete', '安全成员例外删除', SCOPE_BO, 'delete'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    from meta.migrations import _migration_schema as _ms
    return _ms.has_table(conn, name)


def _columns(conn: sqlite3.Connection, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    from meta.migrations import _migration_schema as _ms
    return set(_ms.table_columns(conn, table))


def migrate_conn(conn, skip_backup: bool = False) -> bool:
    print('[v472] 开始: 安全成员例外权限码（Q11 M1-2a）')
    try:
        if not _table_exists(conn, PERMISSION_TABLE):
            print(f'  - [SKIP] 表 {PERMISSION_TABLE} 不存在')
            conn.commit()
            return True
        created = 0
        for code, name, resource_type, action in PERMISSIONS:
            cur = conn.execute(
                'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
                'VALUES (?, ?, ?, ?)',
                (code, name, resource_type, action))
            if cur.rowcount:
                created += 1
                print(f'  - [CREATE] 权限 {code} ({name})')
            else:
                print(f'  - [SKIP] 权限 {code} 已存在')
        conn.commit()
        print(f'[v472] 迁移完成: +{created} 权限码')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v472] 失败: {e}')
        raise


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v472] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return migrate_conn(conn, skip_backup=skip_backup)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _table_exists(conn, PERMISSION_TABLE):
        print(f'[v472 verify] SKIP: 表 {PERMISSION_TABLE} 不存在')
        return True
    missing = [code for code, _n, _r, _a in PERMISSIONS
               if not conn.execute(
                   'SELECT 1 FROM permissions WHERE code=?', (code,)
               ).fetchone()]
    if missing:
        print(f'[v472 verify] FAIL: 缺权限 {missing}')
        return False
    print('[v472 verify] PASS')
    return True


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v472 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        if _table_exists(conn, PERMISSION_SET_PERMISSION_TABLE):
            cols = _columns(conn, PERMISSION_SET_PERMISSION_TABLE)
            for code, _name, _rtype, _action in PERMISSIONS:
                if 'permission_code' in cols:
                    conn.execute(
                        'DELETE FROM permission_set_permissions WHERE permission_code=?',
                        (code,))
                else:
                    row = conn.execute(
                        'SELECT id FROM permissions WHERE code=?', (code,)
                    ).fetchone() if _table_exists(conn, PERMISSION_TABLE) else None
                    if row:
                        conn.execute(
                            'DELETE FROM permission_set_permissions WHERE permission_id=?',
                            (row[0],))
        if _table_exists(conn, PERMISSION_TABLE):
            for code, _name, _rtype, _action in PERMISSIONS:
                cur = conn.execute('DELETE FROM permissions WHERE code=?', (code,))
                if cur.rowcount:
                    print(f'  - [DROP] 权限 {code}')
        conn.commit()
        print('[v472 rollback] 完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v472 rollback] 失败: {e}')
        return False


def rollback(db_path: Path) -> bool:
    if not db_path.exists():
        print(f'[v472 rollback] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)

    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    elif '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    else:
        sys.exit(0 if migrate(db, skip_backup=True) else 1)