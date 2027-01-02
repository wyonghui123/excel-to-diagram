# -*- coding: utf-8 -*-
"""PG 迁移执行适配器。

用途：让既有迁移里的 ``migrate_conn(conn)`` 以最小改动在 PostgreSQL 上重放
（仅用于 > PG_LEGACY_MAX_VERSION 且已补 ``migrate_pg`` 的迁移）。PG 基线已
包含目标表结构，因此这里会跳过已存在表的建表/建触发器语句，只重放数据
播种、回填与缺失列补齐。

本模块以下划线开头，不参与迁移扫描与执行。
"""
from __future__ import annotations

import re

from meta.core.pg_dialect_compat import ddl as _compat_ddl
from meta.core.pg_dialect_compat import dml as _compat_dml
from meta.core.pg_dialect_compat import params as _compat_params
from meta.core.pg_dialect_compat.dml import _split_top_level_csv as _split_top_level

_CREATE_TABLE_RE = re.compile(
    r'^CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["`]?(\w+)["`]?', re.I | re.S)
_CREATE_INDEX_RE = re.compile(
    r'^CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?["`]?(\w+)["`]?'
    r'\s+ON\s+["`]?(\w+)["`]?', re.I | re.S)
_ALTER_ADD_RE = re.compile(
    r'^ALTER\s+TABLE\s+["`]?(\w+)["`]?\s+ADD\s+(?:COLUMN\s+)?["`]?(\w+)["`]?'
    r'\s+(.*)$', re.I | re.S)
_INSERT_RE = re.compile(
    r'^INSERT\s+INTO\s+["`]?(\w+)["`]?\s*\(([^)]*)\)\s*VALUES\s*\((.*)\)\s*$',
    re.I | re.S)
_INSERT_SELECT_RE = re.compile(
    r'^INSERT\s+INTO\s+["`]?(\w+)["`]?\s*\(([^)]*)\)\s*SELECT\s+(.*)$',
    re.I | re.S)
_UPDATE_RE = re.compile(
    r'^UPDATE\s+["`]?(\w+)["`]?\s+SET\s+(.*?)(?:\s+WHERE\s+.*)?$', re.I | re.S)
_TRIGGER_DDL_RE = re.compile(r'^(?:CREATE\s+(?:TEMP\s+)?TRIGGER|DROP\s+TRIGGER)\b', re.I)
_TX_DDL_RE = re.compile(r'^(?:BEGIN|COMMIT|ROLLBACK)\b', re.I)
_UNSUPPORTED_REBUILD_RE = re.compile(
    r'^(?:DROP\s+TABLE|ALTER\s+TABLE\s+["`]?\w+["`]?\s+RENAME)\b', re.I)


class _DummyCursor:
    description = None
    rowcount = 0
    lastrowid = None

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def fetchmany(self, size=None):
        return []

    def __iter__(self):
        return iter(())

    def close(self):
        return None


def _translate_ddl_types(sql: str) -> str:
    return _compat_ddl.rewrite_ddl_types(sql)


class PgMigrationConn:
    """把迁移里的 DB-API 连接调用代理到 PostgreSQLAdapter。"""

    is_pg_shim = True
    dialect = 'postgresql'

    def __init__(self, data_source):
        self.ds = data_source
        self._columns_cache = {}

    # ---- DB-API 兼容层 ----
    def execute(self, sql, params=None):
        raw = (sql or '').strip()
        if not raw:
            return _DummyCursor()
        up = raw.upper()
        if _TX_DDL_RE.match(up):
            return _DummyCursor()
        if _TRIGGER_DDL_RE.match(up):
            return _DummyCursor()

        m = _CREATE_TABLE_RE.match(raw)
        if m:
            if self.schema_has_table(m.group(1)):
                return _DummyCursor()
            raw = _translate_ddl_types(raw)

        m = _CREATE_INDEX_RE.match(raw)
        if m:
            if self.schema_index_exists(m.group(1)):
                return _DummyCursor()
            raw = _compat_dml.rewrite_bool_where_literals(
                raw, self._table_col_map(m.group(2)))

        m = _ALTER_ADD_RE.match(raw)
        if m:
            table, column, coldef = m.group(1), m.group(2), m.group(3)
            existing = {c.lower() for c in self.schema_table_columns(table)}
            if column.lower() in existing:
                return _DummyCursor()
            raw = 'ALTER TABLE %s ADD COLUMN %s %s' % (
                table, column, _translate_ddl_types(coldef))

        if _UNSUPPORTED_REBUILD_RE.match(up):
            raise RuntimeError('PG migrate shim 不支持表重建语句: %s' % raw[:160])

        sql2, params2 = self._adapt(raw, params)
        cur = self.ds.execute(sql2, params2)
        return cur

    def executemany(self, sql, seq_of_params):
        last = _DummyCursor()
        for params in seq_of_params:
            last = self.execute(sql, params)
        return last

    def commit(self):
        return None

    def rollback(self):
        return None

    def close(self):
        return None

    # ---- schema 探测（供 _migration_schema 调用）----
    def _table_col_map(self, table):
        key = table.lower()
        if key not in self._columns_cache:
            try:
                self._columns_cache[key] = self.ds.get_table_columns(table)
            except Exception:  # noqa: BLE001
                self._columns_cache[key] = {}
        return self._columns_cache[key]

    def schema_has_table(self, name):
        try:
            return bool(self.ds.table_exists(name))
        except Exception:  # noqa: BLE001
            return False

    def schema_table_columns(self, table):
        return list(self._table_col_map(table).keys())

    def schema_index_names(self, table):
        try:
            rows = self.ds.query(
                "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
                "AND tablename = %s", (table,))
            return [r.get('indexname') for r in rows]
        except Exception:  # noqa: BLE001
            return []

    def schema_index_exists(self, index_name):
        try:
            rows = self.ds.query(
                "SELECT 1 AS ok FROM pg_indexes WHERE schemaname = current_schema() "
                "AND indexname = %s", (index_name,))
            return bool(rows)
        except Exception:  # noqa: BLE001
            return False

    def schema_table_sql(self, table):
        try:
            cols = self.ds.query(
                "SELECT a.attname AS column_name, "
                "format_type(a.atttypid, a.atttypmod) AS data_type, "
                "a.attnotnull AS not_null, "
                "pg_get_expr(d.adbin, d.adrelid) AS column_default "
                "FROM pg_attribute a "
                "JOIN pg_class c ON c.oid = a.attrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid "
                "AND d.adnum = a.attnum "
                "WHERE n.nspname = current_schema() AND c.relname = %s "
                "AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum",
                (table,))
            parts = []
            for row in cols:
                piece = '%s %s' % (row.get('column_name'),
                                   row.get('data_type'))
                if row.get('not_null'):
                    piece += ' NOT NULL'
                if row.get('column_default'):
                    piece += ' DEFAULT %s' % row.get('column_default')
                parts.append(piece)
            checks = self.ds.query(
                "SELECT pg_get_constraintdef(con.oid) AS definition "
                "FROM pg_constraint con "
                "JOIN pg_class c ON c.oid = con.conrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = current_schema() AND c.relname = %s "
                "AND con.contype = 'c' ORDER BY con.conname", (table,))
            for row in checks:
                definition = str(row.get('definition') or '')
                if definition:
                    parts.append(definition)
            if parts:
                return ' '.join(parts)
        except Exception:  # noqa: BLE001
            pass
        cols = self.schema_table_columns(table)
        return ' '.join(cols)

    # ---- 参数/布尔适配 ----
    def _adapt(self, sql, params):
        if not params:
            return self._adapt_literals(sql, None), None
        values = list(params)
        sql = self._adapt_literals(sql, values)
        return sql, tuple(values)

    def _adapt_literals(self, sql, values):
        m_sel = _INSERT_SELECT_RE.match(sql)
        if m_sel and not _INSERT_RE.match(sql):
            return _compat_dml.rewrite_bool_insert_select_literals(
                sql, self._table_col_map(m_sel.group(1)))
        m = _INSERT_RE.match(sql)
        if not m:
            return sql
        table = m.group(1)
        col_map = self._table_col_map(table)
        original_sql = sql
        sql = _compat_dml.rewrite_bool_insert_literals(sql, col_map)
        if sql != original_sql:
            m = _INSERT_RE.match(sql)
            cols_norm = [
                c.strip().strip('"`') for c in m.group(2).split(',') if c.strip()
            ]
            exprs_norm = _split_top_level(m.group(3))
            sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
                m.group(1), ', '.join(cols_norm), ', '.join(exprs_norm))
        m = _INSERT_RE.match(sql)
        cols = [c.strip().strip('"`') for c in m.group(2).split(',') if c.strip()]
        exprs = _split_top_level(m.group(3))
        if len(cols) != len(exprs):
            return sql
        param_idx = 0
        for col, expr in zip(cols, exprs):
            if expr != '?':
                continue
            info = col_map.get(col) or col_map.get(col.lower()) or {}
            ctype = str(info.get('type', '')).upper()
            if values is not None and param_idx < len(values):
                values[param_idx] = self._coerce_value(ctype, values[param_idx])
            param_idx += 1
        return sql

    @staticmethod
    def _coerce_value(ctype, value):
        return _compat_params.coerce_value(value, ctype, 'migration')


def run_pg_migration_conn(data_source, migrate_conn):
    """用 PG shim 执行既有 migrate_conn 逻辑；异常交由 runner 回滚。"""
    # PG baseline 的 tenant_id 默认值取 current_setting('app.tenant_id')::int，
    # 迁移内未显式传 tenant_id 的 INSERT 需要事务级租户上下文。
    try:
        data_source.execute("SELECT set_config('app.tenant_id', '1', true)")
    except Exception:  # noqa: BLE001 - 兼容非 PG 数据源或无此 GUC 的测试替身
        pass
    conn = PgMigrationConn(data_source)
    result = migrate_conn(conn)
    return True if result is None else bool(result)


def run_pg_verify_conn(data_source, verify_conn):
    """用 PG shim 执行既有 verify_conn 逻辑（不落盘、不改数据）。"""
    try:
        data_source.execute("SELECT set_config('app.tenant_id', '1', true)")
    except Exception:  # noqa: BLE001 - 兼容非 PG 数据源或无此 GUC 的测试替身
        pass
    conn = PgMigrationConn(data_source)
    result = verify_conn(conn)
    if isinstance(result, dict):
        return bool(result.get('ok'))
    return bool(result)
