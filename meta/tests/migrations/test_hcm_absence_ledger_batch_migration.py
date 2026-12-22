# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v516：假勤台账批号核销（H11）——历史回填 / 对账 / 幂等 / 回滚。"""

import sqlite3

from meta.migrations import v516__hcm_absence_ledger_batch as v516

DDL = """
CREATE TABLE absence_ledgers (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id     INTEGER NOT NULL DEFAULT 1,
    employee_id   INTEGER NOT NULL,
    plan_id       INTEGER NOT NULL,
    event_type    VARCHAR(24) NOT NULL,
    quantity      REAL NOT NULL,
    unit          VARCHAR(16) NOT NULL DEFAULT 'DAY',
    effective_date DATE,
    expire_date   DATE,
    source_type   VARCHAR(24) NOT NULL DEFAULT 'MANUAL',
    source_id     INTEGER NOT NULL DEFAULT 0,
    remark        VARCHAR(256),
    org_id        INTEGER
);
CREATE UNIQUE INDEX uq_absence_ledgers_source_event ON absence_ledgers
    (tenant_id, source_type, source_id, event_type, employee_id, plan_id, effective_date);
"""


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _add(conn, event_type, quantity, effective_date, source_type='ACCRUAL_JOB',
         source_id=0, expire_date=None, employee_id=100, plan_id=1, remark=None):
    conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, expire_date, source_type, source_id, remark) '
        "VALUES (1, ?, ?, ?, ?, 'DAY', ?, ?, ?, ?, ?)",
        (employee_id, plan_id, event_type, quantity, effective_date,
         expire_date, source_type, source_id, remark))
    return conn.execute('SELECT MAX(id) FROM absence_ledgers').fetchone()[0]


def _balance(conn):
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE event_type WHEN 'GRANT' THEN quantity "
        "WHEN 'USE' THEN -quantity WHEN 'EXPIRE' THEN -quantity "
        "WHEN 'REVERSE' THEN -quantity WHEN 'ENCASH' THEN -quantity "
        'ELSE quantity END), 0) FROM absence_ledgers').fetchone()
    return round(float(row[0]), 4)


def _two_batches(conn):
    a = _add(conn, 'GRANT', 5, '2025-01-01', expire_date='2026-06-30')
    b = _add(conn, 'GRANT', 5, '2025-02-01', expire_date='2026-12-31')
    return a, b


def test_backfills_grants_and_splits_use_by_fefo(tmp_path):
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        a, b = _two_batches(conn)
        _add(conn, 'USE', 7, '2025-03-01', source_type='REQUEST', source_id=9)
        conn.commit()
        before = _balance(conn)
    finally:
        conn.close()

    assert v516.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        # 回填不改变余额
        assert _balance(conn) == before == 3.0
        # 授予行即批号
        assert conn.execute(
            "SELECT id, batch_id FROM absence_ledgers WHERE event_type='GRANT' "
            'ORDER BY id').fetchall() == [(a, a), (b, b)]
        # USE 7 跨批拆两行：先到期批 5 + 后到期批 2
        assert conn.execute(
            "SELECT batch_id, quantity FROM absence_ledgers WHERE event_type='USE' "
            'ORDER BY id').fetchall() == [(a, 5.0), (b, 2.0)]
    finally:
        conn.close()
    assert v516.verify(str(db_path)) is True


def test_backfills_reverse_keeping_negative_quantity(tmp_path):
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        a, b = _two_batches(conn)
        _add(conn, 'USE', 7, '2025-03-01', source_type='REQUEST', source_id=9)
        _add(conn, 'REVERSE', -7, '2025-04-01', source_type='REQUEST', source_id=9)
        conn.commit()
        before = _balance(conn)
    finally:
        conn.close()

    assert v516.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        assert _balance(conn) == before == 10.0
        # REVERSE 按原申请 LIFO 回补：后到期批 2 先回补，再早到期批 5；负号保持
        assert conn.execute(
            "SELECT batch_id, quantity FROM absence_ledgers WHERE event_type='REVERSE' "
            'ORDER BY id').fetchall() == [(b, -2.0), (a, -5.0)]
    finally:
        conn.close()
    assert v516.verify(str(db_path)) is True


def test_backfills_expire_to_nearest_expiring_batch(tmp_path):
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        a, _b = _two_batches(conn)
        _add(conn, 'EXPIRE', 3, '2026-07-01')
        conn.commit()
    finally:
        conn.close()

    assert v516.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute(
            "SELECT batch_id, quantity FROM absence_ledgers WHERE event_type='EXPIRE'"
        ).fetchall() == [(a, 3.0)]
        assert _balance(conn) == 7.0
    finally:
        conn.close()


def test_backfill_keeps_pooled_remainder_for_overdraft(tmp_path):
    """跨批不足的部分记 batch_id=0（池化），负余额语义不被回填吃掉。"""
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        _add(conn, 'GRANT', 5, '2025-01-01', expire_date='2026-06-30')
        _add(conn, 'USE', 7, '2025-03-01', source_type='REQUEST', source_id=9)
        conn.commit()
    finally:
        conn.close()

    assert v516.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute(
            "SELECT batch_id, quantity FROM absence_ledgers WHERE event_type='USE' "
            'ORDER BY id').fetchall() == [(1, 5.0), (0, 2.0)]
        assert _balance(conn) == -2.0
    finally:
        conn.close()


def test_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        _two_batches(conn)
        _add(conn, 'USE', 7, '2025-03-01', source_type='REQUEST', source_id=9)
        conn.commit()
    finally:
        conn.close()

    assert v516.migrate(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        rows_after_first = conn.execute(
            'SELECT COUNT(*) FROM absence_ledgers').fetchone()[0]
    finally:
        conn.close()

    assert v516.migrate(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute(
            'SELECT COUNT(*) FROM absence_ledgers').fetchone()[0] == rows_after_first
    finally:
        conn.close()
    assert v516.verify(str(db_path)) is True


def test_verify_detects_missing_column_and_index(tmp_path):
    db_path = _make_db(tmp_path)
    assert v516.verify(str(db_path)) is False


def test_verify_detects_orphan_batch(tmp_path):
    db_path = _make_db(tmp_path)
    assert v516.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        _add(conn, 'USE', 1, '2027-01-01', source_type='REQUEST', source_id=77)
        conn.execute('UPDATE absence_ledgers SET batch_id=999 WHERE event_type=?',
                     ('USE',))
        conn.commit()
    finally:
        conn.close()

    assert v516.verify(str(db_path)) is False


def test_rollback_restores_old_unique_index(tmp_path):
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        _add(conn, 'GRANT', 5, '2025-01-01')
        _add(conn, 'USE', 2, '2025-03-01', source_type='REQUEST', source_id=9)
        conn.commit()
    finally:
        conn.close()

    assert v516.migrate(str(db_path)) is True
    assert v516.rollback(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        assert [row[2] for row in conn.execute(
            'PRAGMA index_info(%s)' % v516.INDEX).fetchall()] == \
            v516.OLD_INDEX_COLUMNS
    finally:
        conn.close()


def test_missing_tables_are_skipped(tmp_path):
    db_path = tmp_path / 'empty.db'
    sqlite3.connect(str(db_path)).close()

    assert v516.migrate(str(db_path)) is True
    assert v516.verify(str(db_path)) is True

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
