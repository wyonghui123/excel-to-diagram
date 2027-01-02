# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: reason=方言翻译矩阵测试需在字符串中保留 SQLite 语法作为被测输入; owner=platform-core; expires=2027-06-30; ref=docs/specs/spec-tenant-pg-rls-2026-12-16/spec-g1-dialect-diff-inventory-2027-01-02.md
# ALLOW_RAW_SQL=1（本文件只对 SQL 字符串做纯函数改写断言，不连库、不执行 SQL）
"""G-1 M1：共享方言库骨架 + 角色化矩阵测试（characterization）。

覆盖：
- 共享库 ``meta.core.pg_dialect_compat`` 仅标准库、纯函数、无 ``meta.*`` 导入；
- 角色化 profile 矩阵（production / migration / test）；
- characterization：共享函数输出与现行生产/测试实现逐字等价；
- 管线阶段顺序固定；
- RULES 与 backend_contracts.DIALECT_DIFFS 双向对齐。
"""
import ast
import datetime
import decimal
import pathlib

import pytest

from meta.core import pg_dialect_compat as compat
from meta.core import sql_adapters
from meta.core.backend_contracts import (
    DIALECT_DIFFS,
    DIALECT_DIFF_BOUNDARIES,
)
from meta.core.dialect_strategies.pg import translate_sqlite_ddl_to_postgres
from meta.core.pg_dialect_compat import ddl, dml, functions, params, pipeline, pragma
from meta.migrations import _pg_migration_shim as shim
from meta.tests import test_db_support as tds

pytestmark = pytest.mark.unit

PACKAGE_DIR = pathlib.Path(compat.__file__).parent


def _strategy():
    from meta.core.sql_adapters import _pg_strategy
    return _pg_strategy()


class _TestConnStub(tds._AdapterCompatConnection):
    """仅提供列元数据桩，不建立任何连接。"""

    def __init__(self, bool_names=(), date_names=(), column_types=None,
                 text_cols=None):
        self._boot_bool_names = set(bool_names)
        self._boot_date_names = set(date_names)
        self._boot_column_types = {
            k.lower(): dict(v) for k, v in (column_types or {}).items()
        }
        self._boot_text_cols = set(text_cols or ())

    def _pg_bool_column_names(self):
        return set(self._boot_bool_names)

    def _pg_date_column_names(self):
        return set(self._boot_date_names)

    def _pg_column_types(self, table):
        return self._boot_column_types.get(str(table).lower(), {})

    def _pg_text_columns_in_sql(self, sql):
        return set(self._boot_text_cols)


class _ProdAdapterStub(sql_adapters.PostgreSQLAdapter):
    """仅提供表类型/布尔列解析桩，不建立任何连接。"""

    def __init__(self, table_types=None, bool_names=None):
        self._boot_table_types = {
            k.lower(): dict(v) for k, v in (table_types or {}).items()
        }
        self._boot_bool_names = set(bool_names or ())

    def _pg_table_types(self, table):
        return dict(self._boot_table_types.get(str(table).lower(), {}))

    def _pg_bool_columns_for_sql(self, sql):
        return set(self._boot_bool_names)


# ---------------------------------------------------------------------------
# 1. 包结构与静态约束
# ---------------------------------------------------------------------------

def test_package_stdlib_only():
    module_files = sorted(PACKAGE_DIR.glob('*.py'))
    assert module_files, 'pg_dialect_compat 包应为空'
    forbidden_roots = {'meta', 'sqlite3', 'psycopg2', 'psycopg'}
    for path in module_files:
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split('.')[0]
                    assert root not in forbidden_roots, (
                        '%s 禁止导入 %s' % (path.name, alias.name))
                    assert root in _stdlib_roots() or root == '__future__', (
                        '%s 非标准库导入 %s' % (path.name, alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    continue
                root = (node.module or '').split('.')[0]
                assert root not in forbidden_roots, (
                    '%s 禁止导入 %s' % (path.name, node.module))
                assert root in _stdlib_roots() or root == '__future__', (
                    '%s 非标准库导入 %s' % (path.name, node.module))


def _stdlib_roots():
    import sys
    return set(getattr(sys, 'stdlib_module_names', ()))


# ---------------------------------------------------------------------------
# 2. Profile 矩阵
# ---------------------------------------------------------------------------

def test_profile_matrix_matches_contract():
    assert set(compat.PROFILES) == {'production', 'migration', 'test'}
    prod = compat.PROFILES['production']
    mig = compat.PROFILES['migration']
    test = compat.PROFILES['test']

    assert (prod.identity_mode, mig.identity_mode, test.identity_mode) == (
        'identity', 'identity', 'identity')
    assert (prod.fk_strip, mig.fk_strip, test.fk_strip) == (
        False, False, True)
    assert (prod.tenant_guc_default, mig.tenant_guc_default,
            test.tenant_guc_default) == (False, False, True)
    assert (prod.datetime_now_modifiers, mig.datetime_now_modifiers,
            test.datetime_now_modifiers) == (False, False, True)
    assert (prod.date_empty_compare, mig.date_empty_compare,
            test.date_empty_compare) == (False, False, True)
    assert (prod.nullable_text_affinity, mig.nullable_text_affinity,
            test.nullable_text_affinity) == (False, False, True)
    assert (prod.bool_insert_literals, mig.bool_insert_literals,
            test.bool_insert_literals) == (False, True, True)
    assert prod.pragma_table_info is True
    assert (prod.pragma_other, mig.pragma_other, test.pragma_other) == (
        False, False, True)
    assert (prod.table_info_fn_rewrite, test.table_info_fn_rewrite) == (
        False, True)
    assert (prod.sqlite_master_emulation, test.sqlite_master_emulation) == (
        False, True)
    assert (prod.raise_trigger_translation, test.raise_trigger_translation) == (
        False, True)
    assert (prod.noop_pragma, test.noop_pragma) == (False, True)
    assert (prod.explicit_id_identity_sync, mig.explicit_id_identity_sync,
            test.explicit_id_identity_sync) == (True, True, True)
    assert prod.result_value_style == 'pg'
    assert test.result_value_style == 'sqlite'


def test_identity_modes_preserved():
    assert ddl.identity_sql('id', 'identity') == (
        'id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY')
    assert ddl.identity_sql('id', 'serial') == 'id SERIAL PRIMARY KEY'
    assert ddl.identity_sql('id', 'pgaic_trigger') == (
        'id INTEGER PRIMARY KEY')
    assert ddl.identity_clause('identity') == (
        'GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY')
    assert ddl.identity_clause('serial') == 'SERIAL PRIMARY KEY'
    assert ddl.identity_clause('pgaic_trigger') == 'PRIMARY KEY'


def test_ddl_production_unified_identity_and_rollback():
    import dataclasses

    sql = 'CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)'
    out = ddl.rewrite_ddl(sql, compat.PRODUCTION)
    assert out == (
        'CREATE TABLE t (id INTEGER GENERATED BY DEFAULT AS IDENTITY '
        'PRIMARY KEY, name TEXT)')
    assert 'pgaic' not in out.lower()
    rolled = ddl.rewrite_ddl(
        sql, dataclasses.replace(
            compat.PRODUCTION, identity_mode='pgaic_trigger'))
    assert 'pgaic_t_trg' in rolled
    assert 'IDENTITY' not in rolled.upper()


def test_migrate_ddl_uses_shared_identity():
    from meta.migrations._migration_schema import migrate_ddl

    class _PgConnStub:
        is_pg_shim = True

    sql = 'CREATE TABLE t (id INTEGER PRIMARY KEY, created_at DATETIME)'
    out = migrate_ddl(_PgConnStub(), sql)
    assert 'id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY' in out
    assert 'SERIAL' not in out.upper()


def test_schema_ddl_provider_identity_clause_uses_shared():
    from meta.core.models import FieldType
    from meta.core.schema_ddl.pg import PgDDLProvider

    field = type('F', (), {'field_type': FieldType.INTEGER})()
    assert PgDDLProvider.identity_clause(None, field) == (
        ddl.identity_clause('identity'))


class _IdentityCursorStub:
    def __init__(self, seq):
        self.seq = seq
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchone(self):
        return (self.seq,) if self.seq else (None,)


def test_pg_adapter_identity_sync_helper_uses_shared_statements():
    cur = _IdentityCursorStub('public.items_id_seq')
    _ProdAdapterStub()._sync_pg_identity_after_explicit_id(cur, 'items')
    assert cur.calls[0] == (
        'SELECT pg_get_serial_sequence(%s, %s)', ('items', 'id'))
    assert cur.calls[1][0] == (
        'SELECT setval(%s, COALESCE((SELECT MAX(id) FROM items), 1))')
    assert cur.calls[1][1] == ('public.items_id_seq',)
    no_seq = _IdentityCursorStub(None)
    _ProdAdapterStub()._sync_pg_identity_after_explicit_id(no_seq, 'items')
    assert len(no_seq.calls) == 1


# ---------------------------------------------------------------------------
# 3. DDL characterization
# ---------------------------------------------------------------------------

_DDL_PROD_SAMPLES = (
    'CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)',
    'CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)',
    'CREATE TABLE "t" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT);',
    ('CREATE TEMP TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY AUTOINCREMENT, '
     'name TEXT)'),
    'CREATE TABLE t (id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY)',
    'CREATE INDEX idx_t_name ON t (name)',
    '',
)


@pytest.mark.parametrize('sql', _DDL_PROD_SAMPLES)
def test_ddl_production_characterization(sql):
    expected = translate_sqlite_ddl_to_postgres(sql)
    assert ddl.rewrite_ddl(sql, compat.PRODUCTION) == expected
    assert _strategy().translate_ddl(sql) == expected


_DDL_TEST_SAMPLES = (
    'CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)',
    'CREATE TABLE t (id INTEGER PRIMARY KEY, name VARCHAR(50))',
    'CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'created_at DATETIME, amount REAL, ratio DOUBLE, note TEXT(200), '
    'flag BOOLEAN DEFAULT 0, enabled BOOLEAN NOT NULL DEFAULT 1)',
    "CREATE TABLE t (id INTEGER PRIMARY KEY, tenant_id INTEGER DEFAULT "
    "current_setting('app.tenant_id')::int, "
    "FOREIGN KEY (parent_id) REFERENCES t (id) ON DELETE NO ACTION)",
    'CREATE VIEW IF NOT EXISTS v AS SELECT 1',
    '-- comment\nCREATE VIEW IF NOT EXISTS v AS SELECT 1',
    'ALTER TABLE t ADD COLUMN extra DATETIME',
    'CREATE INDEX idx_t_name ON t (name)',
)


@pytest.mark.parametrize('sql', _DDL_TEST_SAMPLES)
def test_ddl_test_profile_characterization(sql):
    expected = tds._translate_ddl_for_pg(sql)
    assert ddl.rewrite_ddl(sql, compat.TEST) == expected


def test_ddl_migration_shim_types_characterization():
    samples = (
        'created_at DATETIME',
        'name TEXT(200)',
        'amount REAL',
        'CREATE TABLE t (id INTEGER PRIMARY KEY, created_at DATETIME)',
        '',
    )
    for sql in samples:
        assert ddl.rewrite_ddl_types(sql) == shim._translate_ddl_types(sql)


def test_ddl_profile_flags_isolate_test_only_steps():
    sql = ("CREATE TABLE t (id INTEGER PRIMARY KEY, "
           "tenant_id INTEGER DEFAULT current_setting('app.tenant_id')::int, "
           "FOREIGN KEY (pid) REFERENCES t (id))")
    base = compat.TEST
    import dataclasses
    no_fk = dataclasses.replace(base, fk_strip=False)
    no_guc = dataclasses.replace(base, tenant_guc_default=False)
    assert 'FOREIGN KEY' not in ddl.rewrite_ddl(sql, base)
    assert 'FOREIGN KEY' in ddl.rewrite_ddl(sql, no_fk)
    assert "current_setting('app.tenant_id')" not in ddl.rewrite_ddl(sql, base)
    assert "current_setting('app.tenant_id')" in ddl.rewrite_ddl(sql, no_guc)


# ---------------------------------------------------------------------------
# 4. 函数/表达式 characterization
# ---------------------------------------------------------------------------

_NORMALIZE_SAMPLES = (
    ('SELECT * FROM t WHERE id = ? AND name = ?', True),
    ("SELECT '100%' || ? FROM t WHERE id = ?", True),
    ("SELECT * FROM t WHERE a = %s AND b = 'x%'", True),
    ('SELECT * FROM t -- 10% ?\nWHERE id = ?', True),
    ('SELECT $tag$a ? % b$tag$, ? FROM t', True),
    ('SELECT 1', False),
)


@pytest.mark.parametrize('sql,has_params', _NORMALIZE_SAMPLES)
def test_normalize_sql_characterization(sql, has_params):
    expected = _strategy().normalize_sql(sql, has_params=has_params)
    assert functions.normalize_sql(sql, has_params=has_params) == expected
    assert functions.finalize_sql(sql, has_params=has_params) == expected


def test_placeholders_to_question_characterization():
    sqls = (
        "SELECT * FROM t WHERE a = %s AND b = 'x%s'",
        'SELECT %s FROM t WHERE id = %s',
        'SELECT 1',
    )
    for sql in sqls:
        assert functions.normalize_placeholders_in(sql) == (
            _strategy().placeholders_to_question(sql))


@pytest.mark.parametrize('sql', (
    "SELECT IFNULL(a, 0), datetime('now'), DATETIME('now') FROM t",
    "UPDATE t SET updated_at = datetime('now') WHERE id = ?",
))
def test_now_ifnull_characterization(sql):
    assert functions.rewrite_now_ifnull(sql) == (
        _strategy().rewrite_now_and_ifnull(sql))


@pytest.mark.parametrize('sql', (
    'SELECT GROUP_CONCAT(name) FROM t',
    "SELECT GROUP_CONCAT(name, ';') FROM t",
    'SELECT GROUP_CONCAT(DISTINCT name) FROM t',
    "SELECT GROUP_CONCAT(name, ',') FROM t WHERE tag = 'a,b'",
    'SELECT MIN(a, b), MAX(c, d) FROM t',
    "SELECT JULIANDAY('2027-01-01') FROM t",
    'SELECT MIN(a) FROM t',
    'SELECT rowid, name FROM t',
))
def test_sqlite_functions_and_rowid_characterization(sql):
    strategy = _strategy()
    assert functions.rewrite_sqlite_functions(sql) == (
        strategy.rewrite_sqlite_functions(sql))
    assert functions.rewrite_rowid(sql) == strategy.rewrite_rowid(sql)


def test_group_concat_minmax_julianday_wrappers_match_production():
    strategy = _strategy()
    assert functions.rewrite_group_concat(
        'SELECT GROUP_CONCAT(name) FROM t') == (
        strategy.rewrite_sqlite_functions('SELECT GROUP_CONCAT(name) FROM t'))
    assert functions.rewrite_minmax(
        'SELECT MIN(a, b) FROM t') == (
        strategy.rewrite_sqlite_functions('SELECT MIN(a, b) FROM t'))
    assert functions.rewrite_julianday(
        "SELECT JULIANDAY('2027-01-01') FROM t") == (
        strategy.rewrite_sqlite_functions(
            "SELECT JULIANDAY('2027-01-01') FROM t"))


_FN_TEST_SAMPLES = (
    "SELECT datetime('now') FROM t",
    "SELECT datetime('now', '+1 day'), date('now', '+2 hours') FROM t",
    "SELECT time('now', 'localtime') FROM t",
    "SELECT date(created_at), datetime(created_at) FROM t",
    "SELECT datetime('now', 'localtime') FROM t",
    'SELECT 1 FROM t',
)


@pytest.mark.parametrize('sql', _FN_TEST_SAMPLES)
def test_sqlite_fns_test_characterization(sql):
    assert functions.rewrite_sqlite_fns(sql) == (
        tds._translate_sqlite_fns_for_pg(sql))


@pytest.mark.parametrize('sql', (
    'SELECT substr(created_at, 1, 10) FROM t',
    'SELECT substr(name, 1, 2), substr(created_at, 1, 19) FROM t',
    'SELECT name FROM t',
))
def test_substr_test_characterization(sql):
    assert functions.rewrite_substr(sql) == tds._rewrite_substr_for_pg(sql)


@pytest.mark.parametrize('sql', (
    "SELECT name FROM pragma_table_info('t')",
    "SELECT * FROM pragma_table_info('users') WHERE name = 'id'",
    'SELECT 1',
))
def test_table_info_fn_test_characterization(sql):
    assert functions.rewrite_table_info_fn(sql) == (
        tds._rewrite_pragma_table_info_fn_for_pg(sql))


# ---------------------------------------------------------------------------
# 5. PRAGMA characterization
# ---------------------------------------------------------------------------

def test_table_info_sql_constants_equal_current_implementations():
    strategy = _strategy()
    assert pragma.TABLE_INFO_SQL == strategy.table_info_sql
    assert pragma.TABLE_INFO_SQL == sql_adapters._PG_PRAGMA_TABLE_INFO_SQL
    assert pragma.TABLE_INFO_SQL == tds._PG_PRAGMA_TABLE_INFO_SQL
    assert 'format_type(' in pragma.TABLE_INFO_SQL
    assert 'information_schema.columns' in pragma.TABLE_INFO_DATA_TYPE_SQL
    assert 'data_type' in pragma.TABLE_INFO_DATA_TYPE_SQL
    assert pragma.TABLE_INFO_DATA_TYPE_SQL != pragma.TABLE_INFO_SQL


def test_pragma_production_build_and_parse_characterization():
    strategy = _strategy()
    sql, sql_params = pragma.build_pragma_sql(
        'table_info', 'users', type_format='format_type', inline=False)
    assert sql == strategy.table_info_sql
    assert sql_params == ('users',)
    assert pragma.build_pragma_sql('table_info', 'users') == (sql, sql_params)
    for text, expected in (
        ('PRAGMA table_info(users)', 'users'),
        ('PRAGMA table_info("users")', 'users'),
        ('  PRAGMA table_info(users);  ', 'users'),
        ('PRAGMA index_list(users)', None),
    ):
        assert pragma.parse_table_info(text) == expected
        assert strategy.parse_pragma_table_info(text) == expected


@pytest.mark.parametrize('sql', (
    'PRAGMA table_info(users)',
    'PRAGMA table_info("users")',
    "PRAGMA index_list('users')",
    'PRAGMA index_info(idx_users_name)',
    'PRAGMA foreign_key_list(orders)',
    'PRAGMA foreign_keys = ON',
    'SELECT 1',
))
def test_pragma_test_characterization(sql):
    expected = tds._translate_pragma_for_pg(sql)
    translated = pragma.translate_pragma_for_pg(sql, inline=True)
    assert translated == expected
    legacy = pragma.translate_pragma_for_pg(
        sql, type_format='data_type', inline=True)
    if expected is not None:
        assert translated is not None
        assert translated[1] is None
        assert legacy is not None
    else:
        assert translated is None
        assert legacy is None


def test_pragma_data_type_is_transitional_compat():
    data_type_sql = pragma.translate_pragma_for_pg(
        'PRAGMA table_info(users)', type_format='data_type', inline=True)
    assert data_type_sql is not None
    assert 'information_schema.columns' in data_type_sql[0]
    assert data_type_sql[0] == pragma.build_pragma_sql(
        'table_info', 'users', type_format='data_type', inline=True)[0]


def test_pragma_noop_and_dml_noop_are_aligned():
    assert pragma.noop_pragma_sql('PRAGMA foreign_keys = ON;') is True
    assert pragma.noop_pragma_sql('PRAGMA table_info(users)') is False
    assert pragma.noop_pragma_sql('SELECT 1') is False


# ---------------------------------------------------------------------------
# 6. DML characterization
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('sql', (
    'INSERT OR IGNORE INTO t (a, b) VALUES (?, ?)',
    'INSERT OR IGNORE INTO t (a) VALUES (?) ON CONFLICT DO NOTHING',
    'INSERT OR REPLACE INTO t (id, name) VALUES (?, ?)',
    'INSERT OR REPLACE INTO t (id, name) VALUES (?, ?);',
    'INSERT INTO t (id, name) VALUES (?, ?) ON CONFLICT (id) DO UPDATE SET name = name',
    'UPDATE t SET name = ? WHERE id = ?',
))
def test_insert_or_characterization(sql):
    strategy = _strategy()
    assert dml.rewrite_insert_or(sql) == strategy.rewrite_insert_or(sql)
    assert dml.rewrite_insert_or(
        sql, lambda table, cols: ['id'] if 'id' in cols else []) == (
        strategy.rewrite_insert_or(
            sql, lambda table, cols: ['id'] if 'id' in cols else []))
    assert dml.rewrite_insert_or_ignore(sql) == (
        tds._rewrite_insert_or_ignore_for_pg(sql))


@pytest.mark.parametrize('sql', (
    'INSERT INTO t (id, name) VALUES (?, ?) '
    'ON CONFLICT (id) DO UPDATE SET name = excluded.name',
    'INSERT INTO t (id, a, b) VALUES (?, ?, ?) '
    'ON CONFLICT (id) DO UPDATE SET a = a + 1, b = excluded.b WHERE a > 0',
    'UPDATE t SET a = ? WHERE id = ?',
))
def test_qualify_on_conflict_characterization(sql):
    assert dml.qualify_on_conflict(sql) == (
        _strategy().qualify_on_conflict_columns(sql))


@pytest.mark.parametrize('sql', (
    'INSERT INTO t (name) VALUES (?)',
    'INSERT INTO t (id, name) VALUES (?, ?)',
    'INSERT INTO t (name) VALUES (?) RETURNING id',
    'UPDATE t SET name = ? WHERE id = ?',
))
def test_returning_id_characterization(sql):
    strategy = _strategy()
    for has_id in (True, False):
        assert dml.rewrite_returning_id(sql, lambda t: has_id) == (
            strategy.rewrite_returning_id(sql, lambda t: has_id))


@pytest.mark.parametrize('sql', (
    'SELECT * FROM t WHERE flag = 1 AND enabled = 0',
    'SELECT * FROM t WHERE flag = 1 AND age = 2',
    'SELECT * FROM t WHERE flag = 01',
))
def test_bool_compare_production_characterization(sql):
    names = {'flag', 'enabled'}
    assert dml.rewrite_bool_compare(sql, names) == (
        _strategy().rewrite_bool_compare(sql, names))


def test_bool_sql_test_characterization():
    conn = _TestConnStub(bool_names={'flag', 'enabled'},
                         date_names={'created_at', 'updated_at'})

    def shared(sql):
        out = dml.rewrite_nullif_empty(sql)
        out = dml.rewrite_date_empty(out, {'created_at', 'updated_at'})
        return dml.rewrite_bool_compare_test(out, {'flag', 'enabled'})

    samples = (
        'SELECT * FROM t WHERE flag = 1 AND enabled = 0',
        "SELECT * FROM t WHERE created_at = '' AND updated_at <> ''",
        "SELECT NULLIF(name, '') FROM t WHERE flag = 1",
        'SELECT * FROM t WHERE age = 1',
        "SELECT * FROM t WHERE flag = 1 AND created_at = ''",
    )
    for sql in samples:
        assert shared(sql) == conn._rewrite_pg_bool_sql(sql)


@pytest.mark.parametrize('sql', (
    "SELECT * FROM t WHERE name = 123 AND code = 45",
    "SELECT * FROM t WHERE name = 'x'",
))
def test_text_affinity_test_characterization(sql):
    conn = _TestConnStub(text_cols={'name', 'code'})
    assert dml.rewrite_text_affinity(sql, {'name', 'code'}) == (
        conn._rewrite_pg_text_literals(sql))


@pytest.mark.parametrize('sql', (
    "INSERT INTO t (id, name, flag) VALUES (1, 'x', 1)",
    "INSERT INTO t (id, name, flag) VALUES (1, 'x', 0), (2, 'y', 1)",
    "INSERT INTO t (id, name) VALUES (1, 'x')",
    "UPDATE t SET flag = 1 WHERE id = 1",
))
def test_bool_insert_literals_characterization(sql):
    types = {'id': 'integer', 'name': 'character varying', 'flag': 'boolean'}
    conn = _TestConnStub(column_types={'t': types})
    assert dml.rewrite_bool_insert_literals(sql, types) == (
        conn._rewrite_pg_bool_insert_literals(sql))


# ---------------------------------------------------------------------------
# 7. 参数/结果值归一 characterization
# ---------------------------------------------------------------------------

_PROD_TYPES = {
    'id': 'INTEGER',
    'name': 'VARCHAR(50)',
    'flag': 'BOOLEAN',
    'age': 'INTEGER',
    'created_at': 'TIMESTAMP',
}


def test_prod_coerce_params_characterization():
    stub = _ProdAdapterStub(table_types={'t': _PROD_TYPES},
                            bool_names={'flag'})
    cases = (
        ('INSERT INTO t (name, flag, age, created_at) VALUES (?, ?, ?, ?)',
         ('x', 1, 5, '')),
        ('INSERT INTO t (id, flag) VALUES (1, ?)', (0,)),
        ('UPDATE t SET flag = ?, name = ?, age = ? WHERE id = ?',
         (0, 7, 3, 9)),
        ('SELECT * FROM t WHERE flag = ? AND age = ?', (1, 1)),
    )
    for sql, values in cases:
        expected = stub._coerce_pg_params(sql, values)
        actual = params.coerce_params(
            sql, values,
            column_types={'t': _PROD_TYPES},
            style='production',
            bool_names={'flag'},
        )
        assert actual == expected


@pytest.mark.parametrize('value,dtype', (
    (1, 'BOOLEAN'),
    (0, 'BOOLEAN'),
    ('x', 'BOOLEAN'),
    (True, 'INTEGER'),
    ('', 'TIMESTAMP'),
    (7, 'VARCHAR(50)'),
    (7, 'TEXT'),
    ('plain', 'TEXT'),
))
def test_prod_coerce_value_characterization(value, dtype):
    assert params.coerce_value(value, dtype, 'production') == (
        sql_adapters.PostgreSQLAdapter._coerce_pg_value(value, dtype))


_TEST_TYPES = {
    'id': 'integer',
    'name': 'character varying',
    'flag': 'boolean',
    'age': 'integer',
    'created_at': 'timestamp without time zone',
    'payload': 'json',
}


@pytest.mark.parametrize('value,dtype', (
    (1, 'boolean'),
    ('x', 'boolean'),
    (True, 'integer'),
    ('', 'integer'),
    ('', 'double precision'),
    ('', 'date'),
    (7, 'character varying'),
    (1.5, 'text'),
    ({'a': 1}, 'json'),
    ([1, 2], 'json'),
))
def test_test_coerce_value_characterization(value, dtype):
    assert params.coerce_value(value, dtype, 'test') == (
        tds._AdapterCompatConnection._coerce_pg_value(value, dtype))


def test_test_coerce_params_characterization():
    conn = _TestConnStub(
        bool_names={'flag'}, date_names={'created_at'},
        column_types={'t': _TEST_TYPES},
        text_cols={'name'},
    )
    cases = (
        ('INSERT INTO t (id, name, flag, age, created_at, payload) '
         'VALUES (1, ?, ?, ?, ?, ?)', ('x', 1, '', '', {'a': 1})),
        ('UPDATE t SET flag = ?, name = ?, age = ? WHERE id = ?',
         (0, 7, 3, 9)),
        ("SELECT * FROM t WHERE name = ? AND created_at = ? AND flag = ?",
         (123, '', 1)),
    )
    for sql, values in cases:
        expected = conn._coerce_pg_bool_params(sql, values)
        actual = params.coerce_params(
            sql, values,
            column_types={'t': _TEST_TYPES},
            style='test',
            bool_names={'flag'},
            date_names={'created_at'},
            text_cols=conn._pg_text_columns_in_sql(sql),
        )
        assert list(actual) == list(expected)


def test_coerce_row_characterization():
    conn = _TestConnStub(column_types={'t': _TEST_TYPES})
    data = {'name': 123, 'flag': 1, 'created_at': '', 'payload': {'a': 1},
            'unknown': 9}
    assert params.coerce_row('t', data, {'t': _TEST_TYPES}, style='test') == (
        conn._coerce_pg_row('t', dict(data)))


@pytest.mark.parametrize('value', (
    datetime.datetime(2027, 1, 2, 0, 0, 0),
    datetime.datetime(2027, 1, 2, 3, 4, 5),
    datetime.datetime(2027, 1, 2, 3, 4, 5, 123456),
    datetime.date(2027, 1, 2),
    decimal.Decimal('1.25'),
    {'a': 1},
    [1, 2],
    'text',
    42,
))
def test_value_normalization_characterization(value):
    assert params.normalize_sqlite_value(value) == (
        tds._sqlite_style_value(value))
    assert params.normalize_value(value, 'production') == (
        _strategy().normalize_value(value))


def test_raise_trigger_parse_and_build():
    sql = (
        "CREATE TRIGGER trg_guard BEFORE INSERT ON items "
        "WHEN NEW.qty < 0 BEGIN "
        "SELECT RAISE(ABORT, 'qty must be >= 0'); END"
    )
    parsed = dml.match_raise_trigger(sql)
    assert parsed is not None
    assert parsed['name'] == 'trg_guard'
    assert parsed['timing'] == 'BEFORE'
    assert parsed['event'] == 'INSERT'
    assert parsed['table'] == 'items'
    assert parsed['when'] == 'NEW.qty < 0'
    assert parsed['message'] == 'qty must be >= 0'
    statements = dml.build_raise_trigger_statements(parsed)
    assert len(statements) == 3
    assert "RAISE EXCEPTION 'qty must be >= 0'" in statements[0]
    assert statements[1] == 'DROP TRIGGER IF EXISTS trg_guard ON items'
    assert 'EXECUTE FUNCTION trg_guard_fn()' in statements[2]
    assert dml.match_raise_trigger('SELECT 1') is None


def test_identity_sync_helpers():
    assert params.explicit_id_insert('INSERT INTO t (id, name) VALUES (1, ?)')
    assert params.explicit_id_insert_table(
        'INSERT INTO t (id, name) VALUES (1, ?)') == 't'
    assert not params.explicit_id_insert(
        'INSERT INTO t (name) VALUES (?)')
    assert params.explicit_id_insert_table(
        'INSERT INTO t (name) VALUES (?)') is None
    lookup, setval_sql = params.identity_sync_statements('items')
    assert lookup == 'SELECT pg_get_serial_sequence(%s, %s)'
    assert setval_sql == (
        'SELECT setval(%s, COALESCE((SELECT MAX(id) FROM items), 1))')
    assert dml.map_last_insert_rowid(
        'SELECT last_insert_rowid()') == 'SELECT lastval()'
    assert dml.map_last_insert_rowid('SELECT 1') == 'SELECT 1'


# ---------------------------------------------------------------------------
# 8. 管线阶段顺序与 profile 开关
# ---------------------------------------------------------------------------

def test_pipeline_stage_order_is_fixed():
    assert pipeline.PIPELINE_STAGES == (
        'precheck', 'placeholders_in', 'ddl', 'functions', 'dml',
        'returning_id', 'params', 'finalize', 'postcheck',
    )
    result = pipeline.run_pipeline(
        "SELECT IFNULL(name, 'x'), rowid FROM t WHERE id = ?",
        (1,),
        compat.RewriteContext(profile=compat.PRODUCTION),
    )
    assert tuple(result.trace) == pipeline.PIPELINE_STAGES
    assert 'COALESCE(' in result.sql
    assert 'id FROM t' in result.sql
    assert '?' not in result.sql
    assert '%s' in result.sql


def test_pipeline_precheck_hook_short_circuits():
    ctx = compat.RewriteContext(profile=compat.PRODUCTION)
    hooks = pipeline.PipelineHooks(
        pre_handle=lambda sql, values, c: ('SELECT 1', values))
    result = pipeline.run_pipeline('SELECT ?', (1,), ctx, hooks)
    assert result.handled is True
    assert result.sql == 'SELECT 1'
    assert result.trace['precheck'] is True


def test_pipeline_profile_selection_changes_only_enabled_rules():
    ctx_prod = compat.RewriteContext(profile=compat.PRODUCTION)
    ctx_test = compat.RewriteContext(
        profile=compat.TEST,
        columns={'t': {'id': 'integer', 'flag': 'boolean',
                       'created_at': 'timestamp without time zone'}},
    )
    sql = "SELECT * FROM t WHERE flag = 1 AND created_at = ''"
    prod_result = pipeline.run_pipeline(sql, None, ctx_prod)
    test_result = pipeline.run_pipeline(sql, None, ctx_test)
    assert prod_result.sql == sql
    assert "flag = TRUE" in test_result.sql
    assert 'created_at IS NULL' in test_result.sql


def test_savepoint_statements_contract():
    assert pipeline.savepoint_statements('pgsave_1') == (
        'SAVEPOINT pgsave_1',
        'ROLLBACK TO SAVEPOINT pgsave_1',
        'RELEASE SAVEPOINT pgsave_1',
    )


# ---------------------------------------------------------------------------
# 9. RULES 注册表对齐守卫
# ---------------------------------------------------------------------------

def test_rules_align_with_dialect_diffs_both_directions():
    diffs = {item['id']: item for item in DIALECT_DIFFS}
    non_boundary = {
        diff_id for diff_id, item in diffs.items()
        if item.get('impl') not in DIALECT_DIFF_BOUNDARIES
    }
    production_rules = {
        rule_id for rule_id, rule in compat.RULES.items()
        if 'production' in rule.profiles
    }
    assert production_rules == non_boundary
    assert production_rules <= set(diffs)


def test_test_only_diffs_registered_and_never_production():
    assert compat.TEST_ONLY_DIFFS
    for entry in compat.TEST_ONLY_DIFFS:
        rule_id = entry['id']
        assert rule_id in compat.RULES, rule_id
        rule = compat.RULES[rule_id]
        assert 'production' not in rule.profiles, rule_id
        assert rule.profiles, rule_id
        assert rule.stage == entry['stage']
    registered_test_only = {
        rule_id for rule_id, rule in compat.RULES.items()
        if 'production' not in rule.profiles
    }
    assert registered_test_only == {
        entry['id'] for entry in compat.TEST_ONLY_DIFFS
    }


def test_rules_entries_shape():
    valid_profiles = {'production', 'migration', 'test'}
    for rule_id, rule in compat.RULES.items():
        assert rule.stage in compat.STAGES, rule_id
        assert callable(rule.handler), rule_id
        assert rule.profiles, rule_id
        assert set(rule.profiles) <= valid_profiles, rule_id
        assert rule.owner == 'platform-core'
        assert rule.removal_phase
    for diff_id in compat.RULES:
        rule = compat.get_rule(diff_id)
        assert rule is compat.RULES[diff_id]
    assert compat.has_rule('placeholder_qmark')
    assert not compat.has_rule('__nope__')
