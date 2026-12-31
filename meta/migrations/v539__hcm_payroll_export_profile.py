# -*- coding: utf-8 -*-
"""v539 —— HCM 薪资导出方案（payroll_export_profiles）+ 目标系统 / 文件格式枚举
+ 5 条默认列映射种子 + employee_payroll_profiles 补 payroll_export_profile_id。

依据:
  docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.5（导出方案）/ §3（payroll_export_profile_service）
  · column_mapping_json 源字段白名单由报文 DTO 键集合派生（本迁移的种子只用当前 DTO 键）；
  · 唯一 ux_payroll_export_profile_code(tenant_id, code)；
  · 种子按 target_system 各 1 条（GENERIC_CSV / SAP_HCM / WORKDAY / YONYOU / KINGDEE），
    已存在 (tenant_id, code) 不覆盖（尊重租户改列名），打印 [SKIP]。

不变量:
  · 新增 payroll_export_profile_id 为可空列（无方案 = 批次级默认），不改动历史行；
  · 该列同时补 FK 列索引 idx_employee_payroll_profiles_payroll_export_profile_id，
    与 generated_schema.sql 一致。

不在本迁移: 导出接入取方案（T7）、明细两列快照（T6）、菜单 / BO 注册（HCM 统一 skip_auto_menu）。

幂等: CREATE TABLE / INDEX IF NOT EXISTS；ALTER 前查 PRAGMA；枚举 / 种子按业务键判重。
回滚: DROP TABLE + 删除枚举 / 种子 + 尝试 DROP COLUMN（SQLite ≥3.35）。
"""

import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v539__hcm_payroll_export_profile'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
TENANT_ID = 1

TABLE = 'payroll_export_profiles'
PROFILE_TABLE = 'employee_payroll_profiles'
PROFILE_COLUMN = 'payroll_export_profile_id'
PROFILE_INDEX = 'idx_employee_payroll_profiles_payroll_export_profile_id'

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: payroll_export_profile.yaml）
TABLE_SQL = """CREATE TABLE IF NOT EXISTS payroll_export_profiles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    target_system VARCHAR(32) NOT NULL DEFAULT 'GENERIC_CSV' CHECK (target_system IN ('GENERIC_CSV', 'SAP_HCM', 'WORKDAY', 'YONYOU', 'KINGDEE')),
    currency_id INTEGER,
    file_format VARCHAR(16) NOT NULL DEFAULT 'CSV' CHECK (file_format IN ('CSV', 'XLSX', 'JSON')),
    column_mapping_json TEXT NOT NULL,
    quantity_decimal_places INTEGER NOT NULL DEFAULT 4,
    amount_decimal_places INTEGER NOT NULL DEFAULT 2,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)"""

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_payroll_export_profiles_currency_id '
    'ON payroll_export_profiles(currency_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_export_profile_code '
    'ON payroll_export_profiles(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_export_profile_status '
    'ON payroll_export_profiles(status)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_export_profile_target '
    'ON payroll_export_profiles(target_system)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_export_profiles_name '
    'ON payroll_export_profiles(name)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_export_profiles_tenant '
    'ON payroll_export_profiles(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_export_profiles_uid '
    'ON payroll_export_profiles(uid)',
)

REQUIRED_COLUMNS = (
    'code', 'name', 'target_system', 'currency_id', 'file_format',
    'column_mapping_json', 'quantity_decimal_places', 'amount_decimal_places',
    'status', 'created_at', 'updated_at', 'tenant_id', 'uid',
)

REQUIRED_INDEXES = (
    'ux_payroll_export_profile_code',
    'idx_payroll_export_profile_status',
    'idx_payroll_export_profile_target',
)

# 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
NEW_ENUMS = (
    ('payroll_target_system', '薪资目标系统', (
        ('GENERIC_CSV', '通用 CSV', 'GENERIC_CSV'),
        ('SAP_HCM', 'SAP HCM', 'SAP_HCM'),
        ('WORKDAY', 'Workday', 'WORKDAY'),
        ('YONYOU', '用友', 'YONYOU'),
        ('KINGDEE', '金蝶', 'KINGDEE'),
    )),
    ('payroll_export_file_format', '薪资导出文件格式', (
        ('CSV', 'CSV', 'CSV'),
        ('XLSX', 'Excel', 'XLSX'),
        ('JSON', 'JSON', 'JSON'),
    )),
)


def _mapping(*pairs):
    return json.dumps([{'target_column': target, 'source_field': source}
                       for target, source in pairs], ensure_ascii=False)


# 种子: (code, name, target_system, column_mapping_json)
SEEDS = (
    ('GENERIC_CSV', '通用 CSV 导出', 'GENERIC_CSV', _mapping(
        ('EmployeeNo', 'employee_no'), ('EmployeeName', 'employee_name'),
        ('ItemCode', 'item_code'), ('Quantity', 'quantity'),
        ('Unit', 'unit'), ('Amount', 'amount'),
        ('SourceType', 'source_type'), ('SourceId', 'source_id'))),
    ('SAP_HCM', 'SAP HCM 导出', 'SAP_HCM', _mapping(
        ('PERNR', 'employee_no'), ('ENAME', 'employee_name'),
        ('LGART', 'item_code'), ('ANZHL', 'quantity'),
        ('MEINS', 'unit'), ('BETRG', 'amount'),
        ('AWART', 'source_type'), ('SRCID', 'source_id'))),
    ('WORKDAY', 'Workday 导出', 'WORKDAY', _mapping(
        ('Worker_ID', 'employee_no'), ('Worker', 'employee_name'),
        ('Earnings_Code', 'item_code'), ('Hours', 'quantity'),
        ('Unit', 'unit'), ('Amount', 'amount'),
        ('Source', 'source_type'), ('Source_ID', 'source_id'))),
    ('YONYOU', '用友导出', 'YONYOU', _mapping(
        ('员工编码', 'employee_no'), ('员工姓名', 'employee_name'),
        ('工资项目', 'item_code'), ('数量', 'quantity'),
        ('计量单位', 'unit'), ('金额', 'amount'),
        ('来源类型', 'source_type'), ('来源ID', 'source_id'))),
    ('KINGDEE', '金蝶导出', 'KINGDEE', _mapping(
        ('员工编号', 'employee_no'), ('员工名称', 'employee_name'),
        ('薪资项目', 'item_code'), ('数量', 'quantity'),
        ('单位', 'unit'), ('金额', 'amount'),
        ('来源类型', 'source_type'), ('来源单号', 'source_id'))),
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


def _do_profile_column(conn):
    if not _has_table(conn, PROFILE_TABLE):
        print('  - [SKIP] %s 不存在' % PROFILE_TABLE)
        return
    if PROFILE_COLUMN in _column_names(conn, PROFILE_TABLE):
        print('  - [SKIP] 列 %s.%s 已存在' % (PROFILE_TABLE, PROFILE_COLUMN))
    else:
        conn.execute(
            'ALTER TABLE "%s" ADD COLUMN %s INTEGER REFERENCES payroll_export_profiles(id)'
            % (PROFILE_TABLE, PROFILE_COLUMN))
        print('  + ALTER %s ADD COLUMN %s' % (PROFILE_TABLE, PROFILE_COLUMN))
    conn.execute(
        'CREATE INDEX IF NOT EXISTS %s ON %s(%s)'
        % (PROFILE_INDEX, PROFILE_TABLE, PROFILE_COLUMN))


def _do_seeds(conn):
    inserted = 0
    for code, name, target_system, mapping_json in SEEDS:
        if conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id=? AND code=?' % TABLE,
                (TENANT_ID, code)).fetchone():
            print('  - [SKIP] 导出方案 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, target_system, currency_id, file_format, '
            'column_mapping_json, quantity_decimal_places, amount_decimal_places, '
            "status, tenant_id, created_at, updated_at) VALUES (?, ?, ?, NULL, 'CSV', "
            "?, 4, 2, 'active', ?, datetime('now'), datetime('now'))" % TABLE,
            (code, name, target_system, mapping_json, TENANT_ID))
        inserted += 1
    print('  + INSERT 导出方案种子 %d 条' % inserted)


def _do_table(conn):
    conn.execute(TABLE_SQL)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE %s（含 %d 条索引）' % (TABLE, len(INDEX_SQLS)))


def migrate_conn(conn):
    """在已打开连接上建表 + 补列 + 播种（内存库 / 测试用；事务由调用方控制）。"""
    _do_table(conn)
    _do_enums(conn)
    _do_profile_column(conn)
    _do_seeds(conn)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v539] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v539] 开始: 薪资导出方案 + 目标系统 / 文件格式枚举 + 5 条默认列映射 + 薪资关系补列')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v539] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    if not _has_table(conn, TABLE):
        print('[v539 verify] [SKIP] 表 %s 不存在（新库走快照建表）' % TABLE)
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

    if _has_table(conn, PROFILE_TABLE):
        if PROFILE_COLUMN not in _column_names(conn, PROFILE_TABLE):
            problems.append('缺列: %s.%s' % (PROFILE_TABLE, PROFILE_COLUMN))
        if PROFILE_INDEX not in _index_names(conn, PROFILE_TABLE):
            problems.append('缺索引: %s' % PROFILE_INDEX)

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

    rows = conn.execute(
        'SELECT code, column_mapping_json FROM %s WHERE tenant_id=?' % TABLE,
        (TENANT_ID,)).fetchall()
    found = {row[0]: row[1] for row in rows}
    for code, _name, _system, mapping_json in SEEDS:
        if code not in found:
            problems.append('缺导出方案种子: %s' % code)
        elif not found[code]:
            problems.append('导出方案 %s 列映射为空' % code)

    if problems:
        print('[v539 verify] FAIL:\n  - ' + '\n  - '.join(problems))
        return False
    print('[v539 verify] OK')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v539 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    try:
        conn.execute('BEGIN IMMEDIATE')
        # 先撤销引用列（含 FK 约束）与索引，再 DROP TABLE（PG 下 FK 依赖会阻止删表）
        if _has_table(conn, PROFILE_TABLE):
            conn.execute('DROP INDEX IF EXISTS %s' % PROFILE_INDEX)
            if PROFILE_COLUMN in _column_names(conn, PROFILE_TABLE):
                try:
                    conn.execute('ALTER TABLE "%s" DROP COLUMN %s'
                                 % (PROFILE_TABLE, PROFILE_COLUMN))
                    print('  - ALTER %s DROP COLUMN %s' % (PROFILE_TABLE, PROFILE_COLUMN))
                except sqlite3.OperationalError:
                    print('  - [SKIP] 当前 SQLite 不支持 DROP COLUMN，保留 %s' % PROFILE_COLUMN)
        if _has_table(conn, TABLE):
            conn.execute('DROP TABLE "%s"' % TABLE)
            print('  - DROP TABLE %s' % TABLE)
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _name, values in NEW_ENUMS:
                for code, _label, _en in values:
                    conn.execute(
                        'DELETE FROM %s WHERE enum_type_id=? AND code=?'
                        % ENUM_VALUE_TABLE, (enum_type_id, code))
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
                print('  - DELETE enum %s' % enum_type_id)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v539 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


downgrade = rollback