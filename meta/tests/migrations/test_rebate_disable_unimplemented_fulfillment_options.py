# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v445：停用未实现的 ap_offset / cash 兑现选项，保留编码以便解析历史单据。"""

import sqlite3

from meta.migrations import (
    v445__rebate_disable_unimplemented_fulfillment_options as v445,
)
from meta.tests.shared.schema_subset import create_tables

ENUM_TYPE_ID = 'rebate_settlement_method'


def _make_db(tmp_path, values=(('credit_note', 1), ('ap_offset', 1), ('cash', 1))):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        create_tables(conn, ['enum_types', 'enum_values'])
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability) "
            "VALUES (?, '返利结算方式', 'business', 'extensible')",
            (ENUM_TYPE_ID,))
        for sort_order, (code, is_active) in enumerate(values, start=1):
            conn.execute(
                "INSERT INTO enum_values (enum_type_id, code, name, sort_order,"
                " is_active, is_system, created_at) "
                "VALUES (?, ?, ?, ?, ?, 0, datetime('now'))",
                (ENUM_TYPE_ID, code, code, sort_order, is_active))
        conn.commit()
    finally:
        conn.close()
    return db_path


def _active_map(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return dict(conn.execute(
            'SELECT code, is_active FROM enum_values WHERE enum_type_id = ?',
            (ENUM_TYPE_ID,)).fetchall())
    finally:
        conn.close()


def test_migrate_disables_unimplemented_options(tmp_path):
    db_path = _make_db(tmp_path)

    assert v445.upgrade(db_path, skip_backup=True) is True
    assert v445.verify(db_path) is True

    active = _active_map(db_path)
    # 未实现形态隐藏；已实现的 credit_note 不能被误停用
    assert active == {'credit_note': 1, 'ap_offset': 0, 'cash': 0}


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)

    assert v445.upgrade(db_path, skip_backup=True) is True
    assert v445.upgrade(db_path, skip_backup=True) is True
    assert v445.verify(db_path) is True
    assert _active_map(db_path) == {
        'credit_note': 1, 'ap_offset': 0, 'cash': 0}


def test_rollback_restores_options(tmp_path):
    db_path = _make_db(tmp_path)

    assert v445.upgrade(db_path, skip_backup=True) is True
    assert v445.rollback(db_path) is True

    assert _active_map(db_path) == {
        'credit_note': 1, 'ap_offset': 1, 'cash': 1}
    # 选项恢复可见后，verify 应判定不满足「未实现形态不可选」
    assert v445.verify(db_path) is False