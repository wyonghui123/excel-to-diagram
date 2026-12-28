# -*- coding: utf-8 -*-
"""
SQL 数据源适配器

提供关系型数据库的通用实现和具体适配器：
- SQLDataSource: SQL 数据源基类
- SQLiteAdapter: SQLite 适配器（支持连接池模式）
- MySQLAdapter: MySQL 适配器（预留）
- PostgreSQLAdapter: PostgreSQL 适配器（预留）
"""

import datetime
import re
import sqlite3
import threading
import time
import logging
import os
from abc import abstractmethod
from contextlib import contextmanager
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)

# [FIX 2026-06-04] Strip Element Plus sortable column index suffix.
# Frontend (el-table) sends ordering like "-updated_at:1" where ":1" is the
# column index in the columns array, not part of the field name. Without
# stripping, SQLite would treat ":1" as a parameter binding and resolve
# the column name to "updated_at" (causing "no such column" errors for
# virtual fields like updated_at from audit_aspect).
_SORTABLE_INDEX_SUFFIX = re.compile(r':\d+$')

# [FIX 2026-06-04] Per-thread cache for PRAGMA table_info results,
# used to validate that ORDER BY fields exist in the table before
# emitting SQL (prevents 400 errors on virtual/missing columns).
_table_columns_cache: Dict[str, frozenset] = {}
_table_columns_lock = threading.Lock()

from meta.core.datasource import DataSource, DataSourceType, DataSourceFactory
from meta.core.db_backends import SQLITE_AUTOINCREMENT_TOKEN
from meta.core.models import FieldType
from meta.core.table_name_validator import validate_table_name

_DOLLAR_QUOTE_RE = re.compile(r'\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$')

# ---------------------------------------------------------------------------
# [P1-7] PgBouncer transaction pooling 契约（静态 + 运行时检查）
# 事务池下同一客户端连接会在事务间被复用/切换后端，以下会话级 SQL 一律禁止：
# - 会话级 SET / RESET / DISCARD（允许 SET LOCAL / SET TRANSACTION / SET CONSTRAINTS）
# - 会话级 pg_advisory_lock() / pg_advisory_unlock() / pg_try_advisory_lock() 等
#   （迁移互斥必须用事务级 pg_advisory_xact_lock）
# ---------------------------------------------------------------------------
PGBOUNCER_FORBIDDEN_SQL_PATTERNS = (
    (re.compile(r'^\s*SET\s+(?!LOCAL\b|TRANSACTION\b|CONSTRAINTS\b)', re.I),
     'session-level SET'),
    (re.compile(r'^\s*(?:RESET|DISCARD)\b', re.I),
     'session-level RESET/DISCARD'),
    (re.compile(r'\bpg_(?:try_)?advisory_(?:un)?lock(?:_all)?\s*\(', re.I),
     'session-level pg_advisory_lock()'),
)


def pgbouncer_transaction_pooling_violation(sql: str) -> Optional[str]:
    """返回违反 PgBouncer 事务池契约的标签；合规返回 None。"""
    if not sql:
        return None
    for pattern, label in PGBOUNCER_FORBIDDEN_SQL_PATTERNS:
        if pattern.search(sql):
            return label
    return None


def translate_sql_to_postgres(sql: str, has_params: bool = True) -> str:
    """把 SQLite 风格 ``?`` 占位符 SQL 转为 psycopg2 可执行 SQL。

    - ``has_params=False``：psycopg2 不做参数插值，原样返回；
    - ``has_params=True``：psycopg2 走 Python ``%`` 插值：
      1) 字符串 / 标识符 / 注释 / dollar-quote 内的 ``%`` 转义为 ``%%``；
      2) 字面量之外的 ``%s`` 原生占位符保留，孤立 ``%`` 转义为 ``%%``；
      3) 字面量之外的 ``?`` 替换为 ``%s``。
    """
    if not sql or not has_params:
        return sql

    out = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            out.append(sql[i:j].replace('%', '%%'))
            i = j
            continue
        if ch == '"':
            j = i + 1
            while j < n:
                if sql[j] == '"':
                    if j + 1 < n and sql[j + 1] == '"':
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            out.append(sql[i:j].replace('%', '%%'))
            i = j
            continue
        if ch == '-' and sql.startswith('--', i):
            j = sql.find('\n', i)
            if j == -1:
                j = n
            out.append(sql[i:j].replace('%', '%%'))
            i = j
            continue
        if ch == '/' and sql.startswith('/*', i):
            j = sql.find('*/', i + 2)
            j = n if j == -1 else j + 2
            out.append(sql[i:j].replace('%', '%%'))
            i = j
            continue
        if ch == '$':
            m = _DOLLAR_QUOTE_RE.match(sql, i)
            if m:
                tag = m.group(0)
                end = sql.find(tag, i + len(tag))
                j = n if end == -1 else end + len(tag)
                out.append(sql[i:j].replace('%', '%%'))
                i = j
                continue
        if ch == '?':
            out.append('%s')
        elif ch == '%':
            if i + 1 < n and sql[i + 1] == 's':
                out.append('%s')
                i += 2
                continue
            out.append('%%')
        else:
            out.append(ch)
        i += 1
    return ''.join(out)


_PG_DDL_CREATE_TABLE_RE = re.compile(
    r"^\s*CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?\"?([A-Za-z_]\w*)\"?",
    re.IGNORECASE,
)
_PG_DDL_AUTO_PK_RE = re.compile(
    r"(?P<col>\"?[A-Za-z_]\w*\"?)\s+INTEGER\s+PRIMARY\s+KEY(?:\s+"
    + SQLITE_AUTOINCREMENT_TOKEN + r"){0,1}\b",
    re.IGNORECASE,
)
_PG_INSERT_OR_RE = re.compile(
    r"^\s*INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO\s+", re.IGNORECASE
)
_PG_INSERT_COLS_RE = re.compile(
    r"^\s*INSERT\s+INTO\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*VALUES\s*\(", re.IGNORECASE
)
_PG_INSERT_INTO_RE = re.compile(
    r'^\s*INSERT\s+INTO\s+(?:"?\w+"?\.)?"?([A-Za-z_][A-Za-z0-9_]*)"?',
    re.IGNORECASE,
)
_PG_SQLITE_NOW_RE = re.compile(r"\bdatetime\s*\(\s*'now'\s*\)", re.IGNORECASE)
_PG_IFNULL_RE = re.compile(r"\bIFNULL\s*\(", re.IGNORECASE)
_PG_INSERT_TABLE_COLS_RE = re.compile(
    r'^\s*INSERT\s+INTO\s+(?:"?\w+"?\.)?"?([A-Za-z_][A-Za-z0-9_]*)"?\s*\(([^)]*)\)',
    re.IGNORECASE,
)
_PG_CONFLICT_DO_UPDATE_RE = re.compile(r"\bDO\s+UPDATE\s+SET\b", re.IGNORECASE)
_PG_PRAGMA_TABLE_INFO_RE = re.compile(
    r'^\s*PRAGMA\s+table_info\s*\(\s*"{0,1}([A-Za-z_][A-Za-z0-9_]*)"{0,1}\s*\)\s*;{0,1}\s*$',
    re.IGNORECASE,
)
_PG_PRAGMA_TABLE_INFO_SQL = (
    "SELECT (a.attnum - 1) AS cid, a.attname AS name, "
    "format_type(a.atttypid, a.atttypmod) AS type, "
    "CASE WHEN a.attnotnull THEN 1 ELSE 0 END AS notnull, "
    "pg_get_expr(d.adbin, d.adrelid) AS dflt_value, "
    "CASE WHEN pk.attnum IS NOT NULL THEN 1 ELSE 0 END AS pk "
    "FROM pg_attribute a "
    "JOIN pg_class c ON c.oid = a.attrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
    "LEFT JOIN (SELECT con.conrelid, unnest(con.conkey) AS attnum "
    "           FROM pg_constraint con WHERE con.contype = 'p') pk "
    "  ON pk.conrelid = a.attrelid AND pk.attnum = a.attnum "
    "WHERE n.nspname = current_schema() AND c.relname = %s "
    "AND a.attnum > 0 AND NOT a.attisdropped "
    "ORDER BY a.attnum"
)


def translate_sqlite_ddl_to_postgres(sql: str) -> str:
    """把 SQLite 风格 DDL 的自增主键改写为 PG 等价语义。

    SQLite 的 ``INTEGER PRIMARY KEY [AUTOINCREMENT]`` 是 rowid 别名，缺省取
    ``MAX(id)+1``（显式写 id 也合法且不回退）；PG 的 ``INTEGER PRIMARY KEY``
    没有默认值，IDENTITY 序列又不会感知显式 id（会撞主键）。因此改为保留普通
    PRIMARY KEY，并追加 BEFORE INSERT 触发器实现 ``MAX(col)+1``。
    仅作用于 ``CREATE TABLE`` 语句；DDL 无参数时 psycopg2 支持多语句执行。
    """
    if not sql:
        return sql
    m = _PG_DDL_CREATE_TABLE_RE.match(sql)
    if not m:
        return sql
    matches = list(_PG_DDL_AUTO_PK_RE.finditer(sql))
    if not matches:
        return sql
    if re.search(r"\bGENERATED\s+(?:ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY\b", sql, re.I):
        return sql
    table = m.group(1)
    col = matches[0].group('col').strip('"')
    rewritten = _PG_DDL_AUTO_PK_RE.sub(
        lambda mm: '%s INTEGER PRIMARY KEY' % mm.group('col'), sql
    ).rstrip().rstrip(';')
    func = 'pgaic_%s' % table.lower()
    trig = 'pgaic_%s_trg' % table.lower()
    trigger_sql = (
        '; CREATE OR REPLACE FUNCTION %(f)s() RETURNS trigger AS $pgaic$ '
        'BEGIN IF NEW."%(c)s" IS NULL THEN '
        'SELECT COALESCE(MAX("%(c)s"), 0) + 1 INTO NEW."%(c)s" FROM "%(t)s"; '
        'END IF; RETURN NEW; END $pgaic$ LANGUAGE plpgsql; '
        'CREATE OR REPLACE TRIGGER %(tr)s BEFORE INSERT ON "%(t)s" '
        'FOR EACH ROW EXECUTE FUNCTION %(f)s()'
    ) % {'f': func, 'tr': trig, 'c': col, 't': table}
    return rewritten + trigger_sql


def _pg_placeholders_to_question(sql: str) -> str:
    """把字面量之外的 ``%s`` 占位符还原为 ``?``（供租户改写器/sqlglot 解析）。

    仅改写引号/注释/dollar-quote 之外的 ``%s``；最终仍由
    ``translate_sql_to_postgres`` 转回 ``%s`` 并转义字面量中的 ``%``。
    """
    if not sql or '%s' not in sql:
        return sql
    out = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            out.append(sql[i:j])
            i = j
            continue
        if ch == '"':
            j = i + 1
            while j < n:
                if sql[j] == '"':
                    if j + 1 < n and sql[j + 1] == '"':
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            out.append(sql[i:j])
            i = j
            continue
        if ch == '-' and sql.startswith('--', i):
            j = sql.find('\n', i)
            if j == -1:
                j = n
            out.append(sql[i:j])
            i = j
            continue
        if ch == '/' and sql.startswith('/*', i):
            j = sql.find('*/', i + 2)
            j = n if j == -1 else j + 2
            out.append(sql[i:j])
            i = j
            continue
        if ch == '$':
            m = _DOLLAR_QUOTE_RE.match(sql, i)
            if m:
                tag = m.group(0)
                end = sql.find(tag, i + len(tag))
                j = n if end == -1 else end + len(tag)
                out.append(sql[i:j])
                i = j
                continue
        if ch == '%' and i + 1 < n and sql[i + 1] == 's':
            out.append('?')
            i += 2
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def _skip_sql_verbatim(sql: str, i: int) -> int:
    """若 ``sql[i]`` 是字符串/标识符/注释/dollar-quote 起点，返回其结束位置。"""
    n = len(sql)
    ch = sql[i]
    if ch in ("'", '"'):
        quote = ch
        j = i + 1
        while j < n:
            if sql[j] == quote:
                if j + 1 < n and sql[j + 1] == quote:
                    j += 2
                    continue
                return j + 1
            j += 1
        return n
    if ch == '-' and sql.startswith('--', i):
        j = sql.find('\n', i)
        return n if j == -1 else j
    if ch == '/' and sql.startswith('/*', i):
        j = sql.find('*/', i + 2)
        return n if j == -1 else j + 2
    if ch == '$':
        m = _DOLLAR_QUOTE_RE.match(sql, i)
        if m:
            tag = m.group(0)
            end = sql.find(tag, i + len(tag))
            return n if end == -1 else end + len(tag)
    return -1


def _find_matching_paren(sql: str, open_idx: int) -> int:
    depth = 0
    i = open_idx
    n = len(sql)
    while i < n:
        end = _skip_sql_verbatim(sql, i)
        if end != -1:
            i = end
            continue
        ch = sql[i]
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _split_top_level_args(text: str) -> List[str]:
    args: List[str] = []
    depth = 0
    start = 0
    i = 0
    n = len(text)
    while i < n:
        end = _skip_sql_verbatim(text, i)
        if end != -1:
            i = end
            continue
        ch = text[i]
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        elif ch == ',' and depth == 0:
            args.append(text[start:i].strip())
            start = i + 1
        i += 1
    tail = text[start:].strip()
    if tail or args:
        args.append(tail)
    return args


def _pg_group_concat_sql(args: List[str]) -> str:
    if not args or not args[0]:
        return "string_agg('', '')"
    first = args[0].strip()
    distinct = False
    m = re.match(r'^DISTINCT\s+(.*)$', first, re.IGNORECASE | re.DOTALL)
    if m:
        distinct = True
        first = m.group(1).strip()
    sep = args[1].strip() if len(args) > 1 and args[1].strip() else "','"
    inner = 'CAST(%s AS TEXT)' % first
    if distinct:
        return 'string_agg(DISTINCT %s, %s)' % (inner, sep)
    return 'string_agg(%s, %s)' % (inner, sep)


def _pg_rewrite_sqlite_functions(sql: str) -> str:
    """SQLite 方言函数 → PG 等价写法（GROUP_CONCAT / 标量 MIN/MAX）。"""
    if not sql:
        return sql
    out: List[str] = []
    i = 0
    n = len(sql)
    while i < n:
        end = _skip_sql_verbatim(sql, i)
        if end != -1:
            out.append(sql[i:end])
            i = end
            continue
        ch = sql[i]
        if ch.isalpha() or ch == '_':
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == '_'):
                j += 1
            word = sql[i:j]
            k = j
            while k < n and sql[k] in ' \t\r\n':
                k += 1
            upper = word.upper()
            if k < n and sql[k] == '(' and upper in (
                'GROUP_CONCAT', 'MIN', 'MAX', 'JULIANDAY'
            ):
                close = _find_matching_paren(sql, k)
                if close != -1:
                    inner = _pg_rewrite_sqlite_functions(sql[k + 1:close])
                    args = _split_top_level_args(inner)
                    if upper == 'GROUP_CONCAT':
                        out.append(_pg_group_concat_sql(args))
                        i = close + 1
                        continue
                    if upper == 'JULIANDAY':
                        out.append(
                            '(EXTRACT(EPOCH FROM CAST(%s AS TIMESTAMP)) / 86400.0)'
                            % inner
                        )
                        i = close + 1
                        continue
                    if len(args) >= 2:
                        fn = 'LEAST' if upper == 'MIN' else 'GREATEST'
                        out.append('%s(%s)' % (fn, inner))
                        i = close + 1
                        continue
                    out.append('%s(%s)' % (word, inner))
                    i = close + 1
                    continue
            out.append(word)
            i = j
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def _pg_qualify_on_conflict_columns(command: str) -> str:
    """``ON CONFLICT DO UPDATE SET`` 中裸列名在 PG 下与 excluded 混淆，
    为 SET/WHERE 表达式里的目标列补上表名前缀（赋值左侧除外）。"""
    if not command or not _PG_CONFLICT_DO_UPDATE_RE.search(command):
        return command
    m = _PG_INSERT_TABLE_COLS_RE.match(command)
    if not m:
        return command
    table = m.group(1)
    cols = {
        part.strip().strip('"').lower()
        for part in m.group(2).split(',')
        if part.strip()
    }
    if not cols:
        return command
    dm = _PG_CONFLICT_DO_UPDATE_RE.search(command)
    prefix = command[:dm.end()]
    suffix = command[dm.end():]
    out: List[str] = []
    i = 0
    n = len(suffix)
    while i < n:
        end = _skip_sql_verbatim(suffix, i)
        if end != -1:
            out.append(suffix[i:end])
            i = end
            continue
        ch = suffix[i]
        if ch.isalpha() or ch == '_':
            j = i + 1
            while j < n and (suffix[j].isalnum() or suffix[j] == '_'):
                j += 1
            word = suffix[i:j]
            prev = suffix[i - 1] if i > 0 else ' '
            k = j
            while k < n and suffix[k] in ' \t\r\n':
                k += 1
            is_lhs = (
                k < n and suffix[k] == '='
                and (k + 1 >= n or suffix[k + 1] != '=')
            )
            if word.lower() in cols and prev != '.' and not is_lhs:
                out.append('%s.%s' % (table, word))
            else:
                out.append(word)
            i = j
            continue
        out.append(ch)
        i += 1
    return prefix + ''.join(out)


def _pg_rewrite_rowid(sql: str) -> str:
    """把 SQLite 伪列 ``rowid`` 映射为 PG 主键 ``id``（字面量之外）。"""
    if not sql or 'rowid' not in sql.lower():
        return sql
    out: List[str] = []
    i = 0
    n = len(sql)
    while i < n:
        end = _skip_sql_verbatim(sql, i)
        if end != -1:
            out.append(sql[i:end])
            i = end
            continue
        ch = sql[i]
        if ch.isalpha() or ch == '_':
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == '_'):
                j += 1
            word = sql[i:j]
            out.append('id' if word.lower() == 'rowid' else word)
            i = j
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def _pg_normalize_value(value: Any) -> Any:
    """把 PG 日期/时间对象归一为 SQLite 风格字符串，保持服务层语义一致。"""
    if isinstance(value, datetime.datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(value, datetime.date):
        return value.isoformat()
    return value


class SQLDataSource(DataSource):
    """
    SQL 数据源基类
    
    提供关系型数据库的通用实现，子类只需实现特定的 SQL 方言差异。
    """
    
    TYPE_MAPPING = {
        FieldType.STRING: "VARCHAR(200)",
        FieldType.INTEGER: "INTEGER",
        FieldType.FLOAT: "REAL",
        FieldType.BOOLEAN: "INTEGER",
        FieldType.DATETIME: "DATETIME",
        FieldType.TEXT: "TEXT",
        FieldType.JSON: "TEXT",
    }
    
    def __init__(self):
        self._connection = None
        self._cursor = None
        # [TEST-EFF P1-5] 最近一次访问时间，供有界数据源缓存按 LRU 淘汰
        self._last_used = time.time()

    def _ensure_pool(self) -> None:
        """确保连接可用 — 基类空实现（池化适配器覆盖）。"""
    
    @property
    def in_transaction(self) -> bool:
        return getattr(self, '_in_transaction', False)
    
    @property
    def is_connected(self) -> bool:
        return self._connection is not None
    
    @property
    @abstractmethod
    def dialect(self) -> str:
        """返回 SQL 方言"""
        pass
    
    def get_sql_type(self, field_type: FieldType) -> str:
        """获取 SQL 类型"""
        return self.TYPE_MAPPING.get(field_type, "TEXT")
    
    def generate_column_def(self, column_name: str, column_def: Dict) -> str:
        """
        生成列定义 SQL
        
        Args:
            column_name: 列名
            column_def: 列定义
            
        Returns:
            列定义 SQL
        """
        parts = [column_name]
        
        col_type = column_def.get("type", "TEXT")
        parts.append(col_type)
        
        if column_def.get("primary_key"):
            parts.append(self._primary_key_clause())
        elif column_def.get("unique"):
            parts.append("UNIQUE")
        
        if column_def.get("required") and not column_def.get("primary_key"):
            parts.append("NOT NULL")
        
        default = column_def.get("default")
        if default is not None:
            parts.append("DEFAULT {0}".format(self._default_sql_literal(default)))
        
        return " ".join(parts)
    
    def _default_sql_literal(self, value: Any) -> str:
        """列默认值的 SQL 字面量（子类可按方言覆盖，如 PG 布尔用 TRUE/FALSE）。"""
        if isinstance(value, bool):
            return "1" if value else "0"
        if isinstance(value, str):
            return "'{0}'".format(value)
        return str(value)
    
    @abstractmethod
    def _primary_key_clause(self) -> str:
        """返回主键子句"""
        pass
    
    @abstractmethod
    def _auto_increment_clause(self) -> str:
        """返回自增子句"""
        pass
    
    def create_table(self, table_name: str, columns: Dict[str, Dict], **options) -> bool:
        """创建表"""
        table_name = validate_table_name(table_name)
        column_defs = []
        primary_key = options.get("primary_key", "id")
        foreign_keys = options.get("foreign_keys", [])
        
        for col_name, col_def in columns.items():
            col_def_copy = col_def.copy()
            if col_name == primary_key:
                col_def_copy["primary_key"] = True
                col_def_copy["type"] = self._auto_increment_type()
            column_defs.append(self.generate_column_def(col_name, col_def_copy))
        
        for fk in foreign_keys:
            fk_clause = "FOREIGN KEY ({0}) REFERENCES {1}({2})".format(
                fk["column"], fk["ref_table"], fk["ref_column"]
            )
            column_defs.append(fk_clause)
        
        sql = "CREATE TABLE IF NOT EXISTS {0} (\n    {1}\n)".format(
            table_name,
            ",\n    ".join(column_defs)
        )
        
        try:
            self.execute(sql)
            if not self.in_transaction:
                self.commit()
            # [租户模型 P2] 运行期建表可能带 tenant_id 列，失效列探针缓存
            try:
                from meta.core.tenant_sql_guard import reset_tenant_column_cache

                reset_tenant_column_cache(table_name)
            except Exception:  # noqa: BLE001 - 缓存清理失败不影响建表结果
                pass
            return True
        except Exception as e:
            logger.error("Create table failed: %s", str(e))
            return False
    
    @abstractmethod
    def _auto_increment_type(self) -> str:
        """返回自增字段类型"""
        pass
    
    def add_column(self, table_name: str, column_name: str, column_def: Dict) -> bool:
        """添加列"""
        table_name = validate_table_name(table_name)
        col_sql = self.generate_column_def(column_name, column_def)
        sql = "ALTER TABLE {0} ADD COLUMN {1}".format(table_name, col_sql)
        
        try:
            self.execute(sql)
            self.commit()
            # [租户模型 P2] 新增列可能就是 tenant_id，失效列探针缓存
            try:
                from meta.core.tenant_sql_guard import reset_tenant_column_cache

                reset_tenant_column_cache(table_name)
            except Exception:  # noqa: BLE001 - 缓存清理失败不影响加列结果
                pass
            return True
        except Exception as e:
            logger.error("Add column failed: %s", str(e))
            return False
    
    def create_index(self, table_name: str, column_name: str, index_name: Optional[str] = None) -> bool:
        """创建索引"""
        table_name = validate_table_name(table_name)
        if not index_name:
            index_name = "idx_{0}_{1}".format(table_name, column_name)
        
        sql = "CREATE INDEX IF NOT EXISTS {0} ON {1}({2})".format(
            index_name, table_name, column_name
        )
        
        try:
            self.execute(sql)
            self.commit()
            return True
        except Exception as e:
            logger.error("Create index failed: %s", str(e))
            return False
    
    @staticmethod
    def _tenant_sql_rewrite_mode() -> str:
        """租户 SQL 改写模式（``TENANT_SQL_REWRITE``，默认 shadow）。"""
        return os.environ.get('TENANT_SQL_REWRITE', 'shadow').strip().lower()

    def _tenant_rewrite_sql(self, command: str, params: Optional[tuple]):
        """执行入口统一改写租户谓词（T5.2 / T7.5，MySQL/PG 共用）。

        - ``off`` / 非法值：原样执行
        - ``shadow``：只记录不改写
        - ``enforce``：没有显式租户上下文时由改写器抛 ``TenantContextMissingError``
          （不再回落默认租户 1）
        - ``system_scope``：显式跨租户/平台白名单，原样执行
        """
        mode = self._tenant_sql_rewrite_mode()
        if mode not in ('shadow', 'enforce'):
            return command, params

        from meta.core.tenant_context import explicit_tenant_id, is_system_scope

        if is_system_scope():
            return command, params

        from meta.core.tenant_sql_rewriter import rewrite_sql

        tenant_id = explicit_tenant_id() if mode == 'enforce' else None
        return rewrite_sql(command, params, tenant_id=tenant_id, mode=mode, data_source=self)

    def _tenant_write_value(self, table_name: str) -> Optional[int]:
        """写路径应落库的租户 ID（fail-closed，T7.5）。

        - ``off`` / ``shadow``（默认 shadow）：沿用 ``current_tenant_id()``（无上下文回落 1，保持旧行为）
        - ``enforce``：只接受显式上下文，缺失抛 ``TenantContextMissingError``
        - ``system_scope``：返回 None，表示旁路由调用方显式 data / 列默认值决定
        """
        from meta.core.tenant_context import (
            current_tenant_id,
            explicit_tenant_id,
            is_system_scope,
        )

        if is_system_scope():
            return None
        if self._tenant_sql_rewrite_mode() != 'enforce':
            return current_tenant_id()

        tenant_id = explicit_tenant_id()
        if tenant_id is None:
            from meta.core.tenant_sql_rewriter import TenantContextMissingError

            raise TenantContextMissingError(
                'tenant context is required to write tenant-scoped table: %s' % table_name
            )
        return tenant_id

    def _stamp_uid(self, table_name: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """[uid S1 2026-11-21] 插入路径身份盖章（与 tenant_id 同一层）。

        - 表无 ``uid`` 列（未迁移旧库）→ 原样返回，不阻断旧库写入；
        - 调用方显式传 ``uid``（迁移导入）→ 保留原值，但必须格式合法；
        - 其余情况按注册表类型码生成新 uid；类型码未登记抛 ``UidError``。
        """
        from meta.core.uid import UidError, is_valid_uid, new_uid, type_code_for_table

        if data.get('uid') is not None:
            if not is_valid_uid(data['uid']):
                raise UidError('uid 格式非法: %r' % (data['uid'],))
            return data
        # 显式 uid=None 视为未提供（交给盖章 / 后续回填）
        data = {k: v for k, v in data.items() if k != 'uid'}

        from meta.core.tenant_sql_guard import has_uid_column

        if not has_uid_column(self, table_name):
            return data
        return dict(data, uid=new_uid(type_code_for_table(table_name)))

    def _stamp_source_uid(self, table_name: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """[S3 2026-11-21] ``source_doc_no`` 统一存来源 uid。

        只有同时给了 ``source_doc_type`` 与 ``source_doc_id`` 且原值不是合法 uid
        时才解析；解析失败保持原值（不阻断写入，悬空由每日检测兜底）。
        """
        from meta.core.collab_ref import (
            SOURCE_ID_FIELD,
            SOURCE_NO_FIELD,
            SOURCE_TYPE_FIELD,
            normalize_source_ref,
        )

        if data.get(SOURCE_TYPE_FIELD) is None or data.get(SOURCE_ID_FIELD) is None:
            return data
        from meta.core.tenant_sql_guard import has_uid_column

        if not has_uid_column(self, table_name):
            return data
        try:
            return normalize_source_ref(self, data)
        except Exception as exc:  # noqa: BLE001 - 引用解析失败不阻断业务写入
            logger.debug('[insert] source uid normalize skipped table=%s: %s', table_name, exc)
            return data

    def insert(self, table_name: str, data: Dict[str, Any]) -> Optional[Any]:
        """插入记录"""
        table_name = validate_table_name(table_name)
        # [租户模型 P2/T7.5] 写路径单一收口：
        # 1) 显式 tenant_id=None → 剔除，交给列默认值（DEFAULT 1）；enforce 下无上下文则拒绝；
        # 2) 未显式给值且表有该列 → 自动落当前租户上下文（后台线程可用 tenant_scope 覆盖）。
        if data.get('tenant_id', 0) is None:
            self._tenant_write_value(table_name)
            data = {k: v for k, v in data.items() if k != 'tenant_id'}
        elif 'tenant_id' not in data:
            try:
                from meta.core.tenant_sql_guard import has_tenant_column

                if has_tenant_column(self, table_name):
                    tenant_id = self._tenant_write_value(table_name)
                    if tenant_id is not None:
                        data = dict(data, tenant_id=tenant_id)
            except Exception:  # noqa: BLE001 - 探针失败在 off/shadow 不阻断
                if self._tenant_sql_rewrite_mode() == 'enforce':
                    from meta.core.tenant_sql_rewriter import TenantRewriteError

                    raise TenantRewriteError(
                        'tenant column probe failed, refuse write: %s' % table_name
                    )
                logger.debug('[SQLDataSource.insert] tenant_id 自动落值跳过 table=%s', table_name)
        # [uid S1 2026-11-21] 身份盖章：仅表有 uid 列时生效，显式传入校验后保留
        data = self._stamp_uid(table_name, data)
        # [S3 2026-11-21] 来源引用统一存 uid（source_doc_no）
        data = self._stamp_source_uid(table_name, data)
        columns = list(data.keys())
        placeholders = self._placeholders(len(columns))
        
        sql = "INSERT INTO {0} ({1}) VALUES ({2})".format(
            table_name,
            ", ".join(columns),
            placeholders
        )
        returning = self._insert_returning_clause()
        if returning:
            sql = sql + returning
        
        try:
            cursor = self.execute(sql, tuple(data.values()))
            if returning:
                row = cursor.fetchone()
                return row[0] if row else None
            if not self.in_transaction:
                self.commit()
            return cursor.lastrowid
        except Exception as e:
            logger.error("[SQLiteDataSource.insert] FAILED table=%s sql=%s data=%s error=%s",
                         table_name, sql, data, e)
            raise
    
    @abstractmethod
    def _placeholders(self, count: int) -> str:
        """返回占位符"""
        pass
    
    def _insert_returning_clause(self) -> str:
        """INSERT 尾部子句；PostgreSQL 用 ``RETURNING id`` 取回自增主键。"""
        return ""
    
    def find_by_id(self, table_name: str, id_value: Any) -> Optional[Dict[str, Any]]:
        """根据ID查询"""
        table_name = validate_table_name(table_name)
        sql = "SELECT * FROM {0} WHERE id = {1}".format(
            table_name, self._placeholder()
        )
        cursor = self.execute(sql, (id_value,))
        row = cursor.fetchone()
        
        if row:
            columns = [desc[0] for desc in cursor.description]
            return dict(zip(columns, row))
        return None
    
    @abstractmethod
    def _placeholder(self) -> str:
        """返回单个占位符"""
        pass
    
    def _build_conditions(self, filters: Dict[str, Any], table_prefix: str = None) -> tuple:
        """构建SQL WHERE条件

        [FIX 2026-06-08] 接受可选 table_prefix 参数，用于消除 JOIN 后的列名歧义。
        例如：relationship 表 JOIN business_objects 时，
        `version_id` 在两个表中都存在，必须限定为 `relationships.version_id`，
        否则 SQLite 报 "ambiguous column name: version_id"。
        """
        conditions = []
        params = []

        def _qualify(col: str) -> str:
            """给列名加表前缀（如果 prefix 非空）"""
            if not table_prefix:
                return col
            # 防止重复加前缀（防御性）
            if col.startswith(f"{table_prefix}."):
                return col
            return f"{table_prefix}.{col}"

        for key, value in filters.items():
            # 处理 __in 后缀（多选过滤，Django风格）
            if key.endswith('__in'):
                field = key[:-4]  # 移除 __in 后缀
                if isinstance(value, str):
                    # 逗号分隔的字符串转为列表
                    values = [v.strip() for v in value.split(',') if v.strip()]
                else:
                    values = list(value) if hasattr(value, '__iter__') else [value]

                if values:
                    placeholders = ', '.join([self._placeholder()] * len(values))
                    conditions.append(f"{_qualify(field)} IN ({placeholders})")
                    params.extend(values)
                continue

            # 处理 __notin 后缀（排除过滤）
            if key.endswith('__notin'):
                field = key[:-7]  # 移除 __notin 后缀
                if isinstance(value, str):
                    values = [v.strip() for v in value.split(',') if v.strip()]
                else:
                    values = list(value) if hasattr(value, '__iter__') else [value]

                if values:
                    placeholders = ', '.join([self._placeholder()] * len(values))
                    conditions.append(f"{_qualify(field)} NOT IN ({placeholders})")
                    params.extend(values)
                continue

            # 按长度降序检测操作符（长操作符优先，消除 >=/> 歧义）
            operators = [
                (' >=', '>=', lambda k: k.split(' >=')[0]),
                (' <=', '<=', lambda k: k.split(' <=')[0]),
                (' >',  '>',  lambda k: k.split(' >')[0]),
                (' <',  '<',  lambda k: k.split(' <')[0]),
            ]

            matched = False
            for detect, sql_op, extract_fn in operators:
                if detect in key:
                    field = extract_fn(key).strip()
                    conditions.append(f"{_qualify(field)} {sql_op} {self._placeholder()}")
                    params.append(value)
                    matched = True
                    break

            if matched:
                continue

            if 'LIKE' in key.upper():  # 模糊搜索：key 格式为 "column_name LIKE"
                field = key.replace(' LIKE', '').replace(' like', '').strip()
                conditions.append(f"{_qualify(field)} LIKE {self._placeholder()}")
                params.append(value)
            elif 'IN' in key.upper():  # 多选过滤：key 格式为 "column_name IN"
                field = key.replace(' IN', '').replace(' in', '').strip()
                if isinstance(value, (list, tuple)):
                    placeholders = ', '.join([self._placeholder()] * len(value))
                    conditions.append(f"{_qualify(field)} IN ({placeholders})")
                    params.extend(value)
                else:
                    conditions.append(f"{_qualify(field)} IN ({self._placeholder()})")
                    params.append(value)
            else:
                # 默认精确匹配
                conditions.append(f"{_qualify(key)} = {self._placeholder()}")
                params.append(value)

        return conditions, params
    
    def _get_table_columns(self, table_name: str) -> frozenset:
        """获取表的实际列名集合（带缓存）

        [FIX 2026-06-04] 用于在生成 ORDER BY 之前校验字段是否存在，
        避免对虚拟字段（如 audit_aspect 的 updated_at）或拼写错误的字段
        生成无效 SQL。
        """
        if table_name in _table_columns_cache:
            return _table_columns_cache[table_name]
        try:
            cursor = self.execute(f"PRAGMA table_info({table_name})")
            cols = frozenset(row[1] for row in cursor.fetchall())
        except Exception as e:
            logger.warning(f"[SQLAdapter] PRAGMA table_info({table_name}) failed: {e}")
            cols = frozenset()
        with _table_columns_lock:
            _table_columns_cache[table_name] = cols
        return cols

    def find(self, table_name: str, filters: Optional[Dict[str, Any]] = None,
             order_by: Optional[str] = None, limit: Optional[int] = None,
             offset: Optional[int] = None) -> List[Dict[str, Any]]:
        """查询记录"""
        table_name = validate_table_name(table_name)
        sql = "SELECT * FROM {0}".format(table_name)
        params = []

        if filters:
            conditions, params = self._build_conditions(filters)
            sql += " WHERE " + " AND ".join(conditions)
            logger.info(f"[SQLAdapter] 生成的 WHERE 条件: {conditions}")
            logger.info(f"[SQLAdapter] SQL 参数: {params}")

        # 记录完整 SQL（参数用占位符显示）
        logger.debug(f"[SQLAdapter] [SEARCH] 执行查询 SQL: {sql}")

        if order_by:
            # [FIX 2026-06-04] 在生成 ORDER BY 前做两道防护：
            # 1) 去掉 Element Plus 可排序列索引后缀 ":N"（如 "-updated_at:1" → "-updated_at"），
            #    否则 SQLite 会把 ":1" 解释为参数绑定，把列名解析为 "updated_at"，
            #    对虚拟字段（audit_aspect 声明的 updated_at）触发 no such column。
            # 2) 校验字段是否实际存在于表中；不存在则跳过该 ORDER BY 段
            #    （典型场景：aspect 声明的 virtual 字段、或拼写错误的字段名），
            #    避免整个列表查询 400 失败。
            available_columns = self._get_table_columns(table_name)
            order_parts = []
            skipped_fields = []
            for part in order_by.split(','):
                part = part.strip()
                if not part:
                    continue

                # 解析字段名和排序方向
                tokens = part.split()
                if len(tokens) >= 2:
                    # 格式: "field DESC" 或 "field ASC"
                    field = tokens[0]
                    direction = tokens[1].upper()
                    is_desc = direction == 'DESC'
                else:
                    # 格式: "field" 或 "-field"
                    is_desc = part.startswith('-')
                    field = part.lstrip('-')

                # 去掉 Element Plus 可排序列索引后缀 ":N"
                field = _SORTABLE_INDEX_SUFFIX.sub('', field)

                # 校验字段是否存在于表中
                if available_columns and field not in available_columns:
                    skipped_fields.append(field)
                    continue

                # 确保NULL值在最后
                order_parts.append(f"{field} IS NULL")
                order_parts.append(f"{field} {'DESC' if is_desc else 'ASC'}")

            if skipped_fields:
                logger.warning(
                    f"[SQLAdapter] find({table_name}) skipping ORDER BY for "
                    f"non-existent fields: {skipped_fields} (likely virtual fields "
                    f"e.g. audit_aspect.updated_at). order_by was: {order_by!r}"
                )

            if order_parts:
                sql += " ORDER BY " + ", ".join(order_parts)

        if limit:
            sql += " LIMIT {0}".format(limit)

            if offset:
                sql += " OFFSET {0}".format(offset)

        cursor = self.execute(sql, tuple(params) if params else None)
        rows = cursor.fetchall()

        if rows:
            columns = [desc[0] for desc in cursor.description]
            return [dict(zip(columns, row)) for row in rows]
        return []
    
    def count(self, table_name: str, filters: Optional[Dict[str, Any]] = None) -> int:
        """统计记录数"""
        table_name = validate_table_name(table_name)
        sql = "SELECT COUNT(*) as count FROM {0}".format(table_name)
        params = []
        
        if filters:
            conditions, params = self._build_conditions(filters)
            sql += " WHERE " + " AND ".join(conditions)
        
        cursor = self.execute(sql, tuple(params) if params else None)
        row = cursor.fetchone()
        
        return row[0] if row else 0
    
    def update(self, table_name: str, id_value: Any, data: Dict[str, Any]) -> bool:
        """更新记录"""
        table_name = validate_table_name(table_name)
        # [uid S1 2026-11-21] uid 一经生成不可变：更新路径出现即拒绝（spec §5.1）
        if 'uid' in data:
            raise ValueError('uid 不可变，禁止在更新路径改写: %s' % table_name)
        # [租户模型 P2] 禁止把 tenant_id 更新为 NULL（归属不可变）
        if data.get('tenant_id', 0) is None:
            data = {k: v for k, v in data.items() if k != 'tenant_id'}
        # 检测标量列（避免 list 绑定失败）
        scalar_columns = self._get_scalar_columns(table_name)
        sanitized = {}
        for k, v in data.items():
            if isinstance(v, list) and k in scalar_columns:
                # 单值字段被误传为 list：取第一个非空元素
                first = next((x for x in v if x is not None), None)
                sanitized[k] = first
            else:
                sanitized[k] = v

        set_parts = ["{0} = {1}".format(k, self._placeholder())
                     for k in sanitized.keys()]
        params = list(sanitized.values())
        # [S6 2026-11-21] 单据头带 version 列且调用方未显式给值时自动 +1
        # （跨实例入站的陈旧版本检测依赖该列，语义同 update_with_version）
        if 'version' not in sanitized and \
                'version' in self._get_scalar_columns(table_name):
            set_parts.append("version = version + 1")

        sql = "UPDATE {0} SET {1} WHERE id = {2}".format(
            table_name, ", ".join(set_parts), self._placeholder()
        )

        params.append(id_value)
        self.execute(sql, tuple(params))
        if not self.in_transaction:
            self.commit()
        return True

    def _get_scalar_columns(self, table_name: str) -> set:
        """获取表的标量列名集合（用于单值字段验证）"""
        cache_key = "_scalar_columns_cache"
        if not hasattr(self, cache_key):
            setattr(self, cache_key, {})
        cache = getattr(self, cache_key)
        if table_name in cache:
            return cache[table_name]
        try:
            cursor = self.execute("PRAGMA table_info({0})".format(validate_table_name(table_name)))
            scalar = {row[1] for row in cursor.fetchall()}
            cache[table_name] = scalar
            return scalar
        except Exception:
            return set()
    
    def update_with_version(self, table_name: str, id_value: Any,
                            data: Dict[str, Any],
                            expected_version: int = None) -> bool:
        """带乐观锁版本检查的更新

        参考 SAP ENQUEUE 机制和 Salesforce 版本号控制。
        如果 expected_version 不为 None，则检查当前版本号是否匹配，
        匹配则更新并递增版本号，不匹配则抛出 ConcurrentModificationError。
        如果表中没有 version 列，自动降级为普通 update。
        """
        table_name = validate_table_name(table_name)
        from meta.core.exceptions import ConcurrentModificationError

        # [uid S1 2026-11-21] uid 不可变：乐观锁更新同样拒绝改写
        if 'uid' in data:
            raise ValueError('uid 不可变，禁止在更新路径改写: %s' % table_name)

        if expected_version is not None:
            try:
                data['version'] = expected_version + 1
                set_clause = ", ".join([
                    "{0} = {1}".format(k, self._placeholder()) for k in data.keys()
                ])
                sql = "UPDATE {0} SET {1} WHERE id = {2} AND version = {3}".format(
                    table_name, set_clause, self._placeholder(), self._placeholder()
                )
                params = list(data.values()) + [id_value, expected_version]
                cursor = self.execute(sql, tuple(params))
                if cursor.rowcount == 0:
                    raise ConcurrentModificationError(
                        "记录已被其他用户修改（期望版本 {0}）".format(expected_version)
                    )
                if not self.in_transaction:
                    self.commit()
                return True
            except ConcurrentModificationError:
                raise
            except Exception:
                data.pop('version', None)
                return self.update(table_name, id_value, data)
        else:
            return self.update(table_name, id_value, data)
    
    def delete(self, table_name: str, id_value: Any) -> bool:
        """删除记录"""
        table_name = validate_table_name(table_name)
        sql = "DELETE FROM {0} WHERE id = {1}".format(
            table_name, self._placeholder()
        )
        self.execute(sql, (id_value,))
        if not self.in_transaction:
            self.commit()
        return True
    
    def batch_insert(self, table_name: str, data_list: List[Dict[str, Any]]) -> int:
        # [TEST-EFF P1-5] 该路径直接使用 _cursor，缓存淘汰后需先惰性重连。
        # 用 getattr 兼容测试中复用该方法的轻量桩（无连接池）。
        ensure_pool = getattr(self, '_ensure_pool', None)
        if ensure_pool is not None:
            ensure_pool()
        table_name = validate_table_name(table_name)
        if not data_list:
            return 0

        # [租户模型 P2/T7.5] 批量写路径与 insert 同口径：
        # 表有 tenant_id 列时统一落当前租户上下文，显式 tenant_id=None 交给列默认值；
        # enforce 且无显式上下文时 fail-closed（抛 TenantContextMissingError）。
        try:
            from meta.core.tenant_sql_guard import has_tenant_column

            if has_tenant_column(self, table_name):
                normalized = []
                for item in data_list:
                    if item.get('tenant_id', 0) is None:
                        self._tenant_write_value(table_name)
                        normalized.append({k: v for k, v in item.items() if k != 'tenant_id'})
                    elif 'tenant_id' in item:
                        normalized.append(item)
                    else:
                        tid = self._tenant_write_value(table_name)
                        if tid is None:
                            normalized.append(item)
                        else:
                            normalized.append(dict(item, tenant_id=tid))
                data_list = normalized
        except Exception:  # noqa: BLE001 - 探针失败在 off/shadow 不阻断
            if self._tenant_sql_rewrite_mode() == 'enforce':
                from meta.core.tenant_sql_rewriter import TenantRewriteError

                raise TenantRewriteError(
                    'tenant column probe failed, refuse batch write: %s' % table_name
                )
            logger.debug('[SQLDataSource.batch_insert] tenant_id 自动落值跳过 table=%s', table_name)

        # [uid S1 2026-11-21] 批量身份盖章（与单条 insert 同口径）
        data_list = [self._stamp_uid(table_name, item) for item in data_list]
        # [S3 2026-11-21] 来源引用统一存 uid（与单条 insert 同口径）
        data_list = [self._stamp_source_uid(table_name, item) for item in data_list]

        columns = list(data_list[0].keys())
        placeholders = self._placeholders(len(columns))
        
        sql = "INSERT INTO {0} ({1}) VALUES ({2})".format(
            table_name,
            ", ".join(columns),
            placeholders
        )
        
        param_list = [tuple(d.get(k) for k in columns) for d in data_list]
        # [TEST-EFF 2026-12-11] 不显式开事务时连接是 autocommit(isolation_level=None)，
        # executemany 会逐行提交 —— journal=DELETE + synchronous=NORMAL 下每行一次
        # fsync，实测 1200 行 7.7s（审计保留用例的主要耗时）。整批包进一次事务。
        # getattr 兼容复用该方法的轻量桩（无事务方法）。
        begin_transaction = getattr(self, 'begin_transaction', None)
        commit = getattr(self, 'commit', None)
        rollback = getattr(self, 'rollback', None)
        own_transaction = (
            not self.in_transaction
            and begin_transaction is not None
            and commit is not None
        )
        if own_transaction:
            begin_transaction()
        try:
            self._cursor.executemany(sql, param_list)
            if own_transaction:
                commit()
        except Exception:
            if own_transaction and rollback is not None:
                rollback()
            raise
        return len(data_list)
    
    def begin_transaction(self) -> None:
        """开始事务 — 基类空实现，子类覆盖"""
        pass
    
    def commit(self) -> None:
        """提交事务 — 基类实现，子类可覆盖"""
        if self._connection and not self.in_transaction:
            self._connection.commit()
    
    def rollback(self) -> None:
        """回滚事务 — 基类实现，子类可覆盖"""
        if self._connection and not self.in_transaction:
            self._connection.rollback()


_WRITE_PREFIXES = ('INSERT', 'UPDATE', 'DELETE', 'CREATE', 'DROP',
                   'ALTER', 'REPLACE')
_WRITE_PRAGMA_KEYWORDS = ('JOURNAL_MODE', 'WAL_CHECKPOINT',
                          'SYNCHRONOUS', 'CACHE_SIZE', 'FOREIGN_KEYS',
                          'LEGACY_ALTER_TABLE', 'WAL_AUTO_CHECKPOINT',
                          'IGNORE_CHECK_CONSTRAINTS')


def _classify_operation(sql: str) -> str:
    stripped = sql.strip()
    upper = stripped[:30].upper()
    for prefix in _WRITE_PREFIXES:
        if upper.startswith(prefix):
            return 'write'
    if upper.startswith('PRAGMA'):
        upper_full = stripped.upper()
        for kw in _WRITE_PRAGMA_KEYWORDS:
            if kw in upper_full:
                return 'write'
        return 'read'
    return 'read'


class SQLiteAdapter(SQLDataSource):
    """SQLite 数据源适配器

    [DECORATIVE] v3.13 完全池化:
    - 唯一模式: 读写分离连接池 + WriteQueue 串行化写入
    - legacy 模式已废弃 (use_pool 参数, _connect_legacy, _execute_legacy 全删)
    - 池初始化失败时: 直接 raise (不再 fallback)
    """

    def __init__(self):
        super().__init__()
        # [DECORATIVE] v3.13: 删 use_pool 参数 - 池模式是唯一路径
        # [DECORATIVE] v3.12: 删 self._lock (threading.Lock 字段)
        self._in_transaction = False
        self._savepoint_counter = 0
        self._commit_counter = 0
        self._checkpoint_interval = 10
        self._pool = None
        self._write_queue = None
        self._db_path = None
        self._slow_query_logger = None
        # [TEST-EFF P1-5] 惰性重连的实例锁: 防止并发线程在 _pool 为 None 时
        # 各自 _connect_pool 建出两个池（check-then-act 双建）。
        self._ensure_pool_lock = threading.Lock()

    @property
    def slow_query_logger(self):
        return self._slow_query_logger

    def enable_slow_query_logging(self, threshold_ms: float = 100.0,
                                  alert_threshold: int = 10, buffer_size: int = 200,
                                  log_file: Optional[str] = None):
        from meta.core.sql_slow_query_logger import SlowQueryLogger
        self._slow_query_logger = SlowQueryLogger(
            threshold_ms=threshold_ms, alert_threshold=alert_threshold,
            buffer_size=buffer_size, log_file=log_file,
        )
        self._slow_query_logger.start()
        logger.info("SlowQueryLogger enabled for SQLiteAdapter (threshold=%.0fms)", threshold_ms)

    def disable_slow_query_logging(self):
        if self._slow_query_logger:
            self._slow_query_logger.stop()
            self._slow_query_logger = None

    @property
    def source_type(self) -> DataSourceType:
        return DataSourceType.SQLITE

    @property
    def dialect(self) -> str:
        return "sqlite"

    @property
    def pool(self):
        return self._pool

    @property
    def write_queue(self):
        return self._write_queue

    def connect(self, **kwargs) -> bool:
        """连接 SQLite 数据库 ([DECORATIVE] v3.13: 唯一路径 - 池模式)

        注意: :memory: 不再支持 - 池需要 file-based DB
        """
        db_path = kwargs.get("path", kwargs.get("database"))
        if not db_path or db_path == ":memory:":
            raise ValueError(
                "v3.13+ :memory: 数据库已不支持 (池模式需要 file-based DB)。"
                "请用 tmp_path / file-based DB 替代。"
            )
        self._db_path = db_path
        return self._connect_pool(db_path, **kwargs)

    def _connect_pool(self, db_path: str, **kwargs) -> bool:
        from meta.core.sql_connection_pool import (
            SQLiteConnectionPool, ConnectionConfig,
        )
        from meta.core.sql_write_queue import WriteQueue, WriteQueueConfig

        pool_config = ConnectionConfig(
            max_readers=int(os.environ.get(
                'SQLITE_MAX_READERS',
                str(kwargs.get("max_readers", 10))  # V007.42 FR-009: 20 → 10
            )),
            mmap_size=int(os.environ.get(
                'SQLITE_MMAP_SIZE',
                str(kwargs.get("mmap_size", 0))  # V007.42 FR-008: 默认 0 (禁用)
            )),
            idle_timeout=kwargs.get("idle_timeout", 300.0),
            max_lifetime=kwargs.get("max_lifetime", 3600.0),
            acquire_timeout=kwargs.get("acquire_timeout", 30.0),
        )
        queue_config = WriteQueueConfig(
            checkpoint_interval=kwargs.get("checkpoint_interval", 50),
            # [V007.40 BUG-FIX] 默认 TRUNCATE → PASSIVE
            # 背景: V007.39 修了 sql_config.py 的 WriteQueueConfig 默认值,
            #       但 sql_adapters.py 这里又显式传 "TRUNCATE" 覆盖了默认值.
            #       修法: 改 PASSIVE, 与 sql_config.py 默认值一致.
            checkpoint_mode=kwargs.get("checkpoint_mode", "PASSIVE"),
        )

        # [DECORATIVE] v3.13: 池初始化失败时, 直接 raise (不再 fallback to legacy)
        self._pool = SQLiteConnectionPool(db_path, pool_config)
        if not self._pool.initialize():
            raise RuntimeError(f"Pool init failed for {db_path}")

        from meta.core.sql_write_queue import DISABLE_WRITE_QUEUE
        if not DISABLE_WRITE_QUEUE:
            self._write_queue = WriteQueue(self._pool, queue_config)
            self._write_queue.start()
        else:
            logger.info("WriteQueue disabled (test mode)")

        self._connection = self._pool._writer_conn.connection
        self._cursor = self._connection.cursor()
        self._in_transaction = False
        self._savepoint_counter = 0

        logger.info("SQLite connected in pool mode: %s", db_path)
        return True

    def disconnect(self) -> None:
        """断开连接"""
        if self._write_queue:
            self._write_queue.stop()
            self._write_queue = None
        if self._pool:
            self._pool.shutdown()
            self._pool = None
        if self._connection:
            self._connection.close()
            self._connection = None
            self._cursor = None

    def _ensure_pool(self) -> None:
        """[TEST-EFF P1-5] 惰性重连：有界缓存淘汰关闭连接池后自动重建。

        外部组件（bo_framework / app_builder）可能长期持有适配器实例，
        实例被移出缓存并 disconnect 后，下一次 execute/batch_insert/
        begin_transaction 不能直接抛 ``'NoneType' object has no attribute``。
        重连只恢复连接，不改变缓存归属；下次 get_data_source 按需创建规范实例。

        [TEST-EFF P1-5 加固] 并发安全 + 收尾守卫:
        - 实例锁 + 双重检查: 两个线程同时发现 ``_pool is None`` 时只有先拿锁的
          线程会建池，另一个直接复用，避免双建连接池 / 双起写线程。
        - shutdown 守卫: 进程收尾后残留 daemon 线程不得再复活连接池（否则重新
          占句柄，引发退出阶段泄漏 / WinError 32）；需由 get_data_source 建新
          实例时复位标志后才能重连。
        """
        if self._pool is not None:
            return
        with self._ensure_pool_lock:
            if self._pool is not None:  # 双重检查: 等锁期间可能已被其它线程建好
                return
            from meta.core.datasource import is_data_sources_shutdown

            if is_data_sources_shutdown():
                raise RuntimeError(
                    "data sources already shut down; refusing lazy reconnect "
                    "for {0}".format(self._db_path)
                )
            if not self._db_path:
                raise RuntimeError("SQLite adapter disconnected and no db_path recorded")
            logger.warning("[datasource] reconnect evicted SQLite adapter: %s", self._db_path)
            self._connect_pool(self._db_path)
            self._last_used = time.time()
        try:
            from meta.core.datasource import (
                DataSourceType as _DST,
                _reacquire_data_source_slot,
            )

            _reacquire_data_source_slot(self, (_DST.SQLITE, self._db_path))
        except Exception as e:  # noqa: BLE001 - 登记失败不影响本次执行
            logger.debug("[datasource] reacquire cache slot skipped: %s", e)

    def _primary_key_clause(self) -> str:
        return "PRIMARY KEY AUTOINCREMENT"

    def _auto_increment_clause(self) -> str:
        return "AUTOINCREMENT"

    def _auto_increment_type(self) -> str:
        return "INTEGER"

    def _placeholders(self, count: int) -> str:
        return ", ".join(["?"] * count)

    def _placeholder(self) -> str:
        return "?"

    def table_exists(self, table_name: str) -> bool:
        """检查表是否存在"""
        table_name = validate_table_name(table_name)
        sql = "SELECT name FROM sqlite_master WHERE type='table' AND name=?"
        cursor = self.execute(sql, (table_name,))
        return cursor.fetchone() is not None

    def get_table_columns(self, table_name: str) -> Dict[str, Dict]:
        """获取表的列定义"""
        table_name = validate_table_name(table_name)
        cursor = self.execute("PRAGMA table_info({0})".format(table_name))
        columns = {}
        
        for row in cursor.fetchall():
            columns[row[1]] = {
                "type": row[2],
                "required": row[3] == 1,
                "default": row[4],
                "primary_key": row[5] == 1,
            }
        
        return columns

    def drop_column(self, table_name: str, column_name: str) -> bool:
        logger.warning("SQLite does not support DROP COLUMN directly")
        return False

    def list_tables(self) -> List[str]:
        """列出所有表"""
        sql = "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        cursor = self.execute(sql)
        return [row[0] for row in cursor.fetchall()]

    def execute(self, command: str, params: Optional[tuple] = None) -> Any:
        # [DTBO §13.20.1 M-E3 2026-12-27] 状态列写入守卫：绕过 apply_state 的直写拦截
        from meta.core.status_write_guard import check_status_write
        check_status_write(command)
        # [TEST-EFF P1-5] 缓存淘汰后惰性重连，并刷新 LRU 访问时间
        self._ensure_pool()
        self._last_used = time.time()
        # [T5.2/T7.5] 租户谓词改写：分派前一次完成，shadow 模式只记录不改变 SQL；
        # enforce 模式无显式上下文时抛 TenantContextMissingError（system_scope 可旁路）。
        command, params = self._tenant_rewrite_sql(command, params)

        # [DECORATIVE] v3.13: 唯一路径 - 池模式 (不再 fallback to _execute_legacy)
        slow = self._slow_query_logger
        if slow:
            start = time.monotonic()
        op_type = _classify_operation(command)
        if op_type == 'write':
            result = self._execute_via_write_queue(command, params)
        else:
            result = self._execute_via_read_pool(command, params)
        if slow:
            elapsed = (time.monotonic() - start) * 1000
            slow.check(command, params, elapsed, op_type)
        return result

    def _execute_via_read_pool(self, command: str, params: Optional[tuple]) -> Any:
        # [DECORATIVE] v3.18: 事务中使用写入连接，确保能看到未提交的数据
        if self._in_transaction and self._connection:
            cursor = self._connection.cursor()
            if params:
                return cursor.execute(command, params)
            return cursor.execute(command)

        # [V007.42 FR-001] 升级 retry 机制: Decorrelated Jitter + I/O 限流
        # 升级要点 (对比 V007.34):
        #   - base: 50ms → 200ms (SQLite 官方建议最小 200ms)
        #   - cap: 无限 → 2s
        #   - 算法: 固定指数 → Decorrelated Jitter (AWS 2015)
        #     delay = min(cap, random.uniform(base, prev_sleep * 3))
        #   - 总预算: ≥ 250ms (实测 retry span 156~193ms, 三次研究 D1)
        #   - 集成 I/O 限流 (FR-002): 每执行前 check, 失败时 record
        max_retries = int(os.environ.get('SQLITE_READ_RETRY_MAX', '3'))
        retry_base = float(os.environ.get('SQLITE_READ_RETRY_BASE_MS', '200')) / 1000.0
        retry_cap = 2.0  # 硬编码 cap=2s
        last_error = None
        prev_sleep = retry_base
        import random as _random

        # 尝试获取 metric 记录 (失败降级)
        try:
            from meta.core.observability import metrics_inc as _metrics_inc
        except ImportError:
            _metrics_inc = None

        for attempt in range(max_retries):
            conn = None
            try:
                # [V007.42 FR-002] I/O 限流检查 (限流状态下减速 200ms)
                if hasattr(self._pool, '_check_io_rate_limit'):
                    self._pool._check_io_rate_limit()

                with self._pool.reader() as conn:
                    cursor = conn.cursor()
                    if params:
                        result = cursor.execute(command, params)
                    else:
                        result = cursor.execute(command)
                    # 成功! 清除该 connection 的错误标记
                    if hasattr(self._pool, '_thread_connections'):
                        tid = threading.get_ident()
                        if tid in self._pool._thread_connections:
                            self._pool._thread_connections[tid].clear_error()
                    if attempt > 0 and _metrics_inc:
                        _metrics_inc('read_retry_success_total')
                    return result
            except Exception as e:
                last_error = e
                err_str = str(e).lower()
                # [V007.16] 标记 thread-local connection 为 bad (触发重建)
                if "disk i/o error" in err_str or "database is locked" in err_str:
                    if hasattr(self._pool, '_thread_connections'):
                        tid = threading.get_ident()
                        if tid in self._pool._thread_connections:
                            self._pool._thread_connections[tid].mark_error(err_str)
                            logger.warning(
                                "[V007.16] _execute_via_read_pool: marked bad connection "
                                "(tid=%d, attempt=%d, err=%s)",
                                tid, attempt, err_str
                            )
                    # [V007.42 FR-002] I/O 限流: 记录此次错误
                    if hasattr(self._pool, '_record_io_error'):
                        self._pool._record_io_error()
                    # [V007.42 FR-001] Decorrelated Jitter 重试
                    # AWS 2015 paper: sleep = min(cap, random.uniform(base, prev * 3))
                    if attempt < max_retries - 1:
                        delay = min(
                            retry_cap,
                            _random.uniform(retry_base, prev_sleep * 3)
                        )
                        prev_sleep = delay
                        if _metrics_inc:
                            _metrics_inc('read_retry_total')
                        logger.warning(
                            "[V007.42] _execute_via_read_pool: retrying (Decorrelated Jitter) "
                            "(attempt %d/%d, sleep %.3fs): %s",
                            attempt + 1, max_retries, delay, err_str
                        )
                        time.sleep(delay)
                        continue
                if "closed database" in err_str or "operational" in err_str:
                    if attempt < max_retries - 1:
                        # 短暂退避后重试 (新 connection)
                        time.sleep(0.05 * (attempt + 1))
                        continue
                raise
        raise last_error

    @contextmanager
    def fresh_connection(self):
        """提供一个全新的 sqlite3 连接，绕过读池（read pool）。

        读池连接可能被复用在长事务中，导致看到过期的 WAL 数据。
        对于依赖相关子查询（如 computed *_count 过滤）的 SQL，
        必须用新连接才能读到最新数据。

        [V007.41 BUG-FIX] 改用 safe_connect_for_read 统一 L0 入口
        背景: 第4次全面检查发现 fresh_connection() 漏修, V007.41 统一改工厂.

        用法：
            with registry.ds.fresh_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(sql, params)
                ...
        """
        if not self._db_path:
            raise RuntimeError("SQL adapter not connected; call connect() first")
        # [V007.41 BUG-FIX] 用 safe_connect_for_read 统一 L0 入口
        from meta.core.safe_connect import safe_connect_for_read
        with safe_connect_for_read(self._db_path) as conn:
            yield conn

    def _execute_via_write_queue(self, command: str, params: Optional[tuple]) -> Any:
        # [DECORATIVE] v3.18: 记录 DB 操作到监控日志（含 trace_id）
        try:
            from meta.core.db_corruption_monitor import get_monitor
            from meta.core.trace_id import TraceId
            monitor = get_monitor()
            monitor.log_access("execute", {
                "command": command[:100],
                "has_params": params is not None,
                "in_transaction": self._in_transaction,
                "trace_id": TraceId.get()  # [DECORATIVE] 添加 trace_id
            })
        except:
            pass

        # [DECORATIVE] v3.18: WriteQueue 禁用时直接执行（测试模式）
        if self._write_queue is None:
            cursor = self._connection.cursor()
            if params:
                result = cursor.execute(command, params)
            else:
                result = cursor.execute(command)
            # 只有不在事务中才自动提交
            if not self._in_transaction:
                self._connection.commit()
            return result

        auto_commit = not self._in_transaction

        def _do_write(conn):
            cursor = conn.cursor()
            if params:
                result = cursor.execute(command, params)
            else:
                result = cursor.execute(command)
            if auto_commit:
                conn.commit()
                # [V007.39 BUG-FIX] 删除 _do_write 里的重复 checkpoint 逻辑
                # WriteQueue.commit() 已经在每 N 次 commit 后自动执行 checkpoint,
                # 这里再执行一次是双重触发, 且 except Exception: pass 静默吞掉 disk I/O error
            return result

        return self._write_queue.submit_and_wait(_do_write)

    def begin_transaction(self) -> None:
        """开始显式事务 ([DECORATIVE] v3.13: 池唯一路径)"""
        # [TEST-EFF P1-5] 缓存淘汰后惰性重连（事务不能在空池上开始）
        self._ensure_pool()
        self._last_used = time.time()
        # [DECORATIVE] v3.18: 记录事务开始
        try:
            from meta.core.db_corruption_monitor import get_monitor
            monitor = get_monitor()
            monitor.log_access("begin_transaction", {})
        except:
            pass

        if self._write_queue and not self._write_queue.in_transaction:
            self._write_queue.begin_transaction()
            self._in_transaction = True
        elif not self._write_queue and self._connection and not self._in_transaction:
            # WriteQueue 禁用时，直接操作连接
            self._connection.execute("BEGIN IMMEDIATE")
            self._in_transaction = True

    @property
    def in_transaction(self) -> bool:
        if self._write_queue:
            return self._write_queue.in_transaction
        return self._in_transaction

    def commit(self) -> None:
        """提交事务 ([DECORATIVE] v3.13: 池唯一路径)"""
        # [DECORATIVE] v3.18: 记录事务提交
        try:
            from meta.core.db_corruption_monitor import get_monitor
            monitor = get_monitor()
            monitor.log_access("commit", {})
        except:
            pass

        if self._write_queue:
            self._write_queue.commit()
        elif self._connection and self._in_transaction:
            self._connection.commit()
        self._in_transaction = False
        self._flush_after_transaction()

    def rollback(self) -> None:
        """回滚事务 ([DECORATIVE] v3.13: 池唯一路径)"""
        # [DECORATIVE] v3.18: 记录事务回滚
        try:
            from meta.core.db_corruption_monitor import get_monitor
            monitor = get_monitor()
            monitor.log_access("rollback", {})
        except:
            pass

        if self._write_queue:
            self._write_queue.rollback()
        elif self._connection and self._in_transaction:
            self._connection.rollback()
        self._in_transaction = False
        self._flush_after_transaction()

    def set_savepoint(self, name: str = None) -> str:
        """设置保存点 ([DECORATIVE] v3.13: 池唯一路径)"""
        if self._write_queue:
            return self._write_queue.set_savepoint(name)
        elif self._connection:
            # WriteQueue 禁用时，直接操作连接
            if not hasattr(self, '_savepoint_counter'):
                self._savepoint_counter = 0
            self._savepoint_counter += 1
            sp_name = name or f"sp_{self._savepoint_counter}"
            self._connection.execute(f"SAVEPOINT {sp_name}")
            return sp_name
        return ""

    def rollback_to(self, savepoint_name: str) -> None:
        """回滚到保存点 ([DECORATIVE] v3.13: 池唯一路径)"""
        if self._write_queue:
            self._write_queue.rollback_to(savepoint_name)
        elif self._connection:
            self._connection.execute(f"ROLLBACK TO SAVEPOINT {savepoint_name}")

    def release_savepoint(self, savepoint_name: str) -> None:
        """释放保存点 ([DECORATIVE] v3.13: 池唯一路径)"""
        if self._write_queue:
            self._write_queue.release_savepoint(savepoint_name)
        elif self._connection:
            self._connection.execute(f"RELEASE SAVEPOINT {savepoint_name}")

    def checkpoint(self, mode: str = "PASSIVE") -> None:
        """执行 WAL checkpoint ([DECORATIVE] v3.13: 池唯一路径)

        [V007.40 BUG-FIX] 默认 TRUNCATE → PASSIVE
        背景: 这是另一处顶层 checkpoint 入口 (写连接 adapter, line 1007),
              V007.39 漏修. 改 PASSIVE 跟 sql_adapters.py:1003 保持一致.
        """
        if self._write_queue:
            self._write_queue.checkpoint(mode)

    def query(self, sql: str, params: Optional[tuple] = None) -> List[Dict[str, Any]]:
        """执行查询并返回结果列表"""
        cursor = self.execute(sql, params)
        rows = cursor.fetchall()
        
        if rows:
            columns = [desc[0] for desc in cursor.description]
            return [dict(zip(columns, row)) for row in rows]
        return []

    def get_pool_stats(self) -> Dict[str, Any]:
        """获取连接池统计信息 ([DECORATIVE] v3.13: 池唯一路径)"""
        if self._pool is None:  # [TEST-EFF P1-5] 被缓存淘汰后不再抛 AttributeError
            return {}
        return self._pool.get_stats()

    def get_write_queue_stats(self) -> Dict[str, Any]:
        """获取写队列统计信息 ([DECORATIVE] v3.13: 池唯一路径)

        DISABLE_WRITE_QUEUE=1 时 _write_queue 为 None，须返回空统计而非抛
        AttributeError（否则 /api/v1/system/database/metrics 直接 500）。
        """
        if self._write_queue is None:
            return {"depth": 0, "pending": 0}
        return self._write_queue.get_stats()

    def health_check(self) -> Dict[str, Any]:
        """数据库健康检查"""
        if self._pool:
            return self._pool.health_check()
        result = {"status": "healthy", "checks": {}}
        try:
            if self._connection:
                self._connection.execute("SELECT 1")
                result["checks"]["connection"] = {"status": "pass"}
            else:
                result["checks"]["connection"] = {"status": "fail"}
                result["status"] = "unhealthy"
        except Exception as e:
            result["status"] = "unhealthy"
            result["checks"]["connection"] = {"status": "fail", "error": str(e)}
        return result

    # [M7.2 2026-06-05] JSON / FTS 抽象实现
    def json_extract(self, field: str, path: str) -> str:
        """SQLite JSON1 提取：JSON_EXTRACT(field, '$.path')."""
        return f"JSON_EXTRACT({field}, '$.{path}')"

    def supports_full_text_search(self) -> bool:
        return True  # FTS5

    def build_fts_query(
        self, table: str, columns: List[str], query: str,
    ) -> tuple:
        """SQLite FTS5 搜索（虚拟表 *_fts）。"""
        fts_table = f'{table}_fts'
        return (
            f"SELECT * FROM {table} WHERE id IN "
            f"(SELECT rowid FROM {fts_table} WHERE {fts_table} MATCH ?)",
            [query],
        )


class MySQLAdapter(SQLDataSource):
    """MySQL 数据源适配器（预留实现）"""
    
    def __init__(self):
        super().__init__()
        self._in_transaction = False
        self._savepoint_counter = 0
    
    @property
    def source_type(self) -> DataSourceType:
        return DataSourceType.MYSQL
    
    @property
    def dialect(self) -> str:
        return "mysql"
    
    def connect(self, **kwargs) -> bool:
        """连接 MySQL 数据库"""
        try:
            import pymysql
            self._connection = pymysql.connect(
                host=kwargs.get("host", "localhost"),
                port=kwargs.get("port", 3306),
                user=kwargs.get("user", "root"),
                password=kwargs.get("password", ""),
                database=kwargs.get("database", ""),
                charset=kwargs.get("charset", "utf8mb4"),
            )
            self._cursor = self._connection.cursor()
            return True
        except ImportError:
            logger.error("pymysql not installed. Run: pip install pymysql")
            return False
        except Exception as e:
            logger.error("MySQL connect failed: %s", str(e))
            return False
    
    def disconnect(self) -> None:
        if self._connection:
            self._connection.close()
            self._connection = None
            self._cursor = None
    
    def _primary_key_clause(self) -> str:
        return "PRIMARY KEY AUTO_INCREMENT"
    
    def _auto_increment_clause(self) -> str:
        return "AUTO_INCREMENT"
    
    def _auto_increment_type(self) -> str:
        return "INT"
    
    def _placeholders(self, count: int) -> str:
        return ", ".join(["%s"] * count)
    
    def _placeholder(self) -> str:
        return "%s"
    
    def table_exists(self, table_name: str) -> bool:
        sql = "SHOW TABLES LIKE %s"
        cursor = self.execute(sql, (table_name,))
        return cursor.fetchone() is not None
    
    def get_table_columns(self, table_name: str) -> Dict[str, Dict]:
        sql = "DESCRIBE {0}".format(table_name)
        cursor = self.execute(sql)
        columns = {}
        
        for row in cursor.fetchall():
            columns[row[0]] = {
                "type": row[1],
                "required": row[2] == "NO",
                "default": row[4],
                "primary_key": row[3] == "PRI",
            }
        
        return columns
    
    def drop_column(self, table_name: str, column_name: str) -> bool:
        sql = "ALTER TABLE {0} DROP COLUMN {1}".format(table_name, column_name)
        try:
            self.execute(sql)
            self.commit()
            return True
        except Exception as e:
            logger.error("Drop column failed: %s", str(e))
            return False
    
    def list_tables(self) -> List[str]:
        sql = "SHOW TABLES"
        cursor = self.execute(sql)
        return [row[0] for row in cursor.fetchall()]
    
    def execute(self, command: str, params: Optional[tuple] = None) -> Any:
        # [DTBO §13.20.1 M-E3 2026-12-27] 状态列写入守卫：绕过 apply_state 的直写拦截
        from meta.core.status_write_guard import check_status_write
        check_status_write(command)
        # [T7.5] 与 SQLiteAdapter 同一改写入口（fail-closed + system_scope 白名单）
        command, params = self._tenant_rewrite_sql(command, params)
        if params:
            return self._cursor.execute(command, params)
        return self._cursor.execute(command)

    @property
    def in_transaction(self) -> bool:
        return self._in_transaction

    def begin_transaction(self) -> None:
        if self._connection and not self._in_transaction:
            self._connection.begin()
            self._in_transaction = True

    def commit(self) -> None:
        if self._connection and self._in_transaction:
            self._connection.commit()
            self._in_transaction = False
        self._flush_after_transaction()

    def rollback(self) -> None:
        if self._connection and self._in_transaction:
            self._connection.rollback()
            self._in_transaction = False
        self._flush_after_transaction()

    def set_savepoint(self, name: str = None) -> str:
        if not self._in_transaction:
            self.begin_transaction()
        self._savepoint_counter += 1
        sp_name = name or "sp_{0}".format(self._savepoint_counter)
        self._cursor.execute("SAVEPOINT {0}".format(sp_name))
        return sp_name

    def rollback_to(self, savepoint_name: str) -> None:
        if self._connection and self._in_transaction:
            self._cursor.execute("ROLLBACK TO SAVEPOINT {0}".format(savepoint_name))

    def release_savepoint(self, savepoint_name: str) -> None:
        if self._connection and self._in_transaction:
            self._cursor.execute("RELEASE SAVEPOINT {0}".format(savepoint_name))

    # [M7.2 2026-06-05] JSON / FTS 抽象实现
    def json_extract(self, field: str, path: str) -> str:
        """PostgreSQL JSONB 提取：(field)::jsonb ->> 'path'."""
        return f"({field})::jsonb ->> '{path}'"

    def supports_full_text_search(self) -> bool:
        return True  # tsvector

    def build_fts_query(
        self, table: str, columns: List[str], query: str,
    ) -> tuple:
        """PostgreSQL tsvector @@ plainto_tsquery 搜索."""
        tsvector = ' || '.join(
            f"to_tsvector('simple', coalesce({col}, ''))" for col in columns
        )
        return (
            f"SELECT * FROM {table} WHERE {tsvector} @@ plainto_tsquery('simple', ?)",
            [query],
        )

    # [M7.2 2026-06-05] JSON / FTS 抽象实现
    def json_extract(self, field: str, path: str) -> str:
        """MySQL JSON 提取：JSON_EXTRACT(field, '$.path')."""
        return f"JSON_EXTRACT({field}, '$.{path}')"

    def supports_full_text_search(self) -> bool:
        return True  # FULLTEXT

    def build_fts_query(
        self, table: str, columns: List[str], query: str,
    ) -> tuple:
        """MySQL FULLTEXT 搜索."""
        match_cols = ', '.join(columns)
        return (
            f"SELECT * FROM {table} WHERE MATCH({match_cols}) "
            f"AGAINST (? IN NATURAL LANGUAGE MODE)",
            [query],
        )


_PGAD_INSERT_VALUES_RE = re.compile(
    r'^\s*INSERT\s+(?:OR\s+\w+\s+)?INTO\s+"?([A-Za-z_][A-Za-z0-9_]*)"?\s*'
    r'\(([^)]*)\)\s*VALUES\s*(.*)$', re.I | re.S)
_PGAD_UPDATE_SET_RE = re.compile(
    r'^\s*UPDATE\s+"?([A-Za-z_][A-Za-z0-9_]*)"?\s+SET\s+(.*?)(?:\s+WHERE\s+.*)?$',
    re.I | re.S)
# [P2 批 115] 提取 SQL 引用的表名（供表级 boolean 列类型判定，解决同名歧义）
_PGAD_TABLE_REF_RE = re.compile(
    r'\b(?:FROM|JOIN|UPDATE|INTO)\s+("?[A-Za-z_][A-Za-z0-9_]*"?)', re.I)


class _PGBufferedCursor:
    """单条语句结果缓冲游标：连接归还连接池后仍可读取结果。"""

    def __init__(self, description, rows, rowcount=None, lastrowid=None):
        self.description = description
        self._rows = list(rows or [])
        self._index = 0
        self.rowcount = len(self._rows) if rowcount is None or rowcount < 0 else rowcount
        self.lastrowid = lastrowid

    def fetchone(self):
        if self._index >= len(self._rows):
            return None
        row = self._rows[self._index]
        self._index += 1
        return row

    def fetchall(self):
        rows = self._rows[self._index:]
        self._index = len(self._rows)
        return rows

    def fetchmany(self, size: Optional[int] = None):
        if size is None:
            size = 1
        rows = self._rows[self._index:self._index + size]
        self._index += len(rows)
        return rows

    def close(self) -> None:
        self._rows = []
        self._index = 0
        self.description = None

    def __iter__(self):
        return iter(self.fetchall())


class _PGReturningCursor:
    """事务共享游标包装器：补充 ``lastrowid``，其余属性透明委托。"""

    def __init__(self, cursor, lastrowid=None):
        self._cursor = cursor
        self.lastrowid = lastrowid

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    def __iter__(self):
        return iter(self._cursor)

    def close(self) -> None:
        # 共享游标由事务生命周期管理，不能让包装器提前关闭
        return None


class PostgreSQLAdapter(SQLDataSource):
    """PostgreSQL 数据源适配器（psycopg2 + 连接池 + 事务级租户上下文）。

    约定（spec-tenant-pg-rls §3.2）：
    - 语句级访问走连接池 autocommit 连接，结果缓冲后立即归还连接；
    - ``transaction()`` / ``tenant_transaction(tenant_id)`` 在事务内执行，
      租户上下文用事务级 ``set_config(..., true)`` 注入，事务结束自动失效；
    - 归还连接前断言租户上下文已清空，未清空则关闭该连接而不回池。
    """

    DEFAULT_POOL_MIN = 1
    DEFAULT_POOL_MAX = 10

    TYPE_MAPPING_PG = {
        FieldType.STRING: "VARCHAR(200)",
        FieldType.INTEGER: "INTEGER",
        FieldType.FLOAT: "DOUBLE PRECISION",
        FieldType.BOOLEAN: "BOOLEAN",
        FieldType.DATETIME: "TIMESTAMPTZ",
        FieldType.TEXT: "TEXT",
        FieldType.JSON: "JSONB",
    }

    _PG_TYPE_ALIASES = {
        "character varying": "VARCHAR",
        "character": "CHAR",
        "text": "TEXT",
        "integer": "INTEGER",
        "bigint": "BIGINT",
        "smallint": "SMALLINT",
        "boolean": "BOOLEAN",
        "double precision": "DOUBLE PRECISION",
        "real": "REAL",
        "numeric": "NUMERIC",
        "decimal": "NUMERIC",
        "timestamp with time zone": "TIMESTAMPTZ",
        "timestamp without time zone": "TIMESTAMP",
        "date": "DATE",
        "time without time zone": "TIME",
        "time with time zone": "TIMETZ",
        "jsonb": "JSONB",
        "json": "JSON",
        "uuid": "UUID",
        "bytea": "BYTEA",
    }

    def __init__(self):
        super().__init__()
        self._in_transaction = False
        self._savepoint_counter = 0
        self._pool = None
        self._connect_kwargs: Optional[Dict[str, Any]] = None
        self._tx_conn = None
        self._tx_tenant_id: Optional[int] = None
        self._id_column_cache: Dict[str, bool] = {}
        self._schema_meta_cache: Optional[Dict[str, Any]] = None
        # [P2 批 52] 布尔列字面量/绑定参数/写入值归一（SQLite 0/1 惯用写法 → PG bool）
        self._bool_col_names: Optional[set] = None
        self._bool_meta_loading = False
        self._pg_meta_refreshing = False
        self._pg_col_types_cache: Dict[str, Dict[str, str]] = {}
        self._sp_cursor = None
        self._sp_seq = 0
        self._advisory_lock_conn = None

    @property
    def source_type(self) -> DataSourceType:
        return DataSourceType.POSTGRESQL

    @property
    def dialect(self) -> str:
        return "postgresql"

    @property
    def is_connected(self) -> bool:
        return self._pool is not None or self._connection is not None

    def health_check(self) -> Dict[str, Any]:
        """数据库健康检查（与 SQLDataSource.health_check 同契约，供 /system/database/health|metrics）。"""
        result: Dict[str, Any] = {"status": "healthy", "checks": {}}
        try:
            if self._in_transaction and self._tx_conn is not None:
                cur = self._tx_conn.cursor()
                try:
                    cur.execute("SELECT 1")
                    cur.fetchone()
                finally:
                    cur.close()
            elif self.is_connected:
                self.execute("SELECT 1")
            else:
                raise RuntimeError("PostgreSQLAdapter is not connected")
            result["checks"]["connection"] = {"status": "pass"}
        except Exception as e:  # noqa: BLE001
            result["status"] = "unhealthy"
            result["checks"]["connection"] = {"status": "fail", "error": str(e)}
        return result

    def get_sql_type(self, field_type: FieldType) -> str:
        return self.TYPE_MAPPING_PG.get(field_type, "TEXT")

    def _default_sql_literal(self, value: Any) -> str:
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        if isinstance(value, str):
            return "'{0}'".format(value.replace("'", "''"))
        return str(value)

    def connect(self, **kwargs) -> bool:
        """建立 PostgreSQL 连接池（psycopg2 延迟导入，最小版本 PG 15）。"""
        kwargs = dict(kwargs)
        try:
            from psycopg2 import pool as pg_pool
        except ImportError:
            logger.error("psycopg2 not installed. Run: pip install psycopg2-binary")
            return False

        try:
            from meta.core.pg_rls import MIN_PG_VERSION

            minconn = int(kwargs.pop("minconn", self.DEFAULT_POOL_MIN))
            maxconn = int(kwargs.pop("maxconn", self.DEFAULT_POOL_MAX))
            dsn = kwargs.pop("dsn", None) or os.environ.get("PG_DSN") or ""
            conn_kwargs: Dict[str, Any] = {}
            if dsn:
                # [Phase 1.5 §3.13] DSN 是唯一连接真源：只透传显式 kwargs 覆盖，
                # 不再用 PGHOST/PGUSER/默认值填充，避免悄悄覆盖 DSN 内的角色/主机/库名。
                for key in ("database", "dbname", "host", "port", "user", "password"):
                    if kwargs.get(key) is not None:
                        conn_kwargs[key] = kwargs.pop(key)
                conn_kwargs["application_name"] = kwargs.pop(
                    "application_name", os.environ.get("PG_APP_NAME", "meta-app")
                )
            else:
                if kwargs.get("database") is None and kwargs.get("dbname") is None:
                    conn_kwargs["database"] = os.environ.get("PGDATABASE", "meta")
                elif kwargs.get("database") is not None:
                    conn_kwargs["database"] = kwargs.pop("database")
                conn_kwargs["host"] = kwargs.pop("host", os.environ.get("PGHOST", "localhost"))
                conn_kwargs["port"] = int(kwargs.pop("port", os.environ.get("PGPORT", "5432")))
                conn_kwargs["user"] = kwargs.pop("user", os.environ.get("PGUSER", "postgres"))
                conn_kwargs["password"] = kwargs.pop("password", os.environ.get("PGPASSWORD", ""))
                conn_kwargs["application_name"] = kwargs.pop(
                    "application_name", os.environ.get("PG_APP_NAME", "meta-app")
                )
                if kwargs.get("dbname") is not None:
                    conn_kwargs["dbname"] = kwargs.pop("dbname")
            # 其余合法 psycopg2 关键字（options/sslmode 等）原样透传
            conn_kwargs.update(kwargs)

            new_pool = pg_pool.ThreadedConnectionPool(
                minconn, maxconn, dsn, **conn_kwargs
            )
            try:
                probe = new_pool.getconn()
                try:
                    cur = probe.cursor()
                    try:
                        cur.execute("SHOW server_version_num")
                        row = cur.fetchone()
                        version_num = int(row[0]) if row else 0
                    finally:
                        cur.close()
                finally:
                    new_pool.putconn(probe)
                if version_num and version_num < MIN_PG_VERSION * 10000:
                    raise RuntimeError(
                        "PostgreSQL >= {0} required, got server_version_num={1}".format(
                            MIN_PG_VERSION, version_num
                        )
                    )
            except Exception:
                try:
                    new_pool.closeall()
                except Exception:  # noqa: BLE001 - 关闭失败不掩盖原始错误
                    pass
                raise

            old_pool = self._pool
            self._pool = new_pool
            self._connection = None
            self._cursor = None
            self._connect_kwargs = dict(kwargs, minconn=minconn, maxconn=maxconn,
                                        dsn=dsn, host=conn_kwargs.get("host"),
                                        port=conn_kwargs.get("port"),
                                        user=conn_kwargs.get("user"),
                                        password=conn_kwargs.get("password"),
                                        database=conn_kwargs.get("database"),
                                        application_name=conn_kwargs.get("application_name"))
            if old_pool is not None:
                try:
                    old_pool.closeall()
                except Exception:  # noqa: BLE001
                    pass
            return True
        except Exception as e:
            logger.error("PostgreSQL connect failed: %s", str(e))
            return False

    def disconnect(self) -> None:
        if self._in_transaction:
            try:
                self.rollback()
            except Exception:  # noqa: BLE001 - 断开时清理失败不阻断
                logger.debug("PostgreSQL rollback during disconnect failed", exc_info=True)
        if self._advisory_lock_conn is not None:
            try:
                self.release_advisory_xact_lock()
            except Exception:  # noqa: BLE001 - 断开时释放锁失败不阻断
                logger.debug("PostgreSQL advisory lock release during disconnect failed",
                             exc_info=True)
        pool = self._pool
        self._pool = None
        self._connect_kwargs = None
        self._connection = None
        self._cursor = None
        if pool is not None:
            try:
                pool.closeall()
            except Exception as e:  # noqa: BLE001
                logger.warning("PostgreSQL pool close failed: %s", str(e))

    def apply_local_timeouts(self, lock_timeout_ms: Optional[int] = None,
                             statement_timeout_ms: Optional[int] = None) -> None:
        """事务内设置 ``SET LOCAL lock_timeout/statement_timeout``。

        仅允许在活动事务内调用（事务结束自动失效），PgBouncer 事务池安全。
        """
        if not self._in_transaction or self._cursor is None:
            raise RuntimeError(
                "apply_local_timeouts requires an active transaction "
                "(SET LOCAL is transaction-scoped)"
            )
        for name, value in (
            ("lock_timeout", lock_timeout_ms),
            ("statement_timeout", statement_timeout_ms),
        ):
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(
                    "%s must be a non-negative int (ms), got %r" % (name, value)
                )
            self._cursor.execute("SET LOCAL %s = '%dms'" % (name, value))

    def acquire_advisory_xact_lock(self, key: int, timeout_ms: int = 60000) -> bool:
        """用独立连接的事务持有 ``pg_advisory_xact_lock(key)``（迁移互斥）。

        - 事务级锁：连接在事务间可被 PgBouncer 复用，事务结束/回滚自动释放；
        - 等待上限由 ``SET LOCAL lock_timeout`` 控制，超时返回 False（不抛错）；
        - 成功返回 True，锁由 :meth:`release_advisory_xact_lock` 释放。
        """
        if self._advisory_lock_conn is not None:
            raise RuntimeError("advisory xact lock already held by this adapter")
        if isinstance(key, bool) or not isinstance(key, int):
            raise ValueError("advisory lock key must be an int, got %r" % (key,))
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or timeout_ms < 0:
            raise ValueError("timeout_ms must be a non-negative int, got %r" % (timeout_ms,))
        self._ensure_pool()
        conn = self._pool.getconn()
        cur = None
        try:
            conn.autocommit = False
            cur = conn.cursor()
            cur.execute("SET LOCAL lock_timeout = '%dms'" % timeout_ms)
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (key,))
        except Exception as exc:
            pgcode = getattr(exc, "pgcode", None)
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            try:
                conn.autocommit = True
            except Exception:  # noqa: BLE001
                pass
            if cur is not None:
                try:
                    cur.close()
                except Exception:  # noqa: BLE001
                    pass
            try:
                self._pool.putconn(conn)
            except Exception:  # noqa: BLE001
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
            message = str(exc).lower()
            if pgcode == '55P03' or 'lock timeout' in message:
                return False
            raise
        if cur is not None:
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                pass
        self._advisory_lock_conn = conn
        return True

    def release_advisory_xact_lock(self) -> None:
        """释放 :meth:`acquire_advisory_xact_lock` 持有的锁（回滚事务并还池）。"""
        conn = self._advisory_lock_conn
        self._advisory_lock_conn = None
        if conn is None:
            return
        pool = self._pool
        try:
            conn.rollback()
        finally:
            try:
                conn.autocommit = True
            except Exception:  # noqa: BLE001
                pass
            if pool is not None:
                try:
                    pool.putconn(conn)
                except Exception:  # noqa: BLE001
                    try:
                        conn.close()
                    except Exception:  # noqa: BLE001
                        pass
            else:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass

    def _ensure_pool(self) -> None:
        if self._pool is not None:
            return
        if self._cursor is not None:
            return
        if not self._connect_kwargs:
            raise RuntimeError("PostgreSQLAdapter is not connected; call connect() first")
        if not self.connect(**self._connect_kwargs):
            raise RuntimeError("PostgreSQLAdapter reconnect failed")

    def _primary_key_clause(self) -> str:
        return "GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY"

    def _auto_increment_clause(self) -> str:
        return ""

    def _auto_increment_type(self) -> str:
        return "INTEGER"

    def _insert_returning_clause(self) -> str:
        return " RETURNING id"

    @staticmethod
    def _append_pg_clause(sql: str, clause: str) -> str:
        body = sql.rstrip()
        if body.endswith(';'):
            body = body[:-1].rstrip()
        return '{0} {1}'.format(body, clause)

    def _pg_replace_conflict_target(self, table: str, columns: List[str]) -> List[str]:
        """为 ``INSERT OR REPLACE`` 选择可用的唯一索引列（主键优先）。"""
        sql = (
            "SELECT i.indexrelid::text AS idx, a.attname "
            "FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY(i.indkey) "
            "WHERE i.indisunique AND i.indpred IS NULL AND c.relname = %s "
            "AND n.nspname = current_schema() "
            "ORDER BY i.indisprimary DESC, i.indexrelid, "
            "array_position(i.indkey, a.attnum)"
        )
        rows = self.execute(sql, (table,)).fetchall()
        groups: Dict[str, List[str]] = {}
        order: List[str] = []
        for idx, col in rows:
            if idx not in groups:
                groups[idx] = []
                order.append(idx)
            groups[idx].append(col)
        colset = set(c.lower() for c in columns)
        for idx in order:
            cols = groups[idx]
            if cols and all(c.lower() in colset for c in cols):
                return cols
        return []

    def _translate_sqlite_insert_or(self, command: str) -> str:
        """SQLite ``INSERT OR IGNORE/REPLACE`` → PG ``ON CONFLICT`` 等价写法。"""
        m = _PG_INSERT_OR_RE.match(command or '')
        if not m:
            return command
        verb = m.group(1).lower()
        base = _PG_INSERT_OR_RE.sub("INSERT INTO ", command, count=1)
        if re.search(r"\bON\s+CONFLICT\b", base, re.IGNORECASE):
            return base
        if verb == 'ignore':
            return self._append_pg_clause(base, "ON CONFLICT DO NOTHING")
        cols_m = _PG_INSERT_COLS_RE.match(base)
        if not cols_m:
            return self._append_pg_clause(base, "ON CONFLICT DO NOTHING")
        table = cols_m.group(1)
        columns = [c.strip().strip('"') for c in cols_m.group(2).split(',') if c.strip()]
        target = self._pg_replace_conflict_target(table, columns)
        if not target:
            return self._append_pg_clause(base, "ON CONFLICT DO NOTHING")
        target_sql = ", ".join(target)
        updatable = [c for c in columns if c not in target]
        if not updatable:
            return self._append_pg_clause(
                base, "ON CONFLICT ({0}) DO NOTHING".format(target_sql)
            )
        assignments = ", ".join(
            "{0} = EXCLUDED.{0}".format(c) for c in updatable
        )
        return self._append_pg_clause(
            base,
            "ON CONFLICT ({0}) DO UPDATE SET {1}".format(target_sql, assignments),
        )

    def _table_has_id_column(self, table: str) -> bool:
        key = table.lower()
        if key in self._id_column_cache:
            return self._id_column_cache[key]
        sql = (
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s "
            "AND column_name = 'id' LIMIT 1"
        )
        found = False
        try:
            if self._tx_conn is not None:
                cur = self._tx_conn.cursor()
                try:
                    cur.execute(sql, (table,))
                    found = cur.fetchone() is not None
                finally:
                    cur.close()
            elif self._cursor is not None:
                conn = getattr(self._cursor, 'connection', None)
                if conn is None:
                    return False
                cur = conn.cursor()
                try:
                    cur.execute(sql, (table,))
                    found = cur.fetchone() is not None
                finally:
                    cur.close()
            else:
                self._ensure_pool()
                conn = self._pool.getconn()
                try:
                    prev_autocommit = conn.autocommit
                    conn.autocommit = True
                    cur = conn.cursor()
                    try:
                        cur.execute(sql, (table,))
                        found = cur.fetchone() is not None
                    finally:
                        cur.close()
                    conn.autocommit = prev_autocommit
                finally:
                    self._pool.putconn(conn)
        except Exception:  # noqa: BLE001 - 探针失败按无 id 列处理
            return False
        if found:
            self._id_column_cache[key] = True
        return found

    def _maybe_append_returning_id(self, command: str):
        """无 RETURNING 的 INSERT 自动追加 ``RETURNING id`` 以支持 lastrowid。"""
        if not command or re.search(r"\bRETURNING\b", command, re.IGNORECASE):
            return command, False
        m = _PG_INSERT_INTO_RE.match(command)
        if not m:
            return command, False
        body = command.strip()
        if ';' in body.rstrip(';'):
            return command, False
        if not self._table_has_id_column(m.group(1)):
            return command, False
        return self._append_pg_clause(command, "RETURNING id"), True

    def _placeholders(self, count: int) -> str:
        return ", ".join(["%s"] * count)

    def _placeholder(self) -> str:
        return "%s"

    def _load_schema_meta(self) -> Dict[str, Any]:
        """一次性批量加载当前 schema 的表/视图与列元数据（供 schema sync 加速）。

        逐表查询 information_schema 在 500+ 表上代价极高（每表两次重查询），
        SchemaComparator 逐对象比较时会退化为分钟级；这里按 schema 缓存，
        DDL 执行后自动失效。
        """
        cache = self._schema_meta_cache
        # [P2 批 109] 只含 '_bool_col_names' 的过渡 dict（_pg_bool_column_names
        # 在元数据尚未加载时写入）不是合法缓存，必须继续走完整加载并整体重建，
        # 否则 tables/columns 消费方会拿到残缺元数据（静默退化为空类型表）。
        if cache is not None and 'tables' in cache:
            return cache
        tables_cur = self.execute(
            "SELECT c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() "
            "AND c.relkind IN ('r', 'p', 'v', 'm', 'f')"
        )
        tables = {row[0] for row in tables_cur.fetchall()}
        columns_cur = self.execute(
            """
            SELECT c.relname,
                   a.attname,
                   CASE t.typname
                     WHEN 'varchar' THEN 'character varying'
                     WHEN 'bpchar' THEN 'character'
                     WHEN 'int4' THEN 'integer'
                     WHEN 'int8' THEN 'bigint'
                     WHEN 'int2' THEN 'smallint'
                     WHEN 'bool' THEN 'boolean'
                     WHEN 'float8' THEN 'double precision'
                     WHEN 'float4' THEN 'real'
                     WHEN 'numeric' THEN 'numeric'
                     WHEN 'timestamptz' THEN 'timestamp with time zone'
                     WHEN 'timestamp' THEN 'timestamp without time zone'
                     WHEN 'date' THEN 'date'
                     WHEN 'time' THEN 'time without time zone'
                     WHEN 'timetz' THEN 'time with time zone'
                     WHEN 'jsonb' THEN 'jsonb'
                     WHEN 'json' THEN 'json'
                     WHEN 'uuid' THEN 'uuid'
                     WHEN 'bytea' THEN 'bytea'
                     WHEN 'text' THEN 'text'
                     ELSE t.typname
                   END AS data_type,
                   NOT a.attnotnull AS is_nullable,
                   pg_get_expr(d.adbin, d.adrelid) AS column_default,
                   CASE WHEN t.typname IN ('varchar', 'bpchar') AND a.atttypmod > 4
                        THEN a.atttypmod - 4 ELSE NULL END AS max_length,
                   t.typname AS udt_name,
                   CASE WHEN pk.attnum IS NOT NULL THEN 1 ELSE 0 END AS is_pk
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid
            JOIN pg_type t ON t.oid = a.atttypid
            LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
            LEFT JOIN (
                SELECT i.indrelid, unnest(i.indkey) AS attnum
                FROM pg_index i
                WHERE i.indisprimary
            ) pk ON pk.indrelid = c.oid AND pk.attnum = a.attnum
            WHERE n.nspname = current_schema()
              AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
              AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY c.relname, a.attnum
            """
        )
        columns: Dict[str, Dict[str, Dict]] = {}
        for row in columns_cur.fetchall():
            tbl = row[0]
            columns.setdefault(tbl, {})[row[1]] = {
                "type": self._normalize_pg_type(row[2], row[6], row[5]),
                "required": row[3] == "NO",
                "default": row[4],
                "primary_key": bool(row[7]),
            }
        cache = {'tables': tables, 'columns': columns}
        self._schema_meta_cache = cache
        return cache

    def table_exists(self, table_name: str) -> bool:
        return table_name in self._load_schema_meta()['tables']

    @classmethod
    def _normalize_pg_type(cls, data_type: str, udt_name: str = None,
                           max_length: Any = None) -> str:
        base = (data_type or "").lower()
        name = cls._PG_TYPE_ALIASES.get(base)
        if name is None:
            name = (udt_name or base or "TEXT").upper()
        if name in ("VARCHAR", "CHAR") and max_length:
            return "{0}({1})".format(name, max_length)
        if name == "VARCHAR":
            return "VARCHAR(200)"
        return name

    def get_table_columns(self, table_name: str) -> Dict[str, Dict]:
        cached = self._load_schema_meta()['columns'].get(table_name) or {}
        return {name: dict(info) for name, info in cached.items()}

    def drop_column(self, table_name: str, column_name: str) -> bool:
        table_name = validate_table_name(table_name)
        sql = "ALTER TABLE {0} DROP COLUMN {1}".format(
            table_name, validate_table_name(column_name)
        )
        try:
            self.execute(sql)
            self.commit()
            return True
        except Exception as e:
            logger.error("Drop column failed: %s", str(e))
            return False

    def list_tables(self) -> List[str]:
        sql = (
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' "
            "ORDER BY table_name"
        )
        cursor = self.execute(sql)
        return [row[0] for row in cursor.fetchall()]

    def query(self, sql: str, params: Optional[tuple] = None) -> List[Dict[str, Any]]:
        cursor = self.execute(sql, params)
        try:
            rows = cursor.fetchall()
            columns = [desc[0] for desc in (cursor.description or [])]
            return [
                dict(zip(columns, (_pg_normalize_value(v) for v in row)))
                for row in rows
            ]
        finally:
            # 事务模式下 execute 返回共享的 self._cursor，不能在这里关闭，
            # 否则同一事务内后续语句会报 cursor already closed。
            if cursor is not self._cursor:
                try:
                    cursor.close()
                except Exception:  # noqa: BLE001
                    pass

    def _run_pg_statement(self, sql: str, args) -> None:
        """执行单条语句；事务内用独立游标包 SAVEPOINT，使被吞掉的失败语句
        不污染整个事务（对齐 SQLite 单语句失败不中止事务的语义）。"""
        if self._in_transaction and self._tx_conn is not None:
            if self._sp_cursor is None:
                self._sp_cursor = self._tx_conn.cursor()
            self._sp_seq += 1
            sp = 'pgsave_%d' % self._sp_seq
            try:
                self._sp_cursor.execute('SAVEPOINT ' + sp)
            except Exception:  # noqa: BLE001
                # [P2 批 62] psycopg2 不会为 SAVEPOINT 自动发 BEGIN：首语句前显式开启
                self._sp_cursor.execute('BEGIN')
                self._sp_cursor.execute('SAVEPOINT ' + sp)
            try:
                if args is not None:
                    self._cursor.execute(sql, args)
                else:
                    self._cursor.execute(sql)
            except Exception:
                try:
                    self._sp_cursor.execute('ROLLBACK TO SAVEPOINT ' + sp)
                    self._sp_cursor.execute('RELEASE SAVEPOINT ' + sp)
                except Exception:  # noqa: BLE001
                    pass
                raise
            try:
                self._sp_cursor.execute('RELEASE SAVEPOINT ' + sp)
            except Exception:  # noqa: BLE001
                pass
            return
        if args is not None:
            self._cursor.execute(sql, args)
        else:
            self._cursor.execute(sql)

    # -- [P2 批 52] SQLite 惯用 0/1 布尔写法 → PG boolean 归一 ---------------
    _PG_BOOL_TYPES = ('BOOLEAN', 'BOOL')
    _PG_INT_TYPES = ('INTEGER', 'BIGINT', 'SMALLINT')
    _PG_DATE_TYPES = ('DATE', 'TIMESTAMP', 'TIMESTAMPTZ')
    _PG_TEXT_TYPES = ('VARCHAR', 'TEXT', 'CHAR', 'CHARACTER VARYING', 'CLOB')

    def _pg_table_types(self, table: str) -> Dict[str, str]:
        """当前 PG schema 指定表的 {列名小写: 归一类型} 缓存。

        [P2 批 123] 表克隆走管理连接直连（``_clone_template_into``），不经过
        adapter.execute 的 DDL 失效；快照若在克隆前生成会缺表，缓存成 ``{}``
        后布尔改写永远拿不到真实类型。这里发现快照无此表时失效并重载一次。
        """
        if not table:
            return {}
        key = str(table).strip().strip('"').lower()
        cached = self._pg_col_types_cache.get(key)
        if cached is not None:
            return cached
        try:
            meta = self._load_schema_meta()
            cols = (meta.get('columns') or {}).get(key) or {}
            if not cols and key not in (meta.get('tables') or set()) \
                    and not self._pg_meta_refreshing:
                self._pg_meta_refreshing = True
                try:
                    self._schema_meta_cache = None
                    self._pg_col_types_cache.clear()
                    self._bool_col_names = None
                    meta = self._load_schema_meta()
                    cols = (meta.get('columns') or {}).get(key) or {}
                finally:
                    self._pg_meta_refreshing = False
            cached = {str(c).lower(): str((info or {}).get('type') or '').upper()
                      for c, info in cols.items()}
        except Exception:  # noqa: BLE001 - 元数据不可用时跳过归一
            cached = {}
        self._pg_col_types_cache[key] = cached
        return cached

    def _pg_bool_column_names(self) -> set:
        """当前 PG schema 中「确定为 boolean」的列名集合（全库同名非布尔则剔除）。

        [P2 批 109] 缓存挂到 ``_schema_meta_cache``（同生同灭）：独立缓存只在
        DDL 经 adapter.execute 时失效，而测试种子链的表克隆走管理连接直连
        （``_clone_template_into``），建表后独立缓存仍持有「空 schema 期」的
        过期判定 → 已知误伤：print_bindings.is_active 是 INTEGER 却被改写
        ``= 1 → = TRUE`` 报 integer = boolean。随 schema 元数据一起失效即可
        覆盖直连 DDL（元数据查询自身递归走 execute，DDL 后必然重查）。
        """
        schema_cache = self._schema_meta_cache
        if schema_cache is not None and schema_cache.get('_bool_col_names') is not None:
            return schema_cache['_bool_col_names']
        if self._bool_meta_loading:
            return set()
        self._bool_meta_loading = True
        bools, others = set(), set()
        queried = False
        try:
            # [P2 批 62] 以当前 PG schema 实际列类型为准（元数据可能把某表 is_active
            # 误标 boolean，而实际列为 integer 时 = 1 改写 TRUE 会报 integer = boolean）。
            raw_conn = getattr(self._cursor, 'connection', None)
            pooled = False
            prev_autocommit = None
            if raw_conn is None:
                self._ensure_pool()
                raw_conn = self._pool.getconn()
                pooled = True
                prev_autocommit = getattr(raw_conn, 'autocommit', None)
                if prev_autocommit is False:
                    raw_conn.autocommit = True
            if raw_conn is not None:
                try:
                    cur = raw_conn.cursor()
                    try:
                        cur.execute(
                            'SELECT column_name, data_type FROM information_schema.columns '
                            'WHERE table_schema = current_schema()')
                        rows = cur.fetchall()
                        queried = True
                        for cname, dtype in rows:
                            name = str(cname).lower()
                            if str(dtype or '').lower() == 'boolean':
                                bools.add(name)
                            else:
                                others.add(name)
                    finally:
                        cur.close()
                finally:
                    if pooled:
                        if prev_autocommit is not None:
                            try:
                                raw_conn.autocommit = prev_autocommit
                            except Exception:  # noqa: BLE001
                                pass
                        self._pool.putconn(raw_conn)
            if not queried:
                tables = self._load_schema_meta().get('columns') or {}
                for cols in tables.values():
                    for cname, info in cols.items():
                        if str((info or {}).get('type') or '').upper() in self._PG_BOOL_TYPES:
                            bools.add(cname.lower())
                        else:
                            others.add(cname.lower())
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._bool_meta_loading = False
        result = bools - others
        if queried and not bools and not others:
            # 空 schema（建连初期/兼容对象安装期）：不缓存，待表克隆后再探测
            return result
        self._schema_meta_cache = dict(self._schema_meta_cache or {})
        self._schema_meta_cache['_bool_col_names'] = result
        return result

    @staticmethod
    def _pg_sql_tables(sql: str) -> List[str]:
        """提取 SQL 引用的表名（小写去引号、去重）；FROM 后紧跟 '(' 的子查询忽略。"""
        tables: List[str] = []
        for match in _PGAD_TABLE_REF_RE.finditer(sql or ''):
            name = match.group(1).strip('"').lower()
            if name and name not in tables:
                tables.append(name)
        return tables

    def _pg_bool_columns_for_sql(self, sql: str) -> set:
        """本次 SQL 可安全按 boolean 改写的列名集合（表级判定优先）。

        [P2 批 115] 全局 ``_pg_bool_column_names`` 会把「某些表 boolean、另一些表
        integer」的同名列（如 is_active）整体剔除，导致 boolean 表上的
        ``is_active = 1`` 不被改写、PG 报 ``operator does not exist: boolean = integer``。
        这里按 SQL 引用的表读取真实列类型：仅当该列在所有被引用表中都是 boolean
        才补入；被引用表中没有元数据时仍沿用全局集合。
        """
        base = self._pg_bool_column_names()
        if not base:
            # 探针被禁用或无布尔列元数据（如纯逻辑单测）：不做表级二次探测
            return set()
        col_types: Dict[str, set] = {}
        for table in self._pg_sql_tables(sql):
            for col, dtype in self._pg_table_types(table).items():
                col_types.setdefault(str(col).lower(), set()).add(dtype)
        bool_types = set(self._PG_BOOL_TYPES)
        # [P2 批 123] 表级判定同时负责「剔除」：全局集合可能来自过期快照
        # （或别表同名 boolean 列），若本次 SQL 引用表中该列实为 INTEGER，
        # 必须移出，否则 `is_active = 0` 被改写为 `= FALSE` 报 integer = boolean。
        names = set(base)
        for col, types in col_types.items():
            if types and types <= bool_types:
                names.add(col)
            elif types:
                names.discard(col)
        return names

    @classmethod
    def _coerce_pg_value(cls, value, dtype: str):
        """按 PG 列类型归一 SQLite 夹具惯用值（bool/int 互换、空日期串→NULL）。"""
        if dtype in cls._PG_BOOL_TYPES:
            if type(value) is int and value in (0, 1):
                return bool(value)
            return value
        if dtype in cls._PG_INT_TYPES:
            if isinstance(value, bool):
                return int(value)
            return value
        if dtype in cls._PG_DATE_TYPES and value == '':
            return None
        if dtype.startswith(cls._PG_TEXT_TYPES) \
                and isinstance(value, int) and not isinstance(value, bool):
            return str(value)
        return value

    @staticmethod
    def _stringify_int_params(values):
        """整型绑定参数转字符串字面量。

        PG 中未知类型字面量按目标列类型自适应：既可比较整数列，也可比较
        多态字符串列（避免 varchar = integer 报错）；SQLite 侧不受影响。
        """
        return tuple(str(v) if type(v) is int else v for v in values)

    def _coerce_pg_params(self, sql: str, params):
        """PG 下按目标列类型归一绑定参数（SQLite 0/1 → bool 等）。"""
        if not params:
            return params
        out = list(params)

        def _conv(index, column, types):
            if index >= len(out):
                return
            dtype = types.get(column.lower())
            if not dtype:
                return
            out[index] = self._coerce_pg_value(out[index], dtype)

        match = _PGAD_INSERT_VALUES_RE.match(sql or '')
        if match:
            table = match.group(1)
            columns = [c.strip().strip('"') for c in match.group(2).split(',')]
            types = self._pg_table_types(table)
            values_text = (match.group(3) or '').strip()
            if columns and values_text.startswith('('):
                # 按 VALUES 表达式位置映射列（允许字面量占位，避免参数错位）
                depth = 0
                end = -1
                for i, ch in enumerate(values_text):
                    if ch == '(':
                        depth += 1
                    elif ch == ')':
                        depth -= 1
                        if depth == 0:
                            end = i
                            break
                inner = values_text[1:end] if end > 0 else ''
                tail = values_text[end + 1:] if end > 0 else ''
                if end > 0 and '(' not in tail:
                    exprs, buf, d = [], [], 0
                    for ch in inner:
                        if ch == '(':
                            d += 1
                        elif ch == ')':
                            d -= 1
                        if ch == ',' and d == 0:
                            exprs.append(''.join(buf).strip())
                            buf = []
                        else:
                            buf.append(ch)
                    exprs.append(''.join(buf).strip())
                    pidx = 0
                    for si, expr in enumerate(exprs):
                        for _ in range(expr.count('?')):
                            if si < len(columns):
                                _conv(pidx, columns[si], types)
                            pidx += 1
                    return self._stringify_int_params(out)
            for pos in range(values_text.count('?')):
                if columns:
                    _conv(pos, columns[pos % len(columns)], types)
            return self._stringify_int_params(out)
        match = _PGAD_UPDATE_SET_RE.match(sql or '')
        if match:
            table = match.group(1)
            types = self._pg_table_types(table)
            pidx = 0
            for segment in re.split(r',(?![^()]*\))', match.group(2)):
                assign = re.match(r'\s*"?(\w+)"?\s*=\s*(?:\?|%s)', segment)
                if assign:
                    _conv(pidx, assign.group(1), types)
                    pidx += 1
                else:
                    pidx += segment.count('?')
            return self._stringify_int_params(out)
        bool_names = self._pg_bool_columns_for_sql(sql)
        if bool_names and '?' in (sql or ''):
            pidx = 0
            for hit in re.finditer(r'\?', sql):
                prefix = sql[:hit.start()]
                cm = re.search(
                    r'"?([A-Za-z_][A-Za-z0-9_]*)"?\s*(?:=|<>|!=|<=|>=|<|>)\s*$', prefix)
                if cm and pidx < len(out):
                    out[pidx] = self._coerce_pg_value(out[pidx], 'BOOLEAN') \
                        if cm.group(1).lower() in bool_names else out[pidx]
                pidx += 1
            return self._stringify_int_params(out)
        return self._stringify_int_params(out)

    def _rewrite_pg_bool_compare(self, sql: str) -> str:
        """把布尔列 ``= 0/1`` 字面量比较改写为 ``= FALSE/TRUE``（SQLite 写法兼容）。"""
        if not sql or '=' not in sql or '(' in sql and sql.lstrip().startswith('('):
            return sql
        # 仅当 SQL 含 `= 0/1` 字面量比较时才需要查布尔列元数据；避免普通参数化
        # 查询（WHERE id = ?）也打一次 information_schema 并占用额外连接。
        if not re.search(r'=\s*[01](?![\w.])', sql):
            return sql
        names = self._pg_bool_columns_for_sql(sql)
        if not names:
            return sql
        pattern = re.compile(
            # [P2 批 109] 左侧断言 (?<![\w"])：布尔集合按「列名」收集且允许后缀
            # 子串共存（print_bindings.is_active 是 INTEGER，同名集合剔除后仍可能有
            # 别表的 active/is_active 等超集名），无边界的正则会从标识符中间命中
            # （is_active 被当作 active 改写 = 1 → TRUE，PG 报 integer = boolean）。
            r'(?<![\w"])("?(?:%s)"?)\s*=\s*([01])(?![\w.])'
            % '|'.join(re.escape(n) for n in sorted(names, key=len, reverse=True)),
            re.I)
        return pattern.sub(
            lambda m: '%s = %s' % (m.group(1), 'TRUE' if m.group(2) == '1' else 'FALSE'),
            sql)

    def execute(self, command: str, params: Optional[tuple] = None) -> Any:
        # [DTBO §13.20.1 M-E3 2026-12-27] 状态列写入守卫：绕过 apply_state 的直写拦截
        from meta.core.status_write_guard import check_status_write
        check_status_write(command)
        violation = pgbouncer_transaction_pooling_violation(command)
        if violation is not None:
            raise ValueError(
                "PgBouncer transaction pooling 契约禁止 %s: %s"
                % (violation, (command or '').strip()[:120])
            )
        pragma_table = None
        if command:
            pm = _PG_PRAGMA_TABLE_INFO_RE.match(command)
            if pm:
                pragma_table = pm.group(1)
        if pragma_table is not None:
            command = _PG_PRAGMA_TABLE_INFO_SQL
            params = (pragma_table,)
        elif params:
            # 原生 %s 占位符先还原为 ? 供租户改写器解析（sqlglot 不认 %s），
            # 随后 translate_sql_to_postgres 统一转回 %s。
            command = _pg_placeholders_to_question(command)
        if pragma_table is None:
            # [T7.5] 与 SQLiteAdapter 同一改写入口（fail-closed + system_scope 白名单）
            command, params = self._tenant_rewrite_sql(command, params)
        command = translate_sqlite_ddl_to_postgres(command)
        command = _PG_SQLITE_NOW_RE.sub("CURRENT_TIMESTAMP", command)
        command = _PG_IFNULL_RE.sub("COALESCE(", command)
        command = self._translate_sqlite_insert_or(command)
        command = _pg_qualify_on_conflict_columns(command)
        command = _pg_rewrite_rowid(command)
        command = _pg_rewrite_sqlite_functions(command)
        if not re.match(r'\s*(?:CREATE|ALTER|DROP|TRUNCATE)\b', command or '', re.I):
            command = self._rewrite_pg_bool_compare(command)
        command, want_id = self._maybe_append_returning_id(command)
        if not params:
            params = None
        else:
            params = self._coerce_pg_params(command, params)
        sql = translate_sql_to_postgres(command, has_params=params is not None)
        args = tuple(params) if params is not None else None
        if sql and re.match(r'\s*(?:CREATE|ALTER|DROP|TRUNCATE)\b', sql, re.I):
            # [P2 批 109] _bool_col_names 随 _schema_meta_cache 同生同灭
            # （缓存已迁入该 dict，无需单独清理；保留属性本身兼容旧引用）。
            self._schema_meta_cache = None
            self._pg_col_types_cache.clear()
            self._bool_col_names = None

        # 事务内游标，或测试/调用方注入的游标（不依赖连接池）
        if self._cursor is not None:
            self._run_pg_statement(sql, args)
            if want_id:
                row = self._cursor.fetchone()
                return _PGReturningCursor(self._cursor, row[0] if row else None)
            return self._cursor

        if self._in_transaction:
            self._ensure_pool()
            self._cursor = self._tx_conn.cursor()
            self._run_pg_statement(sql, args)
            if want_id:
                row = self._cursor.fetchone()
                return _PGReturningCursor(self._cursor, row[0] if row else None)
            return self._cursor

        self._ensure_pool()
        conn = self._pool.getconn()
        try:
            if getattr(conn, "closed", 0):
                self._pool.putconn(conn, close=True)
                conn = self._pool.getconn()
            conn.autocommit = True
            cur = conn.cursor()
            try:
                if args is not None:
                    cur.execute(sql, args)
                else:
                    cur.execute(sql)
                description = cur.description
                rows = cur.fetchall() if description is not None else []
                rowcount = getattr(cur, "rowcount", None)
            finally:
                try:
                    cur.close()
                except Exception:  # noqa: BLE001
                    pass
        except Exception:
            self._pool.putconn(conn, close=True)
            raise
        self._pool.putconn(conn)
        last_id = None
        if want_id:
            if rows:
                last_id = rows[0][0]
            # 自动追加的 RETURNING 行已被消费：对外保持原 INSERT 无结果集语义
            rows = []
            description = None
        return _PGBufferedCursor(description, rows, rowcount, lastrowid=last_id)

    @contextmanager
    def fresh_connection(self):
        """[P2 批 61] PG 等价实现：提供一次性游标，绕过事务/连接复用。

        与 SQLiteAdapter.fresh_connection 同契约（供 persistence_interceptor
        的 computed 列表查询路径使用）：`with ds.fresh_connection() as conn:`
        → `cur = conn.cursor()` → `cur.execute(sql, params)` → `cur.fetchall()`。
        """
        adapter = self

        class _FreshCursor:
            def __init__(self):
                self._result = None

            def execute(self, sql, params=None):
                if params:
                    self._result = adapter.execute(sql, tuple(params))
                else:
                    self._result = adapter.execute(sql)
                return self._result

            def fetchall(self):
                return self._result.fetchall() if self._result is not None else []

            @property
            def description(self):
                return self._result.description if self._result is not None else None

        class _FreshConn:
            def cursor(self):
                return _FreshCursor()

        yield _FreshConn()

    @property
    def in_transaction(self) -> bool:
        return self._in_transaction

    def begin_transaction(self) -> None:
        if self._in_transaction:
            return
        self._ensure_pool()
        conn = self._pool.getconn()
        try:
            conn.autocommit = False
            cur = conn.cursor()
        except Exception:
            self._pool.putconn(conn, close=True)
            raise
        self._tx_conn = conn
        self._tx_tenant_id = None
        self._connection = conn
        self._cursor = cur
        self._sp_cursor = None
        self._sp_seq = 0
        self._in_transaction = True

    @staticmethod
    def _verify_context_clean(conn) -> bool:
        """归还连接前断言事务级租户上下文已清空（spec §3.2）。"""
        from meta.core.pg_rls import GUC_TENANT_ID

        cur = None
        try:
            cur = conn.cursor()
            cur.execute("SELECT current_setting(%s, true)", (GUC_TENANT_ID,))
            row = cur.fetchone()
            value = row[0] if row else None
            return not value
        except Exception:  # noqa: BLE001 - 校验失败按不干净处理
            logger.warning("PostgreSQL tenant context check failed; closing connection",
                           exc_info=True)
            return False
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:  # noqa: BLE001
                    pass

    def _release_transaction(self, do_commit: bool) -> None:
        conn = self._tx_conn
        pool = self._pool
        sp_cursor = self._sp_cursor
        self._in_transaction = False
        self._connection = None
        self._cursor = None
        self._sp_cursor = None
        self._sp_seq = 0
        self._tx_conn = None
        self._tx_tenant_id = None
        try:
            if conn is None:
                return
            try:
                if do_commit:
                    conn.commit()
                else:
                    conn.rollback()
                conn.autocommit = True
            except Exception:
                try:
                    conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
                if pool is not None:
                    try:
                        pool.putconn(conn, close=True)
                    except Exception:  # noqa: BLE001
                        pass
                raise
            clean = self._verify_context_clean(conn)
            if pool is not None:
                if clean:
                    pool.putconn(conn)
                else:
                    pool.putconn(conn, close=True)
            elif not clean:
                conn.close()
        finally:
            if sp_cursor is not None:
                try:
                    sp_cursor.close()
                except Exception:  # noqa: BLE001
                    pass
            self._flush_after_transaction()

    def commit(self) -> None:
        if self._in_transaction:
            self._release_transaction(do_commit=True)

    def rollback(self) -> None:
        if self._in_transaction:
            self._release_transaction(do_commit=False)

    @contextmanager
    def transaction(self):
        """事务上下文（yield 事务游标）；嵌套时加入外层事务。"""
        if self._in_transaction:
            yield self._cursor
            return
        self.begin_transaction()
        try:
            yield self._cursor
        except BaseException:
            self.rollback()
            raise
        else:
            self.commit()

    @contextmanager
    def tenant_transaction(self, tenant_id: int):
        """租户事务：BEGIN + 事务级 ``set_config('app.tenant_id', id, true)``。

        用法::

            with ds.tenant_transaction(tenant_id) as cur:
                cur.execute("SELECT ... WHERE tenant_id = %s", (tenant_id,))
        """
        if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) or tenant_id < 0:
            raise ValueError("tenant_id must be a non-negative int, got %r" % (tenant_id,))
        from meta.core.pg_rls import GUC_TENANT_ID

        if self._in_transaction:
            if self._tx_tenant_id is not None and self._tx_tenant_id != tenant_id:
                raise RuntimeError(
                    "cannot switch tenant inside an active transaction (%s -> %s)"
                    % (self._tx_tenant_id, tenant_id)
                )
            if self._tx_tenant_id is None:
                self._cursor.execute(
                    "SELECT set_config(%s, %s, true)", (GUC_TENANT_ID, str(tenant_id))
                )
                self._tx_tenant_id = tenant_id
            yield self._cursor
            return

        self.begin_transaction()
        try:
            self._cursor.execute(
                "SELECT set_config(%s, %s, true)", (GUC_TENANT_ID, str(tenant_id))
            )
            self._tx_tenant_id = tenant_id
            yield self._cursor
        except BaseException:
            self.rollback()
            raise
        else:
            self.commit()

    def set_savepoint(self, name: str = None) -> str:
        if not self._in_transaction:
            self.begin_transaction()
        self._savepoint_counter += 1
        sp_name = name or "sp_{0}".format(self._savepoint_counter)
        self._cursor.execute("SAVEPOINT {0}".format(sp_name))
        return sp_name

    def rollback_to(self, savepoint_name: str) -> None:
        if self._connection and self._in_transaction:
            self._cursor.execute("ROLLBACK TO SAVEPOINT {0}".format(savepoint_name))

    def release_savepoint(self, savepoint_name: str) -> None:
        if self._connection and self._in_transaction:
            self._cursor.execute("RELEASE SAVEPOINT {0}".format(savepoint_name))

    # [M7.2 2026-06-05] JSON / FTS 抽象实现
    def json_extract(self, field: str, path: str) -> str:
        """PostgreSQL JSONB 提取：(field)::jsonb ->> 'path'."""
        return f"({field})::jsonb ->> '{path}'"

    def supports_full_text_search(self) -> bool:
        return True  # tsvector

    def build_fts_query(
        self, table: str, columns: List[str], query: str,
    ) -> tuple:
        """PostgreSQL tsvector @@ plainto_tsquery 搜索（占位符为 SQLite 风格 ?）。"""
        tsvector = ' || '.join(
            f"to_tsvector('simple', coalesce({col}, ''))" for col in columns
        )
        return (
            f"SELECT * FROM {table} WHERE {tsvector} @@ plainto_tsquery('simple', ?)",
            [query],
        )


DataSourceFactory.register(DataSourceType.SQLITE, SQLiteAdapter)
DataSourceFactory.register(DataSourceType.MYSQL, MySQLAdapter)
DataSourceFactory.register(DataSourceType.POSTGRESQL, PostgreSQLAdapter)
