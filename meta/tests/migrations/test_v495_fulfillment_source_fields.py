# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写旧版 DDL 与种子，验证列/回填/索引/幂等回滚。
"""v495：履约多态来源字段 + 建行敞口快照。"""

import sqlite3

from meta.migrations import v495__fulfillment_source_fields as v495

HEADER_DDL = '''
CREATE TABLE fulfillment_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_no TEXT,
    order_id INTEGER,
    customer_account_id INTEGER,
    fulfillment_type TEXT DEFAULT 'delivery',
    status TEXT DEFAULT 'released',
    created_at TEXT,
    updated_at TEXT
)
'''

LINE_DDL = '''
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER,
    order_line_id INTEGER,
    qty_requested REAL,
    status TEXT
)
'''


def _make_db(tmp_path, headers=((1, 'delivery'),)):
    """旧版库：按 (order_id, fulfillment_type) 逐条建头，并带一条行。"""
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(HEADER_DDL)
        conn.execute(LINE_DDL)
        for seq, (order_id, fulfillment_type) in enumerate(headers, start=1):
            conn.execute(
                'INSERT INTO fulfillment_orders '
                '(id, fulfillment_no, order_id, fulfillment_type, status) '
                "VALUES (?, ?, ?, ?, 'released')",
                (seq, 'FO-%04d' % seq, order_id, fulfillment_type))
            conn.execute(
                'INSERT INTO fulfillment_order_lines '
                '(fulfillment_order_id, order_line_id, qty_requested, status) '
                "VALUES (?, ?, 1, 'pending')", (seq, 500 + seq))
        conn.commit()
    finally:
        conn.close()
    return db_path


def _columns(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA table_info({0})'.format(table))}
    finally:
        conn.close()


def _index_sql(db_path, name):
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?",
            (name,)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def test_migrate_adds_header_and_line_columns_and_verify_passes(tmp_path):
    db_path = _make_db(tmp_path)

    assert v495.migrate(db_path) is True

    header_columns = _columns(db_path, 'fulfillment_orders')
    line_columns = _columns(db_path, 'fulfillment_order_lines')
    for column in ('source_object_type', 'source_object_id', 'execution_channel',
                   'direction', 'source_profile_key'):
        assert column in header_columns
    for column in ('source_line_object_type', 'source_line_id', 'open_qty_at_build'):
        assert column in line_columns

    assert v495.verify(db_path) is True
    index_sql = _index_sql(db_path, v495.HEADER_CHANNEL_INDEX)
    assert index_sql and 'UNIQUE' in index_sql.upper()


def test_migrate_backfills_header_and_line_sources(tmp_path):
    db_path = _make_db(tmp_path, headers=(
        (101, 'delivery'), (102, 'pickup'), (103, 'onsite'), (104, 'remote')))

    assert v495.migrate(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            'SELECT order_id, source_object_type, source_object_id, direction, '
            '       execution_channel, source_profile_key '
            '  FROM fulfillment_orders ORDER BY id').fetchall()
        line = conn.execute(
            'SELECT order_line_id, source_line_object_type, source_line_id '
            '  FROM fulfillment_order_lines WHERE fulfillment_order_id = 1').fetchone()
    finally:
        conn.close()

    assert [(row[2], row[4]) for row in rows] == [
        (101, 'ship'), (102, 'pickup'), (103, 'onsite'), (104, 'remote')]
    assert all(row[1] == 'sales_order' for row in rows)
    assert all(row[3] == 'outbound' for row in rows)
    assert all(row[5] is None for row in rows)

    assert line[0] == 501
    assert line[1] == 'sales_order_line'
    assert line[2] == 501


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)

    assert v495.migrate(db_path) is True
    assert v495.migrate(db_path) is True

    header_columns = _columns(db_path, 'fulfillment_orders')
    for column in ('source_object_type', 'source_object_id', 'execution_channel',
                   'direction', 'source_profile_key'):
        assert column in header_columns
    assert v495.verify(db_path) is True


def test_duplicate_source_keys_degrade_unique_index(tmp_path):
    db_path = _make_db(tmp_path, headers=((7, 'delivery'), (7, 'delivery')))

    assert v495.migrate(db_path) is True

    index_sql = _index_sql(db_path, v495.HEADER_CHANNEL_INDEX)
    assert index_sql and 'UNIQUE' not in index_sql.upper()
    # 重复数据保留，verify 明确报告失败而不是抛异常
    assert v495.verify(db_path) is False
    assert v495.migrate(db_path) is True


def test_rollback_drops_indexes_but_keeps_columns(tmp_path):
    db_path = _make_db(tmp_path)
    assert v495.migrate(db_path) is True

    assert v495.rollback(db_path) is True

    for name in (v495.HEADER_SOURCE_INDEX, v495.HEADER_CHANNEL_INDEX,
                 v495.LINE_SOURCE_INDEX):
        assert _index_sql(db_path, name) is None
    assert 'source_profile_key' in _columns(db_path, 'fulfillment_orders')
    assert 'open_qty_at_build' in _columns(db_path, 'fulfillment_order_lines')

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
