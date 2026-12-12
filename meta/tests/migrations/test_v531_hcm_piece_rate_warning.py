# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写依赖表最小 DDL。
"""v531：计件稽核预警表（建表 / 幂等 / 回滚删除）。"""

import sqlite3

from meta.migrations import v531__hcm_piece_rate_warning as v531

DDL = [
    'CREATE TABLE attendance_payroll_inputs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1, '
    "status VARCHAR(16) NOT NULL DEFAULT 'DRAFT')",
    'CREATE TABLE employees ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1)',
]


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _q(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _columns(db_path, table='piece_rate_warnings'):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[1] for row in conn.execute(
            'PRAGMA table_info("%s")' % table).fetchall()]
    finally:
        conn.close()


def test_建表_幂等_并落预警行(tmp_path):
    db_path = _make_db(tmp_path)
    assert v531.verify(db_path) is False
    assert v531.migrate(db_path) is True
    assert v531.verify(db_path) is True
    assert 'detail_json' in _columns(db_path)

    # 重放幂等：不报错，表结构不变
    assert v531.migrate(db_path) is True
    assert _columns(db_path).count('code') == 1

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'INSERT INTO piece_rate_warnings '
            '(tenant_id, period_start, period_end, batch_id, employee_id, work_date, '
            ' code, severity, actual_value, threshold_value, detail_json) '
            "VALUES (1, '2026-12-01', '2026-12-31', 1, 1001, '2026-12-05', "
            " 'PIECE_QTY_SPIKE', 'WARN', 120, 60, '{}')")
        conn.commit()
    finally:
        conn.close()
    assert _q(db_path, 'SELECT code, severity FROM piece_rate_warnings')[0] == (
        'PIECE_QTY_SPIKE', 'WARN')


def test_回滚删除表且可重放(tmp_path):
    db_path = _make_db(tmp_path)
    assert v531.migrate(db_path) is True
    assert v531.rollback(db_path) is True
    assert not v531.verify(db_path)
    assert _q(db_path, "SELECT name FROM sqlite_master WHERE type='table' "
                       "AND name='piece_rate_warnings'") == []
    # 回滚可重放 / 表不存在时为空操作
    assert v531.rollback(db_path) is True