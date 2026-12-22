# -*- coding: utf-8 -*-
"""v305: purchase_orders.origin_receipt_id → origin_delivery_id。

覆盖：旧库重命名（保留数据）、两列并存合并、幂等、verify、rollback。
ALLOW_RAW_SQL: 结构定义型测试，需构造历史 DDL。
"""
import importlib.util
import sqlite3
from pathlib import Path

import pytest

pytestmark = [pytest.mark.unit]

_MIGRATION = (Path(__file__).resolve().parents[2]
              / 'migrations' / 'v305__purchase_return_origin_delivery.py')


def _load_migration():
    spec = importlib.util.spec_from_file_location('v305_origin_delivery', _MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _build_legacy_db(path):
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            'CREATE TABLE purchase_orders ('
            ' id INTEGER PRIMARY KEY,'
            ' order_no TEXT,'
            ' origin_receipt_id INTEGER)')
        conn.execute(
            'INSERT INTO purchase_orders (id, order_no, origin_receipt_id) '
            "VALUES (1, 'RPO-1', 100)")
        conn.commit()
    finally:
        conn.close()


def test_rename_keeps_data_and_is_idempotent(tmp_path):
    db_path = tmp_path / 'legacy.db'
    _build_legacy_db(db_path)
    mod = _load_migration()

    assert mod.migrate(db_path) is True
    assert mod.verify(db_path) is True
    # 幂等：第二次直接跳过
    assert mod.migrate(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(purchase_orders)')}
        assert 'origin_delivery_id' in columns
        assert 'origin_receipt_id' not in columns
        assert conn.execute(
            'SELECT origin_delivery_id FROM purchase_orders WHERE id = 1'
        ).fetchone()[0] == 100
    finally:
        conn.close()


def test_merge_when_both_columns_exist(tmp_path):
    db_path = tmp_path / 'both.db'
    _build_legacy_db(db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('ALTER TABLE purchase_orders ADD COLUMN origin_delivery_id INTEGER')
        conn.commit()
    finally:
        conn.close()

    mod = _load_migration()
    assert mod.migrate(db_path) is True
    assert mod.verify(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(purchase_orders)')}
        assert 'origin_receipt_id' not in columns
        assert conn.execute(
            'SELECT origin_delivery_id FROM purchase_orders WHERE id = 1'
        ).fetchone()[0] == 100
    finally:
        conn.close()


def test_rollback_restores_old_column(tmp_path):
    db_path = tmp_path / 'legacy.db'
    _build_legacy_db(db_path)
    mod = _load_migration()
    assert mod.migrate(db_path) is True

    assert mod.rollback(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(purchase_orders)')}
        assert 'origin_receipt_id' in columns
        assert 'origin_delivery_id' not in columns
    finally:
        conn.close()


# --- P2 PG 兼容（批 68）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
