# -*- coding: utf-8 -*-
"""PostgreSQL 方言策略（Phase 1.6 WP6.2 / WP9.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.2 N4、WP6.2、WP9.1

职责:
- 定义 PG 禁用 SQL 规则的单一来源（运行时 + 迁移共用，含 RESET/DISCARD）；
- 承载 SQLite→PG 语句/DDL 改写与参数占位符转换逻辑；
- 类型映射委托 ``SchemaDDLProvider``（唯一类型表 PG_TYPE_MAPPING）；
- 提供 ``DialectStrategy`` introspection 与旧原生符号的兼容导出。
"""

from __future__ import annotations

import datetime
import re
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from meta.core.backend_contracts import (
    BACKEND_PG,
    ColumnInfo,
    ForbiddenSqlPattern,
    select_forbidden_patterns,
)
from meta.core.backend_profiles.sqlite import SQLITE_AUTOINCREMENT_TOKEN
from meta.core.schema_ddl import PG_TYPE_MAPPING

__all__ = [
    'PGDialectStrategy',
    'PGBOUNCER_FORBIDDEN_SQL_PATTERNS',
    'PG_INCOMPATIBLE_SQL_PATTERNS',
    'create_provider',
    'pgbouncer_transaction_pooling_violation',
    'translate_sql_to_postgres',
    'translate_sqlite_ddl_to_postgres',
]

_RULE_REASON = 'PgBouncer transaction pooling / 迁移 PG 兼容红线'
_RULE_REMOVAL_PHASE = 'Phase 4'

_FORBIDDEN_RULES: Tuple[ForbiddenSqlPattern, ...] = (
    ForbiddenSqlPattern(
        id='pg.runtime.session_set',
        regex=r'^\s*SET\s+(?!LOCAL\b|TRANSACTION\b|CONSTRAINTS\b)',
        reason=_RULE_REASON,
        scope='runtime',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level SET',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.runtime.session_reset_discard',
        regex=r'^\s*(?:RESET|DISCARD)\b',
        reason=_RULE_REASON,
        scope='runtime',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level RESET/DISCARD',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.runtime.session_advisory_lock',
        regex=r'\bpg_(?:try_)?advisory_(?:un)?lock(?:_all)?\s*\(',
        reason=_RULE_REASON,
        scope='runtime',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level pg_advisory_lock()',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.autoincrement',
        regex=r'\bAUTOINCREMENT\b',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='AUTOINCREMENT',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.pragma',
        regex=r'\bPRAGMA\b',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='PRAGMA',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.sqlite_master',
        regex=r'\bsqlite_master\b',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='sqlite_master',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.insert_or',
        regex=r'\bINSERT\s+OR\s+(?:REPLACE|IGNORE)\b',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='INSERT OR REPLACE/IGNORE',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.sqlite_now',
        regex=r'\bdatetime\s*\(\s*[\'"]now[\'"]',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label="datetime('now')",
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.strftime',
        regex=r'\bstrftime\s*\(',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='strftime()',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.session_set',
        regex=r'^\s*SET\s+(?!LOCAL\b|TRANSACTION\b|CONSTRAINTS\b)',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level SET (use SET LOCAL)',
        flags=re.I | re.M,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.session_advisory_lock',
        regex=r'\bpg_(?:try_)?advisory_(?:un)?lock(?:_all)?\s*\(',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level pg_advisory_lock() (use pg_advisory_xact_lock)',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.session_reset_discard',
        regex=r'^\s*(?:RESET|DISCARD)\b',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level RESET/DISCARD',
        flags=re.I | re.M,
    ),
)

# 兼容旧常量视图（派生只读；唯一规则源为 _FORBIDDEN_RULES）
PGBOUNCER_FORBIDDEN_SQL_PATTERNS: Tuple[ForbiddenSqlPattern, ...] = tuple(
    item for item in _FORBIDDEN_RULES if item.scope == 'runtime'
)
PG_INCOMPATIBLE_SQL_PATTERNS: Tuple[ForbiddenSqlPattern, ...] = tuple(
    item for item in _FORBIDDEN_RULES if item.scope == 'migration'
)


def forbidden_patterns(scope: str = 'both') -> Tuple[ForbiddenSqlPattern, ...]:
    return select_forbidden_patterns(_FORBIDDEN_RULES, scope)


def pgbouncer_transaction_pooling_violation(sql: str) -> Optional[str]:
    """返回违反 PgBouncer 事务池契约的标签；合规返回 None。"""
    if not sql:
        return None
    for rule in forbidden_patterns('runtime'):
        if rule.search(sql):
            return rule.display_label
    return None


_DOLLAR_QUOTE_RE = re.compile(r'\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$')
_SORTABLE_INDEX_SUFFIX = re.compile(r':\d+$')

_PG_DDL_CREATE_TABLE_RE = re.compile(
    r"^\s*CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?\"?([A-Za-z_]\w*)\"?",
    re.IGNORECASE,
)
_PG_DDL_AUTO_PK_RE = re.compile(
    r"(?P<col>\"?[A-Za-z_]\w*\"?)\s+INTEGER\s+PRIMARY\s+KEY(?:\s+"
    + SQLITE_AUTOINCREMENT_TOKEN + r"){0,1}\b",
    re.IGNORECASE,
)
_PG_DDL_GENERATED_RE = re.compile(
    r"\bGENERATED\s+(?:ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY\b", re.IGNORECASE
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
_PGAD_INSERT_VALUES_RE = re.compile(
    r'^\s*INSERT\s+(?:OR\s+\w+\s+)?INTO\s+"?([A-Za-z_][A-Za-z0-9_]*)"?\s*'
    r'\(([^)]*)\)\s*VALUES\s*(.*)$', re.I | re.S)
_PGAD_UPDATE_SET_RE = re.compile(
    r'^\s*UPDATE\s+"?([A-Za-z_][A-Za-z0-9_]*)"?\s+SET\s+(.*?)(?:\s+WHERE\s+.*)?$',
    re.I | re.S)
# [P2 批 115] 提取 SQL 引用的表名（供表级 boolean 列类型判定，解决同名歧义）
_PGAD_TABLE_REF_RE = re.compile(
    r'\b(?:FROM|JOIN|UPDATE|INTO)\s+("?[A-Za-z_][A-Za-z0-9_]*"?)', re.I)
_PG_ON_CONFLICT_RE = re.compile(r"\bON\s+CONFLICT\b", re.IGNORECASE)
_PG_RETURNING_RE = re.compile(r"\bRETURNING\b", re.IGNORECASE)
_PG_DDL_PREFIX_RE = re.compile(r'\s*(?:CREATE|ALTER|DROP|TRUNCATE)\b', re.I)
_PG_BOOL_LITERAL_PRECHECK_RE = re.compile(r'=\s*[01](?![\w.])')
_PG_GROUP_CONCAT_DISTINCT_RE = re.compile(r'^DISTINCT\s+(.*)$', re.IGNORECASE | re.DOTALL)
_PG_UPDATE_SET_SPLIT_RE = re.compile(r',(?![^()]*\))')
_PG_UPDATE_ASSIGN_RE = re.compile(r'\s*"?(\w+)"?\s*=\s*(?:\?|%s)')
_PG_PLACEHOLDER_RE = re.compile(r'\?')
_PG_PARAM_COL_COMPARE_RE = re.compile(
    r'"?([A-Za-z_][A-Za-z0-9_]*)"?\s*(?:=|<>|!=|<=|>=|<|>)\s*$'
)


def translate_sql_to_postgres(sql: str, has_params: bool = True) -> str:
    """把 SQLite 风格 ``?`` 占位符 SQL 转为 psycopg2 可执行 SQL。"""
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


def translate_sqlite_ddl_to_postgres(sql: str) -> str:
    """把 SQLite 风格 DDL 的自增主键改写为 PG 等价语义。"""
    if not sql:
        return sql
    m = _PG_DDL_CREATE_TABLE_RE.match(sql)
    if not m:
        return sql
    matches = list(_PG_DDL_AUTO_PK_RE.finditer(sql))
    if not matches:
        return sql
    if _PG_DDL_GENERATED_RE.search(sql):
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
    m = _PG_GROUP_CONCAT_DISTINCT_RE.match(first)
    if m:
        distinct = True
        first = m.group(1).strip()
    sep = args[1].strip() if len(args) > 1 and args[1].strip() else "','"
    inner = 'CAST(%s AS TEXT)' % first
    if distinct:
        return 'string_agg(DISTINCT %s, %s)' % (inner, sep)
    return 'string_agg(%s, %s)' % (inner, sep)


def _pg_rewrite_sqlite_functions(sql: str) -> str:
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
    if isinstance(value, datetime.datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(value, datetime.date):
        return value.isoformat()
    return value


class PGDialectStrategy:
    """PostgreSQL 方言策略。"""

    backend = BACKEND_PG

    # 常用编译正则（供 adapter 复用，避免在 adapter 内新增 re.compile）
    ddl_create_table_re = _PG_DDL_CREATE_TABLE_RE
    ddl_auto_pk_re = _PG_DDL_AUTO_PK_RE
    insert_or_re = _PG_INSERT_OR_RE
    insert_cols_re = _PG_INSERT_COLS_RE
    insert_into_re = _PG_INSERT_INTO_RE
    insert_table_cols_re = _PG_INSERT_TABLE_COLS_RE
    conflict_do_update_re = _PG_CONFLICT_DO_UPDATE_RE
    pragma_table_info_re = _PG_PRAGMA_TABLE_INFO_RE
    sqlite_now_re = _PG_SQLITE_NOW_RE
    ifnull_re = _PG_IFNULL_RE
    on_conflict_re = _PG_ON_CONFLICT_RE
    returning_re = _PG_RETURNING_RE
    ddl_prefix_re = _PG_DDL_PREFIX_RE
    pgad_insert_values_re = _PGAD_INSERT_VALUES_RE
    pgad_update_set_re = _PGAD_UPDATE_SET_RE
    pgad_table_ref_re = _PGAD_TABLE_REF_RE
    bool_literal_precheck_re = _PG_BOOL_LITERAL_PRECHECK_RE
    update_set_split_re = _PG_UPDATE_SET_SPLIT_RE
    update_assign_re = _PG_UPDATE_ASSIGN_RE
    placeholder_re = _PG_PLACEHOLDER_RE
    param_col_compare_re = _PG_PARAM_COL_COMPARE_RE
    sortable_index_suffix = _SORTABLE_INDEX_SUFFIX
    table_info_sql = _PG_PRAGMA_TABLE_INFO_SQL
    dollar_quote_re = _DOLLAR_QUOTE_RE

    def forbidden_patterns(
        self, scope: str = 'both'
    ) -> Tuple[ForbiddenSqlPattern, ...]:
        return select_forbidden_patterns(_FORBIDDEN_RULES, scope)

    def normalize_sql(self, sql: str, has_params: bool = True) -> str:
        return translate_sql_to_postgres(sql, has_params=has_params)

    def translate_statement(self, sql: str, has_params: bool = True) -> str:
        return translate_sql_to_postgres(sql, has_params=has_params)

    def type_mapping(self) -> Mapping[Any, str]:
        return PG_TYPE_MAPPING

    def introspect_columns(self, conn: Any, table: str) -> Tuple[ColumnInfo, ...]:
        cur = conn.cursor()
        try:
            cur.execute(_PG_PRAGMA_TABLE_INFO_SQL, (table,))
            rows = cur.fetchall()
        finally:
            close = getattr(cur, 'close', None)
            if callable(close):
                close()
        return tuple(
            ColumnInfo(
                cid=int(row[0]),
                name=str(row[1]),
                type=str(row[2] or ''),
                notnull=int(row[3] or 0),
                dflt_value=row[4] if len(row) > 4 else None,
                pk=int(row[5] or 0) if len(row) > 5 else 0,
            )
            for row in rows
        )

    # -- 兼容旧模块级 helper 的方法入口 ---------------------------------
    def parse_pragma_table_info(self, command: str) -> Optional[str]:
        if not command:
            return None
        m = _PG_PRAGMA_TABLE_INFO_RE.match(command)
        return m.group(1) if m else None

    def placeholders_to_question(self, sql: str) -> str:
        return _pg_placeholders_to_question(sql)

    def translate_ddl(self, sql: str) -> str:
        return translate_sqlite_ddl_to_postgres(sql)

    def rewrite_now_and_ifnull(self, sql: str) -> str:
        sql = _PG_SQLITE_NOW_RE.sub("CURRENT_TIMESTAMP", sql)
        return _PG_IFNULL_RE.sub("COALESCE(", sql)

    def qualify_on_conflict_columns(self, sql: str) -> str:
        return _pg_qualify_on_conflict_columns(sql)

    def rewrite_rowid(self, sql: str) -> str:
        return _pg_rewrite_rowid(sql)

    def rewrite_sqlite_functions(self, sql: str) -> str:
        return _pg_rewrite_sqlite_functions(sql)

    def rewrite_bool_compare(self, sql: str, names) -> str:
        if not names:
            return sql
        pattern = re.compile(
            r'(?<![\w"])("?(?:%s)"?)\s*=\s*([01])(?![\w.])'
            % '|'.join(re.escape(n) for n in sorted(names, key=len, reverse=True)),
            re.I,
        )
        return pattern.sub(
            lambda m: '%s = %s' % (
                m.group(1), 'TRUE' if m.group(2) == '1' else 'FALSE'
            ),
            sql,
        )

    def normalize_value(self, value: Any) -> Any:
        return _pg_normalize_value(value)

    # -- WP9.2 稳定 key 对应方法：INSERT OR / RETURNING / SAVEPOINT 迁入策略 -----
    def append_clause(self, sql: str, clause: str) -> str:
        """在 SQL 主体（去尾分号）后追加一个子句。"""
        body = (sql or '').rstrip()
        if body.endswith(';'):
            body = body[:-1].rstrip()
        return '{0} {1}'.format(body, clause)

    def rewrite_insert_or(
        self,
        command: str,
        conflict_target_resolver: Optional[Callable[[str, List[str]], List[str]]] = None,
    ) -> str:
        """SQLite ``INSERT OR IGNORE/REPLACE`` → PG ``ON CONFLICT`` 等价写法。

        ``conflict_target_resolver(table, columns) -> columns`` 由适配器注入，
        用于查询 PG 唯一索引（保持策略层不直接依赖连接）。
        """
        m = self.insert_or_re.match(command or '')
        if not m:
            return command
        verb = m.group(1).lower()
        base = self.insert_or_re.sub("INSERT INTO ", command, count=1)
        if self.on_conflict_re.search(base):
            return base
        if verb == 'ignore':
            return self.append_clause(base, "ON CONFLICT DO NOTHING")
        cols_m = self.insert_cols_re.match(base)
        if not cols_m:
            return self.append_clause(base, "ON CONFLICT DO NOTHING")
        table = cols_m.group(1)
        columns = [c.strip().strip('"') for c in cols_m.group(2).split(',') if c.strip()]
        target: List[str] = []
        if conflict_target_resolver is not None:
            target = list(conflict_target_resolver(table, columns) or [])
        if not target:
            return self.append_clause(base, "ON CONFLICT DO NOTHING")
        target_sql = ", ".join(target)
        updatable = [c for c in columns if c not in target]
        if not updatable:
            return self.append_clause(
                base, "ON CONFLICT ({0}) DO NOTHING".format(target_sql)
            )
        assignments = ", ".join(
            "{0} = EXCLUDED.{0}".format(c) for c in updatable
        )
        return self.append_clause(
            base,
            "ON CONFLICT ({0}) DO UPDATE SET {1}".format(target_sql, assignments),
        )

    def rewrite_returning_id(
        self,
        command: str,
        has_id_column: Optional[Callable[[str], bool]] = None,
    ) -> Tuple[str, bool]:
        """无 RETURNING 的 INSERT 自动追加 ``RETURNING id`` 以支持 lastrowid。

        ``has_id_column(table) -> bool`` 由适配器注入（查询 information_schema）。
        """
        if not command or self.returning_re.search(command):
            return command, False
        m = self.insert_into_re.match(command)
        if not m:
            return command, False
        body = command.strip()
        if ';' in body.rstrip(';'):
            return command, False
        if has_id_column is None or not has_id_column(m.group(1)):
            return command, False
        return self.append_clause(command, "RETURNING id"), True

    def execute_with_savepoint(self, target: Any, sql: str, args: Any) -> None:
        """执行单条语句；事务内用独立游标包 SAVEPOINT，使被吞掉的失败语句
        不污染整个事务（对齐 SQLite 单语句失败不中止事务的语义）。

        ``target`` 为适配器实例，提供 ``_in_transaction``/``_tx_conn``/
        ``_sp_cursor``/``_sp_seq``/``_cursor`` 状态属性。
        """
        if (
            getattr(target, '_in_transaction', False)
            and getattr(target, '_tx_conn', None) is not None
        ):
            if getattr(target, '_sp_cursor', None) is None:
                target._sp_cursor = target._tx_conn.cursor()
            target._sp_seq += 1
            sp = 'pgsave_%d' % target._sp_seq
            try:
                target._sp_cursor.execute('SAVEPOINT ' + sp)
            except Exception:  # noqa: BLE001
                # psycopg2 不会为 SAVEPOINT 自动发 BEGIN：首语句前显式开启
                target._sp_cursor.execute('BEGIN')
                target._sp_cursor.execute('SAVEPOINT ' + sp)
            try:
                if args is not None:
                    target._cursor.execute(sql, args)
                else:
                    target._cursor.execute(sql)
            except Exception:
                try:
                    target._sp_cursor.execute('ROLLBACK TO SAVEPOINT ' + sp)
                    target._sp_cursor.execute('RELEASE SAVEPOINT ' + sp)
                except Exception:  # noqa: BLE001
                    pass
                raise
            try:
                target._sp_cursor.execute('RELEASE SAVEPOINT ' + sp)
            except Exception:  # noqa: BLE001
                pass
            return
        if args is not None:
            target._cursor.execute(sql, args)
        else:
            target._cursor.execute(sql)


_SINGLETON = PGDialectStrategy()


def create_provider() -> PGDialectStrategy:
    """profile provider 工厂（meta.core.dialect_strategies.pg:create_provider）。"""
    return _SINGLETON
