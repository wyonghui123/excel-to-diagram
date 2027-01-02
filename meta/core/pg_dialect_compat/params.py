# -*- coding: utf-8 -*-
"""参数归一与结果值归一（纯函数，元数据由调用方注入）。"""
from __future__ import annotations

import datetime
import decimal
import json
import re
from typing import Any, Callable, Mapping, Optional

from .dml import INSERT_VALUES_RE, UPDATE_SET_RE
from .types import type_family

PLACEHOLDER_RE = re.compile(r'\?')
PARAM_COL_COMPARE_RE = re.compile(
    r'"?([A-Za-z_][A-Za-z0-9_]*)"?\s*(?:=|<>|!=|<=|>=|<|>)\s*$')
UPDATE_SET_SPLIT_RE = re.compile(r',(?![^()]*\))')
UPDATE_ASSIGN_RE = re.compile(r'\s*"?(\w+)"?\s*=\s*(?:\?|%s)')
INSERT_COLS_RE = re.compile(
    r'^\s*INSERT\s+(?:OR\s+\w+\s+)?INTO\s+"?([A-Za-z_][A-Za-z0-9_]*)"?\s*\(([^)]*)\)',
    re.I)
IDENTITY_SEQ_LOOKUP_SQL = 'SELECT pg_get_serial_sequence(%s, %s)'

_PRODUCTION_TEXT_PREFIXES = (
    'VARCHAR', 'TEXT', 'CHAR', 'CHARACTER VARYING', 'CLOB')
_TEST_TEXT_TYPES = frozenset({'text', 'character varying', 'character', 'uuid'})


def coerce_value(value: Any, dtype: Optional[str], style: str = 'production') -> Any:
    """按目标列类型归一绑定值（三种调用方口径）。"""
    raw = '' if dtype is None else str(dtype)
    if style == 'migration':
        ctype = raw.upper()
        if value is None:
            return value
        if ctype == 'BOOLEAN':
            if isinstance(value, bool):
                return value
            if isinstance(value, int) and value in (0, 1):
                return bool(value)
            if isinstance(value, str) and value.strip().lower() in (
                    '0', '1', 'true', 'false'):
                return value.strip().lower() in ('1', 'true')
        if ctype in ('JSON', 'JSONB') and isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return value
    if style == 'test':
        low = raw.lower()
        if low == 'boolean':
            if type(value) is int and value in (0, 1):
                return bool(value)
            return value
        if low in ('integer', 'bigint', 'smallint'):
            if isinstance(value, bool):
                return int(value)
            if value == '':
                return None
            return value
        if low in ('double precision', 'real', 'numeric') and value == '':
            return None
        if low in ('date', 'timestamp without time zone',
                   'timestamp with time zone') and value == '':
            return None
        if low in ('json', 'jsonb') and isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        if low in _TEST_TEXT_TYPES and isinstance(value, (int, float)) \
                and not isinstance(value, bool):
            return str(value)
        return value
    # production
    fam = type_family(raw)
    if fam == 'bool':
        if type(value) is int and value in (0, 1):
            return bool(value)
        return value
    if fam == 'int':
        if isinstance(value, bool):
            return int(value)
        return value
    if fam == 'date' and value == '':
        return None
    if raw.upper().startswith(_PRODUCTION_TEXT_PREFIXES) \
            and isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return value


def stringify_int_params(values):
    """整型绑定参数转字符串字面量。"""
    return tuple(str(v) if type(v) is int else v for v in values)


def _resolve_table_types(column_types, table: str) -> Mapping[str, str]:
    if column_types is None:
        return {}
    if callable(column_types):
        resolved = column_types(table)
        return resolved if isinstance(resolved, Mapping) else {}
    if isinstance(column_types, Mapping):
        sub = column_types.get(table)
        if isinstance(sub, Mapping):
            return sub
        low = str(table).lower()
        for key, value in column_types.items():
            if str(key).lower() == low and isinstance(value, Mapping):
                return value
    return {}


def _lookup_type(types: Mapping[str, str], column: str) -> Optional[str]:
    if not types:
        return None
    low = str(column).lower()
    for key, value in types.items():
        if str(key).lower() == low:
            return value
    return None


def coerce_params(
    sql: str,
    params,
    *,
    column_types=None,
    style: str = 'production',
    bool_names=None,
    date_names=None,
    text_cols=None,
    stringify_ints: Optional[bool] = None,
) -> Any:
    """PG 下按目标列类型归一绑定参数（生产/测试两种口径）。"""
    if not params:
        return params
    if stringify_ints is None:
        stringify_ints = (style != 'test')
    out = list(params)

    def _conv(index, column, types):
        if index >= len(out):
            return
        dtype = _lookup_type(types, column)
        if dtype is None:
            return
        if style == 'test':
            value = out[index]
            if isinstance(value, bool):
                if type_family(dtype) == 'int':
                    out[index] = int(value)
                return
            out[index] = coerce_value(value, dtype, style)
            return
        out[index] = coerce_value(out[index], dtype, style)

    match = INSERT_VALUES_RE.match(sql or '')
    if match:
        table = match.group(1)
        columns = [c.strip().strip('"') for c in match.group(2).split(',')]
        types = _resolve_table_types(column_types, table)
        values_text = (match.group(3) or '').strip()
        if columns and values_text.startswith('('):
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
                return stringify_int_params(out) if stringify_ints else out
        for pos in range(values_text.count('?')):
            if columns:
                _conv(pos, columns[pos % len(columns)], types)
        return stringify_int_params(out) if stringify_ints else out

    match = UPDATE_SET_RE.match(sql or '')
    if match:
        table = match.group(1)
        types = _resolve_table_types(column_types, table)
        pidx = 0
        for segment in UPDATE_SET_SPLIT_RE.split(match.group(2)):
            assign = UPDATE_ASSIGN_RE.match(segment)
            if assign:
                _conv(pidx, assign.group(1), types)
                pidx += 1
            else:
                pidx += segment.count('?')
        return stringify_int_params(out) if stringify_ints else out

    if style == 'test':
        bools = bool_names or set()
        dates = date_names or set()
        texts = text_cols or set()
        if (bools or dates or texts) and '?' in (sql or ''):
            pidx = 0
            for hit in PLACEHOLDER_RE.finditer(sql):
                prefix = sql[:hit.start()]
                cm = PARAM_COL_COMPARE_RE.search(prefix)
                if cm and pidx < len(out):
                    col = cm.group(1).lower()
                    if bools and col in bools:
                        value = out[pidx]
                        if type(value) is int and value in (0, 1):
                            out[pidx] = bool(value)
                    if dates and col in dates and out[pidx] == '':
                        out[pidx] = None
                    if col in texts:
                        value = out[pidx]
                        if isinstance(value, (int, float)) \
                                and not isinstance(value, bool):
                            out[pidx] = str(value)
                pidx += 1
            return out
        return params

    bools = bool_names or set()
    if bools and '?' in (sql or ''):
        pidx = 0
        for hit in PLACEHOLDER_RE.finditer(sql):
            prefix = sql[:hit.start()]
            cm = PARAM_COL_COMPARE_RE.search(prefix)
            if cm and pidx < len(out):
                out[pidx] = coerce_value(out[pidx], 'BOOLEAN', style) \
                    if cm.group(1).lower() in bools else out[pidx]
            pidx += 1
        return stringify_int_params(out) if stringify_ints else out
    return stringify_int_params(out) if stringify_ints else out


def coerce_row(table: str, data: Any, column_types, style: str = 'test') -> Any:
    """按列类型归一 dict 行数据（INSERT/UPDATE 参数对象）。"""
    if not isinstance(data, dict):
        return data
    types = _resolve_table_types(column_types, table)
    if not types:
        return data
    out = None
    for key, value in data.items():
        dtype = _lookup_type(types, key)
        if dtype is None:
            continue
        new_value = coerce_value(value, dtype, style)
        if new_value is not value:
            if out is None:
                out = dict(data)
            out[key] = new_value
    return data if out is None else out


def _normalize_pg_value(value: Any) -> Any:
    if isinstance(value, datetime.datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(value, datetime.date):
        return value.isoformat()
    return value


def _normalize_sqlite_impl(value: Any) -> Any:
    if isinstance(value, datetime.datetime):
        if value.microsecond == 0 and value.second == 0 \
                and value.minute == 0 and value.hour == 0:
            return value.date().isoformat()
        fmt = '%Y-%m-%d %H:%M:%S.%f' if value.microsecond \
            else '%Y-%m-%d %H:%M:%S'
        return value.strftime(fmt)
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    return value


_VALUE_NORMALIZERS = {
    'production': _normalize_pg_value,
    'migration': _normalize_pg_value,
    'pg': _normalize_pg_value,
    'sqlite': _normalize_sqlite_impl,
    'test': _normalize_sqlite_impl,
}


def normalize_value(value: Any, style: str = 'production') -> Any:
    """结果值归一（按 style 分派到对应展示口径）。"""
    return _VALUE_NORMALIZERS.get(style, _normalize_pg_value)(value)


def normalize_sqlite_value(value: Any) -> Any:
    """sqlite3 风格结果值归一（测试兼容层口径）。"""
    return _normalize_sqlite_impl(value)


def normalize_row(values, style: str = 'production'):
    return [normalize_value(v, style=style) for v in values]


def explicit_id_insert_table(sql: str) -> Optional[str]:
    """显式写入 ``id`` 列的 INSERT 返回目标表名；否则 None（同步触发条件）。"""
    m = INSERT_COLS_RE.match(sql or '')
    if not m:
        return None
    cols = [c.strip().strip('"').lower() for c in m.group(2).split(',')]
    return m.group(1) if 'id' in cols else None


def explicit_id_insert(sql: str) -> bool:
    """判定 INSERT 是否显式写入 ``id`` 列（identity 序列同步触发条件）。"""
    return explicit_id_insert_table(sql) is not None


def identity_sync_statements(table: str):
    """显式写 id 后同步 identity 序列的两条语句（第二条留 ``%s`` 参数）。"""
    return (
        IDENTITY_SEQ_LOOKUP_SQL,
        'SELECT setval(%%s, COALESCE((SELECT MAX(id) FROM %s), 1))' % table,
    )
