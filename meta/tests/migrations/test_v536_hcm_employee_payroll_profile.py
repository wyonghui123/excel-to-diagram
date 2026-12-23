# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写枚举 / 参数 / 权限表结构。
"""[B1-T1] v536 员工薪资关系迁移：建表 / 索引 / 枚举与参数播种 / 幂等 / 回滚。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.1 / §4
  · 迁移内 DDL 与 generated_schema.sql 逐字一致（旧库升级路径）
  · 月计薪天数只能落在控制参数里，禁止代码写死 21.75 / 174
"""

import sqlite3

import pytest

from meta.migrations import v536__hcm_employee_payroll_profile as v536


def _make_db(tmp_path, with_seed_tables=True):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('CREATE TABLE _anchor (id INTEGER PRIMARY KEY)')
        if with_seed_tables:
            conn.execute(
                'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, '
                'category TEXT, mutability TEXT, dimension_schema TEXT, '
                'description TEXT, created_at TEXT)')
            conn.execute(
                'CREATE TABLE enum_values (enum_type_id TEXT, code TEXT, name TEXT, '
                'name_en TEXT, sort_order INTEGER, is_active INTEGER, '
                'is_system INTEGER, created_at TEXT)')
            conn.execute(
                'CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY '
                'AUTOINCREMENT, code TEXT, name TEXT, domain TEXT, value_type TEXT, '
                'default_value TEXT, status TEXT, description TEXT, tenant_id INTEGER, '
                'created_at TEXT)')
            conn.execute(
                'CREATE TABLE permissions (code TEXT PRIMARY KEY, name TEXT, '
                'resource_type TEXT, action TEXT)')
        conn.commit()
    finally:
        conn.close()
    return db_path


def _q(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _has_table(db_path, table):
    return bool(_q(db_path,
                   "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                   (table,)))


def test_建表与索引落地(tmp_path):
    db_path = _make_db(tmp_path)
    assert v536.migrate(str(db_path)) is True

    columns = {row[1] for row in _q(db_path, 'PRAGMA table_info("employee_payroll_profiles")')}
    for name in v536.REQUIRED_COLUMNS:
        assert name in columns, name

    indexes = {row[1] for row in _q(db_path, 'PRAGMA index_list("employee_payroll_profiles")')}
    for name in v536.REQUIRED_INDEXES:
        assert name in indexes, name

    assert v536.verify(str(db_path)) is True


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    v536.migrate(str(db_path))
    before = _q(db_path,
                'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
                ('payroll_frequency',))[0][0]
    v536.migrate(str(db_path))
    after = _q(db_path,
               'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
               ('payroll_frequency',))[0][0]
    assert before == after == 5


def test_薪资频率枚举播种(tmp_path):
    db_path = _make_db(tmp_path)
    v536.migrate(str(db_path))
    values = dict(_q(db_path,
                     'SELECT code, sort_order FROM enum_values '
                     'WHERE enum_type_id=? ORDER BY sort_order',
                     ('payroll_frequency',)))
    assert set(values) == {'MONTHLY', 'SEMI_MONTHLY', 'BIWEEKLY', 'WEEKLY', 'HOURLY'}
    assert sorted(values.values()) == [1, 2, 3, 4, 5]
    assert _q(db_path, 'SELECT category FROM enum_types WHERE id=?',
              ('payroll_frequency',))[0][0] == 'business'


def test_月计薪天数参数播种(tmp_path):
    db_path = _make_db(tmp_path)
    v536.migrate(str(db_path))
    row = _q(db_path, 'SELECT default_value, domain, status FROM control_parameter_defs '
                     'WHERE code=? AND tenant_id=?',
              ('payroll_month_work_days', 1))
    assert row and str(row[0][0]) == '21.75'
    assert row[0][1] == 'hcm' and row[0][2] == 'active'


def test_关闭动作权限播种(tmp_path):
    db_path = _make_db(tmp_path)
    v536.migrate(str(db_path))
    row = _q(db_path, 'SELECT resource_type, action FROM permissions WHERE code=?',
              ('employee_payroll_profile:close',))
    assert row == [('employee_payroll_profile', 'close')]


def test_回滚删除表与种子(tmp_path):
    db_path = _make_db(tmp_path)
    v536.migrate(str(db_path))
    assert v536.rollback(str(db_path)) is True
    assert not _has_table(db_path, 'employee_payroll_profiles')
    assert not _q(db_path, 'SELECT 1 FROM enum_types WHERE id=?',
                  ('payroll_frequency',))
    assert not _q(db_path, 'SELECT 1 FROM control_parameter_defs WHERE code=?',
                  ('payroll_month_work_days',))
    assert not _q(db_path, 'SELECT 1 FROM permissions WHERE code=?',
                  ('employee_payroll_profile:close',))


def test_快照建表时_verify_跳过(tmp_path):
    db_path = _make_db(tmp_path, with_seed_tables=False)
    assert v536.verify(str(db_path)) is True


# --- P2 PG 兼容（批 68）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
