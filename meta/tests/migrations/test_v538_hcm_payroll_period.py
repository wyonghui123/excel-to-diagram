# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试夹具经 new_compat_conn 翻译（AUTOINCREMENT / PRAGMA / sqlite_master 由兼容层改写），双后端已验证。
# ALLOW_RAW_SQL: 迁移测试在临时库手写枚举 / 权限表结构。
"""[B1-T4] v538 薪资周期迁移：建表 / 索引 / 周期状态枚举 / 动作权限码 / 幂等 / 回滚。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.4 / §3
  · payroll_period_status 四值 OPEN / LOCKED / EXPORTED / CLOSED
  · 唯一 ux_payroll_period_code(tenant_id, period_code)
  · 动作权限码 payroll_period:lock / export / close
"""

import sqlite3

import pytest

from meta.migrations import v538__hcm_payroll_period as v538
from meta.tests import test_db_support as _tds


def _make_conn(tmp_path, with_seed_tables=True):
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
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
            'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'code VARCHAR(200) UNIQUE NOT NULL, name VARCHAR(200) NOT NULL, '
            'resource_type VARCHAR(200), action VARCHAR(200), description TEXT)')
    conn.commit()
    return conn


@pytest.fixture
def conn(tmp_path):
    c = _make_conn(tmp_path)
    yield c
    c.close()


def _q(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _has_table(conn, table):
    return bool(_q(conn,
                   "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                   (table,)))


def test_建表与索引落地(conn):
    assert v538.migrate_conn(conn) is True

    columns = {row[1] for row in _q(conn, 'PRAGMA table_info("payroll_periods")')}
    for name in v538.REQUIRED_COLUMNS:
        assert name in columns, name

    indexes = {row[1] for row in _q(conn, 'PRAGMA index_list("payroll_periods")')}
    for name in v538.REQUIRED_INDEXES:
        assert name in indexes, name

    assert v538.verify_conn(conn) is True


def test_唯一周期编码按租户(conn):
    v538.migrate_conn(conn)
    conn.execute(
        'INSERT INTO payroll_periods (period_code, period_start, period_end, '
        'tenant_id) VALUES (?, ?, ?, ?)',
        ('2026-12', '2026-12-01', '2026-12-31', 1))
    conn.execute(
        'INSERT INTO payroll_periods (period_code, period_start, period_end, '
        'tenant_id) VALUES (?, ?, ?, ?)',
        ('2026-12', '2026-12-01', '2026-12-31', 2))
    conn.commit()
    try:
        conn.execute(
            'INSERT INTO payroll_periods (period_code, period_start, period_end, '
            'tenant_id) VALUES (?, ?, ?, ?)',
            ('2026-12', '2026-12-01', '2026-12-31', 1))
        conn.commit()
        duplicated = True
    except sqlite3.IntegrityError:
        conn.rollback()
        duplicated = False
    assert duplicated is False


def test_周期状态枚举播种(conn):
    v538.migrate_conn(conn)
    statuses = dict(_q(conn,
                       'SELECT code, sort_order FROM enum_values '
                       'WHERE enum_type_id=? ORDER BY sort_order',
                       ('payroll_period_status',)))
    assert set(statuses) == {'OPEN', 'LOCKED', 'EXPORTED', 'CLOSED'}
    assert sorted(statuses.values()) == [1, 2, 3, 4]
    assert _q(conn, 'SELECT category FROM enum_types WHERE id=?',
              ('payroll_period_status',))[0][0] == 'business'


def test_动作权限码播种(conn):
    v538.migrate_conn(conn)
    rows = dict(_q(conn,
                   'SELECT code, action FROM permissions '
                   'WHERE resource_type=? ORDER BY code',
                   ('payroll_period',)))
    assert set(rows) == {'payroll_period:lock', 'payroll_period:export',
                         'payroll_period:close'}
    assert rows['payroll_period:lock'] == 'lock'
    assert rows['payroll_period:close'] == 'close'


def test_重复执行幂等(conn):
    v538.migrate_conn(conn)
    before = _q(conn, 'SELECT COUNT(*) FROM permissions')[0][0]
    v538.migrate_conn(conn)
    assert _q(conn, 'SELECT COUNT(*) FROM permissions')[0][0] == before == 3
    assert len(_q(conn,
                  'SELECT code FROM enum_values WHERE enum_type_id=?',
                  ('payroll_period_status',))) == 4


def test_回滚删除表与枚举权限(conn):
    v538.migrate_conn(conn)
    assert v538.rollback_conn(conn) is True
    conn.commit()
    assert not _has_table(conn, 'payroll_periods')
    assert not _q(conn, 'SELECT 1 FROM enum_types WHERE id=?',
                  ('payroll_period_status',))
    assert not _q(conn, 'SELECT 1 FROM permissions WHERE code=?',
                  ('payroll_period:lock',))


def test_快照建表时_verify_跳过(tmp_path):
    conn = _make_conn(tmp_path, with_seed_tables=False)
    try:
        assert v538.verify_conn(conn) is True
    finally:
        conn.close()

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
