# -*- coding: utf-8 -*-
"""v537 —— HCM 工资项字典（payroll_items）+ 分类 / 金额口径枚举 + 13 条种子。

依据:
  docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.3（工资项字典）/ §3.1（常量收敛）
  · code = 外部薪资系统工资项编码（外码）；source_item_code = 考勤输入项内部码；
  · calc_type 三值 FIXED / INPUT / COMPUTED 与导出服务历史三类金额规则逐一对应；
  · 唯一 ux_payroll_item_code(tenant_id, code)、ux_payroll_item_source(tenant_id, source_item_code)。

种子口径（13 条，code == source_item_code）:
  · FIXED：夜班津贴 / 班次津贴 / 全勤 / 迟到扣款
  · COMPUTED：计件金额 / 计件补发 / 计件加班加成
  · INPUT：其余（出勤工时 / 三类加班 / 带薪假 / 无薪假）
  · 已有 (tenant_id, code) 行不覆盖（尊重租户改码），打印 [SKIP]。

不在本迁移: 导出映射（属 payroll_export_profile，T5）；菜单 / BO 注册（HCM 统一 skip_auto_menu）。

幂等: CREATE TABLE / INDEX IF NOT EXISTS；枚举按业务键判重；种子按 (tenant_id, code) 判重。
回滚: DROP TABLE（索引随表删）+ 删除本迁移枚举值与枚举类型 + 删除 seed 行。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v537__hcm_payroll_item'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
TENANT_ID = 1

TABLE = 'payroll_items'

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: payroll_item.yaml）
TABLE_SQL = """CREATE TABLE IF NOT EXISTS payroll_items (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    category VARCHAR(16) NOT NULL DEFAULT 'EARNING' CHECK (category IN ('EARNING', 'DEDUCTION', 'EMPLOYER_COST', 'STATISTIC')),
    source_item_code VARCHAR(64),
    unit VARCHAR(16) CHECK (unit IN ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')),
    calc_type VARCHAR(16) NOT NULL DEFAULT 'INPUT' CHECK (calc_type IN ('FIXED', 'INPUT', 'COMPUTED')),
    is_taxable INTEGER NOT NULL DEFAULT 1,
    is_si_base INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 100,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)"""

INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_item_code '
    'ON payroll_items(tenant_id, code)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_item_source '
    'ON payroll_items(tenant_id, source_item_code)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_item_category '
    'ON payroll_items(category, status)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_items_name '
    'ON payroll_items(name)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_items_sort_order '
    'ON payroll_items(sort_order)',
    'CREATE INDEX IF NOT EXISTS idx_payroll_items_tenant '
    'ON payroll_items(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_items_uid '
    'ON payroll_items(uid)',
)

REQUIRED_COLUMNS = (
    'code', 'name', 'category', 'source_item_code', 'unit', 'calc_type',
    'is_taxable', 'is_si_base', 'sort_order', 'status',
    'created_at', 'updated_at', 'tenant_id', 'uid',
)

REQUIRED_INDEXES = (
    'ux_payroll_item_code',
    'ux_payroll_item_source',
    'idx_payroll_item_category',
)

# 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
NEW_ENUMS = (
    ('payroll_item_category', '工资项分类', (
        ('EARNING', '收入项', 'EARNING'),
        ('DEDUCTION', '扣减项', 'DEDUCTION'),
        ('EMPLOYER_COST', '雇主成本', 'EMPLOYER_COST'),
        ('STATISTIC', '统计项', 'STATISTIC'),
    )),
    ('payroll_item_calc_type', '工资项金额口径', (
        ('FIXED', '固定金额', 'FIXED'),
        ('INPUT', '仅数量', 'INPUT'),
        ('COMPUTED', '服务计算', 'COMPUTED'),
    )),
)

# 种子: (code, name, category, unit, calc_type, is_taxable, is_si_base, sort_order)
SEEDS = (
    ('ATT_WORK_MINUTES', '出勤工时', 'EARNING', 'MINUTE', 'INPUT', 1, 1, 10),
    ('ATT_OT_WEEKDAY', '工作日加班', 'EARNING', 'MINUTE', 'INPUT', 1, 1, 20),
    ('ATT_OT_REST_DAY', '休息日加班', 'EARNING', 'MINUTE', 'INPUT', 1, 1, 30),
    ('ATT_OT_HOLIDAY', '法定节假日加班', 'EARNING', 'MINUTE', 'INPUT', 1, 1, 40),
    ('ATT_NIGHT_SHIFT_ALLOWANCE', '夜班津贴', 'EARNING', 'AMOUNT', 'FIXED', 1, 1, 50),
    ('ATT_SHIFT_ALLOWANCE', '班次津贴', 'EARNING', 'AMOUNT', 'FIXED', 1, 1, 60),
    ('ATT_FULL_ATTENDANCE', '全勤奖', 'EARNING', 'AMOUNT', 'FIXED', 1, 1, 70),
    ('LEAVE_PAID_DAYS', '带薪假天数', 'EARNING', 'DAY', 'INPUT', 1, 1, 80),
    ('LEAVE_UNPAID_DAYS', '无薪假天数', 'STATISTIC', 'DAY', 'INPUT', 0, 0, 90),
    ('LATE_DEDUCTION', '迟到扣款', 'DEDUCTION', 'AMOUNT', 'FIXED', 0, 0, 100),
    ('ATT_PIECE_RATE_AMOUNT', '计件金额', 'EARNING', 'AMOUNT', 'COMPUTED', 1, 1, 110),
    ('ATT_PIECE_RATE_RETRO', '计件补发', 'EARNING', 'AMOUNT', 'COMPUTED', 1, 1, 120),
    ('ATT_PIECE_OT_PREMIUM', '计件加班加成', 'EARNING', 'AMOUNT', 'COMPUTED', 1, 1, 130),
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


def _do_seeds(conn):
    inserted = 0
    for (code, name, category, unit, calc_type,
         is_taxable, is_si_base, sort_order) in SEEDS:
        if conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id=? AND code=?'
                % TABLE, (TENANT_ID, code)).fetchone():
            print('  - [SKIP] 工资项 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, category, source_item_code, unit, calc_type, '
            'is_taxable, is_si_base, sort_order, status, tenant_id, created_at, updated_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, datetime('now'), datetime('now'))"
            % TABLE,
            (code, name, category, code, unit, calc_type,
             is_taxable, is_si_base, sort_order, TENANT_ID))
        inserted += 1
    print('  + INSERT 工资项种子 %d 条' % inserted)


def _do_table(conn):
    conn.execute(TABLE_SQL)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE %s（含 %d 条索引）' % (TABLE, len(INDEX_SQLS)))


def migrate_conn(conn):
    """在已打开连接上建表 + 播种（内存库 / 测试用；事务由调用方控制）。"""
    _do_table(conn)
    _do_enums(conn)
    _do_seeds(conn)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v537] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v537] 开始: 工资项字典 + 分类 / 金额口径枚举 + 13 条种子')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v537] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not _has_table(conn, TABLE):
            print('[v537 verify] [SKIP] %s 不存在（快照库走 schema 建表）' % TABLE)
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

        for enum_type_id, _, values in NEW_ENUMS:
            if not _has_table(conn, ENUM_TYPE_TABLE):
                break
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
            'SELECT source_item_code, calc_type FROM %s WHERE tenant_id=?' % TABLE,
            (TENANT_ID,)).fetchall()
        existing = {row[0]: row[1] for row in rows}
        miss_seed = [s[0] for s in SEEDS if s[0] not in existing]
        if miss_seed:
            problems.append('缺种子: %s' % ', '.join(miss_seed))
        mismatch = [s[0] for s in SEEDS
                    if existing.get(s[0]) and existing[s[0]] != s[4]]
        if mismatch:
            problems.append('种子 calc_type 漂移: %s' % ', '.join(mismatch))

        if problems:
            print('[v537 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v537 verify] OK: %s 列 / 索引 / 枚举 / 13 条种子' % TABLE)
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v537 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, TABLE):
            conn.execute('DROP TABLE IF EXISTS %s' % TABLE)
            print('  - DROP TABLE %s' % TABLE)
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                             (enum_type_id,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
        conn.commit()
        print('[v537 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback