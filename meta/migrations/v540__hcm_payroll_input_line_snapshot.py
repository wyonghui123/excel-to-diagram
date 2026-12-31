# -*- coding: utf-8 -*-
"""v540 —— HCM 薪资输入明细两列快照（social_insurance_city / payroll_profile_code）。

依据:
  docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.6（明细两列扩展）/ §10-S6（快照不变量）
  · `social_insurance_city` = build 时按员工生效薪资关系快照的城市编码（social_insurance_city.code）；
  · `payroll_profile_code`  = 同上快照的导出方案编码（payroll_export_profile.code）；
  · 两列均可空、只读投影，无默认值 —— 无薪资关系的存量行保持 NULL，行为不变。

不变量:
  · 快照随批次 build / rebuild 全量刷新；批次 EXPORTED 后冻结（由 build 的门禁保证，不在本迁移）；
  · 导出只读这两列，禁止实时 join profile；也不得用快照列反算金额（金额唯一源仍是 amount）。

幂等: ALTER 前查 PRAGMA table_info 判重。
回滚: 尝试 DROP COLUMN（SQLite ≥3.35），不支持时保留列并打印 [SKIP]。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v540__hcm_payroll_input_line_snapshot'

TABLE = 'attendance_payroll_input_lines'

#: 新增列 (列名, 类型定义)；与 generated_schema.sql 逐字一致（YAML: attendance_payroll_input_line.yaml）
SNAPSHOT_COLUMNS = (
    ('social_insurance_city', 'VARCHAR(40)'),
    ('payroll_profile_code', 'VARCHAR(40)'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def migrate_conn(conn):
    """在已打开连接上加列（内存库 / 测试用；事务由调用方控制）。"""
    if not _has_table(conn, TABLE):
        print('  - [SKIP] %s 不存在' % TABLE)
        return True
    existing = set(_column_names(conn, TABLE))
    for column, ddl in SNAPSHOT_COLUMNS:
        if column in existing:
            print('  - [SKIP] 列 %s.%s 已存在' % (TABLE, column))
            continue
        conn.execute('ALTER TABLE "%s" ADD COLUMN %s %s' % (TABLE, column, ddl))
        print('  + ALTER %s ADD COLUMN %s' % (TABLE, column))
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v540] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v540] 开始: 薪资输入明细两列快照')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v540] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    if not _has_table(conn, TABLE):
        print('[v540 verify] [SKIP] 表 %s 不存在（新库走快照建表）' % TABLE)
        return True
    columns = set(_column_names(conn, TABLE))
    missing = [column for column, _ddl in SNAPSHOT_COLUMNS if column not in columns]
    if missing:
        print('[v540 verify] FAIL: 缺列 %s' % ', '.join(missing))
        return False
    print('[v540 verify] OK')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v540 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    if _has_table(conn, TABLE):
        columns = _column_names(conn, TABLE)
        for column, _ddl in SNAPSHOT_COLUMNS:
            if column not in columns:
                continue
            try:
                conn.execute('ALTER TABLE "%s" DROP COLUMN %s' % (TABLE, column))
                print('  - ALTER %s DROP COLUMN %s' % (TABLE, column))
            except sqlite3.OperationalError:
                print('  - [SKIP] 当前 SQLite 不支持 DROP COLUMN，保留 %s' % column)
    return True


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v540 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback