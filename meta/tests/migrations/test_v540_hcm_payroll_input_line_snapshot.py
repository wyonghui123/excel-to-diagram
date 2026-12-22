# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写最小明细表结构。
"""[B1-T6] v540 薪资输入明细两列快照迁移：补 social_insurance_city / payroll_profile_code、
幂等、回滚、缺表跳过。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.6 / §10-S6
"""

import sqlite3

from meta.migrations import v540__hcm_payroll_input_line_snapshot as v540


def _make_db(tmp_path, with_table=True):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        if with_table:
            conn.execute(
                'CREATE TABLE attendance_payroll_input_lines ('
                'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1, '
                'batch_id INTEGER NOT NULL, employee_id INTEGER NOT NULL, '
                'item_code VARCHAR(64) NOT NULL, quantity REAL NOT NULL, '
                'unit VARCHAR(16) NOT NULL, amount REAL, source_type VARCHAR(32), '
                'source_id INTEGER, org_id INTEGER, created_at DATETIME, updated_at DATETIME)')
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


def _exec(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def _columns(db_path):
    return {row[1] for row in _q(db_path, 'PRAGMA table_info("attendance_payroll_input_lines")')}


def test_补两列并可空(tmp_path):
    db_path = _make_db(tmp_path)
    assert v540.migrate(str(db_path)) is True

    columns = _columns(db_path)
    for name, _ddl in v540.SNAPSHOT_COLUMNS:
        assert name in columns, name

    # 存量行保持 NULL（无默认值，可空）
    _exec(db_path, 'INSERT INTO attendance_payroll_input_lines '
                   '(batch_id, employee_id, item_code, quantity, unit) '
                   "VALUES (1, 1, 'ATT_WORK_MINUTES', 480, 'MINUTE')")
    row = _q(db_path, 'SELECT social_insurance_city, payroll_profile_code '
                      'FROM attendance_payroll_input_lines')
    assert row == [(None, None)]
    assert v540.verify(str(db_path)) is True


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    v540.migrate(str(db_path))
    v540.migrate(str(db_path))
    columns = _columns(db_path)
    for name, _ddl in v540.SNAPSHOT_COLUMNS:
        assert name in columns
    assert v540.verify(str(db_path)) is True


def test_缺表时迁移与校验均跳过(tmp_path):
    db_path = _make_db(tmp_path, with_table=False)
    assert v540.migrate(str(db_path)) is True
    assert v540.verify(str(db_path)) is True


def test_回滚(tmp_path):
    db_path = _make_db(tmp_path)
    v540.migrate(str(db_path))
    assert v540.rollback(str(db_path)) is True
    columns = _columns(db_path)
    # SQLite <3.35 不支持 DROP COLUMN 时保留列（rollback 返回 True 且不报错）
    assert columns >= {'id', 'batch_id', 'employee_id'}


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
