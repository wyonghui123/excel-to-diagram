# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 结构定义型迁移测试，需在用例级隔离库构造历史 DDL。
# ALLOW_SQLITE_SYNTAX: PRAGMA table_info 查询列由 compat 层翻译为 PG information_schema。
"""v305: purchase_orders.origin_receipt_id → origin_delivery_id。

覆盖：旧库重命名（保留数据）、两列并存合并、幂等、verify、rollback。
"""
import pytest

from meta.migrations import v305__purchase_return_origin_delivery as v305
from meta.tests.test_db_support import new_compat_conn

pytestmark = [pytest.mark.unit]


def _make_conn(tmp_path, *, with_new_column=False):
    conn = new_compat_conn('legacy.db', tmp_path=tmp_path)
    conn.execute(
        'CREATE TABLE purchase_orders ('
        ' id INTEGER PRIMARY KEY,'
        ' order_no TEXT,'
        ' origin_receipt_id INTEGER)')
    if with_new_column:
        conn.execute(
            'ALTER TABLE purchase_orders ADD COLUMN origin_delivery_id INTEGER')
    conn.execute(
        'INSERT INTO purchase_orders (id, order_no, origin_receipt_id) '
        "VALUES (1, 'RPO-1', 100)")
    conn.commit()
    return conn


def _columns(conn):
    return {row[1] for row in conn.execute(
        'PRAGMA table_info(purchase_orders)')}


def test_rename_keeps_data_and_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v305.migrate_conn(conn) is True
        conn.commit()
        assert v305.verify_conn(conn) is True
        # 幂等：第二次直接跳过
        assert v305.migrate_conn(conn) is True
        conn.commit()
        columns = _columns(conn)
        assert 'origin_delivery_id' in columns
        assert 'origin_receipt_id' not in columns
        assert conn.execute(
            'SELECT origin_delivery_id FROM purchase_orders WHERE id = 1'
        ).fetchone()[0] == 100
    finally:
        conn.close()


def test_merge_when_both_columns_exist(tmp_path):
    conn = _make_conn(tmp_path, with_new_column=True)
    try:
        assert v305.migrate_conn(conn) is True
        conn.commit()
        assert v305.verify_conn(conn) is True
        assert 'origin_receipt_id' not in _columns(conn)
        assert conn.execute(
            'SELECT origin_delivery_id FROM purchase_orders WHERE id = 1'
        ).fetchone()[0] == 100
    finally:
        conn.close()


def test_rollback_restores_old_column(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v305.migrate_conn(conn) is True
        conn.commit()
        assert v305.rollback_conn(conn) is True
        conn.commit()
        columns = _columns(conn)
        assert 'origin_receipt_id' in columns
        assert 'origin_delivery_id' not in columns
    finally:
        conn.close()
