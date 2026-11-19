# -*- coding: utf-8 -*-
"""v299 —— 迁移平台权限码播种 + `migration.run` 参数枚举补齐 compare。

FR-008（spec-migration-platform-2026-11-18）:
  · 权限码 `migration:plan|apply|rollback|delete`（resource_type='migration'）；
  · `rollback` / `delete` 默认不授予租户管理员（本迁移只播种"可授予"，
    不写任何 permission_set_permissions，管理员 '*' 天然放行）；
  · `plan|compare|simulate|verify` 统一归 `migration:plan`。

背景:
  v293 的 PARAMS_SCHEMA 漏了 `compare`，导致 HTTP `run-now` 调 compare 被
  `invalid_params` 拒绝（只有 CLI 可用）。这里同步更新已落库的作业定义。

幂等:
  · permissions 用 INSERT OR IGNORE；
  · params_schema 仅在缺 `compare` 时 UPDATE。
"""
import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v299__migration_permissions'

PERMISSIONS = 'permissions'
JOB_TABLE = 'job_definitions'
JOB_CODE = 'migration.run'

SEED = (
    ('migration:plan', '迁移计划/对账/演练（plan/compare/simulate/verify）'),
    ('migration:apply', '迁移执行'),
    ('migration:rollback', '迁移回滚（默认仅平台运维）'),
    ('migration:delete', '迁移数据删除模式（默认仅平台运维）'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _seed_permissions(conn) -> int:
    created = 0
    for code, name in SEED:
        resource_type, action = code.split(':', 1)
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', [code, name, resource_type, action])
        if cur.rowcount and cur.rowcount > 0:
            created += 1
    return created


def _add_compare_mode(conn) -> bool:
    if not _has_table(conn, JOB_TABLE):
        print('  - [SKIP] 表 %s 不存在，跳过参数枚举' % JOB_TABLE)
        return False
    row = conn.execute(
        'SELECT params_schema FROM %s WHERE code=?' % JOB_TABLE, [JOB_CODE]).fetchone()
    if not row or not row[0]:
        print('  - [SKIP] 作业定义 %s 不存在' % JOB_CODE)
        return False
    try:
        schema = json.loads(row[0])
    except (TypeError, ValueError):
        print('  - [SKIP] params_schema 非合法 JSON')
        return False
    mode = ((schema or {}).get('properties') or {}).get('mode') or {}
    enum = list(mode.get('enum') or [])
    if 'compare' in enum:
        print('  - [SKIP] params_schema.mode 已含 compare')
        return False
    if not enum:
        print('  - [SKIP] params_schema 无 mode 枚举')
        return False
    enum.append('compare')
    mode['enum'] = enum
    conn.execute(
        'UPDATE %s SET params_schema=? WHERE code=?' % JOB_TABLE,
        [json.dumps(schema, ensure_ascii=False, sort_keys=True), JOB_CODE])
    print('  - [OK] params_schema.mode += compare')
    return True


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v299] SKIP: database not found: %s' % path)
        return False

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        print('[v299] 开始: 迁移平台权限码')
        if not _has_table(conn, PERMISSIONS):
            print('[v299] [SKIP] permissions 表不存在')
            return False
        created = _seed_permissions(conn)
        _add_compare_mode(conn)
        conn.commit()
        print('[v299] 完成: 新增权限码 %d 条' % created)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v299 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        codes = {r[0] for r in conn.execute(
            'SELECT code FROM %s' % PERMISSIONS)}
        missing = [code for code, _name in SEED if code not in codes]
        if missing:
            print('[v299 verify] FAIL: 缺权限码 %s' % missing)
            return False
        row = conn.execute(
            'SELECT params_schema FROM %s WHERE code=?' % JOB_TABLE, [JOB_CODE]).fetchone()
        if row and row[0]:
            try:
                enum = (json.loads(row[0]).get('properties', {})
                        .get('mode', {}).get('enum') or [])
                if 'compare' not in enum:
                    print('[v299 verify] FAIL: params_schema.mode 缺 compare')
                    return False
            except (TypeError, ValueError):
                pass
        print('[v299 verify] OK: 4 个权限码 + compare 枚举')
        return True
    finally:
        conn.close()


upgrade = migrate
