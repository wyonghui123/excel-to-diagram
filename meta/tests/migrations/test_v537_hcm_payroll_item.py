# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写枚举表结构。
"""[B1-T3] v537 工资项字典迁移：建表 / 索引 / 枚举与 13 条种子 / 幂等 / 回滚。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.3 / §3.1 / §4
  · code == source_item_code（13 条种子，与导出服务 ITEM_CODES 集合相等）
  · calc_type 三类与历史金额规则逐一对应
"""

import sqlite3

from meta.migrations import v537__hcm_payroll_item as v537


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
    assert v537.migrate(str(db_path)) is True

    columns = {row[1] for row in _q(db_path, 'PRAGMA table_info("payroll_items")')}
    for name in v537.REQUIRED_COLUMNS:
        assert name in columns, name

    indexes = {row[1] for row in _q(db_path, 'PRAGMA index_list("payroll_items")')}
    for name in v537.REQUIRED_INDEXES:
        assert name in indexes, name

    assert v537.verify(str(db_path)) is True


def test_种子13条与calc_type分类(tmp_path):
    db_path = _make_db(tmp_path)
    v537.migrate(str(db_path))
    rows = dict(_q(db_path,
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
    mismatch = _q(db_path,
                  'SELECT code FROM payroll_items WHERE tenant_id=? '
                  'AND (source_item_code IS NULL OR source_item_code <> code)', (1,))
    assert mismatch == []


def test_枚举播种(tmp_path):
    db_path = _make_db(tmp_path)
    v537.migrate(str(db_path))
    cats = dict(_q(db_path,
                   'SELECT code, sort_order FROM enum_values '
                   'WHERE enum_type_id=? ORDER BY sort_order',
                   ('payroll_item_category',)))
    assert set(cats) == {'EARNING', 'DEDUCTION', 'EMPLOYER_COST', 'STATISTIC'}
    assert sorted(cats.values()) == [1, 2, 3, 4]

    calcs = dict(_q(db_path,
                    'SELECT code, sort_order FROM enum_values '
                    'WHERE enum_type_id=? ORDER BY sort_order',
                    ('payroll_item_calc_type',)))
    assert set(calcs) == {'FIXED', 'INPUT', 'COMPUTED'}
    assert sorted(calcs.values()) == [1, 2, 3]

    assert _q(db_path, 'SELECT category FROM enum_types WHERE id=?',
              ('payroll_item_category',))[0][0] == 'business'


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    v537.migrate(str(db_path))
    before = _q(db_path, 'SELECT COUNT(*) FROM payroll_items')[0][0]
    v537.migrate(str(db_path))
    after = _q(db_path, 'SELECT COUNT(*) FROM payroll_items')[0][0]
    assert before == after == 13


def test_回滚删除表与种子(tmp_path):
    db_path = _make_db(tmp_path)
    v537.migrate(str(db_path))
    assert v537.rollback(str(db_path)) is True
    assert not _has_table(db_path, 'payroll_items')
    assert not _q(db_path, 'SELECT 1 FROM enum_types WHERE id=?',
                  ('payroll_item_category',))
    assert not _q(db_path, 'SELECT 1 FROM enum_types WHERE id=?',
                  ('payroll_item_calc_type',))


def test_快照建表时_verify_跳过(tmp_path):
    db_path = _make_db(tmp_path, with_seed_tables=False)
    assert v537.verify(str(db_path)) is True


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
