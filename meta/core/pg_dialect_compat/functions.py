# -*- coding: utf-8 -*-
"""执行期函数与表达式改写（tokenizer 级，纯函数）。"""
from __future__ import annotations

import re
from typing import List

from .profile import PRODUCTION

_DOLLAR_QUOTE_RE = re.compile(r'\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$')

_SQLITE_NOW_RE = re.compile(r"\bdatetime\s*\(\s*'now'\s*\)", re.IGNORECASE)
_IFNULL_RE = re.compile(r"\bIFNULL\s*\(", re.IGNORECASE)
_GROUP_CONCAT_DISTINCT_RE = re.compile(
    r'^DISTINCT\s+(.*)$', re.IGNORECASE | re.DOTALL)

_SQLITE_TIME_MOD_RE = re.compile(
    r'^[+-]?\d+(?:\.\d+)?\s+(?:day|days|hour|hours|minute|minutes|second|seconds'
    r'|month|months|year|years)$', re.I)
_SQLITE_NOW_FN_RE = re.compile(
    r"\b(datetime|date|time)\s*\(\s*'now'((?:\s*,\s*'[^']*')*)\s*\)", re.I)
_SQLITE_DATE_FN_RE = re.compile(r'\bdate\s*\(([^()]*)\)', re.I)
_SQLITE_DATETIME_ARG_RE = re.compile(r'\bdatetime\s*\(\s*([^()]+?)\s*\)', re.I)

_TABLE_INFO_FN_RE = re.compile(
    r"pragma_table_info\(\s*(['\"])([A-Za-z_][A-Za-z0-9_]*)\1\s*\)", re.I)


def normalize_sql(sql: str, has_params: bool = True) -> str:
    """``?`` → ``%s``，并转义字面量/注释中的 ``%``（生产现行实现逐字等价）。"""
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


def finalize_sql(sql: str, has_params: bool = True) -> str:
    """管线第 8 阶段：占位符转换 + ``%`` 转义。"""
    return normalize_sql(sql, has_params=has_params)


def normalize_placeholders_in(sql: str) -> str:
    """``%s`` 还原为 ``?``（进入统一改写管线前）。"""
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


def rewrite_now_ifnull(sql: str) -> str:
    """精确 ``datetime('now')`` → CURRENT_TIMESTAMP；``IFNULL(`` → COALESCE(。"""
    if not sql:
        return sql
    sql = _SQLITE_NOW_RE.sub("CURRENT_TIMESTAMP", sql)
    return _IFNULL_RE.sub("COALESCE(", sql)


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


def _group_concat_sql(args: List[str]) -> str:
    if not args or not args[0]:
        return "string_agg('', '')"
    first = args[0].strip()
    distinct = False
    m = _GROUP_CONCAT_DISTINCT_RE.match(first)
    if m:
        distinct = True
        first = m.group(1).strip()
    sep = args[1].strip() if len(args) > 1 and args[1].strip() else "','"
    inner = 'CAST(%s AS TEXT)' % first
    if distinct:
        return 'string_agg(DISTINCT %s, %s)' % (inner, sep)
    return 'string_agg(%s, %s)' % (inner, sep)


def _rewrite_sqlite_functions_core(sql: str, targets) -> str:
    """tokenizer 级 SQLite 函数改写（生产现行实现逐字等价）。"""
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
            if k < n and sql[k] == '(' and upper in targets:
                close = _find_matching_paren(sql, k)
                if close != -1:
                    inner = _rewrite_sqlite_functions_core(
                        sql[k + 1:close], targets)
                    args = _split_top_level_args(inner)
                    if upper == 'GROUP_CONCAT':
                        out.append(_group_concat_sql(args))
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


def rewrite_sqlite_functions(sql: str) -> str:
    """GROUP_CONCAT / 多参 MIN/MAX / JULIANDAY 全量改写（生产入口）。"""
    return _rewrite_sqlite_functions_core(
        sql, ('GROUP_CONCAT', 'MIN', 'MAX', 'JULIANDAY'))


def rewrite_group_concat(sql: str) -> str:
    return _rewrite_sqlite_functions_core(sql, ('GROUP_CONCAT',))


def rewrite_minmax(sql: str) -> str:
    return _rewrite_sqlite_functions_core(sql, ('MIN', 'MAX'))


def rewrite_julianday(sql: str) -> str:
    return _rewrite_sqlite_functions_core(sql, ('JULIANDAY',))


def rewrite_rowid(sql: str) -> str:
    """``rowid`` 标识符 → ``id``（跳过引号/注释/$$ 块）。"""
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


def _pg_now_text_expr(kind: str, mods: List[str]):
    """SQLite ``datetime/time/date('now', ...)`` → PG 等价文本表达式。"""
    local = False
    intervals = []
    for mod in mods:
        low = mod.strip().lower()
        if not low:
            continue
        if low == 'localtime':
            local = True
            continue
        if low == 'utc':
            local = False
            continue
        if _SQLITE_TIME_MOD_RE.match(mod.strip()):
            intervals.append(mod.strip())
            continue
        return None
    base = 'LOCALTIMESTAMP' if local else "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"
    expr = base
    for mod in intervals:
        expr = "(%s + INTERVAL '%s')" % (expr, mod.replace("'", "''"))
    fmt = {
        'datetime': 'YYYY-MM-DD HH24:MI:SS',
        'date': 'YYYY-MM-DD',
        'time': 'HH24:MI:SS',
    }[kind]
    return "to_char(%s, '%s')" % (expr, fmt)


def rewrite_sqlite_fns(sql: str) -> str:
    """测试兼容层：SQLite 时间函数（now 修饰 / date() / datetime(x)）翻译。"""
    if not sql or not re.search(r'\b(?:datetime|date|time)\s*\(', sql, re.I):
        return sql

    def _repl_now(m):
        kind = m.group(1).lower()
        mods = re.findall(r"'([^']*)'", m.group(2) or '')
        if kind == 'datetime' and not mods:
            # 精确 datetime('now') 交给生产转换为 CURRENT_TIMESTAMP
            return m.group(0)
        expr = _pg_now_text_expr(kind, mods)
        return expr if expr is not None else m.group(0)

    out = _SQLITE_NOW_FN_RE.sub(_repl_now, sql)

    def _repl_date(m):
        args = [a.strip() for a in m.group(1).split(',')]
        if any(not a for a in args) or len(args) > 2:
            return m.group(0)
        if args[0].strip("'").lower() == 'now':
            return m.group(0)
        if len(args) == 1:
            return 'CAST(%s AS DATE)' % args[0]
        return 'CAST(CAST(%s AS TIMESTAMP) + CAST(%s AS INTERVAL) AS DATE)' % (
            args[0], args[1])

    out = _SQLITE_DATE_FN_RE.sub(_repl_date, out)

    def _repl_datetime_arg(m):
        arg = m.group(1).strip()
        if arg.lower().startswith("'now'") or arg.lower().startswith('"now"'):
            return m.group(0)
        return 'CAST(%s AS TIMESTAMP)' % arg

    return _SQLITE_DATETIME_ARG_RE.sub(_repl_datetime_arg, out)


def rewrite_table_info_fn(sql: str) -> str:
    """表值函数 ``pragma_table_info('t')`` → PG 系统目录子查询。"""
    if not sql or 'pragma_table_info' not in sql.lower():
        return sql

    def repl(m):
        table = m.group(2)
        return (
            "(SELECT a.attname AS name FROM pg_attribute a "
            "JOIN pg_class c ON c.oid = a.attrelid "
            "WHERE c.relname = '%s' "
            "AND c.relnamespace = current_schema()::regnamespace "
            "AND a.attnum > 0 AND NOT a.attisdropped)" % table
        )

    return _TABLE_INFO_FN_RE.sub(repl, sql)


def rewrite_substr(sql: str) -> str:
    """PG 的 substr 不接受 timestamp，给第一参数补 ``CAST(... AS TEXT)``。"""
    if not sql or 'substr(' not in sql.lower():
        return sql
    lower = sql.lower()
    out = []
    i = 0
    while True:
        idx = lower.find('substr(', i)
        if idx < 0:
            out.append(sql[i:])
            break
        out.append(sql[i:idx])
        j = idx + len('substr(')
        depth = 1
        comma = None
        quote = None
        while j < len(sql) and depth > 0:
            ch = sql[j]
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "'\"":
                quote = ch
            elif ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0:
                    break
            elif ch == ',' and depth == 1 and comma is None:
                comma = j
            j += 1
        if comma is None or j >= len(sql):
            out.append(sql[idx:j + 1])
            i = j + 1
            continue
        first_arg = sql[idx + len('substr('):comma]
        out.append('substr(CAST(' + first_arg + ' AS TEXT)' + sql[comma:j + 1])
        i = j + 1
    return ''.join(out)


def rewrite_functions(sql: str, profile=None) -> str:
    """按 profile 组合函数改写阶段（test 增强在前，生产核心在后）。"""
    if not sql:
        return sql
    prof = profile or PRODUCTION
    if prof.table_info_fn_rewrite:
        sql = rewrite_table_info_fn(sql)
    if prof.substr_cast_text:
        sql = rewrite_substr(sql)
    if prof.datetime_now_modifiers:
        sql = rewrite_sqlite_fns(sql)
    sql = rewrite_now_ifnull(sql)
    sql = rewrite_sqlite_functions(sql)
    return sql
