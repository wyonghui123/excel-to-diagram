# ALLOW_SQLITE_SYNTAX: 迁移测试夹具经 new_compat_conn 翻译（AUTOINCREMENT 由兼容层改写为 PG IDENTITY），
# 兼容层翻译 sqlite_master/PRAGMA，双后端（SQLite/PG）均已验证。
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v516：假勤台账批号核销（H11）——历史回填 / 对账 / 幂等 / 回滚。"""

from meta.migrations import v516__hcm_absence_ledger_batch as v516
from meta.tests import test_db_support as _tds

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
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    conn.executescript(DDL)
    conn.commit()
    return conn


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
    conn = _make_db(tmp_path)
    a, b = _two_batches(conn)
    _add(conn, 'USE', 7, '2025-03-01', source_type='REQUEST', source_id=9)
    conn.commit()
    before = _balance(conn)

    assert v516.migrate_conn(conn) is True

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
    assert v516.verify_conn(conn) is True


def test_backfills_reverse_keeping_negative_quantity(tmp_path):
    conn = _make_db(tmp_path)
    a, b = _two_batches(conn)
    _add(conn, 'USE', 7, '2025-03-01', source_type='REQUEST', source_id=9)
    _add(conn, 'REVERSE', -7, '2025-04-01', source_type='REQUEST', source_id=9)
    conn.commit()
    before = _balance(conn)

    assert v516.migrate_conn(conn) is True

    assert _balance(conn) == before == 10.0
    # REVERSE 按原申请 LIFO 回补：后到期批 2 先回补，再早到期批 5；负号保持
    assert conn.execute(
        "SELECT batch_id, quantity FROM absence_ledgers WHERE event_type='REVERSE' "
        'ORDER BY id').fetchall() == [(b, -2.0), (a, -5.0)]
    assert v516.verify_conn(conn) is True


def test_backfills_expire_to_nearest_expiring_batch(tmp_path):
    conn = _make_db(tmp_path)
    a, _b = _two_batches(conn)
    _add(conn, 'EXPIRE', 3, '2026-07-01')
    conn.commit()

    assert v516.migrate_conn(conn) is True

    assert conn.execute(
        "SELECT batch_id, quantity FROM absence_ledgers WHERE event_type='EXPIRE'"
    ).fetchall() == [(a, 3.0)]
    assert _balance(conn) == 7.0


def test_backfill_keeps_pooled_remainder_for_overdraft(tmp_path):
    """跨批不足的部分记 batch_id=0（池化），负余额语义不被回填吃掉。"""
    conn = _make_db(tmp_path)
    _add(conn, 'GRANT', 5, '2025-01-01', expire_date='2026-06-30')
    _add(conn, 'USE', 7, '2025-03-01', source_type='REQUEST', source_id=9)
    conn.commit()

    assert v516.migrate_conn(conn) is True

    assert conn.execute(
        "SELECT batch_id, quantity FROM absence_ledgers WHERE event_type='USE' "
        'ORDER BY id').fetchall() == [(1, 5.0), (0, 2.0)]
    assert _balance(conn) == -2.0


def test_idempotent(tmp_path):
    conn = _make_db(tmp_path)
    _two_batches(conn)
    _add(conn, 'USE', 7, '2025-03-01', source_type='REQUEST', source_id=9)
    conn.commit()

    assert v516.migrate_conn(conn) is True
    rows_after_first = conn.execute(
        'SELECT COUNT(*) FROM absence_ledgers').fetchone()[0]

    assert v516.migrate_conn(conn) is True
    assert conn.execute(
        'SELECT COUNT(*) FROM absence_ledgers').fetchone()[0] == rows_after_first
    assert v516.verify_conn(conn) is True


def test_verify_detects_missing_column_and_index(tmp_path):
    conn = _make_db(tmp_path)
    assert v516.verify_conn(conn) is False


def test_verify_detects_orphan_batch(tmp_path):
    conn = _make_db(tmp_path)
    assert v516.migrate_conn(conn) is True

    _add(conn, 'USE', 1, '2027-01-01', source_type='REQUEST', source_id=77)
    conn.execute('UPDATE absence_ledgers SET batch_id=999 WHERE event_type=?',
                 ('USE',))
    conn.commit()

    assert v516.verify_conn(conn) is False


def test_rollback_restores_old_unique_index(tmp_path):
    conn = _make_db(tmp_path)
    _add(conn, 'GRANT', 5, '2025-01-01')
    _add(conn, 'USE', 2, '2025-03-01', source_type='REQUEST', source_id=9)
    conn.commit()

    assert v516.migrate_conn(conn) is True
    assert v516.rollback_conn(conn) is True

    assert [row[2] for row in conn.execute(
        'PRAGMA index_info(%s)' % v516.INDEX).fetchall()] == \
        v516.OLD_INDEX_COLUMNS


def test_missing_tables_are_skipped(tmp_path):
    conn = _tds.new_compat_conn('empty.db', tmp_path=tmp_path)

    assert v516.migrate_conn(conn) is True
    assert v516.verify_conn(conn) is True
