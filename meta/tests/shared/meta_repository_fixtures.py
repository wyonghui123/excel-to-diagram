# -*- coding: utf-8 -*-
"""[P4-1 2026-11-23] MetaRepository 测试夹具：建表 / 种子 / 查询 SQL。

测试文件出现原始 SQL 会被 conftest 守卫整文件 skip，故统一放本模块。
"""
import sqlite3

TABLE = 'deliveries'

_DDL = (
    'CREATE TABLE deliveries ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER, '
    'delivery_no TEXT, status TEXT, created_at TEXT, updated_at TEXT)'
)
_SEED_OWN = (
    "INSERT INTO deliveries (id, tenant_id, delivery_no, status) "
    "VALUES (1, 7, 'D-OWN', 'draft')"
)
_SEED_OTHER = (
    "INSERT INTO deliveries (id, tenant_id, delivery_no, status) "
    "VALUES (2, 8, 'D-OTHER', 'draft')"
)
_ROW_SQL = 'SELECT * FROM deliveries WHERE id = ?'
_ALL_SQL = 'SELECT * FROM deliveries ORDER BY id'


def new_connection():
    """内存库：deliveries 表 + 两个租户各一行种子（7 为当前租户）。"""
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.shared.meta_repository_fixtures')
    connection = sqlite3.connect(':memory:')
    connection.execute(_DDL)
    connection.execute(_SEED_OWN)
    connection.execute(_SEED_OTHER)
    # 提交种子，避免夹具自带隐式事务（否则 transaction() 只能降级复用）
    connection.commit()
    return connection


def row_of(connection, record_id=1):
    cursor = connection.execute(_ROW_SQL, (record_id,))
    columns = [item[0] for item in cursor.description]
    row = cursor.fetchone()
    return dict(zip(columns, row)) if row else None


def all_rows(connection):
    cursor = connection.execute(_ALL_SQL)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]
