# ALLOW_RAW_SQL: 迁移用例在用例级隔离库造枚举种子数据
# -*- coding: utf-8 -*-
"""v445：停用未实现的 ap_offset / cash 兑现选项，保留编码以便解析历史单据。"""
import pytest

from meta.migrations import (
    v445__rebate_disable_unimplemented_fulfillment_options as v445,
)
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn

ENUM_TYPE_ID = 'rebate_settlement_method'

pytestmark = pytest.mark.unit


def _make_conn(tmp_path, values=(('credit_note', 1), ('ap_offset', 1), ('cash', 1))):
    conn = new_compat_conn('v445.db', tmp_path=tmp_path)
    create_tables(conn, ['enum_types', 'enum_values'])
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability) "
        "VALUES (?, '返利结算方式', 'business', 'extensible')",
        (ENUM_TYPE_ID,))
    for sort_order, (code, is_active) in enumerate(values, start=1):
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, sort_order,"
            " is_active, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 0, '2026-12-31 00:00:00')",
            (ENUM_TYPE_ID, code, code, sort_order, is_active))
    conn.commit()
    return conn


def _active_map(conn):
    return dict(conn.execute(
        'SELECT code, is_active FROM enum_values WHERE enum_type_id = ?',
        (ENUM_TYPE_ID,)).fetchall())


def test_migrate_disables_unimplemented_options(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v445.upgrade_conn(conn) is True
        conn.commit()
        assert v445.verify_conn(conn) is True
        active = _active_map(conn)
        assert active == {'credit_note': 1, 'ap_offset': 0, 'cash': 0}
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v445.upgrade_conn(conn) is True
        assert v445.upgrade_conn(conn) is True
        conn.commit()
        assert v445.verify_conn(conn) is True
        assert _active_map(conn) == {
            'credit_note': 1, 'ap_offset': 0, 'cash': 0}
    finally:
        conn.close()


def test_rollback_restores_options(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v445.upgrade_conn(conn) is True
        conn.commit()
        assert v445.rollback_conn(conn) is True
        conn.commit()
        assert _active_map(conn) == {
            'credit_note': 1, 'ap_offset': 1, 'cash': 1}
        # 选项恢复可见后，verify 应判定不满足「未实现形态不可选」
        assert v445.verify_conn(conn) is False
    finally:
        conn.close()
