# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写枚举 / 工资项 / 考勤明细最小 DDL。
"""v545：福利 14 表 + 17 组枚举 + 工资项编码扩 4 值 + is_pre_tax（含 item_code 整表重建）。"""

import sqlite3

from meta.migrations import v545__hcm_benefits_p0 as v545

DDL = [
    # 枚举字典（v537 之前的平台口径，本迁移只 INSERT 行）
    'CREATE TABLE enum_types ('
    'id VARCHAR(64) PRIMARY KEY, name VARCHAR(100) NOT NULL, '
    "category VARCHAR(32) NOT NULL DEFAULT 'business', "
    "mutability VARCHAR(16) DEFAULT 'extensible', dimension_schema TEXT, "
    'description TEXT, created_at DATETIME)',
    'CREATE TABLE enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id VARCHAR(64) NOT NULL, '
    'code VARCHAR(64) NOT NULL, name VARCHAR(100) NOT NULL, name_en VARCHAR(100), '
    'sort_order INTEGER NOT NULL DEFAULT 0, is_active INTEGER NOT NULL DEFAULT 1, '
    'is_system INTEGER NOT NULL DEFAULT 0, created_at DATETIME)',
    # 工资项字典（存量口径：无 is_pre_tax 列；其余列与 payroll_items.yaml 对齐，
    # 供 T8 福利工资项种子写入）
    'CREATE TABLE payroll_items ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(64) NOT NULL, '
    'name VARCHAR(200) NOT NULL, '
    "category VARCHAR(16) NOT NULL DEFAULT 'EARNING', "
    'source_item_code VARCHAR(64), unit VARCHAR(16), '
    "calc_type VARCHAR(16) NOT NULL DEFAULT 'INPUT', "
    'is_taxable INTEGER NOT NULL DEFAULT 1, is_si_base INTEGER NOT NULL DEFAULT 0, '
    'sort_order INTEGER NOT NULL DEFAULT 100, '
    "status VARCHAR(16) NOT NULL DEFAULT 'active', "
    'created_at DATETIME, updated_at DATETIME, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE UNIQUE INDEX ux_payroll_item_code ON payroll_items(tenant_id, code)',
    # 考勤薪资明细（v542 之后口径：item_code CHECK 含 13 个编码）
    'CREATE TABLE attendance_payroll_input_lines ('
    'created_by VARCHAR(200), updated_by VARCHAR(200), '
    'id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'batch_id INTEGER NOT NULL, employee_id INTEGER NOT NULL, '
    'item_code VARCHAR(32) NOT NULL CHECK (item_code IN ('
    "'ATT_WORK_MINUTES', 'ATT_OT_WEEKDAY', 'ATT_OT_REST_DAY', 'ATT_OT_HOLIDAY', "
    "'ATT_NIGHT_SHIFT_ALLOWANCE', 'ATT_SHIFT_ALLOWANCE', 'ATT_FULL_ATTENDANCE', "
    "'LEAVE_PAID_DAYS', 'LEAVE_UNPAID_DAYS', 'LATE_DEDUCTION', "
    "'ATT_PIECE_RATE_AMOUNT', 'ATT_PIECE_OT_PREMIUM', 'ATT_PIECE_RATE_RETRO')), "
    'quantity REAL NOT NULL DEFAULT 0, '
    "unit VARCHAR(16) NOT NULL CHECK (unit IN ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')), "
    'amount REAL, source_type VARCHAR(32), source_id INTEGER, org_id INTEGER, '
    'created_at DATETIME, updated_at DATETIME, '
    'tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT(40))',
    'CREATE INDEX idx_payroll_lines_batch '
    'ON attendance_payroll_input_lines (tenant_id, batch_id)',
]


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            conn.execute(ddl)
        conn.execute(
            "INSERT INTO enum_types (id, name) VALUES ('payroll_item_code', '工资项编码')")
        conn.execute(
            "INSERT INTO payroll_items (code, name, tenant_id) VALUES ('ATT_WORK_MINUTES', '出勤工时', 1)")
        conn.execute(
            'INSERT INTO attendance_payroll_input_lines '
            '(batch_id, employee_id, item_code, quantity, unit, amount, tenant_id) '
            "VALUES (1, 1001, 'ATT_PIECE_OT_PREMIUM', 10, 'AMOUNT', 40.0, 1)")
        conn.commit()
    finally:
        conn.close()
    return db_path


def _rows(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _exec(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def _table_names(db_path):
    return {row[0] for row in _rows(
        db_path, "SELECT name FROM sqlite_master WHERE type='table'")}


def _line_ddl(db_path):
    rows = _rows(db_path,
                 "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                 (v545.INPUT_LINE_TABLE,))
    return rows[0][0] if rows else ''


def test_建14张福利表并verify通过(tmp_path):
    db_path = _make_db(tmp_path)
    assert v545.migrate(db_path) is True
    tables = _table_names(db_path)
    missing = [name for name, _ddl, _idx in v545.TABLES if name not in tables]
    assert missing == [], '缺表: %s' % missing
    assert len(v545.TABLES) == 14
    assert v545.verify(db_path) is True


def test_每张表索引齐备(tmp_path):
    db_path = _make_db(tmp_path)
    assert v545.migrate(db_path) is True
    for table, _ddl, _index_sqls in v545.TABLES:
        names = {row[1] for row in _rows(
            db_path, 'PRAGMA index_list("%s")' % table)}
        missing = [name for name in v545.REQUIRED_INDEXES[table] if name not in names]
        assert missing == [], '%s 缺索引: %s' % (table, missing)


def test_17组枚举齐备(tmp_path):
    db_path = _make_db(tmp_path)
    assert v545.migrate(db_path) is True
    assert len(v545.NEW_ENUMS) == 17
    for enum_type_id, _name, values in v545.NEW_ENUMS:
        assert _rows(db_path, 'SELECT id FROM enum_types WHERE id=?', (enum_type_id,)) != [], \
            '缺枚举类型 %s' % enum_type_id
        codes = {row[0] for row in _rows(
            db_path, 'SELECT code FROM enum_values WHERE enum_type_id=?', (enum_type_id,))}
        missing = [code for code, _label, _en in values if code not in codes]
        assert missing == [], '%s 缺值: %s' % (enum_type_id, missing)


def test_工资项编码字典扩4值(tmp_path):
    db_path = _make_db(tmp_path)
    assert v545.migrate(db_path) is True
    codes = {row[0] for row in _rows(
        db_path, 'SELECT code FROM enum_values WHERE enum_type_id=?',
        (v545.PAYROLL_ITEM_CODE_ENUM,))}
    for code, _name in v545.PAYROLL_ITEM_CODE_EXTRA:
        assert code in codes, '缺工资项编码 %s' % code


def test_item_code扩到17值且存量行保留(tmp_path):
    db_path = _make_db(tmp_path)
    before = _rows(db_path, 'SELECT id FROM attendance_payroll_input_lines')
    assert v545.migrate(db_path) is True

    ddl = _line_ddl(db_path)
    missing = [code for code in v545.INPUT_LINE_ITEM_CODES if "'%s'" % code not in ddl]
    assert missing == [], 'CHECK 缺值: %s' % missing
    assert "'LEAVE_UNPAID_DAYS'" in ddl

    after = _rows(db_path, 'SELECT id FROM attendance_payroll_input_lines')
    assert len(after) == len(before) == 1, '重建表不得丢存量明细'
    # 新编码可写入
    _exec(db_path,
          'INSERT INTO attendance_payroll_input_lines '
          '(batch_id, employee_id, item_code, quantity, unit, amount, tenant_id) '
          "VALUES (1, 1001, 'BENEFIT_EE_PRE_TAX', 1, 'AMOUNT', 88.8, 1)")
    assert _rows(
        db_path,
        'SELECT amount FROM attendance_payroll_input_lines WHERE item_code=?',
        ('BENEFIT_EE_PRE_TAX',)) == [(88.8,)]


def test_is_pre_tax默认0(tmp_path):
    db_path = _make_db(tmp_path)
    assert v545.migrate(db_path) is True
    columns = {row[1] for row in _rows(db_path, 'PRAGMA table_info("payroll_items")')}
    assert 'is_pre_tax' in columns
    # 存量行取默认值 0；福利 4 项种子中只有 BENEFIT_EE_PRE_TAX = 1（S10 唯一判定源）
    flags = dict(_rows(db_path, 'SELECT code, is_pre_tax FROM payroll_items'))
    assert flags['ATT_WORK_MINUTES'] == 0
    assert flags['BENEFIT_EE_PRE_TAX'] == 1
    assert flags['BENEFIT_EE_POST_TAX'] == 0
    assert flags['BENEFIT_ER_COST'] == 0
    assert flags['BENEFIT_TAX_QUALIFIED'] == 0


def test_福利工资项种子四项口径(tmp_path):
    db_path = _make_db(tmp_path)
    assert v545.migrate(db_path) is True
    rows = {row[0]: row[1:] for row in _rows(
        db_path,
        'SELECT code, category, unit, calc_type, status, tenant_id '
        'FROM payroll_items WHERE code LIKE "BENEFIT_%"')}
    assert set(rows) == {seed[0] for seed in v545.PAYROLL_ITEM_SEEDS}
    assert rows['BENEFIT_EE_PRE_TAX'] == ('DEDUCTION', 'AMOUNT', 'FIXED', 'active', 1)
    assert rows['BENEFIT_EE_POST_TAX'][0] == 'DEDUCTION'
    assert rows['BENEFIT_ER_COST'][0] == 'EMPLOYER_COST'
    assert rows['BENEFIT_TAX_QUALIFIED'][0] == 'STATISTIC'


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v545.migrate(db_path) is True
    assert v545.migrate(db_path) is True
    assert v545.verify(db_path) is True
    assert len(_rows(db_path, 'SELECT id FROM attendance_payroll_input_lines')) == 1
    # 1 条存量 + 4 条福利种子，重复迁移不重复播种
    assert len(_rows(db_path, 'SELECT id FROM payroll_items')) == 1 + len(v545.PAYROLL_ITEM_SEEDS)
    for enum_type_id, _name, values in v545.NEW_ENUMS:
        assert len(_rows(db_path,
                         'SELECT code FROM enum_values WHERE enum_type_id=?',
                         (enum_type_id,))) == len(values)


def test_回滚再迁移(tmp_path):
    db_path = _make_db(tmp_path)
    assert v545.migrate(db_path) is True
    _exec(db_path,
          'INSERT INTO attendance_payroll_input_lines '
          '(batch_id, employee_id, item_code, quantity, unit, amount, tenant_id) '
          "VALUES (1, 1001, 'BENEFIT_ER_COST', 1, 'AMOUNT', 66.0, 1)")
    assert v545.rollback(db_path) is True

    tables = _table_names(db_path)
    assert [name for name, _ddl, _idx in v545.TABLES if name in tables] == []
    assert _rows(db_path, 'SELECT id FROM enum_types WHERE id=?',
                 ('benefit_enrollment_status',)) == []
    codes = {row[0] for row in _rows(
        db_path, 'SELECT code FROM enum_values WHERE enum_type_id=?',
        (v545.PAYROLL_ITEM_CODE_ENUM,))}
    assert 'BENEFIT_EE_PRE_TAX' not in codes
    assert _rows(db_path,
                 'SELECT id FROM attendance_payroll_input_lines WHERE item_code=?',
                 ('BENEFIT_ER_COST',)) == []
    assert len(_rows(db_path, 'SELECT id FROM attendance_payroll_input_lines')) == 1
    assert "'BENEFIT_EE_PRE_TAX'" not in _line_ddl(db_path)
    assert 'is_pre_tax' not in {
        row[1] for row in _rows(db_path, 'PRAGMA table_info("payroll_items")')}
    assert _rows(db_path, 'SELECT id FROM payroll_items WHERE code LIKE "BENEFIT_%"') == []
    assert len(_rows(db_path, 'SELECT id FROM payroll_items')) == 1

    assert v545.migrate(db_path) is True
    assert v545.verify(db_path) is True

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
