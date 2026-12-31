# -*- coding: utf-8 -*-
"""v533 —— HCM 请假原因字典（absence_reasons）。

依据:
  docs/specs/spec-hcm-attendance-residuals-2026-12-11.md §1（R1 原因字典）
  · §1.4 迁移约定：YAML → generated_schema.sql 为唯一真源，迁移内 DDL 只是
    旧库升级路径的副本，逐字一致
  · §1.7 单一事实 / 元数据驱动自审（复用 active_status 枚举，不另建同值枚举）

范围:
  1. 新表 absence_reasons（请假原因字典）。
  2. absence_requests 补列 reason_id（可空；历史数据保持为空，不回填）。
  3. 不播种业务原因：原因集合属租户数据；枚举复用 active_status（v490 已播种）。

幂等:
  · CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS。
  · reason_id 按 PRAGMA 判列后 ALTER，重复执行打印 [SKIP]。
回滚:
  · DROP TABLE absence_reasons（索引随表删除）。
  · 不回收 absence_requests.reason_id（回滚不丢租户数据；列由快照重放覆盖）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v533__hcm_absence_reason_dictionary'
PARAMS = {}

TABLE = 'absence_reasons'
REQUEST_TABLE = 'absence_requests'

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: absence_reason.yaml）
TABLE_SQL = """CREATE TABLE IF NOT EXISTS absence_reasons (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    absence_type_id INTEGER,
    sort_order INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (absence_type_id) REFERENCES absence_types(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)"""

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_absence_reasons_org_id '
    'ON absence_reasons(org_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_absence_reasons_code '
    'ON absence_reasons(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_absence_reasons_type '
    'ON absence_reasons(absence_type_id, sort_order)',
    'CREATE INDEX IF NOT EXISTS idx_absence_reasons_status '
    'ON absence_reasons(status)',
    'CREATE INDEX IF NOT EXISTS idx_absence_reasons_name '
    'ON absence_reasons(name)',
    'CREATE INDEX IF NOT EXISTS idx_absence_reasons_tenant '
    'ON absence_reasons(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_absence_reasons_uid '
    'ON absence_reasons(uid)',
    'CREATE INDEX IF NOT EXISTS idx_absence_requests_reason '
    'ON absence_requests(reason_id)',
)

REQUIRED_COLUMNS = (
    'code', 'name', 'absence_type_id', 'sort_order', 'status', 'org_id',
    'created_at', 'updated_at', 'tenant_id', 'uid',
)

REQUIRED_INDEXES = (
    'uq_absence_reasons_code',
    'idx_absence_reasons_type',
    'idx_absence_requests_reason',
)


def _has_table(conn, table):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def migrate_conn(conn):
    try:
        print('[v533] 开始: 请假原因字典')
        conn.execute(TABLE_SQL)
        if _has_table(conn, REQUEST_TABLE):
            if 'reason_id' in _column_names(conn, REQUEST_TABLE):
                print('  - [SKIP] %s.reason_id 已存在' % REQUEST_TABLE)
            else:
                conn.execute('ALTER TABLE "%s" ADD COLUMN reason_id INTEGER' % REQUEST_TABLE)
                print('  + ALTER %s ADD reason_id' % REQUEST_TABLE)
        else:
            print('  - [SKIP] %s 不存在（新库由快照建表）' % REQUEST_TABLE)
        for sql in INDEX_SQLS:
            if 'absence_requests' in sql and not _has_table(conn, REQUEST_TABLE):
                continue
            conn.execute(sql)
        conn.commit()
        print('[v533] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v533] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn):
    """校验表 / 列 / 索引落地（只读）。"""
    if not _has_table(conn, TABLE):
        print('[v533 verify] [SKIP] 表 %s 不存在（新库走快照建表）' % TABLE)
        return True
    problems = []
    columns = set(_column_names(conn, TABLE))
    for column in REQUIRED_COLUMNS:
        if column not in columns:
            problems.append('列 %s.%s 缺失' % (TABLE, column))
    if _has_table(conn, REQUEST_TABLE):
        if 'reason_id' not in set(_column_names(conn, REQUEST_TABLE)):
            problems.append('列 %s.reason_id 缺失' % REQUEST_TABLE)
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list("%s")' % REQUEST_TABLE).fetchall()}
        if 'idx_absence_requests_reason' not in indexes:
            problems.append('索引 idx_absence_requests_reason 缺失')
    indexes = {row[1] for row in conn.execute(
        'PRAGMA index_list("%s")' % TABLE).fetchall()}
    for name in ('uq_absence_reasons_code', 'idx_absence_reasons_type'):
        if name not in indexes:
            problems.append('索引 %s 缺失' % name)
    if problems:
        print('[v533 verify] FAIL:\n  - ' + '\n  - '.join(problems))
        return False
    print('[v533 verify] OK')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v533 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    try:
        if _has_table(conn, TABLE):
            conn.execute('DROP TABLE "%s"' % TABLE)
            print('  - DROP TABLE %s' % TABLE)
        else:
            print('  - [SKIP] %s 不存在' % TABLE)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v533 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


downgrade = rollback