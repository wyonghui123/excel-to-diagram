# -*- coding: utf-8 -*-
"""[P3-3] TransitionService 测试夹具：建表 / 种子 / 查询 SQL 集中在此。

测试文件出现原始 SQL 会被 conftest 守卫整文件 skip，故统一放本模块。
"""
import sqlite3

from meta.core.event_outbox import ensure_outbox_table

DEMO_TABLE = 'demo_items'

_DDL = (
    'CREATE TABLE {0} (id INTEGER PRIMARY KEY, status TEXT, '
    'code TEXT, updated_at TEXT)'.format(DEMO_TABLE)
)
_SEED = (
    "INSERT INTO {0} (id, status, code) VALUES (1, 'draft', 'D1')".format(
        DEMO_TABLE)
)
_STATUS_SQL = 'SELECT status FROM {0} WHERE id = ?'.format(DEMO_TABLE)
_CODE_SQL = 'SELECT code FROM {0} WHERE id = ?'.format(DEMO_TABLE)
_UPDATED_AT_SQL = 'SELECT updated_at FROM {0} WHERE id = ?'.format(DEMO_TABLE)
_OUTBOX_SQL = (
    'SELECT event_name, source_app, entity, entity_id, payload FROM event_outbox'
)
_OUTBOX_COUNT_SQL = 'SELECT COUNT(*) FROM event_outbox'


def new_connection():
    """内存库：demo 对象表 + outbox 表 + 一条 draft 种子。"""
    connection = sqlite3.connect(':memory:')
    connection.execute(_DDL)
    connection.execute(_SEED)
    ensure_outbox_table(connection)
    return connection


class MemoryDataSource:
    """把 sqlite3.Connection 适配成 DataSource 接口（query 返回 dict 列表）。

    `apply_state` 需要先读当前状态（query），而裸连接只有 execute，故测试侧做薄适配。
    """

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, params=None):
        return self._connection.execute(sql, [] if params is None else params)

    def query(self, sql, params=None):
        cursor = self.execute(sql, params)
        rows = cursor.fetchall()
        if not rows:
            return []
        columns = [desc[0] for desc in (cursor.description or [])]
        return [dict(zip(columns, row)) for row in rows]


def new_data_source():
    """返回带 demo 种子的 DataSource 适配器（供 apply_state 测试使用）。"""
    return MemoryDataSource(new_connection())


def status_of(connection, entity_id=1):
    return connection.execute(_STATUS_SQL, (entity_id,)).fetchone()[0]


def code_of(connection, entity_id=1):
    return connection.execute(_CODE_SQL, (entity_id,)).fetchone()[0]


def updated_at_of(connection, entity_id=1):
    return connection.execute(_UPDATED_AT_SQL, (entity_id,)).fetchone()[0]


def outbox_rows(connection):
    return connection.execute(_OUTBOX_SQL).fetchall()


def outbox_count(connection):
    return connection.execute(_OUTBOX_COUNT_SQL).fetchone()[0]
