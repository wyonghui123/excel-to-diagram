# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v515：假勤应计工龄口径 + 取整口径（H12 / H13）。"""

import sqlite3

from meta.migrations import v515__hcm_absence_tenure_and_rounding as v515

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
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            conn.execute(ddl)
        conn.execute("INSERT INTO employees (id, tenant_id, hire_date) "
                     "VALUES (100, 1, '2020-01-01')")
        conn.execute("INSERT INTO absence_accrual_rules (id, tenant_id, frequency, amount) "
                     "VALUES (200, 1, 'MONTHLY', 1.5)")
        conn.commit()
    finally:
        conn.close()
    return db_path


def _columns(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)]
    finally:
        conn.close()


def _enum_codes(db_path, enum_type_id):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[0] for row in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
            (enum_type_id,))]
    finally:
        conn.close()


def test_adds_columns_with_defaults_keeping_existing_rows(tmp_path):
    db_path = _make_db(tmp_path)
    assert v515.migrate(str(db_path)) is True

    assert 'work_start_date' in _columns(db_path, 'employees')
    assert {'tenure_source', 'rounding'} <= set(_columns(db_path, 'absence_accrual_rules'))

    conn = sqlite3.connect(str(db_path))
    try:
        # 存量行取默认值 ⇒ 升级前后算法口径不变；work_start_date 不回填（真源在 HR 主数据）
        assert conn.execute('SELECT work_start_date FROM employees WHERE id=100').fetchone() == (None,)
        assert conn.execute(
            'SELECT tenure_source, rounding FROM absence_accrual_rules WHERE id=200'
        ).fetchone() == ('SENIORITY', 'NONE')
    finally:
        conn.close()
    assert v515.verify(str(db_path)) is True


def test_seeds_tenure_and_rounding_enums(tmp_path):
    db_path = _make_db(tmp_path)
    assert v515.migrate(str(db_path)) is True

    assert _enum_codes(db_path, 'absence_tenure_source') == ['SENIORITY', 'WORK_YEARS']
    assert _enum_codes(db_path, 'absence_rounding') == ['NONE', 'HALF_DAY', 'FULL_DAY']


def test_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v515.migrate(str(db_path)) is True
    assert v515.migrate(str(db_path)) is True

    assert _columns(db_path, 'employees').count('work_start_date') == 1
    assert _enum_codes(db_path, 'absence_rounding') == ['NONE', 'HALF_DAY', 'FULL_DAY']
    assert v515.verify(str(db_path)) is True


def test_verify_detects_missing_columns(tmp_path):
    db_path = _make_db(tmp_path)
    assert v515.verify(str(db_path)) is False


def test_verify_detects_missing_enum_value(tmp_path):
    db_path = _make_db(tmp_path)
    assert v515.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("DELETE FROM enum_values WHERE enum_type_id='absence_rounding' "
                     "AND code='FULL_DAY'")
        conn.commit()
    finally:
        conn.close()

    assert v515.verify(str(db_path)) is False


def test_missing_tables_are_skipped(tmp_path):
    """表不存在时 [SKIP] 而不是报错；枚举仍按需注册。"""
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(DDL[2])
        conn.execute(DDL[3])
        conn.commit()
    finally:
        conn.close()

    assert v515.migrate(str(db_path)) is True
    assert v515.verify(str(db_path)) is True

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
