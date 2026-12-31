# -*- coding: utf-8 -*-
"""v531 —— HCM 计件稽核预警表（piece_rate_warnings）。

依据:
  docs/specs/spec-hcm-piece-rate-2026-12-11.md §12.8.3（T10 稽核码 + 批次快照一致）

范围:
  1. 新表 piece_rate_warnings —— 批次稽核结果的库内副本；批次表
     attendance_payroll_inputs.warning_json 只保留展示快照，两者同源同批写入。
  2. 预警码枚举 piece_rate_warning_code 已在 v526 播种（7 码），本迁移不重复。

幂等:
  · CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS。
回滚:
  · DROP TABLE（索引随表删除）；预警属派生数据，可直接丢弃。
"""

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table as _has_table

MIGRATION_NAME = 'v531__hcm_piece_rate_warning'
PARAMS = {}

TABLE = 'piece_rate_warnings'

#: DDL 与 meta/schemas/generated_schema.sql 同源（YAML: piece_rate_warning.yaml）
TABLE_SQL = """CREATE TABLE IF NOT EXISTS piece_rate_warnings (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    batch_id INTEGER,
    employee_id INTEGER,
    work_date DATETIME,
    code VARCHAR(64) NOT NULL CHECK (code IN ('PIECE_RATE_BELOW_MIN_WAGE', 'PIECE_QTY_SPIKE', 'PIECE_DUP_PROCESS', 'PIECE_RULE_AMBIGUOUS', 'PIECE_QTY_MISMATCH_OPERATION')),
    severity VARCHAR(16) NOT NULL DEFAULT 'WARN' CHECK (severity IN ('WARN', 'BLOCK')),
    actual_value REAL,
    threshold_value REAL,
    detail_json TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (batch_id) REFERENCES attendance_payroll_inputs(id),
    FOREIGN KEY (employee_id) REFERENCES employees(id)
)"""

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_warnings_employee_id '
    'ON piece_rate_warnings(employee_id)',
    'DROP INDEX IF EXISTS idx_piece_rate_warnings_batch_code',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_warnings_batch_code '
    'ON piece_rate_warnings(tenant_id, batch_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_warnings_employee_date '
    'ON piece_rate_warnings(employee_id, work_date)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_warnings_tenant '
    'ON piece_rate_warnings(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_piece_rate_warnings_uid '
    'ON piece_rate_warnings(uid)',
)

REQUIRED_COLUMNS = (
    'period_start', 'period_end', 'batch_id', 'employee_id', 'work_date',
    'code', 'severity', 'actual_value', 'threshold_value', 'detail_json',
    'created_at', 'tenant_id', 'uid',
)


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def _table_sql(conn):
    sql = TABLE_SQL
    if getattr(conn, 'is_pg_shim', False):
        sql = sql.replace('INTEGER PRIMARY KEY AUTOINCREMENT',
                          'BIGSERIAL PRIMARY KEY')
    return sql


def migrate_conn(conn):
    """在已打开连接上建表 + 索引（不提交，事务由调用方控制）。"""
    print('[v531] 开始: 计件稽核预警表')
    conn.execute(_table_sql(conn))
    for sql in INDEX_SQLS:
        conn.execute(sql)
    return True


def verify_conn(conn):
    """校验表 / 列 / 索引落地（只读）。"""
    problems = []
    if not _has_table(conn, TABLE):
        problems.append('表 %s 缺失' % TABLE)
    else:
        columns = set(_column_names(conn, TABLE))
        for column in REQUIRED_COLUMNS:
            if column not in columns:
                problems.append('列 %s.%s 缺失' % (TABLE, column))
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list("%s")' % TABLE).fetchall()}
        for name in ('idx_piece_rate_warnings_batch_code',
                     'idx_piece_rate_warnings_employee_date'):
            if name not in indexes:
                problems.append('索引 %s 缺失' % name)
    if problems:
        print('[v531 verify] FAIL:\n  - ' + '\n  - '.join(problems))
        return False
    print('[v531 verify] OK')
    return True


def rollback_conn(conn):
    """在已打开连接上回滚（不提交，事务由调用方控制）。"""
    if _has_table(conn, TABLE):
        conn.execute('DROP TABLE "%s"' % TABLE)
        print('  - DROP TABLE %s' % TABLE)
    else:
        print('  - [SKIP] %s 不存在' % TABLE)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v531] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v531] 开始: 计件稽核预警表')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v531] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    """校验表 / 列 / 索引落地（只读）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v531 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v531 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback