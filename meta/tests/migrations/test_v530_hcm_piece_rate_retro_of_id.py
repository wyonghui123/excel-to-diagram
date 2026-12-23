# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 piece_rate_records 最小 DDL。
"""v530：计件跨期补发字段 retro_of_id（加列 / 幂等 / 回滚重建）。"""

import sqlite3

from meta.migrations import v530__hcm_piece_rate_retro_of_id as v530

DDL = [
    # 存量库口径：无 retro_of_id；单行 DDL 顺带验证回滚的重建解析不依赖换行
    'CREATE TABLE piece_rate_records ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1, '
    'employee_id INTEGER NOT NULL, work_date DATE NOT NULL, org_id INTEGER, '
    'item_id INTEGER, process_code VARCHAR(64), work_order_id INTEGER, '
    'work_order_operation_id INTEGER, time_entry_id INTEGER, '
    "source_type VARCHAR(16) NOT NULL DEFAULT 'MANUAL', "
    'origin_key VARCHAR(120) NOT NULL, good_qty REAL NOT NULL, '
    'defect_qty REAL NOT NULL DEFAULT 0, unit_price REAL NOT NULL, '
    'amount REAL NOT NULL, minutes INTEGER, reversal_of_id INTEGER, '
    "price_origin VARCHAR(16) NOT NULL DEFAULT 'INPUT' "
    "CHECK (price_origin IN ('RULE', 'INPUT')), "
    'rule_id INTEGER, rule_version INTEGER, rule_snapshot_json TEXT, '
    "status VARCHAR(16) NOT NULL DEFAULT 'DRAFT', "
    'created_at DATETIME, updated_at DATETIME, UNIQUE (tenant_id, origin_key))',
]


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            conn.execute(ddl)
        conn.execute(
            'INSERT INTO piece_rate_records '
            '(tenant_id, employee_id, work_date, origin_key, good_qty, unit_price, '
            ' amount, status) '
            "VALUES (1, 1001, '2026-12-01', 'mes:legacy:1', 10, 2, 20, 'CONFIRMED')")
        conn.commit()
    finally:
        conn.close()
    return db_path


def _columns(db_path, table='piece_rate_records'):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[1] for row in conn.execute(
            'PRAGMA table_info("%s")' % table).fetchall()]
    finally:
        conn.close()


def _rows(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_加列_幂等_并保留存量行(tmp_path):
    db_path = _make_db(tmp_path)
    assert v530.verify(db_path) is False
    assert v530.migrate(db_path) is True
    assert v530.verify(db_path) is True
    assert 'retro_of_id' in _columns(db_path)

    assert v530.migrate(db_path) is True
    assert _columns(db_path).count('retro_of_id') == 1

    row = _rows(db_path, 'SELECT retro_of_id, amount, status FROM piece_rate_records '
                         "WHERE origin_key = 'mes:legacy:1'")[0]
    assert row == (None, 20, 'CONFIRMED')


def test_回滚移除列且保留数据与唯一约束(tmp_path):
    db_path = _make_db(tmp_path)
    assert v530.migrate(db_path) is True
    assert v530.rollback(db_path) is True
    assert 'retro_of_id' not in _columns(db_path)

    assert _rows(db_path, 'SELECT COUNT(*) FROM piece_rate_records')[0][0] == 1
    conn = sqlite3.connect(str(db_path))
    try:
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='piece_rate_records'"
        ).fetchone()[0]
        assert 'retro_of_id' not in sql
        assert "CHECK (price_origin IN ('RULE', 'INPUT'))" in sql
        assert 'UNIQUE (tenant_id, origin_key)' in sql
    finally:
        conn.close()
    # 回滚可重放 / 列不存在时为空操作
    assert v530.rollback(db_path) is True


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
