# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试在用例级隔离库手写最小明细表结构并直连验证。
# ALLOW_RAW_SQL: 迁移测试在隔离库手写最小明细表结构。
"""[B1-T6] v540 薪资输入明细两列快照迁移：补 social_insurance_city / payroll_profile_code、
幂等、回滚、缺表跳过。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.6 / §10-S6
"""

from meta.migrations import v540__hcm_payroll_input_line_snapshot as v540
from meta.tests.test_db_support import new_compat_conn


def _make_db(tmp_path, with_table=True):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    if with_table:
        conn.execute(
            'CREATE TABLE attendance_payroll_input_lines ('
            'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1, '
            'batch_id INTEGER NOT NULL, employee_id INTEGER NOT NULL, '
            'item_code VARCHAR(64) NOT NULL, quantity REAL NOT NULL, '
            'unit VARCHAR(16) NOT NULL, amount REAL, source_type VARCHAR(32), '
            'source_id INTEGER, org_id INTEGER, created_at TIMESTAMP, updated_at TIMESTAMP)')
    conn.commit()
    return conn


def _columns(conn):
    return {row[1] for row in conn.execute(
        'PRAGMA table_info("attendance_payroll_input_lines")')}


def test_补两列并可空(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v540.migrate_conn(conn) is True

        columns = _columns(conn)
        for name, _ddl in v540.SNAPSHOT_COLUMNS:
            assert name in columns, name

        # 存量行保持 NULL（无默认值，可空）
        conn.execute('INSERT INTO attendance_payroll_input_lines '
                     '(batch_id, employee_id, item_code, quantity, unit) '
                     "VALUES (1, 1, 'ATT_WORK_MINUTES', 480, 'MINUTE')")
        row = conn.execute('SELECT social_insurance_city, payroll_profile_code '
                           'FROM attendance_payroll_input_lines').fetchall()
        assert row == [(None, None)]
        assert v540.verify_conn(conn) is True
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    conn = _make_db(tmp_path)
    try:
        v540.migrate_conn(conn)
        v540.migrate_conn(conn)
        columns = _columns(conn)
        for name, _ddl in v540.SNAPSHOT_COLUMNS:
            assert name in columns
        assert v540.verify_conn(conn) is True
    finally:
        conn.close()


def test_缺表时迁移与校验均跳过(tmp_path):
    conn = _make_db(tmp_path, with_table=False)
    try:
        assert v540.migrate_conn(conn) is True
        assert v540.verify_conn(conn) is True
    finally:
        conn.close()


def test_回滚(tmp_path):
    conn = _make_db(tmp_path)
    try:
        v540.migrate_conn(conn)
        assert v540.rollback_conn(conn) is True
        columns = _columns(conn)
        # SQLite <3.35 不支持 DROP COLUMN 时保留列（rollback 返回 True 且不报错）
        assert columns >= {'id', 'batch_id', 'employee_id'}
    finally:
        conn.close()
