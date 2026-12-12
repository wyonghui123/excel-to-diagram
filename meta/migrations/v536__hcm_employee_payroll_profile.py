# -*- coding: utf-8 -*-
"""v536 —— HCM 员工薪资关系（employee_payroll_profiles）+ 频率枚举 + 月计薪天数参数。

依据:
  docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.1（薪资关系）/ §3（payroll_profile_service）
  · §2 统一约定：aspects: [audit_aspect]、semantics.category: transactional、
    display_name_field: effective_from、索引含 tenant_id 前缀
  · §4 迁移约定：YAML → generated_schema.sql 为唯一真源，迁移内 DDL 只是旧库升级
    路径的副本，逐字一致（由 test_schema_migration_drift.py 守护）

范围:
  1. 新表 employee_payroll_profiles（员工 × 生效区间的薪资关系版本）。
  2. 索引：ux_employee_payroll_profile_employee_from（租户内员工 + 生效日唯一）、
     区间查询索引、状态索引与 name / tenant / uid 派生索引。
  3. 枚举种子 payroll_frequency（MONTHLY/SEMI_MONTHLY/BIWEEKLY/WEEKLY/HOURLY）。
  4. 控制参数 payroll_month_work_days（月计薪天数，decimal，默认 21.75）：
     最低工资换算「月 → 小时」的唯一口径来源，禁止在代码里写死 21.75 / 174。
  5. 动作权限码 employee_payroll_profile:close（CRUD 四码由 category_config 派生）。

不在本迁移:
  · payroll_export_profile_id 列（T5 建 payroll_export_profiles 后 ALTER 补列）
  · 菜单 / BO 注册（HCM 统一 skip_auto_menu，随 schema 同步脚本落地）
  · 员工级 / 城市级业务数据（属租户数据）

幂等: CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS，枚举与参数按业务键判重，
      重复执行打印 [SKIP]。
回滚: 删除表（索引随表删除）+ 本迁移新增的枚举值 / 枚举类型 / 参数 / 权限码。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v536__hcm_employee_payroll_profile'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PARAM_TABLE = 'control_parameter_defs'
PERMISSION_TABLE = 'permissions'
TENANT_ID = 1

TABLE = 'employee_payroll_profiles'

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: employee_payroll_profile.yaml）
TABLE_SQL = """CREATE TABLE IF NOT EXISTS employee_payroll_profiles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    employment_id INTEGER,
    pay_frequency VARCHAR(16) NOT NULL DEFAULT 'MONTHLY' CHECK (pay_frequency IN ('MONTHLY', 'SEMI_MONTHLY', 'BIWEEKLY', 'WEEKLY', 'HOURLY')),
    currency_id INTEGER NOT NULL,
    base_amount REAL,
    hourly_rate REAL,
    social_insurance_city_id INTEGER,
    bank_account_id INTEGER,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    change_reason VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (employment_id) REFERENCES employment(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (social_insurance_city_id) REFERENCES social_insurance_cities(id),
    FOREIGN KEY (bank_account_id) REFERENCES person_bank_accounts(id)
)"""

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_employee_id '
    'ON employee_payroll_profiles(employee_id)',
    'CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_employment_id '
    'ON employee_payroll_profiles(employment_id)',
    'CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_currency_id '
    'ON employee_payroll_profiles(currency_id)',
    'CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_social_insurance_city_id '
    'ON employee_payroll_profiles(social_insurance_city_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_employee_payroll_profile_employee_from '
    'ON employee_payroll_profiles(tenant_id, employee_id, effective_from)',
    'CREATE INDEX IF NOT EXISTS idx_employee_payroll_profile_employee '
    'ON employee_payroll_profiles(employee_id, effective_from, effective_to)',
    'CREATE INDEX IF NOT EXISTS idx_employee_payroll_profile_status '
    'ON employee_payroll_profiles(status)',
    'CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_tenant '
    'ON employee_payroll_profiles(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_employee_payroll_profiles_uid '
    'ON employee_payroll_profiles(uid)',
)

REQUIRED_COLUMNS = (
    'employee_id', 'employment_id', 'pay_frequency', 'currency_id',
    'base_amount', 'hourly_rate', 'social_insurance_city_id', 'bank_account_id',
    'effective_from', 'effective_to', 'status', 'change_reason',
    'created_at', 'updated_at', 'tenant_id', 'uid',
)

REQUIRED_INDEXES = (
    'ux_employee_payroll_profile_employee_from',
    'idx_employee_payroll_profile_employee',
    'idx_employee_payroll_profile_status',
)

# 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
NEW_ENUMS = (
    ('payroll_frequency', '薪资发放频率', (
        ('MONTHLY', '月薪', 'MONTHLY'),
        ('SEMI_MONTHLY', '半月薪', 'SEMI_MONTHLY'),
        ('BIWEEKLY', '双周薪', 'BIWEEKLY'),
        ('WEEKLY', '周薪', 'WEEKLY'),
        ('HOURLY', '时薪', 'HOURLY'),
    )),
)

# 控制参数: (code, name, domain, value_type, default_value, description)
PARAMS = (
    ('payroll_month_work_days', '月计薪天数', 'hcm', 'decimal', '21.75',
     '最低工资「月 → 小时」换算口径；月标准工时 = 工时制度 standard_daily_minutes × 本参数 ÷ 60'),
)

PERMISSION_SEED = (
    ('employee_payroll_profile:close', '关闭薪资关系'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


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


def _do_params(conn):
    if not _has_table(conn, PARAM_TABLE):
        print('  - [SKIP] %s 不存在' % PARAM_TABLE)
        return
    for code, name, domain, value_type, default_value, description in PARAMS:
        row = conn.execute(
            'SELECT id FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
            (TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE %s SET name=?, domain=?, value_type=?, default_value=?, '
                "status='active', description=? WHERE id=?" % PARAM_TABLE,
                (name, domain, value_type, default_value, description, row[0]))
            print('  - [SKIP] 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, default_value, status, '
            'description, tenant_id, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))" % PARAM_TABLE,
            (code, name, domain, value_type, default_value, description, TENANT_ID))
        print('  + INSERT 参数 %s' % code)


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
                values.append('employee_payroll_profile')
            else:
                values.append('close')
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


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v536] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v536] 开始: 员工薪资关系 + 薪资频率枚举 + 月计薪天数参数')
        conn.execute('BEGIN IMMEDIATE')
        _do_table(conn)
        _do_enums(conn)
        _do_params(conn)
        _do_permissions(conn)
        conn.commit()
        print('[v536] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    """校验表 / 列 / 索引 / 枚举 / 参数 / 权限落地（只读）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v536 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems = []
        if not _has_table(conn, TABLE):
            print('[v536 verify] [SKIP] 表 %s 不存在（新库走快照建表）' % TABLE)
            return True
        columns = set(_column_names(conn, TABLE))
        for column in REQUIRED_COLUMNS:
            if column not in columns:
                problems.append('列 %s.%s 缺失' % (TABLE, column))
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list("%s")' % TABLE).fetchall()}
        for name in REQUIRED_INDEXES:
            if name not in indexes:
                problems.append('索引 %s 缺失' % name)

        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _name, values in NEW_ENUMS:
                for code, _label, _en in values:
                    if not conn.execute(
                            'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                            % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                        problems.append('枚举值 %s.%s 缺失' % (enum_type_id, code))
        if _has_table(conn, PARAM_TABLE):
            for code, _name, domain, _value_type, default_value, _desc in PARAMS:
                row = conn.execute(
                    'SELECT default_value, domain FROM %s WHERE tenant_id=? AND code=?'
                    % PARAM_TABLE, (TENANT_ID, code)).fetchone()
                if row is None:
                    problems.append('参数 %s 缺失' % code)
                elif str(row[0]) != str(default_value) or row[1] != domain:
                    problems.append('参数 %s 定义漂移（%s/%s）' % (code, row[0], row[1]))
        if _has_table(conn, PERMISSION_TABLE):
            for code, _name in PERMISSION_SEED:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                    % PERMISSION_TABLE, (code,)).fetchone():
                    problems.append('权限 %s 缺失' % code)

        if problems:
            print('[v536 verify] FAIL:\n  - ' + '\n  - '.join(problems))
            return False
        print('[v536 verify] OK')
        return True
    finally:
        conn.close()


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v536 rollback] DB 不存在: %s' % path)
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
        if _has_table(conn, PARAM_TABLE):
            for code, _name, _domain, _value_type, _default_value, _desc in PARAMS:
                conn.execute('DELETE FROM %s WHERE tenant_id=? AND code=?'
                             % PARAM_TABLE, (TENANT_ID, code))
                print('  - DELETE 参数 %s' % code)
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