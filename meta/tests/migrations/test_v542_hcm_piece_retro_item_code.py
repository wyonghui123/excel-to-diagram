# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 attendance_payroll_input_lines 最小 DDL。
"""v542：ATT_PIECE_RATE_RETRO 放开 item_code 列级 CHECK（整表重建）。"""

import sqlite3

from meta.migrations import v542__hcm_piece_retro_item_code as v542

DDL = [
    'CREATE TABLE attendance_payroll_inputs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    # 存量库口径（v527 之后）：item_code CHECK 含 12 个编码，不含 RETRO
    'CREATE TABLE attendance_payroll_input_lines ('
    'created_by VARCHAR(200), updated_by VARCHAR(200), '
    'id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'batch_id INTEGER NOT NULL, employee_id INTEGER NOT NULL, '
    'item_code VARCHAR(32) NOT NULL CHECK (item_code IN ('
    "'ATT_WORK_MINUTES', 'ATT_OT_WEEKDAY', 'ATT_OT_REST_DAY', 'ATT_OT_HOLIDAY', "
    "'ATT_NIGHT_SHIFT_ALLOWANCE', 'ATT_SHIFT_ALLOWANCE', 'ATT_FULL_ATTENDANCE', "
    "'LEAVE_PAID_DAYS', 'LEAVE_UNPAID_DAYS', 'LATE_DEDUCTION', "
    "'ATT_PIECE_RATE_AMOUNT', 'ATT_PIECE_OT_PREMIUM')), "
    'quantity REAL NOT NULL DEFAULT 0, '
    "unit VARCHAR(16) NOT NULL CHECK (unit IN ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')), "
    'amount REAL, source_type VARCHAR(32), source_id INTEGER, org_id INTEGER, '
    'created_at DATETIME, updated_at DATETIME, '
    'tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT(40))',
    'CREATE INDEX idx_payroll_lines_batch '
    'ON attendance_payroll_input_lines (tenant_id, batch_id)',
]


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            conn.execute(ddl)
        conn.execute(
            'INSERT INTO attendance_payroll_inputs (id, tenant_id) VALUES (1, 1)')
        conn.execute(
            'INSERT INTO attendance_payroll_input_lines '
            '(batch_id, employee_id, item_code, quantity, unit, amount, tenant_id) '
            "VALUES (1, 1001, 'ATT_PIECE_OT_PREMIUM', 10, 'AMOUNT', 40.0, 1)")
        conn.commit()
    finally:
        conn.close()
    return db_path


def _exec(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def _rows(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _check_values(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return v542._check_values(conn, 'attendance_payroll_input_lines')
    finally:
        conn.close()


def test_放开CHECK且保留存量行(tmp_path):
    db_path = _make_db(tmp_path)
    assert v542.migrate(db_path) is True
    assert v542.verify(db_path) is True

    values = _check_values(db_path)
    assert 'ATT_PIECE_RATE_RETRO' in values
    assert 'ATT_PIECE_OT_PREMIUM' in values
    kept = _rows(
        db_path,
        'SELECT item_code, quantity, amount FROM attendance_payroll_input_lines',
    )
    assert kept == [('ATT_PIECE_OT_PREMIUM', 10.0, 40.0)], '重建表不得丢存量明细'

    # 新编码可写入（补发行同样携带金额）
    _exec(db_path,
          'INSERT INTO attendance_payroll_input_lines '
          '(batch_id, employee_id, item_code, quantity, unit, amount, tenant_id) '
          "VALUES (1, 1001, 'ATT_PIECE_RATE_RETRO', 1, 'AMOUNT', 12.5, 1)")
    assert _rows(
        db_path,
        "SELECT amount FROM attendance_payroll_input_lines WHERE item_code=?",
        ('ATT_PIECE_RATE_RETRO',)) == [(12.5,)]


def test_索引重建(tmp_path):
    db_path = _make_db(tmp_path)
    assert v542.migrate(db_path) is True
    indexes = _rows(
        db_path,
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=? "
        'AND sql IS NOT NULL',
        ('attendance_payroll_input_lines',))
    assert ('idx_payroll_lines_batch',) in indexes


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v542.migrate(db_path) is True
    assert v542.migrate(db_path) is True
    assert len(_rows(db_path, 'SELECT id FROM attendance_payroll_input_lines')) == 1


def test_回滚再迁移(tmp_path):
    db_path = _make_db(tmp_path)
    assert v542.migrate(db_path) is True
    _exec(db_path,
          'INSERT INTO attendance_payroll_input_lines '
          '(batch_id, employee_id, item_code, quantity, unit, amount, tenant_id) '
          "VALUES (1, 1001, 'ATT_PIECE_RATE_RETRO', 1, 'AMOUNT', 12.5, 1)")
    assert v542.rollback(db_path) is True

    assert 'ATT_PIECE_RATE_RETRO' not in _check_values(db_path)
    assert _rows(
        db_path,
        "SELECT id FROM attendance_payroll_input_lines WHERE item_code=?",
        ('ATT_PIECE_RATE_RETRO',)) == []
    assert _rows(db_path, 'SELECT id FROM attendance_payroll_input_lines') != []

    assert v542.migrate(db_path) is True
    assert v542.verify(db_path) is True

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
