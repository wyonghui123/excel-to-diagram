# -*- coding: utf-8 -*-
"""DML 语法改写（INSERT OR / ON CONFLICT / RETURNING / 布尔/日期/文本字面量）。"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from .functions import _skip_sql_verbatim
from .types import type_family

INSERT_OR_RE = re.compile(
    r'^\s*INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO\s+', re.IGNORECASE)
INSERT_COLS_RE = re.compile(
    r'^\s*INSERT\s+INTO\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*VALUES\s*\(',
    re.IGNORECASE)
INSERT_INTO_RE = re.compile(
    r'^\s*INSERT\s+INTO\s+(?:"?\w+"?\.)?"?([A-Za-z_][A-Za-z0-9_]*)"?',
    re.IGNORECASE)
INSERT_TABLE_COLS_RE = re.compile(
    r'^\s*INSERT\s+INTO\s+(?:"?\w+"?\.)?"?([A-Za-z_][A-Za-z0-9_]*)"?\s*\(([^)]*)\)',
    re.IGNORECASE)
INSERT_VALUES_RE = re.compile(
    r'^\s*INSERT\s+(?:OR\s+\w+\s+)?INTO\s+"?([A-Za-z_][A-Za-z0-9_]*)"?\s*'
    r'\(([^)]*)\)\s*VALUES\s*(.*)$', re.I | re.S)
UPDATE_SET_RE = re.compile(
    r'^\s*UPDATE\s+"?([A-Za-z_][A-Za-z0-9_]*)"?\s+SET\s+(.*?)(?:\s+WHERE\s+.*)?$',
    re.I | re.S)
CONFLICT_DO_UPDATE_RE = re.compile(r"\bDO\s+UPDATE\s+SET\b", re.IGNORECASE)
ON_CONFLICT_RE = re.compile(r"\bON\s+CONFLICT\b", re.IGNORECASE)
RETURNING_RE = re.compile(r"\bRETURNING\b", re.IGNORECASE)
BOOL_LITERAL_PRECHECK_RE = re.compile(r'=\s*[01](?![\w.])')
INSERT_OR_IGNORE_RE = re.compile(r'^\s*INSERT\s+OR\s+IGNORE\s+INTO\b', re.I)
SQLITE_MASTER_RE = re.compile(r'\bsqlite_master\b', re.I)
LAST_INSERT_ROWID_RE = re.compile(
    r'^\s*SELECT\s+last_insert_rowid\s*\(\s*\)\s*;?\s*$', re.I)

SQLITE_RAISE_TRIGGER_RE = re.compile(
    r'^\s*CREATE\s+TRIGGER\s+(?:IF\s+NOT\s+EXISTS\s+)?'
    r'"?([A-Za-z_][A-Za-z0-9_]*)"?\s+'
    r'(BEFORE|AFTER)\s+(INSERT|UPDATE|DELETE)'
    r'(?:\s+OF\s+([A-Za-z_][A-Za-z0-9_,\s]*?))?\s+ON\s+'
    r'"?([A-Za-z_][A-Za-z0-9_]*)"?\s+'
    r'(?:FOR\s+EACH\s+ROW\s+)?'
    r'(?:WHEN\s+(.+?)\s+)?'
    r"BEGIN\s+SELECT\s+RAISE\s*\(\s*ABORT\s*,\s*'((?:[^']|'')*)'\s*\)"
    r'\s*;\s*END\s*;?\s*$', re.I | re.S)


def append_clause(sql: str, clause: str) -> str:
    """在 SQL 主体（去尾分号）后追加一个子句。"""
    body = (sql or '').rstrip()
    if body.endswith(';'):
        body = body[:-1].rstrip()
    return '{0} {1}'.format(body, clause)


def rewrite_insert_or(
    command: str,
    conflict_target_resolver: Optional[Callable[[str, List[str]], List[str]]] = None,
) -> str:
    """SQLite ``INSERT OR IGNORE/REPLACE`` → PG ``ON CONFLICT`` 等价写法。"""
    m = INSERT_OR_RE.match(command or '')
    if not m:
        return command
    verb = m.group(1).lower()
    base = INSERT_OR_RE.sub("INSERT INTO ", command, count=1)
    if ON_CONFLICT_RE.search(base):
        return base
    if verb == 'ignore':
        return append_clause(base, "ON CONFLICT DO NOTHING")
    cols_m = INSERT_COLS_RE.match(base)
    if not cols_m:
        return append_clause(base, "ON CONFLICT DO NOTHING")
    table = cols_m.group(1)
    columns = [c.strip().strip('"') for c in cols_m.group(2).split(',') if c.strip()]
    target: List[str] = []
    if conflict_target_resolver is not None:
        target = list(conflict_target_resolver(table, columns) or [])
    if not target:
        return append_clause(base, "ON CONFLICT DO NOTHING")
    target_sql = ", ".join(target)
    updatable = [c for c in columns if c not in target]
    if not updatable:
        return append_clause(
            base, "ON CONFLICT ({0}) DO NOTHING".format(target_sql)
        )
    assignments = ", ".join(
        "{0} = EXCLUDED.{0}".format(c) for c in updatable
    )
    return append_clause(
        base,
        "ON CONFLICT ({0}) DO UPDATE SET {1}".format(target_sql, assignments),
    )


def rewrite_insert_or_ignore(command: str) -> str:
    """测试兼容层：``INSERT OR IGNORE INTO`` → 追加 ``ON CONFLICT DO NOTHING``。"""
    if not command or not INSERT_OR_IGNORE_RE.match(command):
        return command
    out = INSERT_OR_IGNORE_RE.sub('INSERT INTO', command, count=1)
    if re.search(r'\bON\s+CONFLICT\b', out, re.I):
        return out
    return out.rstrip().rstrip(';') + ' ON CONFLICT DO NOTHING'


def qualify_on_conflict(command: str) -> str:
    """``ON CONFLICT ... DO UPDATE SET`` 右侧列名补表名前缀。"""
    if not command or not CONFLICT_DO_UPDATE_RE.search(command):
        return command
    m = INSERT_TABLE_COLS_RE.match(command)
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
    dm = CONFLICT_DO_UPDATE_RE.search(command)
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


# 兼容旧名（DIALECT_DIFFS.impl 中 strategy:pg#qualify_on_conflict_columns）
qualify_on_conflict_columns = qualify_on_conflict


def rewrite_returning_id(
    command: str,
    has_id_column: Optional[Callable[[str], bool]] = None,
) -> Tuple[str, bool]:
    """无 RETURNING 的 INSERT 自动追加 ``RETURNING id`` 以支持 lastrowid。"""
    if not command or RETURNING_RE.search(command):
        return command, False
    m = INSERT_INTO_RE.match(command)
    if not m:
        return command, False
    body = command.strip()
    if ';' in body.rstrip(';'):
        return command, False
    if has_id_column is None or not has_id_column(m.group(1)):
        return command, False
    return append_clause(command, "RETURNING id"), True


def rewrite_bool_compare(sql: str, names) -> str:
    """生产现行实现：布尔列 ``= 0/1`` → ``= FALSE/TRUE``（严格边界）。"""
    if not sql or not names:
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


def rewrite_bool_compare_test(sql: str, names) -> str:
    """测试兼容层实现：布尔列 ``= 0/1`` → ``= TRUE/FALSE``（宽边界）。"""
    if not sql or not names:
        return sql
    if not re.search(r'=\s*[01]\b', sql):
        return sql
    pattern = re.compile(
        r'("?(?:%s)"?)\s*=\s*([01])\b'
        % '|'.join(re.escape(name) for name in sorted(names, key=len, reverse=True)),
        re.I,
    )

    def _repl(match):
        flag = 'TRUE' if match.group(2) == '1' else 'FALSE'
        return '%s = %s' % (match.group(1), flag)

    return pattern.sub(_repl, sql)


def rewrite_nullif_empty(sql: str) -> str:
    """``NULLIF(col, '')`` → ``CASE WHEN CAST(col AS TEXT) = '' THEN NULL ELSE col END``。"""
    if not sql:
        return sql
    return re.sub(
        r"NULLIF\(\s*([A-Za-z_][A-Za-z0-9_.]*)\s*,\s*''\s*\)",
        r"CASE WHEN CAST(\1 AS TEXT) = '' THEN NULL ELSE \1 END",
        sql, flags=re.I)


def rewrite_date_empty(sql: str, date_names) -> str:
    """日期列 ``= ''`` / ``<> ''`` → ``IS NULL`` / ``IS NOT NULL``。"""
    if not sql or not date_names:
        return sql
    if not re.search(r"(?:=|<>|!=)\s*''", sql):
        return sql
    date_alt = '|'.join(
        re.escape(name) for name in sorted(date_names, key=len, reverse=True))
    return re.sub(
        r'("?(?:%s)"?)\s*(?:=|<>|!=)\s*\'\'' % date_alt,
        lambda m: '%s %s NULL' % (
            m.group(1),
            'IS NOT' if ('<' in m.group(0) or '!' in m.group(0)) else 'IS'),
        sql, flags=re.I)


def rewrite_text_affinity(sql: str, cols) -> str:
    """文本列与数字字面量比较 → 字符串字面量（SQLite 亲和性语义）。"""
    if not sql or not cols:
        return sql
    alt = '|'.join(re.escape(c) for c in sorted(cols, key=len, reverse=True))
    pattern = re.compile(
        r'("?(?:%s)"?)\s*(=|<>|!=)\s*(-?\d+(?:\.\d+)?)\b' % alt, re.I)
    return pattern.sub(
        lambda m: "%s %s '%s'" % (m.group(1), m.group(2), m.group(3)), sql)


def split_sql_values(values: str):
    """把 INSERT VALUES 后的顶层元组/逗号按引号与括号安全切开。"""
    tuples = []
    i = 0
    n = len(values)
    while i < n:
        if values[i] == '(':
            depth = 0
            quote = None
            start = i
            while i < n:
                ch = values[i]
                if quote:
                    if ch == quote:
                        if i + 1 < n and values[i + 1] == quote:
                            i += 2
                            continue
                        quote = None
                elif ch in ("'", '"'):
                    quote = ch
                elif ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
                i += 1
            content = values[start + 1:i - 1]
            parts = []
            depth = 0
            quote = None
            buf = []
            for ch in content:
                if quote:
                    buf.append(ch)
                    if ch == quote:
                        quote = None
                    continue
                if ch in ("'", '"'):
                    quote = ch
                    buf.append(ch)
                elif ch == '(':
                    depth += 1
                    buf.append(ch)
                elif ch == ')':
                    depth -= 1
                    buf.append(ch)
                elif ch == ',' and depth == 0:
                    parts.append(''.join(buf))
                    buf = []
                else:
                    buf.append(ch)
            parts.append(''.join(buf))
            tuples.append((start, i, parts))
        else:
            i += 1
    return tuples


def rewrite_bool_insert_literals(sql: str, column_types: Mapping[str, str]) -> str:
    """无参数 INSERT 字面量中布尔列的 0/1 → FALSE/TRUE。"""
    match = INSERT_VALUES_RE.match(sql or '')
    if not match:
        return sql
    table_ignored = match.group(1)
    del table_ignored
    cols_raw, values = match.group(2), match.group(3)
    columns = [c.strip().strip('"').lower() for c in cols_raw.split(',')]
    bool_pos = [
        idx for idx, col in enumerate(columns)
        if type_family(_lookup_col_type(column_types, col)) == 'bool'
    ]
    if not bool_pos:
        return sql
    tuples = split_sql_values(values)
    if not tuples:
        return sql
    changed = False
    pieces = []
    last = 0
    for start, end, parts in tuples:
        if len(parts) != len(columns):
            continue
        for idx in bool_pos:
            raw = parts[idx].strip()
            if raw in ('0', '1'):
                parts[idx] = 'TRUE' if raw == '1' else 'FALSE'
                changed = True
        pieces.append(values[last:start])
        pieces.append('(' + ','.join(parts) + ')')
        last = end
    if not changed:
        return sql
    pieces.append(values[last:])
    return sql[:match.start(3)] + ''.join(pieces)


def _split_top_level_csv(text: str):
    """按顶层逗号分割（忽略引号/括号内），每项 strip。"""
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
    """返回顶层 FROM 关键字起始下标（忽略引号与括号内），未找到 -1。"""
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


def _col_type_text(info: Any) -> str:
    if isinstance(info, Mapping):
        return str(info.get('type', '') or '')
    return str(info or '')


def _lookup_col_type(column_types: Mapping[str, Any], col: str) -> str:
    if not column_types:
        return ''
    info = column_types.get(col)
    if info is None:
        info = column_types.get(col.lower())
    if info is None:
        low = col.lower()
        for key, value in column_types.items():
            if str(key).lower() == low:
                info = value
                break
    return _col_type_text(info)


_WHERE_BOOL_LITERAL_RE = re.compile(
    r'\bWHERE\s+["`]?(\w+)["`]?\s*=\s*([01])\b', re.I)
_INSERT_SELECT_BOOL_RE = re.compile(
    r'^INSERT\s+INTO\s+["`]?(\w+)["`]?\s*\(([^)]*)\)\s*SELECT\s+(.*)$',
    re.I | re.S)


def rewrite_bool_where_literals(
        sql: str, column_types: Mapping[str, Any]) -> str:
    """索引部分条件中布尔列 ``WHERE col = 0/1`` → TRUE/FALSE。"""
    if not sql:
        return sql

    def _fix(match):
        col = match.group(1)
        if type_family(_lookup_col_type(column_types, col)) != 'bool':
            return match.group(0)
        return 'WHERE %s = %s' % (
            match.group(1), 'TRUE' if match.group(2) == '1' else 'FALSE')

    return _WHERE_BOOL_LITERAL_RE.sub(_fix, sql)


def rewrite_bool_insert_select_literals(
        sql: str, column_types: Mapping[str, Any]) -> str:
    """``INSERT INTO t (cols) SELECT exprs FROM ...`` 布尔列 0/1 → TRUE/FALSE。"""
    match = _INSERT_SELECT_BOOL_RE.match(sql or '')
    if not match:
        return sql
    cols = [c.strip().strip('"`') for c in match.group(2).split(',') if c.strip()]
    rest = match.group(3)
    from_pos = _find_top_level_from(rest)
    select_part = rest if from_pos < 0 else rest[:from_pos]
    tail = '' if from_pos < 0 else rest[from_pos:]
    exprs = _split_top_level_csv(select_part)
    if len(cols) != len(exprs):
        return sql
    changed = False
    for i, (col, expr) in enumerate(zip(cols, exprs)):
        if type_family(_lookup_col_type(column_types, col)) == 'bool' \
                and expr in ('0', '1'):
            exprs[i] = 'TRUE' if expr == '1' else 'FALSE'
            changed = True
    if not changed:
        return sql
    return 'INSERT INTO %s (%s) SELECT %s%s' % (
        match.group(1), ', '.join(cols), ', '.join(exprs), tail)


def is_sqlite_master_query(sql: str) -> bool:
    """判定是否为 sqlite_master 查询（测试专属 emulation 入口）。"""
    return bool(sql and SQLITE_MASTER_RE.search(sql))


def map_last_insert_rowid(sql: str) -> str:
    """``SELECT last_insert_rowid()`` → ``SELECT lastval()``。"""
    if not sql:
        return sql
    if LAST_INSERT_ROWID_RE.match(sql):
        return 'SELECT lastval()'
    return sql


def match_raise_trigger(sql: str) -> Optional[Dict[str, Any]]:
    """解析 SQLite ``RAISE(ABORT, msg)`` 触发器；可转 PG 时返回分组字典。"""
    if not sql:
        return None
    m = SQLITE_RAISE_TRIGGER_RE.match(sql)
    if not m:
        return None
    return {
        'name': m.group(1),
        'timing': m.group(2).upper(),
        'event': m.group(3).upper(),
        'of_cols': (m.group(4) or '').strip(),
        'table': m.group(5),
        'when': (m.group(6) or '').strip(),
        'message': m.group(7),
    }


def build_raise_trigger_statements(parsed: Mapping[str, Any]) -> Tuple[str, ...]:
    """由解析结果构建 PG 触发器函数/触发器三条语句（与测试实现逐字等价）。"""
    name = parsed['name']
    timing = parsed['timing']
    event = parsed['event']
    of_cols = parsed.get('of_cols') or ''
    table = parsed['table']
    when = parsed.get('when') or ''
    message = str(parsed['message']).replace("''", "'").replace("'", "''")
    fn = name + '_fn'
    return (
        "CREATE OR REPLACE FUNCTION %s() RETURNS trigger AS $trg$\n"
        "BEGIN\n    RAISE EXCEPTION '%s';\nEND;\n$trg$ LANGUAGE plpgsql"
        % (fn, message),
        'DROP TRIGGER IF EXISTS %s ON %s' % (name, table),
        'CREATE TRIGGER %s %s %s%s ON %s FOR EACH ROW%s EXECUTE FUNCTION %s()'
        % (name, timing, event,
           ' OF ' + of_cols if of_cols else '', table,
           ' WHEN (' + when + ')' if when else '', fn),
    )
