# -*- coding: utf-8 -*-
"""TenantSqlRewriter 单测（T5.1，未接主链路）

覆盖 spec-low-invasiveness.md §6 测试矩阵的改写类用例。

ALLOW_RAW_SQL: 本文件只把 SQL 当作字符串输入做改写断言，执行仅限内存 sqlite，
不触碰任何真实库；无法用 Factory 表达（被测对象就是 SQL 文本）。
"""

import sqlite3

import pytest

from meta.core.tenant_sql_rewriter import (
    TenantContextMissingError,
    TenantRewriteError,
    TenantSqlRewriter,
    get_rewrite_stats,
    reset_rewrite_stats,
)

pytestmark = pytest.mark.unit

rewriter = TenantSqlRewriter()


def _rewrite(sql, params=None, tenant_id=7):
    return rewriter.rewrite(sql, params, tenant_id=tenant_id, mode='enforce')


def test_fast_path_platform_table_unchanged():
    sql = 'SELECT * FROM permission_sets WHERE id = ?'
    assert _rewrite(sql, [1]) == (sql, [1])


def test_global_dictionaries_not_filtered():
    """regions / incoterms 属全局标准字典，enforce 下不追加租户谓词。"""
    for sql in ('SELECT * FROM regions WHERE level = ?', 'SELECT * FROM incoterms'):
        assert _rewrite(sql, [1] if '?' in sql else None)[0] == sql

    sql, params = _rewrite(
        'SELECT a.id FROM addresses a JOIN regions r ON r.id = a.country_id', None
    )
    assert 'a.tenant_id' in sql
    assert 'r.tenant_id' not in sql
    assert params == [7]


def test_ddl_is_bypassed():
    sql = 'CREATE TABLE users (id INTEGER, tenant_id INTEGER)'
    assert _rewrite(sql) == (sql, [])


def test_single_select_adds_predicate():
    sql, params = _rewrite('SELECT * FROM users WHERE id = ?', [1])
    assert 'tenant_id' in sql
    assert params == [1, 7]


def test_select_without_where():
    sql, params = _rewrite('SELECT * FROM users')
    assert 'WHERE' in sql.upper()
    assert params == [7]


def test_join_uses_alias_and_injects_both_tables():
    sql, params = _rewrite(
        'SELECT u.id FROM users u JOIN org_members m ON m.user_id = u.id WHERE u.status = ?',
        ['active'],
    )
    assert 'u.tenant_id' in sql
    assert 'm.tenant_id' in sql
    assert params == ['active', 7, 7]


def test_subquery_is_scoped_independently():
    sql, params = _rewrite(
        'SELECT * FROM users WHERE id IN (SELECT user_id FROM org_members WHERE org_id = ?)',
        [3],
    )
    assert sql.count('tenant_id') == 2
    assert params == [3, 7, 7]


def test_cte_is_scoped():
    sql, params = _rewrite(
        'WITH active AS (SELECT * FROM users WHERE status = ?) SELECT * FROM active',
        ['a'],
    )
    assert sql.count('tenant_id') == 1
    assert params == ['a', 7]


def test_union_scopes_each_branch():
    sql, params = _rewrite('SELECT id FROM users UNION SELECT id FROM projects')
    assert sql.count('tenant_id') == 2
    assert params == [7, 7]


def test_existing_tenant_predicate_not_duplicated():
    sql = 'SELECT * FROM users WHERE tenant_id = ?'
    assert _rewrite(sql, [3]) == (sql, [3])


def test_update_and_delete():
    update_sql, update_params = _rewrite('UPDATE users SET name = ? WHERE id = ?', ['n', 1])
    assert 'tenant_id' in update_sql
    assert update_params == ['n', 1, 7]

    delete_sql, delete_params = _rewrite('DELETE FROM users WHERE id = ?', [1])
    assert 'tenant_id' in delete_sql
    assert delete_params == [1, 7]


def test_insert_with_columns_adds_tenant():
    sql, params = _rewrite('INSERT INTO users (code, name) VALUES (?, ?)', ['c', 'n'])
    assert 'tenant_id' in sql
    assert params == ['c', 'n', 7]


def test_insert_without_columns_is_rejected():
    with pytest.raises(TenantRewriteError):
        _rewrite('INSERT INTO users VALUES (1, 2)')


def test_multi_statement_is_rejected():
    with pytest.raises(TenantRewriteError):
        _rewrite('SELECT * FROM users; DELETE FROM users')


def test_enforce_requires_tenant_id():
    with pytest.raises(TenantContextMissingError):
        rewriter.rewrite('SELECT * FROM users', mode='enforce')


def test_shadow_keeps_original_sql():
    sql, params = rewriter.rewrite('SELECT * FROM users', [1], tenant_id=7, mode='shadow')
    assert (sql, params) == ('SELECT * FROM users', [1])


def test_off_mode_is_noop():
    sql, params = rewriter.rewrite('SELECT * FROM users', [1], tenant_id=7, mode='off')
    assert (sql, params) == ('SELECT * FROM users', [1])


def test_shadow_stats():
    reset_rewrite_stats()
    rewriter.rewrite('SELECT * FROM users', mode='shadow')
    rewriter.rewrite('SELECT * FROM permission_sets', mode='shadow')
    assert get_rewrite_stats() == {
        'calls': 2,
        'skipped': 1,
        'rewritten': 1,
        'failed': 0,
        'skipped_no_column': 0,
    }


def test_rewritten_sql_executes_and_filters_rows():
    conn = sqlite3.connect(':memory:')
    try:
        conn.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, tenant_id INTEGER, code TEXT)')
        conn.executemany(
            'INSERT INTO users (id, tenant_id, code) VALUES (?, ?, ?)',
            [(1, 1, 'a'), (2, 2, 'b')],
        )
        sql, params = _rewrite('SELECT id FROM users ORDER BY id', tenant_id=2)
        rows = conn.execute(sql, params).fetchall()
        assert rows == [(2,)]
    finally:
        conn.close()


def test_insert_rewrite_executes():
    conn = sqlite3.connect(':memory:')
    try:
        conn.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, tenant_id INTEGER, code TEXT)')
        sql, params = _rewrite('INSERT INTO users (code) VALUES (?)', ['x'])
        conn.execute(sql, params)
        assert conn.execute('SELECT tenant_id FROM users').fetchall() == [(7,)]
    finally:
        conn.close()


def test_adapter_shadow_mode_invokes_rewriter(monkeypatch, tmp_path):
    from meta.core.datasource import get_data_source
    import meta.core.tenant_sql_rewriter as rewriter_module

    # 本用例固定验证 shadow，需排除外部 enforce / require-context 环境干扰
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'shadow')
    ds = get_data_source('sqlite', database=str(tmp_path / 'shadow.db'))
    ds.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, tenant_id INTEGER)')
    ds.execute('INSERT INTO users (id, tenant_id) VALUES (?, ?)', [1, 1])

    rewriter_module.reset_rewrite_stats()
    ds.execute('SELECT * FROM users')

    stats = rewriter_module.get_rewrite_stats()
    assert stats['calls'] >= 1
    assert stats['rewritten'] >= 1


def test_missing_tenant_column_is_skipped(tmp_path):
    from meta.core.datasource import get_data_source

    ds = get_data_source('sqlite', database=str(tmp_path / 'no_tenant_col.db'))
    ds.execute('CREATE TABLE users (id INTEGER PRIMARY KEY)')

    sql, params = rewriter.rewrite(
        'SELECT * FROM users', mode='enforce', tenant_id=1, data_source=ds
    )
    assert (sql, params) == ('SELECT * FROM users', [])
