# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试夹具经 new_compat_conn 翻译（枚举表 DDL / PRAGMA / sqlite_master 由兼容层改写），双后端已验证。
# ALLOW_RAW_SQL: 迁移测试在临时库手写枚举表结构。
"""[B1-T3] v537 工资项字典迁移：建表 / 索引 / 枚举与 13 条种子 / 幂等 / 回滚。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.3 / §3.1 / §4
  · code == source_item_code（13 条种子，与导出服务 ITEM_CODES 集合相等）
  · calc_type 三类与历史金额规则逐一对应
"""

import pytest

from meta.migrations import v537__hcm_payroll_item as v537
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
    assert v537.migrate_conn(conn) is True

    columns = {row[1] for row in _q(conn, 'PRAGMA table_info("payroll_items")')}
    for name in v537.REQUIRED_COLUMNS:
        assert name in columns, name

    indexes = {row[1] for row in _q(conn, 'PRAGMA index_list("payroll_items")')}
    for name in v537.REQUIRED_INDEXES:
        assert name in indexes, name

    assert v537.verify_conn(conn) is True


def test_种子13条与calc_type分类(conn):
    v537.migrate_conn(conn)
    rows = dict(_q(conn,
                   'SELECT code, calc_type FROM payroll_items WHERE tenant_id=?',
                   (1,)))
    assert len(rows) == 13
    assert {code for code, calc in rows.items() if calc == 'FIXED'} == {
        'ATT_NIGHT_SHIFT_ALLOWANCE', 'ATT_SHIFT_ALLOWANCE',
        'ATT_FULL_ATTENDANCE', 'LATE_DEDUCTION',
    }
    assert {code for code, calc in rows.items() if calc == 'COMPUTED'} == {
        'ATT_PIECE_RATE_AMOUNT', 'ATT_PIECE_RATE_RETRO', 'ATT_PIECE_OT_PREMIUM',
    }
    assert all(rows[code] == 'INPUT' for code in rows
               if code not in {
                   'ATT_NIGHT_SHIFT_ALLOWANCE', 'ATT_SHIFT_ALLOWANCE',
                   'ATT_FULL_ATTENDANCE', 'LATE_DEDUCTION',
                   'ATT_PIECE_RATE_AMOUNT', 'ATT_PIECE_RATE_RETRO',
                   'ATT_PIECE_OT_PREMIUM',
               })
    # code == source_item_code
    mismatch = _q(conn,
                  'SELECT code FROM payroll_items WHERE tenant_id=? '
                  'AND (source_item_code IS NULL OR source_item_code <> code)', (1,))
    assert mismatch == []


def test_枚举播种(conn):
    v537.migrate_conn(conn)
    cats = dict(_q(conn,
                   'SELECT code, sort_order FROM enum_values '
                   'WHERE enum_type_id=? ORDER BY sort_order',
                   ('payroll_item_category',)))
    assert set(cats) == {'EARNING', 'DEDUCTION', 'EMPLOYER_COST', 'STATISTIC'}
    assert sorted(cats.values()) == [1, 2, 3, 4]

    calcs = dict(_q(conn,
                    'SELECT code, sort_order FROM enum_values '
                    'WHERE enum_type_id=? ORDER BY sort_order',
                    ('payroll_item_calc_type',)))
    assert set(calcs) == {'FIXED', 'INPUT', 'COMPUTED'}
    assert sorted(calcs.values()) == [1, 2, 3]

    assert _q(conn, 'SELECT category FROM enum_types WHERE id=?',
              ('payroll_item_category',))[0][0] == 'business'


def test_重复执行幂等(conn):
    v537.migrate_conn(conn)
    before = _q(conn, 'SELECT COUNT(*) FROM payroll_items')[0][0]
    v537.migrate_conn(conn)
    after = _q(conn, 'SELECT COUNT(*) FROM payroll_items')[0][0]
    assert before == after == 13


def test_回滚删除表与种子(conn):
    v537.migrate_conn(conn)
    assert v537.rollback_conn(conn) is True
    conn.commit()
    assert not _has_table(conn, 'payroll_items')
    assert not _q(conn, 'SELECT 1 FROM enum_types WHERE id=?',
                  ('payroll_item_category',))
    assert not _q(conn, 'SELECT 1 FROM enum_types WHERE id=?',
                  ('payroll_item_calc_type',))


def test_快照建表时_verify_跳过(tmp_path):
    conn = _make_conn(tmp_path, with_seed_tables=False)
    try:
        assert v537.verify_conn(conn) is True
    finally:
        conn.close()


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
