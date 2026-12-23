# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v681 —— 主数据目标治理（P0）枚举种子与权限码声明。

依据:
  docs/specs/spec-masterdata-target-dependency-2026-12-23.md §5 P0-4 / 附录 C
  meta/tools/schema_lint.py（LINT-11：主数据 BO 引用的 enum_type_id 必须在 UD 真源中）

内容:
  1. 新枚举类型 qualification_category（资质品类状态 active/inactive）；
  2. 幂等补齐 party_relation_role（往来关系角色 customer/vendor，与
     meta/scripts/migrate_enums.py 的定义一致，供主数据 LINT-11 静态真源识别）；
  3. 声明 qualification_category 权限码字面量（运行时权限行仍由
     PermissionSyncService 按 schema 自动派生，本迁移不重复写 permissions 表）。

幂等: 按 enum_type id / (enum_type_id, code) 判重，已存在则 [SKIP]。
回滚: 删除本迁移新增的枚举类型与枚举值。
"""

import datetime as _dt
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table

MIGRATION_NAME = 'v681__masterdata_target_enum_seed'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

#: 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
NEW_ENUMS = (
    ('qualification_category_status', '资质品类状态', (
        ('active', '启用', 'ACTIVE'),
        ('inactive', '停用', 'INACTIVE'),
    )),
)

#: 与 meta/scripts/migrate_enums.py 对齐的既有枚举（幂等补齐，供 LINT-11 真源）
ALIGNED_ENUMS = (
    ('party_relation_role', '往来关系角色', 'system', 'extensible', (
        ('customer', '客户', 'CUSTOMER'),
        ('vendor', '供应商', 'VENDOR'),
    )),
)

#: qualification_category 权限码（MG-04 静态扫描真源；运行时由权限同步派生）
QUALIFICATION_CATEGORY_PERMISSIONS = (
    'qualification_category:read',
    'qualification_category:list',
    'qualification_category:create',
    'qualification_category:update',
    'qualification_category:delete',
)


def _now_text():
    return _dt.datetime.now().isoformat(sep=' ', timespec='seconds')


def _insert_values(conn, enum_type_id, values, now):
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
        % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
    sort_order = int(row[0] or 0)
    for code, name, name_en in values:
        if conn.execute(
                'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
            print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
            continue
        sort_order += 1
        conn.execute(
            'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
            'is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, ?)'
            % ENUM_VALUE_TABLE,
            (enum_type_id, code, name, name_en, sort_order, now))
        print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def migrate_conn(conn):
    """在已打开连接上播种枚举（内存库 / 测试用；事务由调用方控制）。"""
    if not (has_table(conn, ENUM_TYPE_TABLE) and has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return True
    now = _now_text()
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'locked', NULL, ?, ?)"
                % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, enum_type_name, now))
            print('  + INSERT enum_type %s' % enum_type_id)
        _insert_values(conn, enum_type_id, values, now)
    for enum_type_id, enum_type_name, category, mutability, values in ALIGNED_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                'description, created_at) VALUES (?, ?, ?, ?, NULL, ?, ?)'
                % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, category, mutability, enum_type_name, now))
            print('  + INSERT enum_type %s' % enum_type_id)
        _insert_values(conn, enum_type_id, values, now)
    return True


def requires_tables():
    return []


def prerequisites():
    return []


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v681] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v681] 开始: 主数据目标治理枚举种子')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v681] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _verify_values(conn, enum_type_id, values, problems):
    if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
        problems.append('缺枚举类型: %s' % enum_type_id)
        return
    codes = {row[0] for row in conn.execute(
        'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
        (enum_type_id,)).fetchall()}
    miss = [v[0] for v in values if v[0] not in codes]
    if miss:
        problems.append('枚举 %s 缺值: %s' % (enum_type_id, ', '.join(miss)))


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not has_table(conn, ENUM_TYPE_TABLE):
            print('[v681 verify] [SKIP] enum_types 不存在（快照库走 schema 建表）')
            return True
        problems = []
        for enum_type_id, _, values in NEW_ENUMS:
            _verify_values(conn, enum_type_id, values, problems)
        for enum_type_id, _, _, _, values in ALIGNED_ENUMS:
            _verify_values(conn, enum_type_id, values, problems)
        if problems:
            print('[v681 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v681 verify] OK: 2 个枚举类型 / 4 个枚举值')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v681 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                             (enum_type_id,))
        if has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
        conn.commit()
        print('[v681 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
