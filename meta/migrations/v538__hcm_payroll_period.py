# -*- coding: utf-8 -*-
"""v538 —— HCM 薪资周期（payroll_periods）+ 周期状态枚举 + 三个动作权限码。

依据:
  docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.4（薪资周期）/ §3（payroll_period_service）
  · 状态机 OPEN → LOCKED → EXPORTED → CLOSED，目标状态只来自 payroll_period.yaml transitions；
  · 唯一 ux_payroll_period_code(tenant_id, period_code)；
  · 时间戳不变量：OPEN ⇒ 两戳皆空；LOCKED / CLOSED ⇒ closed_at 非空；
    EXPORTED ⇒ exported_at 非空（closed_at 在 LOCKED 时已写，见规格 §3 lock_period）。

不在本迁移: 导出方案（T5）、明细快照两列（T6）、菜单 / BO 注册（HCM 统一 skip_auto_menu）。

幂等: CREATE TABLE / INDEX IF NOT EXISTS；枚举按业务键判重；权限码按 code 判重。
回滚: DROP TABLE（索引随表删）+ 删除本迁移枚举值与枚举类型 + 删除权限码。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v538__hcm_payroll_period'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'

TABLE = 'payroll_periods'

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: payroll_period.yaml）
TABLE_SQL = """CREATE TABLE IF NOT EXISTS payroll_periods (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_code VARCHAR(40) NOT NULL,
    pay_frequency VARCHAR(16) NOT NULL DEFAULT 'MONTHLY' CHECK (pay_frequency IN ('MONTHLY', 'SEMI_MONTHLY', 'BIWEEKLY', 'WEEKLY', 'HOURLY')),
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    pay_date DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'LOCKED', 'EXPORTED', 'CLOSED')),
    closed_at DATETIME,
    exported_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)"""

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_payroll_periods_org_id '
    'ON payroll_periods(org_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_period_code '
    'ON payroll_periods(tenant_id, period_code)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_period_window '
    'ON payroll_periods(period_start, period_end)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_period_status '
    'ON payroll_periods(status)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_periods_tenant '
    'ON payroll_periods(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_periods_uid '
    'ON payroll_periods(uid)',
)

REQUIRED_COLUMNS = (
    'period_code', 'pay_frequency', 'period_start', 'period_end', 'pay_date',
    'org_id', 'status', 'closed_at', 'exported_at',
    'created_at', 'updated_at', 'tenant_id', 'uid',
)

REQUIRED_INDEXES = (
    'ux_payroll_period_code',
    'idx_payroll_period_window',
    'idx_payroll_period_status',
)

# 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
NEW_ENUMS = (
    ('payroll_period_status', '薪资周期状态', (
        ('OPEN', '开放', 'OPEN'),
        ('LOCKED', '已锁定', 'LOCKED'),
        ('EXPORTED', '已导出', 'EXPORTED'),
        ('CLOSED', '已归档', 'CLOSED'),
    )),
)

# 动作权限码（CRUD 四码由 category_config 派生）
PERMISSION_SEED = (
    ('payroll_period:lock', '锁定薪资周期'),
    ('payroll_period:export', '标记薪资周期已导出'),
    ('payroll_period:close', '归档薪资周期'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def _index_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA index_list("{0}")'.format(table)).fetchall()]


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
                "datetime('now'))" % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)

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
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "datetime('now'))" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))
            print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] %s 不存在' % PERMISSION_TABLE)
        return
    columns = set(_column_names(conn, PERMISSION_TABLE))
    insert_cols = [c for c in ('code', 'name', 'resource_type', 'action') if c in columns]
    for code, name in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限 %s' % code)
            continue
        values = []
        for column in insert_cols:
            if column == 'code':
                values.append(code)
            elif column == 'name':
                values.append(name)
            elif column == 'resource_type':
                values.append('payroll_period')
            else:
                values.append(code.split(':', 1)[1])
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)' % (
                PERMISSION_TABLE, ', '.join(insert_cols),
                ', '.join('?' * len(insert_cols))), values)
        print('  + INSERT 权限 %s' % code)


def _do_table(conn):
    conn.execute(TABLE_SQL)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE %s（含 %d 条索引）' % (TABLE, len(INDEX_SQLS)))


def migrate_conn(conn):
    """在已打开连接上建表 + 播种（内存库 / 测试用；事务由调用方控制）。"""
    _do_table(conn)
    _do_enums(conn)
    _do_permissions(conn)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v538] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v538] 开始: 薪资周期 + 周期状态枚举 + 三个动作权限码')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v538] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v538 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not _has_table(conn, TABLE):
            print('[v538 verify] [SKIP] 表 %s 不存在（新库走快照建表）' % TABLE)
            return True
        problems = []
        columns = set(_column_names(conn, TABLE))
        missing = [c for c in REQUIRED_COLUMNS if c not in columns]
        if missing:
            problems.append('缺列: %s' % ', '.join(missing))
        indexes = set(_index_names(conn, TABLE))
        miss_idx = [i for i in REQUIRED_INDEXES if i not in indexes]
        if miss_idx:
            problems.append('缺索引: %s' % ', '.join(miss_idx))

        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _name, values in NEW_ENUMS:
                if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                                    (enum_type_id,)).fetchone():
                    problems.append('缺枚举类型: %s' % enum_type_id)
                    continue
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                    (enum_type_id,)).fetchall()}
                miss = [v[0] for v in values if v[0] not in codes]
                if miss:
                    problems.append('枚举 %s 缺值: %s' % (enum_type_id, ', '.join(miss)))

        if _has_table(conn, PERMISSION_TABLE):
            for code, _name in PERMISSION_SEED:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                                    (code,)).fetchone():
                    problems.append('缺权限: %s' % code)

        if problems:
            print('[v538 verify] FAIL:\n  - ' + '\n  - '.join(problems))
            return False
        print('[v538 verify] OK')
        return True
    finally:
        conn.close()


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v538 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, TABLE):
            conn.execute('DROP TABLE "%s"' % TABLE)
            print('  - DROP TABLE %s' % TABLE)
        else:
            print('  - [SKIP] %s 不存在' % TABLE)
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _name, values in NEW_ENUMS:
                for code, _label, _en in values:
                    conn.execute(
                        'DELETE FROM %s WHERE enum_type_id=? AND code=?'
                        % ENUM_VALUE_TABLE, (enum_type_id, code))
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
                print('  - DELETE enum %s' % enum_type_id)
        if _has_table(conn, PERMISSION_TABLE):
            for code, _name in PERMISSION_SEED:
                conn.execute('DELETE FROM %s WHERE code=?' % PERMISSION_TABLE, (code,))
                print('  - DELETE 权限 %s' % code)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback