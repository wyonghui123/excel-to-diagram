# -*- coding: utf-8 -*-
"""PG 迁移执行适配器。

用途：让既有迁移里的 ``migrate_conn(conn)`` 以最小改动在 PostgreSQL 上重放
（仅用于 > PG_LEGACY_MAX_VERSION 且已补 ``migrate_pg`` 的迁移）。PG 基线已
包含目标表结构，因此这里会跳过已存在表的建表/建触发器语句，只重放数据
播种、回填与缺失列补齐。

本模块以下划线开头，不参与迁移扫描与执行。
"""
from __future__ import annotations

import json
import re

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


def _split_top_level(text: str):
    parts, buf, depth, quote = [], [], 0, None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                if i + 1 < len(text) and text[i + 1] == quote:
                    buf.append(text[i + 1])
                    i += 1
                else:
                    quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == '(':
            depth += 1
            buf.append(ch)
        elif ch == ')':
            depth -= 1
            buf.append(ch)
        elif ch == ',' and depth == 0:
            parts.append(''.join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = ''.join(buf).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def _find_top_level_from(text: str) -> int:
    """返回顶层 FROM 关键字起始下标（忽略引号与括号内），未找到返回 -1。"""
    quote = None
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            if ch == quote:
                if i + 1 < n and text[i + 1] == quote:
                    i += 1
                else:
                    quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        elif depth == 0 and ch in ' \t\r\n':
            j = i
            while j < n and text[j] in ' \t\r\n':
                j += 1
            if text[j:j + 4].upper() == 'FROM' and (
                    j + 4 >= n or not (text[j + 4].isalnum() or text[j + 4] == '_')):
                return i
        i += 1
    return -1


def _translate_ddl_types(sql: str) -> str:
    sql = re.sub(r'\bDATETIME\b', 'TIMESTAMP', sql, flags=re.I)
    sql = re.sub(r'\bTEXT\s*\(\s*\d+\s*\)', 'TEXT', sql, flags=re.I)
    sql = re.sub(r'\bREAL\b', 'DOUBLE PRECISION', sql, flags=re.I)
    return sql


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
            table = m.group(2)
            col_map = self._table_col_map(table)

            def _fix_bool_where(match):
                col = match.group(1)
                info = col_map.get(col) or col_map.get(col.lower()) or {}
                if str(info.get('type', '')).upper() != 'BOOLEAN':
                    return match.group(0)
                return 'WHERE %s = %s' % (
                    match.group(1), 'TRUE' if match.group(2) == '1' else 'FALSE')

            raw = re.sub(
                r'\bWHERE\s+["`]?(\w+)["`]?\s*=\s*([01])\b',
                _fix_bool_where, raw, flags=re.I)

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
            return self._adapt_insert_select(sql, m_sel)
        m = _INSERT_RE.match(sql)
        if not m:
            return sql
        table = m.group(1)
        cols = [c.strip().strip('"`') for c in m.group(2).split(',') if c.strip()]
        exprs = _split_top_level(m.group(3))
        col_map = self._table_col_map(table)
        if len(cols) != len(exprs):
            return sql
        changed = False
        param_idx = 0
        for i, (col, expr) in enumerate(zip(cols, exprs)):
            info = col_map.get(col) or col_map.get(col.lower()) or {}
            ctype = str(info.get('type', '')).upper()
            if expr == '?':
                if values is not None and param_idx < len(values):
                    v = values[param_idx]
                    values[param_idx] = self._coerce_value(ctype, v)
                param_idx += 1
                continue
            if ctype == 'BOOLEAN' and expr in ('0', '1'):
                exprs[i] = 'TRUE' if expr == '1' else 'FALSE'
                changed = True
        if changed:
            sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
                table, ', '.join(cols), ', '.join(exprs))
        return sql

    def _adapt_insert_select(self, sql, match):
        """INSERT INTO t (cols) SELECT exprs FROM ...：目标列为 boolean 时改写 0/1 常量。"""
        table = match.group(1)
        cols = [c.strip().strip('"`') for c in match.group(2).split(',') if c.strip()]
        rest = match.group(3)
        from_pos = _find_top_level_from(rest)
        select_part = rest if from_pos < 0 else rest[:from_pos]
        tail = '' if from_pos < 0 else rest[from_pos:]
        exprs = _split_top_level(select_part)
        if len(cols) != len(exprs):
            return sql
        col_map = self._table_col_map(table)
        changed = False
        for i, (col, expr) in enumerate(zip(cols, exprs)):
            info = col_map.get(col) or col_map.get(col.lower()) or {}
            if str(info.get('type', '')).upper() == 'BOOLEAN' and expr in ('0', '1'):
                exprs[i] = 'TRUE' if expr == '1' else 'FALSE'
                changed = True
        if not changed:
            return sql
        return 'INSERT INTO %s (%s) SELECT %s%s' % (
            table, ', '.join(cols), ', '.join(exprs), tail)

    @staticmethod
    def _coerce_value(ctype, value):
        if value is None:
            return value
        if ctype == 'BOOLEAN':
            if isinstance(value, bool):
                return value
            if isinstance(value, int) and value in (0, 1):
                return bool(value)
            if isinstance(value, str) and value.strip().lower() in ('0', '1', 'true', 'false'):
                return value.strip().lower() in ('1', 'true')
        if ctype in ('JSON', 'JSONB') and isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return value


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
