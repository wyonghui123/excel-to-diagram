# -*- coding: utf-8 -*-
"""v560 —— 零售 R1：门店与班次 6 张表。

依据:
  docs/specs/spec-retail-module-scope-2026-12-13.md §12.1（R1）+ §4.4.1–4.4.4 / §4.4.14–4.4.16
  · store_profile        门店经营属性（1:1 挂 location，价格管控三档 / 加盟类型 / 营业日切点）
  · store_calendar       营业日历与例外（节假日 / 临时闭店）
  · store_cash_register  收银台与设备绑定
  · store_shift          收银班次（营业日实例，四态 + business_date 开班冻结，D-R17）
  · store_shift_declaration 起始金额 / 支付方式声明（可多次，盲关后可补录）
  · cash_drawer_session  钱箱会话（备用金 opening_float 为只读快照，不当账，D-R22）

不变量:
  · 门店 = locations 中 warehouse_role='store' 的行（D-R2）；store_id/location_id 强 FK 到 locations
  · store_profile 一店一条：UNIQUE(tenant_id, location_id)
  · store_shift 同一收银台同一时刻最多一个占用班次：部分唯一索引
    uq_store_shift_register_active WHERE status IN ('open','suspended')
    （平台 schema DSL 不支持部分唯一索引，故只在迁移内声明）
  · 盲关（blind_closed）即释放收银台，不要求先 closed

幂等: CREATE TABLE / INDEX IF NOT EXISTS。
回滚: DROP 6 张表（索引随表删）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v560__retail_store_tables'

TABLE_PROFILE = 'store_profiles'
TABLE_CALENDAR = 'store_calendars'
TABLE_REGISTER = 'store_cash_registers'
TABLE_SHIFT = 'store_shifts'
TABLE_DECLARATION = 'store_shift_declarations'
TABLE_DRAWER = 'cash_drawer_sessions'

#: 建表顺序：被引用者在前（store_shifts 引用 store_cash_registers）
TABLE_ORDER = (
    TABLE_PROFILE, TABLE_CALENDAR, TABLE_REGISTER, TABLE_SHIFT,
    TABLE_DECLARATION, TABLE_DRAWER,
)

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: store_profiles.yaml）
TABLE_PROFILE_SQL = """CREATE TABLE IF NOT EXISTS store_profiles (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    location_id INTEGER NOT NULL,
    franchise_type VARCHAR(20) NOT NULL DEFAULT 'direct' CHECK (franchise_type IN ('direct', 'franchise', 'joint')),
    price_control_mode VARCHAR(20) NOT NULL DEFAULT 'central' CHECK (price_control_mode IN ('central', 'store_editable', 'store_range')),
    min_margin_pct REAL,
    max_discount_pct REAL,
    day_cutoff_time VARCHAR(8) NOT NULL DEFAULT '00:00',
    manager_employee_id INTEGER,
    default_rate_table_id INTEGER,
    default_tax_classification_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'closed')),
    return_window_days INTEGER NOT NULL DEFAULT 0,
    price_adjust_window_days INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, location_id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (manager_employee_id) REFERENCES employees(id),
    FOREIGN KEY (default_rate_table_id) REFERENCES rate_tables(id),
    FOREIGN KEY (default_tax_classification_id) REFERENCES tax_classifications(id)
)"""

TABLE_CALENDAR_SQL = """CREATE TABLE IF NOT EXISTS store_calendars (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    open_time VARCHAR(8),
    close_time VARCHAR(8),
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'holiday')),
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id)
)"""

TABLE_REGISTER_SQL = """CREATE TABLE IF NOT EXISTS store_cash_registers (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    code VARCHAR(40) NOT NULL,
    device_id VARCHAR(64),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    remark TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id)
)"""

TABLE_SHIFT_SQL = """CREATE TABLE IF NOT EXISTS store_shifts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    register_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    shift_no VARCHAR(20) NOT NULL,
    opened_by_employee_id INTEGER NOT NULL,
    opened_at DATETIME NOT NULL,
    blind_closed_at DATETIME,
    closed_at DATETIME,
    closed_by_employee_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'suspended', 'blind_closed', 'closed', 'voided')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (register_id) REFERENCES store_cash_registers(id),
    FOREIGN KEY (opened_by_employee_id) REFERENCES employees(id),
    FOREIGN KEY (closed_by_employee_id) REFERENCES employees(id)
)"""

TABLE_DECLARATION_SQL = """CREATE TABLE IF NOT EXISTS store_shift_declarations (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id INTEGER NOT NULL,
    type VARCHAR(30) NOT NULL CHECK (type IN ('start_amount', 'tender_declaration')),
    tender_type VARCHAR(20) NOT NULL,
    amount REAL NOT NULL,
    declared_by_employee_id INTEGER NOT NULL,
    declared_at DATETIME NOT NULL,
    is_post_blind INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (shift_id) REFERENCES store_shifts(id),
    FOREIGN KEY (declared_by_employee_id) REFERENCES employees(id)
)"""

TABLE_DRAWER_SQL = """CREATE TABLE IF NOT EXISTS cash_drawer_sessions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    shift_id INTEGER NOT NULL,
    opened_by_employee_id INTEGER NOT NULL,
    opened_at DATETIME NOT NULL,
    opening_float REAL NOT NULL DEFAULT 0,
    closing_count REAL,
    expected_cash REAL,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    is_forced_open INTEGER NOT NULL DEFAULT 0,
    force_reason TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (shift_id) REFERENCES store_shifts(id),
    FOREIGN KEY (opened_by_employee_id) REFERENCES employees(id)
)"""

TABLE_SQLS = {
    TABLE_PROFILE: TABLE_PROFILE_SQL,
    TABLE_CALENDAR: TABLE_CALENDAR_SQL,
    TABLE_REGISTER: TABLE_REGISTER_SQL,
    TABLE_SHIFT: TABLE_SHIFT_SQL,
    TABLE_DECLARATION: TABLE_DECLARATION_SQL,
    TABLE_DRAWER: TABLE_DRAWER_SQL,
}

INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_store_profile_location '
    'ON store_profiles(tenant_id, location_id)',
    'CREATE INDEX IF NOT EXISTS idx_store_profiles_id ON store_profiles(id)',
    'CREATE INDEX IF NOT EXISTS idx_store_profiles_tenant ON store_profiles(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_store_profiles_uid ON store_profiles(uid)',

    'CREATE UNIQUE INDEX IF NOT EXISTS uq_store_calendar_store_date '
    'ON store_calendars(tenant_id, store_id, business_date)',
    'CREATE INDEX IF NOT EXISTS idx_store_calendars_tenant ON store_calendars(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_store_calendars_uid ON store_calendars(uid)',

    'CREATE UNIQUE INDEX IF NOT EXISTS uq_store_cash_register_code '
    'ON store_cash_registers(tenant_id, store_id, code)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_store_cash_register_device '
    'ON store_cash_registers(tenant_id, store_id, device_id)',
    'CREATE INDEX IF NOT EXISTS idx_store_cash_registers_tenant ON store_cash_registers(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_store_cash_registers_uid ON store_cash_registers(uid)',

    'CREATE UNIQUE INDEX IF NOT EXISTS uq_store_shift_no '
    'ON store_shifts(tenant_id, store_id, business_date, register_id, shift_no)',
    'CREATE INDEX IF NOT EXISTS ix_store_shift_register_status ON store_shifts(register_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_store_shifts_opened_at ON store_shifts(opened_at)',
    'CREATE INDEX IF NOT EXISTS idx_store_shifts_tenant ON store_shifts(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_store_shifts_uid ON store_shifts(uid)',
    # [R1 不变量] 一个收银台同一时刻只允许一个占用班次；盲关/关账后释放。
    #   schema DSL 无部分索引语法，故仅在此声明。
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_store_shift_register_active "
    "ON store_shifts(tenant_id, register_id) WHERE status IN ('open', 'suspended')",

    # [tenant-bo residue 2026-12-24] 每班 start_amount 恰好一条（partial unique）
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_store_shift_declaration_start_amount "
    "ON store_shift_declarations(tenant_id, shift_id) WHERE type = 'start_amount'",
    'CREATE INDEX IF NOT EXISTS ix_store_shift_declaration_shift_type '
    'ON store_shift_declarations(shift_id, type)',
    'CREATE INDEX IF NOT EXISTS idx_store_shift_declarations_declared_at '
    'ON store_shift_declarations(declared_at)',
    'CREATE INDEX IF NOT EXISTS idx_store_shift_declarations_tenant '
    'ON store_shift_declarations(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_store_shift_declarations_uid '
    'ON store_shift_declarations(uid)',

    # [tenant-bo residue 2026-12-24] 同一班次最多一个 open 会话（partial unique）
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_cash_drawer_session_open_shift "
    "ON cash_drawer_sessions(tenant_id, shift_id) WHERE status = 'open'",
    'CREATE INDEX IF NOT EXISTS ix_cash_drawer_session_shift_status '
    'ON cash_drawer_sessions(shift_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_cash_drawer_sessions_opened_at ON cash_drawer_sessions(opened_at)',
    'CREATE INDEX IF NOT EXISTS idx_cash_drawer_sessions_tenant ON cash_drawer_sessions(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_cash_drawer_sessions_uid ON cash_drawer_sessions(uid)',
)

REQUIRED_COLUMNS = {
    TABLE_PROFILE: ('id', 'location_id', 'franchise_type', 'price_control_mode',
                    'day_cutoff_time', 'status', 'tenant_id', 'uid'),
    TABLE_CALENDAR: ('id', 'store_id', 'business_date', 'open_time', 'close_time',
                     'status', 'tenant_id', 'uid'),
    TABLE_REGISTER: ('id', 'store_id', 'code', 'device_id', 'status',
                     'tenant_id', 'uid'),
    TABLE_SHIFT: ('id', 'store_id', 'register_id', 'business_date', 'shift_no',
                  'opened_by_employee_id', 'opened_at', 'blind_closed_at',
                  'closed_at', 'status', 'tenant_id', 'uid'),
    TABLE_DECLARATION: ('id', 'shift_id', 'type', 'tender_type', 'amount',
                        'declared_by_employee_id', 'declared_at', 'is_post_blind',
                        'tenant_id', 'uid'),
    TABLE_DRAWER: ('id', 'store_id', 'shift_id', 'opened_by_employee_id', 'opened_at',
                   'opening_float', 'closing_count', 'expected_cash', 'status',
                   'is_forced_open', 'tenant_id', 'uid'),
}

REQUIRED_INDEXES = {
    TABLE_PROFILE: ('uq_store_profile_location',),
    TABLE_CALENDAR: ('uq_store_calendar_store_date',),
    TABLE_REGISTER: ('uq_store_cash_register_code', 'uq_store_cash_register_device'),
    TABLE_SHIFT: ('uq_store_shift_no', 'ix_store_shift_register_status',
                  'uq_store_shift_register_active'),
    TABLE_DECLARATION: ('uq_store_shift_declaration_start_amount',
                        'ix_store_shift_declaration_shift_type'),
    TABLE_DRAWER: ('uq_cash_drawer_session_open_shift',
                   'ix_cash_drawer_session_shift_status'),
}


def _has_table(conn, name):
    from meta.migrations._migration_schema import has_table
    return has_table(conn, name)


def _column_names(conn, table):
    from meta.migrations._migration_schema import table_columns
    return list(table_columns(conn, table))


def _index_names(conn, table):
    from meta.migrations._migration_schema import all_index_names
    return list(all_index_names(conn))


def _ddl_for(conn, ddl):
    if getattr(conn, 'is_pg_shim', False):
        return ddl.replace(
            'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
    return ddl


def migrate_conn(conn):
    for table in TABLE_ORDER:
        conn.execute(_ddl_for(conn, TABLE_SQLS[table]))
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE %d 张（含 %d 条索引）: %s'
          % (len(TABLE_ORDER), len(INDEX_SQLS), ', '.join(TABLE_ORDER)))
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v560] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v560] 开始: 零售 R1 门店与班次 6 表')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v560] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    if not _has_table(conn, TABLE_SHIFT):
        print('[v560 verify] [SKIP] %s 不存在（快照库走 schema 建表）' % TABLE_SHIFT)
        return True
    problems = []
    all_indexes = set(_index_names(conn, TABLE_SHIFT))
    for table in TABLE_ORDER:
        if not _has_table(conn, table):
            problems.append('缺表: %s' % table)
            continue
        columns = set(_column_names(conn, table))
        missing = [c for c in REQUIRED_COLUMNS[table] if c not in columns]
        if missing:
            problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
        miss_idx = [i for i in REQUIRED_INDEXES[table] if i not in all_indexes]
        if miss_idx:
            problems.append('%s 缺索引: %s' % (table, ', '.join(miss_idx)))
    if problems:
        print('[v560 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v560 verify] OK: 6 张表 / 列 / 关键索引')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    for table in reversed(TABLE_ORDER):
        conn.execute('DROP TABLE IF EXISTS %s' % table)
    return True


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v560 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v560 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback
