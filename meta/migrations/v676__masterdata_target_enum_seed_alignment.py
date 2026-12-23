# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v676 —— 主数据目标治理（P2）枚举种子对齐。

依据:
  docs/specs/spec-masterdata-target-dependency-2026-12-23.md §5 P2-2（纳管外部作业者/往来单位组）
  meta/tools/schema_lint.py（LINT-11：主数据 BO 引用的 enum_type_id 必须在 UD 真源中）

内容:
  幂等补齐 5 个枚举类型（与 schema 内联 enum_values / meta/scripts/migrate_enums.py 定义一致，
  供主数据 LINT-11 静态真源识别）:
    - external_worker_worker_category
    - external_worker_status
    - external_worker_classification_status
    - external_worker_classification_basis
    - party_group_role_scope

幂等: 按 enum_type id / (enum_type_id, code) 判重，已存在则 [SKIP]。
回滚: 删除本迁移补齐的枚举类型与枚举值。
"""

import datetime as _dt
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table

MIGRATION_NAME = 'v676__masterdata_target_enum_seed_alignment'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

#: (enum_type_id, 中文名, category, mutability, ((code, name, name_en), ...))
ENUM_TYPES = (
    ('external_worker_worker_category', '外部人员类别', 'business', 'extensible', (
        ('contractor', '承包商', 'CONTRACTOR'),
        ('consultant', '顾问', 'CONSULTANT'),
        ('intern', '实习生', 'INTERN'),
        ('volunteer', '志愿者', 'VOLUNTEER'),
        ('student', '学生', 'STUDENT'),
        ('seasonal', '季节性用工', 'SEASONAL'),
    )),
    ('external_worker_status', '外部人员生命周期状态', 'business', 'locked', (
        ('onboarding', '入场中', 'ONBOARDING'),
        ('active', '在场', 'ACTIVE'),
        ('offboarding', '离场中', 'OFFBOARDING'),
        ('inactive', '已离场', 'INACTIVE'),
        ('blocked', '已阻断', 'BLOCKED'),
    )),
    ('external_worker_classification_status', '外部人员用工分类定性', 'business', 'extensible', (
        ('pending_review', '待复核', 'PENDING_REVIEW'),
        ('contractor', '独立承包商', 'CONTRACTOR'),
        ('employee_like', '类雇员', 'EMPLOYEE_LIKE'),
        ('reclassified', '已重分类', 'RECLASSIFIED'),
    )),
    ('external_worker_classification_basis', '外部人员分类判定依据', 'business', 'extensible', (
        ('abc', 'ABC 测试', 'ABC'),
        ('economic_realities', '经济实质', 'ECONOMIC_REALITIES'),
        ('irs_20_factor', 'IRS 20 因素', 'IRS_20_FACTOR'),
        ('local_law', '当地法规', 'LOCAL_LAW'),
    )),
    ('party_group_role_scope', '往来单位组适用范围', 'system', 'extensible', (
        ('customer', '客户', 'CUSTOMER'),
        ('vendor', '供应商', 'VENDOR'),
        ('both', '通用', 'BOTH'),
    )),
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
    for enum_type_id, enum_type_name, category, mutability, values in ENUM_TYPES:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, ?, ?, NULL, ?, ?)"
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
        print('[v676] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v676] 开始: 主数据目标治理枚举种子对齐')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v676] 迁移提交完成')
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
            print('[v676 verify] [SKIP] enum_types 不存在（快照库走 schema 建表）')
            return True
        problems = []
        for enum_type_id, _, _, _, values in ENUM_TYPES:
            _verify_values(conn, enum_type_id, values, problems)
        if problems:
            print('[v676 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v676 verify] OK: 5 个枚举类型 / 23 个枚举值')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _, _, _, _ in ENUM_TYPES:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                             (enum_type_id,))
        if has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _, _, _ in ENUM_TYPES:
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
        conn.commit()
        print('[v676 rollback] 完成')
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
