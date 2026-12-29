# -*- coding: utf-8 -*-
"""测试用数据库内省 helper（SQLite / PG 兼容）。

优先走 ``PRAGMA`` 与 ``sqlite_master`` 查询：SQLite 原生支持，PG 侧由
``meta.tests.test_db_support._AdapterCompatConnection`` 翻译为系统目录查询，
避免各测试文件重复拼 ``PRAGMA table_info`` / ``sqlite_master`` 语句。
"""
from __future__ import annotations


def _exec(target, sql, params=None):
    """对连接 / DataSource 替身执行查询并返回游标。"""
    if hasattr(target, 'execute'):
        return target.execute(sql, list(params or []))
    conn = getattr(target, 'conn', None)
    if conn is not None and hasattr(conn, 'execute'):
        return conn.execute(sql, list(params or []))
    raise TypeError('unsupported introspection target: %r' % (type(target),))


def _rows(target, sql, params=None):
    cursor = _exec(target, sql, params)
    return list(cursor.fetchall())


def _quote_ident(name):
    return '"%s"' % str(name).replace('"', '""')


def table_info(target, table):
    """返回表列定义原始行（PRAGMA table_info 形态：cid/name/type/notnull/default/pk）。"""
    return _rows(target, 'PRAGMA table_info(%s)' % _quote_ident(table))


def table_columns(target, table):
    """返回表列名集合。"""
    rows = table_info(target, table)
    return {row[1] for row in rows}


def index_sql(target, index):
    """返回索引建表 SQL（SQLite sqlite_master / PG 兼容视图）。"""
    row = _exec(
        target,
        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
        [index]).fetchone()
    return row[0] if row else None


def has_column(target, table, column):
    return column in table_columns(target, table)


def table_exists(target, table):
    row = _exec(
        target,
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [table]).fetchone()
    return row is not None


def table_indexes(target, table):
    """返回表上的索引名集合（含唯一索引）。"""
    rows = _rows(target, 'PRAGMA index_list(%s)' % _quote_ident(table))
    return {row[1] for row in rows}


def index_exists(target, index, table=None):
    """索引是否存在；给定 table 时走 PRAGMA，否则查 sqlite_master。"""
    if table is not None:
        return index in table_indexes(target, table)
    row = _exec(
        target,
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
        [index]).fetchone()
    return row is not None


def foreign_keys(target, table):
    """返回表的外键定义行（PRAGMA foreign_key_list 原始行）。"""
    return _rows(target, 'PRAGMA foreign_key_list(%s)' % _quote_ident(table))


def table_names(target, include_internal=False):
    """返回当前 schema 下的表名集合。"""
    sql = "SELECT name FROM sqlite_master WHERE type='table'"
    if not include_internal:
        sql += " AND name NOT LIKE 'sqlite_%'"
    return {row[0] for row in _rows(target, sql)}
