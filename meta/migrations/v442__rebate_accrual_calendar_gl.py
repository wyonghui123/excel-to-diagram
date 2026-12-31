# -*- coding: utf-8 -*-
"""[v442 2026-12-03] 返利应计日历 + 应计总账开关（F-6 / F-1）

依据:
  docs/superpowers/plans/2026-12-02-rebate-domain-execution-plan.md §9.5 / §9.6
  meta/schemas/rebate_accrual_calendar.yaml
  meta/schemas/rebate_accrual.yaml（accrual_type=reversal / reversal_of_accrual_id）

范围:
  1. 新表 rebate_accrual_calendars（按合同 accrual_frequency 生成的期间行）；
  2. rebate_accrual 增列 reversal_of_accrual_id，并把 accrual_type 的
     CHECK 约束扩展为包含 reversal —— SQLite 无法原地修改 CHECK，故重建表；
  3. 枚举类型 rebate_accrual_calendar_status / rebate_settlement_approval_status
     / rebate_tax_source（后两者补齐 LINT-2 的 value_help 来源）；
     枚举 rebate_accrual_type 追加 reversal；
  4. 控制参数：finance_rebate_posting_enabled（bool，默认 0）、
     rebate_accrual_expense_account_id / rebate_accrual_payable_account_id（ref，默认空）。

口径:
  · 列结构以 `meta/schemas/generated_schema.sql` 为准（本迁移与其保持一致）；
  · 过账开关默认关闭，关闭时不生成 gl_batch_id / 分录；
  · 科目缺失不阻断台账，仅告警 REBATE_GL_ACCOUNT_MISSING。

幂等: 表 / 列 / 索引 / 枚举 / 参数均先查后用；表重建仅在缺列或 CHECK 缺 reversal 时执行。
回滚: 删除新增枚举值 / 枚举类型 / 参数定义 / 日历表；reversal 列与 CHECK 保留（向后兼容）。
"""
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table, index_names, set_sqlite_foreign_keys, table_columns, table_sql,
)

CALENDAR_TABLE = 'rebate_accrual_calendars'

CALENDAR_DDL = """
CREATE TABLE IF NOT EXISTS rebate_accrual_calendars (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    contract_version INTEGER NOT NULL,
    period_code VARCHAR(16) NOT NULL,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    execution_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'accrued', 'skipped', 'error')),
    accrual_id INTEGER,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id),
    FOREIGN KEY (accrual_id) REFERENCES rebate_accrual(id)
)
"""

CALENDAR_INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_accrual_calendar_contract_period '
    'ON rebate_accrual_calendars(tenant_id, contract_id, period_code)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_calendar_status_exec '
    'ON rebate_accrual_calendars(status, execution_date)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_calendar_accrual '
    'ON rebate_accrual_calendars(accrual_id)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_calendars_tenant '
    'ON rebate_accrual_calendars(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_accrual_calendars_uid '
    'ON rebate_accrual_calendars(uid)',
)

# 重建目标：与 generated_schema.sql 中 rebate_accrual 完全一致
ACCRUAL_DDL = """
CREATE TABLE IF NOT EXISTS rebate_accrual_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    contract_version INTEGER NOT NULL,
    period VARCHAR(16) NOT NULL,
    accrual_type VARCHAR(16) NOT NULL
        CHECK (accrual_type IN ('periodic', 'delta', 'manual', 'initial', 'reversal')),
    amount REAL NOT NULL,
    currency VARCHAR(8) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'posted', 'reversed', 'cancelled')),
    posted_at DATETIME,
    reversed_at DATETIME,
    gl_batch_id VARCHAR(64),
    reversal_of_accrual_id INTEGER,
    settlement_id INTEGER,
    fact_hash VARCHAR(64) NOT NULL,
    manual_reason TEXT,
    manual_by VARCHAR(64),
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id),
    FOREIGN KEY (settlement_id) REFERENCES rebate_settlement(id)
)
"""

ACCRUAL_INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_accrual_idempotent '
    'ON rebate_accrual(tenant_id, contract_id, period, accrual_type, contract_version)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_contract_status '
    'ON rebate_accrual(contract_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_settlement '
    'ON rebate_accrual(settlement_id)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_fact_hash '
    'ON rebate_accrual(fact_hash)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_reversal_of '
    'ON rebate_accrual(reversal_of_accrual_id)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_tenant '
    'ON rebate_accrual(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_accrual_uid '
    'ON rebate_accrual(uid)',
)

NEW_ENUM_TYPES = (
    ('rebate_accrual_calendar_status', '返利应计日历状态', '应计日历行的执行状态',
     (('open', '待计提', 'Open'),
      ('accrued', '已计提', 'Accrued'),
      ('skipped', '已跳过', 'Skipped'),
      ('error', '异常', 'Error'))),
    ('rebate_settlement_approval_status', '返利结算审批状态', '结算单审批状态',
     (('not_required', '免审批', 'Not Required'),
      ('pending', '待审批', 'Pending'),
      ('approved', '已审批', 'Approved'),
      ('rejected', '已驳回', 'Rejected'))),
    ('rebate_tax_source', '返利税码来源', '结算行税码取值来源',
     (('invoice_line', '原发票行', 'Invoice Line'),
      ('contract', '合同默认', 'Contract'),
      ('manual', '手工', 'Manual'))),
)

EXTRA_ENUM_VALUES = (
    ('rebate_accrual_type', (
        ('reversal', '次期冲回', 'Reversal'),
    )),
)

PARAM_DOMAIN = 'billing'
PARAM_TARGET_BO = 'rebate_accrual'
PARAM_DEFS = (
    ('finance_rebate_posting_enabled', '返利应计过账总开关', 'bool', '0',
     '默认 0：关闭总账过账（不生成批次号与分录）'),
    ('rebate_accrual_expense_account_id', '返利应计费用科目', 'ref', None,
     '应计计提借方科目 id；缺失时告警 REBATE_GL_ACCOUNT_MISSING，不阻断台账'),
    ('rebate_accrual_payable_account_id', '返利应计应付科目', 'ref', None,
     '应计计提贷方科目 id；缺失时告警 REBATE_GL_ACCOUNT_MISSING，不阻断台账'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return has_table(conn, name)


def _columns(conn: sqlite3.Connection, table: str) -> list:
    if not _table_exists(conn, table):
        return []
    return list(table_columns(conn, table))


def _table_sql(conn: sqlite3.Connection, table: str) -> str:
    return table_sql(conn, table)


def _index_def(conn: sqlite3.Connection, name: str) -> str:
    if getattr(conn, 'is_pg_shim', False):
        row = conn.execute(
            'SELECT indexdef FROM pg_indexes WHERE indexname = ?', (name,)
        ).fetchone()
        return (row[0] or '') if row else ''
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone()
    return (row[0] or '') if row else ''


def _do_calendar(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, CALENDAR_TABLE):
        print('  - [SKIP] 表 {0} 已存在'.format(CALENDAR_TABLE))
        # 兼容早期版本建出的表：缺 tenant_id 会让租户过滤查询直接报 no such column
        columns = set(_columns(conn, CALENDAR_TABLE))
        for column, ddl in (('tenant_id', 'INTEGER NOT NULL DEFAULT 1'),
                            ('uid', 'TEXT(40)')):
            if column not in columns:
                conn.execute('ALTER TABLE {0} ADD COLUMN {1} {2}'.format(
                    CALENDAR_TABLE, column, ddl))
                print('  - [ALTER] {0} 补列 {1}'.format(CALENDAR_TABLE, column))
    else:
        conn.execute(CALENDAR_DDL)
        print('  - [CREATE] 表 {0}'.format(CALENDAR_TABLE))
    # 早期版本建出的唯一索引不含 tenant_id；同名 IF NOT EXISTS 不会更新定义
    legacy_sql = _index_def(conn, 'uidx_rebate_accrual_calendar_contract_period')
    if legacy_sql and 'tenant_id' not in legacy_sql:
        conn.execute('DROP INDEX uidx_rebate_accrual_calendar_contract_period')
        print('  - [REBUILD] 唯一索引补 tenant_id')
    for sql in CALENDAR_INDEXES:
        conn.execute(sql)


def _needs_accrual_rebuild(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, 'rebate_accrual'):
        return True
    if 'reversal_of_accrual_id' not in _columns(conn, 'rebate_accrual'):
        return True
    return "'reversal'" not in _table_sql(conn, 'rebate_accrual')


def _do_accrual_rebuild(conn: sqlite3.Connection) -> None:
    if not _needs_accrual_rebuild(conn):
        print('  - [SKIP] rebate_accrual 已含 reversal 列与约束')
        return

    old_columns = _columns(conn, 'rebate_accrual')
    conn.execute('DROP TABLE IF EXISTS rebate_accrual_new')
    conn.execute(ACCRUAL_DDL)
    new_columns = _columns(conn, 'rebate_accrual_new')
    shared = [c for c in old_columns if c in new_columns]
    if shared:
        names = ', '.join(shared)
        conn.execute(
            'INSERT INTO rebate_accrual_new ({0}) SELECT {0} FROM rebate_accrual'
            .format(names))
    conn.execute('DROP TABLE rebate_accrual')
    conn.execute('ALTER TABLE rebate_accrual_new RENAME TO rebate_accrual')
    for sql in ACCRUAL_INDEXES:
        conn.execute(sql)
    print('  - [REBUILD] rebate_accrual（补 reversal_of_accrual_id / CHECK）')


def _do_enums(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return

    for type_id, type_name, description, values in NEW_ENUM_TYPES:
        if conn.execute('SELECT 1 FROM enum_types WHERE id=?', (type_id,)).fetchone():
            print('  - [SKIP] 枚举类型 {0} 已存在'.format(type_id))
        else:
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                "dimension_schema, description, created_at) "
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (type_id, type_name, description))
            print('  - [CREATE] 枚举类型 {0}'.format(type_id))
        for sort_order, (code, value_name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (type_id, code, value_name, name_en, sort_order))
            print('    - [CREATE] 枚举值 {0}.{1}'.format(type_id, code))

    for type_id, values in EXTRA_ENUM_VALUES:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (type_id,)).fetchone():
            print('  - [SKIP] 枚举类型 {0} 不存在，跳过值扩展'.format(type_id))
            continue
        max_sort = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM enum_values WHERE enum_type_id=?',
            (type_id,)).fetchone()[0]
        for offset, (code, value_name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code)).fetchone():
                print('  - [SKIP] 枚举值 {0}.{1} 已存在'.format(type_id, code))
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (type_id, code, value_name, name_en, max_sort + offset))
            print('  - [CREATE] 枚举值 {0}.{1}'.format(type_id, code))


def _do_params(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'control_parameter_defs'):
        print('  - [SKIP] control_parameter_defs 不存在')
        return
    for code, name, value_type, default_value, description in PARAM_DEFS:
        if conn.execute(
                'SELECT 1 FROM control_parameter_defs WHERE code=?', (code,)
        ).fetchone():
            print('  - [SKIP] 参数定义 {0} 已存在'.format(code))
            continue
        conn.execute(
            'INSERT INTO control_parameter_defs '
            '(code, name, domain, value_type, target_bo, default_value, '
            ' status, description, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, datetime('now'))",
            (code, name, PARAM_DOMAIN, value_type, PARAM_TARGET_BO,
             default_value, description))
        print('  - [CREATE] 参数定义 {0}={1}'.format(code, default_value))


def migrate_conn(conn) -> bool:
    print('[v442] 开始: 返利应计日历 + 应计总账开关')
    # 重建 rebate_accrual 需要临时关闭外键（日历表 FK 指向它）。
    set_sqlite_foreign_keys(conn, False)
    _do_calendar(conn)
    _do_accrual_rebuild(conn)
    _do_enums(conn)
    _do_params(conn)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v442] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v442] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v442] 失败: {0}'.format(e))
        raise
    finally:
        try:
            conn.execute('PRAGMA foreign_keys=ON')
        except sqlite3.Error:
            pass
        conn.close()


def verify_conn(conn) -> bool:
    ok = True
    if not _table_exists(conn, CALENDAR_TABLE):
        print('[v442 verify] FAIL: 缺表 {0}'.format(CALENDAR_TABLE))
        ok = False
    else:
        columns = set(_columns(conn, CALENDAR_TABLE))
        for column in ('contract_id', 'contract_version', 'period_code',
                       'period_start', 'period_end', 'execution_date',
                       'status', 'accrual_id', 'tenant_id', 'uid'):
            if column not in columns:
                print('[v442 verify] FAIL: {0} 缺列 {1}'.format(
                    CALENDAR_TABLE, column))
                ok = False
        indexes = set(index_names(conn, CALENDAR_TABLE))
        for index in ('uidx_rebate_accrual_calendar_contract_period',
                      'idx_rebate_accrual_calendars_tenant',
                      'ux_rebate_accrual_calendars_uid'):
            if index not in indexes:
                print('[v442 verify] FAIL: 缺索引 {0}'.format(index))
                ok = False

    if 'reversal_of_accrual_id' not in _columns(conn, 'rebate_accrual'):
        print('[v442 verify] FAIL: rebate_accrual 缺列 reversal_of_accrual_id')
        ok = False
    if "'reversal'" not in _table_sql(conn, 'rebate_accrual'):
        print('[v442 verify] FAIL: rebate_accrual.accrual_type 约束缺 reversal')
        ok = False

    if _table_exists(conn, 'enum_types'):
        for type_id, _name, _desc, values in NEW_ENUM_TYPES:
            for code, _value_name, _name_en in values:
                if not conn.execute(
                        'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                        (type_id, code)).fetchone():
                    print('[v442 verify] FAIL: 缺枚举值 {0}.{1}'.format(
                        type_id, code))
                    ok = False
        for type_id, values in EXTRA_ENUM_VALUES:
            for code, _value_name, _name_en in values:
                if not conn.execute(
                        'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                        (type_id, code)).fetchone():
                    print('[v442 verify] FAIL: 缺枚举值 {0}.{1}'.format(
                        type_id, code))
                    ok = False

    if _table_exists(conn, 'control_parameter_defs'):
        for code, *_rest in PARAM_DEFS:
            if not conn.execute(
                    'SELECT 1 FROM control_parameter_defs WHERE code=?',
                    (code,)).fetchone():
                print('[v442 verify] FAIL: 缺参数定义 {0}'.format(code))
                ok = False
    else:
        print('[v442 verify] FAIL: 缺 control_parameter_defs 表')
        ok = False

    if ok:
        print('[v442 verify] OK')
    return ok


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v442 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()