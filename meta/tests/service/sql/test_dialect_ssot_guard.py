# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: reason=方言 SSOT 守卫需以 SQLite 专有 token 做静态反例扫描; owner=platform-core; expires=2027-06-30; ref=docs/specs/spec-tenant-pg-rls-2026-12-16/spec-g1-dialect-diff-inventory-2027-01-02.md
"""G-1 M2-A 方言 SSOT 守卫：golden 快照 + DIALECT_DIFFS compat 解析 + 静态去重。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec-g1-dialect-diff-inventory-2027-01-02.md §8.6

本文件不执行 SQL（golden 仅字符串变换），双后端（sqlite/PG）下均应通过。
"""

from __future__ import annotations

import ast
import datetime
import decimal
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

_FIXTURE = Path(__file__).with_name('fixtures') / 'dialect_golden.json'
_REPO = Path(__file__).resolve().parents[4]

_COL_MAP = {
    'id': {'type': 'INTEGER'},
    'is_active': {'type': 'BOOLEAN'},
    'name': {'type': 'TEXT'},
    'payload': {'type': 'JSON'},
}


def _decode(value):
    if isinstance(value, list):
        return [_decode(v) for v in value]
    if isinstance(value, dict):
        tag = value.get('__type__')
        if tag == 'datetime':
            return datetime.datetime.fromisoformat(value['v'])
        if tag == 'date':
            return datetime.date.fromisoformat(value['v'])
        if tag == 'decimal':
            return decimal.Decimal(value['v'])
        if tag == 'tuple':
            return tuple(_decode(v) for v in value['v'])
        return {k: _decode(v) for k, v in value.items()}
    return value


def _encode(value):
    if isinstance(value, datetime.datetime):
        return {'__type__': 'datetime', 'v': value.isoformat()}
    if isinstance(value, datetime.date):
        return {'__type__': 'date', 'v': value.isoformat()}
    if isinstance(value, decimal.Decimal):
        return {'__type__': 'decimal', 'v': str(value)}
    if isinstance(value, tuple):
        return {'__type__': 'tuple', 'v': [_encode(v) for v in value]}
    if isinstance(value, list):
        return [_encode(v) for v in value]
    if isinstance(value, dict):
        return {k: _encode(v) for k, v in value.items()}
    return value


def _load_cases():
    data = json.loads(_FIXTURE.read_text(encoding='utf-8'))
    return data['cases']


def _make_meta(bool_cols=(), dt_cols=()):
    from meta.core.models import FieldType

    fields = []
    for col in bool_cols:
        fields.append(SimpleNamespace(db_column=col, field_type=FieldType.BOOLEAN))
    for col in dt_cols:
        fields.append(SimpleNamespace(db_column=col, field_type=FieldType.DATETIME))
    return SimpleNamespace(fields=fields)


def _run_case(case):
    from meta.core.dialect_strategies.pg import PGDialectStrategy
    from meta.core.models import FieldType
    from meta.core.schema_ddl.pg import PgDDLProvider
    from meta.migrations import _pg_migration_shim as shim

    target = case['target']
    args = _decode(case['args'])
    strategy = PGDialectStrategy()
    provider = PgDDLProvider()

    if target == 'strategy.normalize_sql':
        return strategy.normalize_sql(args['sql'], has_params=args['has_params'])
    if target == 'strategy.translate_ddl':
        return strategy.translate_ddl(args['sql'])
    if target == 'strategy.placeholders_to_question':
        return strategy.placeholders_to_question(args['sql'])
    if target == 'strategy.rewrite_now_and_ifnull':
        return strategy.rewrite_now_and_ifnull(args['sql'])
    if target == 'strategy.qualify_on_conflict_columns':
        return strategy.qualify_on_conflict_columns(args['sql'])
    if target == 'strategy.rewrite_rowid':
        return strategy.rewrite_rowid(args['sql'])
    if target == 'strategy.rewrite_sqlite_functions':
        return strategy.rewrite_sqlite_functions(args['sql'])
    if target == 'strategy.rewrite_bool_compare':
        return strategy.rewrite_bool_compare(args['sql'], args['names'])
    if target == 'strategy.normalize_value':
        return strategy.normalize_value(args['value'])
    if target == 'strategy.append_clause':
        return strategy.append_clause(args['sql'], args['clause'])
    if target == 'strategy.rewrite_insert_or':
        resolver = args['resolver']
        fn = (lambda table, cols, _r=resolver: list(_r)) if resolver is not None else None
        return strategy.rewrite_insert_or(args['sql'], fn)
    if target == 'strategy.rewrite_returning_id':
        has_id = args['has_id']
        return strategy.rewrite_returning_id(
            args['sql'], lambda table, _h=has_id: _h)
    if target == 'strategy.parse_pragma_table_info':
        return strategy.parse_pragma_table_info(args['sql'])
    if target == 'schema_ddl.negative_substr':
        return provider._rewrite_sqlite_negative_substr(args['sql'])
    if target == 'schema_ddl.rewrite_view_sql':
        meta = _make_meta(args['bool_cols'], args['dt_cols'])
        return provider.rewrite_view_sql(meta, args['sql'])
    if target == 'schema_ddl.partial_condition':
        meta = _make_meta(args['bool_cols'])
        return provider.partial_condition(meta, args['condition'])
    if target == 'schema_ddl.index_column_expression':
        meta = _make_meta([], args['dt_cols'])
        return provider.index_column_expression(meta, args['expr'])
    if target == 'schema_ddl.check_literal':
        field = SimpleNamespace(field_type=FieldType[args['field_type']])
        return provider.check_literal(field, args['value'])
    if target == 'schema_ddl.default_clause':
        field = SimpleNamespace(field_type=FieldType[args['field_type']],
                                default=args['default'])
        return provider.default_clause(field)
    if target == 'shim.translate_ddl_types':
        return shim._translate_ddl_types(args['sql'])
    if target == 'shim.coerce_value':
        return shim.PgMigrationConn._coerce_value(args['ctype'], args['value'])
    if target == 'shim.adapt_literals':
        ds = _FakeDs(_COL_MAP)
        conn = shim.PgMigrationConn(ds)
        vals = list(args['values']) if args['values'] is not None else None
        out_sql = conn._adapt_literals(args['sql'], vals)
        return {'sql': out_sql, 'values': vals}
    if target == 'shim.execute':
        ds = _FakeDs(args['col_map'])
        conn = shim.PgMigrationConn(ds)
        conn.execute(args['sql'])
        return {
            'calls': [
                [c[0], list(c[1]) if c[1] is not None else None]
                for c in ds.calls
            ]
        }
    raise AssertionError('未知 golden target: %s' % target)


class _FakeDs:
    def __init__(self, col_map):
        self.col_map = col_map
        self.calls = []

    def get_table_columns(self, table):
        return self.col_map

    def table_exists(self, name):
        return True

    def query(self, sql, params=None):
        return []

    def execute(self, sql, params=None):
        from meta.migrations import _pg_migration_shim as shim

        self.calls.append((sql, params))
        return shim._DummyCursor()


def test_golden_snapshots_byte_equal():
    cases = _load_cases()
    assert len(cases) >= 30, 'golden 快照用例数不足 30: %d' % len(cases)
    mismatches = []
    for case in cases:
        actual = _encode(_run_case(case))
        if actual != case['expected']:
            mismatches.append(
                '%s (%s): expected=%r actual=%r'
                % (case['id'], case['target'], case['expected'], actual)
            )
    assert not mismatches, 'golden 快照不一致:\n' + '\n'.join(mismatches)


def test_dialect_diffs_all_use_compat_key_or_boundary():
    from meta.core.backend_contracts import (
        DIALECT_DIFFS,
        resolve_dialect_diff_impl,
    )

    for entry in DIALECT_DIFFS:
        resolved = resolve_dialect_diff_impl(entry['impl'])
        assert resolved.kind in ('compat', 'boundary'), (
            'M2-A 后 DIALECT_DIFFS[%s] 应使用 compat: key 或 boundary: %s'
            % (entry['id'], entry['impl'])
        )
        if resolved.kind == 'compat':
            assert entry['impl'].startswith('compat:pg#')
            assert callable(resolved.handler)


def test_legacy_strategy_key_still_resolves():
    from meta.core.backend_contracts import resolve_dialect_diff_impl

    resolved = resolve_dialect_diff_impl('strategy:pg#normalize_sql')
    assert resolved.kind == 'strategy'
    assert resolved.backend == 'pg'
    assert callable(resolved.handler)


def test_compat_key_unknown_rule_fail_closed():
    from meta.core.backend_contracts import (
        BackendConfigError,
        resolve_dialect_diff_impl,
    )

    with pytest.raises(BackendConfigError):
        resolve_dialect_diff_impl('compat:pg#no_such_rule')
    with pytest.raises(BackendConfigError):
        resolve_dialect_diff_impl('compat:sqlite#placeholder_qmark')


_MIGRATED_MODULES = (
    'meta/core/schema_ddl/pg.py',
    'meta/migrations/_pg_migration_shim.py',
    'meta/core/sql_adapters.py',
)

_FORBIDDEN_DIALECT_TOKENS = (
    'PRAGMA',
    'sqlite_master',
    'AUTOINCREMENT',
    'INSERT\\s+OR\\s+(?:REPLACE|IGNORE)',
    'datetime\\s*\\(',
    'GROUP_CONCAT',
    'JULIA',
    'INSERT\\s+OR',
    'COALESCE\\(',
)


def _regex_calls_in_module(path: Path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    literal_strings = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        attr = func.attr if isinstance(func, ast.Attribute) else (
            func.id if isinstance(func, ast.Name) else '')
        if attr not in ('compile', 'sub', 'search', 'match', 'finditer', 'subn'):
            continue
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                literal_strings.append((node.lineno, arg.value))
    return literal_strings


def test_migrated_modules_have_no_private_dialect_regex():
    import re

    violations = []
    for rel in _MIGRATED_MODULES:
        for lineno, pattern in _regex_calls_in_module(_REPO / rel):
            for token in _FORBIDDEN_DIALECT_TOKENS:
                if re.search(token, pattern, re.I):
                    violations.append('%s:%d contains dialect token %r' % (
                        rel, lineno, token))
    assert not violations, 'M2-A 模块仍内联方言正则:\n' + '\n'.join(violations)
