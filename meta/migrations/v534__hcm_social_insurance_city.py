# -*- coding: utf-8 -*-
"""v534 —— HCM 参保城市字典（social_insurance_cities）。

依据:
  docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.2（参保城市 + 参考参数）
  · §2 统一约定：aspects: [audit_aspect]、semantics.category: transactional、
    display_name_field: code、索引含 tenant_id 前缀
  · §4 迁移约定：YAML → generated_schema.sql 为唯一真源，迁移内 DDL 只是
    旧库升级路径的副本，逐字一致（由 test_schema_migration_drift.py 守护）

范围:
  1. 新表 social_insurance_cities（城市编码 + 社保参考参数）。
  2. 索引：ux_social_insurance_city_code_effective（租户内 code + 生效日唯一，
     年度调参插新行、不覆盖历史）、idx_social_insurance_city_status、
     name / tenant / uid 派生索引。
  3. 不播种任何城市数据：城市集合与参数属租户数据；不新建枚举
     （status 复用 v490 已播种的 active_status）。

幂等: CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS，可重复执行。
回滚: DROP TABLE social_insurance_cities（索引随表删除）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v534__hcm_social_insurance_city'
PARAMS = {}

TABLE = 'social_insurance_cities'

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: social_insurance_city.yaml）
TABLE_SQL = """CREATE TABLE IF NOT EXISTS social_insurance_cities (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    province VARCHAR(60),
    min_wage_amount REAL,
    si_base_lower REAL,
    si_base_upper REAL,
    effective_from DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)"""

INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_social_insurance_city_code_effective '
    'ON social_insurance_cities(tenant_id, code, effective_from)',
    'CREATE INDEX IF NOT EXISTS idx_social_insurance_city_status '
    'ON social_insurance_cities(status)',
    'CREATE INDEX IF NOT EXISTS idx_social_insurance_cities_name '
    'ON social_insurance_cities(name)',
    'CREATE INDEX IF NOT EXISTS idx_social_insurance_cities_tenant '
    'ON social_insurance_cities(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_social_insurance_cities_uid '
    'ON social_insurance_cities(uid)',
)

REQUIRED_COLUMNS = (
    'code', 'name', 'province', 'min_wage_amount', 'si_base_lower',
    'si_base_upper', 'effective_from', 'status', 'created_at', 'updated_at',
    'tenant_id', 'uid',
)

REQUIRED_INDEXES = (
    'ux_social_insurance_city_code_effective',
    'idx_social_insurance_city_status',
)


def _has_table(conn, table):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v534] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return migrate_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_conn(conn):
    print('[v534] 开始: 参保城市字典')
    conn.execute('BEGIN IMMEDIATE')
    conn.execute(TABLE_SQL)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    conn.commit()
    print('[v534] 迁移提交完成')
    return True


def verify(db_path):
    """校验表 / 列 / 索引落地（只读）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v534 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def verify_conn(conn):
    if not _has_table(conn, TABLE):
        print('[v534 verify] [SKIP] 表 %s 不存在（新库走快照建表）' % TABLE)
        return True
    problems = []
    columns = set(_column_names(conn, TABLE))
    for column in REQUIRED_COLUMNS:
        if column not in columns:
            problems.append('列 %s.%s 缺失' % (TABLE, column))
    indexes = {row[1] for row in conn.execute(
        'PRAGMA index_list("%s")' % TABLE).fetchall()}
    for name in REQUIRED_INDEXES:
        if name not in indexes:
            problems.append('索引 %s 缺失' % name)
    if problems:
        print('[v534 verify] FAIL:\n  - ' + '\n  - '.join(problems))
        return False
    print('[v534 verify] OK')
    return True


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v534 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return rollback_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def rollback_conn(conn):
    conn.execute('BEGIN IMMEDIATE')
    if _has_table(conn, TABLE):
        conn.execute('DROP TABLE "%s"' % TABLE)
        print('  - DROP TABLE %s' % TABLE)
    else:
        print('  - [SKIP] %s 不存在' % TABLE)
    conn.commit()
    return True


downgrade = rollback