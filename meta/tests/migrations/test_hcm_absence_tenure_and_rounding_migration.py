# ALLOW_SQLITE_SYNTAX: 迁移测试夹具经 new_compat_conn 翻译（AUTOINCREMENT 由兼容层改写为 PG IDENTITY），
# 兼容层翻译 sqlite_master/PRAGMA，双后端（SQLite/PG）均已验证。
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v515：假勤应计工龄口径 + 取整口径（H12 / H13）。"""

from meta.migrations import v515__hcm_absence_tenure_and_rounding as v515
from meta.tests import test_db_support as _tds

DDL = (
    """CREATE TABLE IF NOT EXISTS employees (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name      VARCHAR(128),
    hire_date DATE)""",
    """CREATE TABLE IF NOT EXISTS absence_accrual_rules (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name      VARCHAR(128),
    frequency VARCHAR(16),
    amount    REAL)""",
    """CREATE TABLE IF NOT EXISTS enum_types (
    id               TEXT PRIMARY KEY,
    name             TEXT,
    category         TEXT,
    mutability       TEXT,
    dimension_schema TEXT,
    description      TEXT,
    created_at       TEXT)""",
    """CREATE TABLE IF NOT EXISTS enum_values (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id TEXT    NOT NULL,
    code         TEXT    NOT NULL,
    name         TEXT,
    name_en      TEXT,
    sort_order   INTEGER,
    is_active    INTEGER NOT NULL DEFAULT 1,
    is_system    INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT)""",
)


def _make_db(tmp_path):
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        conn.execute(ddl)
    conn.execute("INSERT INTO employees (id, tenant_id, hire_date) "
                 "VALUES (100, 1, '2020-01-01')")
    conn.execute("INSERT INTO absence_accrual_rules (id, tenant_id, frequency, amount) "
                 "VALUES (200, 1, 'MONTHLY', 1.5)")
    conn.commit()
    return conn


def _columns(conn, table):
    return [row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)]


def _enum_codes(conn, enum_type_id):
    return [row[0] for row in conn.execute(
        'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
        (enum_type_id,))]


def test_adds_columns_with_defaults_keeping_existing_rows(tmp_path):
    conn = _make_db(tmp_path)
    assert v515.migrate_conn(conn) is True

    assert 'work_start_date' in _columns(conn, 'employees')
    assert {'tenure_source', 'rounding'} <= set(_columns(conn, 'absence_accrual_rules'))

    # 存量行取默认值 ⇒ 升级前后算法口径不变；work_start_date 不回填（真源在 HR 主数据）
    assert conn.execute('SELECT work_start_date FROM employees WHERE id=100').fetchone() == (None,)
    assert conn.execute(
        'SELECT tenure_source, rounding FROM absence_accrual_rules WHERE id=200'
    ).fetchone() == ('SENIORITY', 'NONE')
    assert v515.verify_conn(conn) is True


def test_seeds_tenure_and_rounding_enums(tmp_path):
    conn = _make_db(tmp_path)
    assert v515.migrate_conn(conn) is True

    assert _enum_codes(conn, 'absence_tenure_source') == ['SENIORITY', 'WORK_YEARS']
    assert _enum_codes(conn, 'absence_rounding') == ['NONE', 'HALF_DAY', 'FULL_DAY']


def test_idempotent(tmp_path):
    conn = _make_db(tmp_path)
    assert v515.migrate_conn(conn) is True
    assert v515.migrate_conn(conn) is True

    assert _columns(conn, 'employees').count('work_start_date') == 1
    assert _enum_codes(conn, 'absence_rounding') == ['NONE', 'HALF_DAY', 'FULL_DAY']
    assert v515.verify_conn(conn) is True


def test_verify_detects_missing_columns(tmp_path):
    conn = _make_db(tmp_path)
    assert v515.verify_conn(conn) is False


def test_verify_detects_missing_enum_value(tmp_path):
    conn = _make_db(tmp_path)
    assert v515.migrate_conn(conn) is True

    conn.execute("DELETE FROM enum_values WHERE enum_type_id='absence_rounding' "
                 "AND code='FULL_DAY'")
    conn.commit()

    assert v515.verify_conn(conn) is False


def test_missing_tables_are_skipped(tmp_path):
    """表不存在时 [SKIP] 而不是报错；枚举仍按需注册。"""
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    conn.execute(DDL[2])
    conn.execute(DDL[3])
    conn.commit()

    assert v515.migrate_conn(conn) is True
    assert v515.verify_conn(conn) is True
