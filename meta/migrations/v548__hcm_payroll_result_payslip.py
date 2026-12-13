# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 建表/枚举/权限播种迁移按平台既有口径直写 DDL 与权限表。
"""v548 —— HCM 薪资结果承接（payroll_result_batches / payroll_result_lines）
+ 工资条（payslips）+ 2 个状态枚举 + 4 个批次动作权限码。

依据:
  docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md §2（对象模型）/ §6（迁移）
  · 批次状态机 IMPORTED → RECONCILED → PUBLISHED → REVOKED，目标状态只来自
    payroll_result_batch.yaml transitions（reconcile / publish / revoke）；
  · 工资条 status 为批次状态投影（PUBLISHED / REVOKED），无独立 transitions；
  · 唯一 ux_payroll_result_batch_code(tenant_id, code) 与
    ux_payroll_result_batch_source(tenant_id, source_system, source_batch_no)；
  · 工资条唯一 ux_payslip_batch_employee(tenant_id, batch_id, employee_id)。

不在本迁移: import 动作 handler 与工资条投影服务（T2）、员工侧自助接口（T4）、
工资条明细子集合（T5，依赖打印平台段级 parent_field）。

建表顺序: batches → payslips → lines（lines 真外键引用 payslips，必须先建）。

幂等: CREATE TABLE / INDEX IF NOT EXISTS；枚举按业务键判重；权限码按 code 判重。
回滚: 子表先删（lines → payslips → batches）+ 删除本迁移枚举值与枚举类型 +
      删除 4 个动作权限码。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v548__hcm_payroll_result_payslip'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'

TABLE_BATCH = 'payroll_result_batches'
TABLE_LINE = 'payroll_result_lines'
TABLE_PAYSLIP = 'payslips'

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: payroll_result_batch.yaml）
TABLE_BATCH_SQL = """CREATE TABLE IF NOT EXISTS payroll_result_batches (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    payroll_period_id INTEGER NOT NULL,
    source_system VARCHAR(20) NOT NULL CHECK (source_system IN ('GENERIC_CSV', 'SAP_HCM', 'WORKDAY', 'YONYOU', 'KINGDEE')),
    source_batch_no VARCHAR(64) NOT NULL,
    attendance_payroll_input_id INTEGER,
    currency_id INTEGER NOT NULL,
    employee_count INTEGER NOT NULL DEFAULT 0,
    gross_total REAL NOT NULL DEFAULT 0,
    deduction_total REAL NOT NULL DEFAULT 0,
    net_total REAL NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'IMPORTED' CHECK (status IN ('IMPORTED', 'RECONCILED', 'PUBLISHED', 'REVOKED')),
    reconcile_summary_json TEXT,
    override_reason VARCHAR(200),
    source_file_hash VARCHAR(64),
    imported_at DATETIME NOT NULL,
    published_at DATETIME,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (payroll_period_id) REFERENCES payroll_periods(id),
    FOREIGN KEY (attendance_payroll_input_id) REFERENCES attendance_payroll_inputs(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)"""

#: DDL 与快照一致（YAML: payslip.yaml）
TABLE_PAYSLIP_SQL = """CREATE TABLE IF NOT EXISTS payslips (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    period_code VARCHAR(40) NOT NULL,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    currency VARCHAR(3) NOT NULL,
    gross_amount REAL NOT NULL DEFAULT 0,
    deduction_amount REAL NOT NULL DEFAULT 0,
    net_amount REAL NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'PUBLISHED' CHECK (status IN ('PUBLISHED', 'REVOKED')),
    published_at DATETIME NOT NULL,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (batch_id) REFERENCES payroll_result_batches(id),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)"""

#: DDL 与快照一致（YAML: payroll_result_line.yaml）
TABLE_LINE_SQL = """CREATE TABLE IF NOT EXISTS payroll_result_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    employee_no VARCHAR(40) NOT NULL,
    item_code VARCHAR(64) NOT NULL,
    item_name VARCHAR(200) NOT NULL,
    category VARCHAR(20) NOT NULL CHECK (category IN ('EARNING', 'DEDUCTION', 'EMPLOYER_COST', 'STATISTIC')),
    quantity REAL,
    unit VARCHAR(16) CHECK (unit IN ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')),
    amount REAL NOT NULL,
    currency VARCHAR(3) NOT NULL,
    cost_center_code VARCHAR(64),
    source_line_no INTEGER,
    payslip_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (batch_id) REFERENCES payroll_result_batches(id),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (payslip_id) REFERENCES payslips(id)
)"""

INDEX_BATCH_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_payroll_period_id '
    'ON payroll_result_batches(payroll_period_id)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_attendance_payroll_input_id '
    'ON payroll_result_batches(attendance_payroll_input_id)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_currency_id '
    'ON payroll_result_batches(currency_id)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_org_id '
    'ON payroll_result_batches(org_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_result_batch_code '
    'ON payroll_result_batches(tenant_id, code)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_result_batch_source '
    'ON payroll_result_batches(tenant_id, source_system, source_batch_no)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_batch_period '
    'ON payroll_result_batches(payroll_period_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_imported_at '
    'ON payroll_result_batches(imported_at)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_tenant '
    'ON payroll_result_batches(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_result_batches_uid '
    'ON payroll_result_batches(uid)',
)

INDEX_PAYSLIP_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_payslips_employee_id ON payslips(employee_id)',
    'CREATE INDEX IF NOT EXISTS idx_payslips_org_id ON payslips(org_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payslip_batch_employee '
    'ON payslips(tenant_id, batch_id, employee_id)',
    'CREATE INDEX IF NOT EXISTS idx_payslips_published_at ON payslips(published_at)',
    'CREATE INDEX IF NOT EXISTS idx_payslips_tenant ON payslips(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payslips_uid ON payslips(uid)',
)

INDEX_LINE_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_lines_employee_id '
    'ON payroll_result_lines(employee_id)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_line_batch '
    'ON payroll_result_lines(batch_id, employee_id)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_line_payslip '
    'ON payroll_result_lines(payslip_id)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_lines_employee_no '
    'ON payroll_result_lines(employee_no)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_result_lines_tenant '
    'ON payroll_result_lines(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_result_lines_uid '
    'ON payroll_result_lines(uid)',
)

REQUIRED_COLUMNS = {
    TABLE_BATCH: (
        'code', 'payroll_period_id', 'source_system', 'source_batch_no',
        'attendance_payroll_input_id', 'currency_id', 'employee_count',
        'gross_total', 'deduction_total', 'net_total', 'status',
        'reconcile_summary_json', 'override_reason', 'source_file_hash',
        'imported_at', 'published_at', 'org_id',
        'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    TABLE_PAYSLIP: (
        'batch_id', 'employee_id', 'period_code', 'period_start', 'period_end',
        'currency', 'gross_amount', 'deduction_amount', 'net_amount', 'status',
        'published_at', 'org_id', 'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    TABLE_LINE: (
        'batch_id', 'employee_id', 'employee_no', 'item_code', 'item_name',
        'category', 'quantity', 'unit', 'amount', 'currency',
        'cost_center_code', 'source_line_no', 'payslip_id',
        'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
}

REQUIRED_INDEXES = {
    TABLE_BATCH: (
        'ux_payroll_result_batch_code',
        'ux_payroll_result_batch_source',
        'idx_payroll_result_batch_period',
        'idx_payroll_result_batches_imported_at',
    ),
    TABLE_PAYSLIP: (
        'ux_payslip_batch_employee',
        'idx_payslips_published_at',
    ),
    TABLE_LINE: (
        'idx_payroll_result_line_batch',
        'idx_payroll_result_line_payslip',
    ),
}

# 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
# payroll_target_system / payroll_item_category / payroll_line_unit 已由 v539 / v537 /
# v490+v520 播种，本迁移只补两个新状态枚举。
NEW_ENUMS = (
    ('payroll_result_status', '薪资结果批次状态', (
        ('IMPORTED', '已导入', 'IMPORTED'),
        ('RECONCILED', '已对账', 'RECONCILED'),
        ('PUBLISHED', '已发布', 'PUBLISHED'),
        ('REVOKED', '已撤销', 'REVOKED'),
    )),
    ('payslip_status', '工资条状态', (
        ('PUBLISHED', '已发布', 'PUBLISHED'),
        ('REVOKED', '已撤销', 'REVOKED'),
    )),
)

# 动作权限码（CRUD 四码由 category_config 派生；resource_type 统一为批次对象）
PERMISSION_SEED = (
    ('payroll_result_batch:import', '导入薪资结果批次'),
    ('payroll_result_batch:reconcile', '对账薪资结果批次'),
    ('payroll_result_batch:publish', '发布薪资结果批次'),
    ('payroll_result_batch:revoke', '撤销薪资结果批次'),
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
                values.append('payroll_result_batch')
            else:
                values.append(code.split(':', 1)[1])
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)' % (
                PERMISSION_TABLE, ', '.join(insert_cols),
                ', '.join('?' * len(insert_cols))), values)
        print('  + INSERT 权限 %s' % code)


def _create_tables(conn):
    """建表 + 索引；顺序固定为 batches → payslips → lines（真外键依赖）。"""
    for table, ddl, index_sqls in (
            (TABLE_BATCH, TABLE_BATCH_SQL, INDEX_BATCH_SQLS),
            (TABLE_PAYSLIP, TABLE_PAYSLIP_SQL, INDEX_PAYSLIP_SQLS),
            (TABLE_LINE, TABLE_LINE_SQL, INDEX_LINE_SQLS)):
        conn.execute(ddl)
        for sql in index_sqls:
            conn.execute(sql)
        print('  + CREATE TABLE %s（含 %d 条索引）' % (table, len(index_sqls)))


def migrate_conn(conn):
    """在已打开连接上建表 + 播种（内存库 / 测试用；事务由调用方控制）。"""
    _create_tables(conn)
    _do_enums(conn)
    _do_permissions(conn)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v548] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v548] 开始: 薪资结果承接 + 工资条 + 2 个状态枚举 + 4 个权限码')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v548] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v548 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not any(_has_table(conn, t)
                   for t in (TABLE_BATCH, TABLE_PAYSLIP, TABLE_LINE)):
            print('[v548 verify] [SKIP] 三张表均不存在（新库走快照建表）')
            return True

        problems = []
        for table in (TABLE_BATCH, TABLE_PAYSLIP, TABLE_LINE):
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
                continue
            columns = set(_column_names(conn, table))
            missing = [c for c in REQUIRED_COLUMNS[table] if c not in columns]
            if missing:
                problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
            indexes = set(_index_names(conn, table))
            miss_idx = [i for i in REQUIRED_INDEXES[table] if i not in indexes]
            if miss_idx:
                problems.append('%s 缺索引: %s' % (table, ', '.join(miss_idx)))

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
            print('[v548 verify] FAIL:\n  - ' + '\n  - '.join(problems))
            return False
        print('[v548 verify] OK')
        return True
    finally:
        conn.close()


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v548 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        # 子表先删：lines 真外键引用 payslips，payslips 引用 batches
        for table in (TABLE_LINE, TABLE_PAYSLIP, TABLE_BATCH):
            if _has_table(conn, table):
                conn.execute('DROP TABLE "%s"' % table)
                print('  - DROP TABLE %s' % table)
            else:
                print('  - [SKIP] %s 不存在' % table)

        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _name, values in NEW_ENUMS:
                for code, _label, _en in values:
                    conn.execute(
                        'DELETE FROM %s WHERE enum_type_id=? AND code=?'
                        % ENUM_VALUE_TABLE, (enum_type_id, code))
                print('  - DELETE enum_values %s' % enum_type_id)
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _name, _values in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
                print('  - DELETE enum_type %s' % enum_type_id)

        if _has_table(conn, PERMISSION_TABLE):
            codes = [code for code, _name in PERMISSION_SEED]
            placeholders = ', '.join('?' for _ in codes)
            conn.execute('DELETE FROM %s WHERE code IN (%s)'
                         % (PERMISSION_TABLE, placeholders), codes)
            print('  - DELETE 权限 %d 条' % len(codes))

        conn.commit()
        print('[v548 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()