# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 attendance_payroll_input_lines 最小 DDL。
# ALLOW_SQLITE_SYNTAX: 基线 DDL 用 AUTOINCREMENT（由兼容层翻译为 PG 序列）。
"""v542：ATT_PIECE_RATE_RETRO 放开 item_code 列级 CHECK（整表重建）。"""

from meta.migrations import v542__hcm_piece_retro_item_code as v542
from meta.tests.test_db_support import new_compat_conn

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
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        conn.execute(ddl)
    conn.execute(
        'INSERT INTO attendance_payroll_inputs (id, tenant_id) VALUES (1, 1)')
    conn.execute(
        'INSERT INTO attendance_payroll_input_lines '
        '(batch_id, employee_id, item_code, quantity, unit, amount, tenant_id) '
        "VALUES (1, 1001, 'ATT_PIECE_OT_PREMIUM', 10, 'AMOUNT', 40.0, 1)")
    conn.commit()
    return conn


def _rows(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _check_values(conn):
    return v542._check_values(conn, 'attendance_payroll_input_lines')


def test_放开CHECK且保留存量行(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v542.migrate_conn(conn) is True
        conn.commit()
        assert v542.verify_conn(conn) is True

        values = _check_values(conn)
        assert 'ATT_PIECE_RATE_RETRO' in values
        assert 'ATT_PIECE_OT_PREMIUM' in values
        kept = _rows(
            conn,
            'SELECT item_code, quantity, amount FROM attendance_payroll_input_lines',
        )
        assert kept == [('ATT_PIECE_OT_PREMIUM', 10.0, 40.0)], '重建表不得丢存量明细'

        # 新编码可写入（补发行同样携带金额）
        conn.execute(
            'INSERT INTO attendance_payroll_input_lines '
            '(batch_id, employee_id, item_code, quantity, unit, amount, tenant_id) '
            "VALUES (1, 1001, 'ATT_PIECE_RATE_RETRO', 1, 'AMOUNT', 12.5, 1)")
        conn.commit()
        assert _rows(
            conn,
            "SELECT amount FROM attendance_payroll_input_lines WHERE item_code=?",
            ('ATT_PIECE_RATE_RETRO',)) == [(12.5,)]
    finally:
        conn.close()


def test_索引重建(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v542.migrate_conn(conn) is True
        conn.commit()
        indexes = _rows(
            conn,
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=? "
            'AND sql IS NOT NULL',
            ('attendance_payroll_input_lines',))
        assert ('idx_payroll_lines_batch',) in indexes
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v542.migrate_conn(conn) is True
        conn.commit()
        assert v542.migrate_conn(conn) is True
        conn.commit()
        assert len(_rows(conn, 'SELECT id FROM attendance_payroll_input_lines')) == 1
    finally:
        conn.close()


def test_回滚再迁移(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v542.migrate_conn(conn) is True
        conn.commit()
        conn.execute(
            'INSERT INTO attendance_payroll_input_lines '
            '(batch_id, employee_id, item_code, quantity, unit, amount, tenant_id) '
            "VALUES (1, 1001, 'ATT_PIECE_RATE_RETRO', 1, 'AMOUNT', 12.5, 1)")
        conn.commit()
        assert v542.rollback_conn(conn) is True
        conn.commit()

        assert 'ATT_PIECE_RATE_RETRO' not in _check_values(conn)
        assert _rows(
            conn,
            "SELECT id FROM attendance_payroll_input_lines WHERE item_code=?",
            ('ATT_PIECE_RATE_RETRO',)) == []
        assert _rows(conn, 'SELECT id FROM attendance_payroll_input_lines') != []

        assert v542.migrate_conn(conn) is True
        conn.commit()
        assert v542.verify_conn(conn) is True
    finally:
        conn.close()
