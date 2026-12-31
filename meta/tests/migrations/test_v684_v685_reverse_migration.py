# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库手写旧表 DDL 与种子，验证回填/删旧列/幂等。
"""v684 / v685 反向边迁移：回填、删旧列与幂等（D-MTD-05 / D-MTD-06）。"""
import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v684__promotion_rule_binding as v684  # noqa: E402
from meta.migrations import v685__rebate_calendar_reverse as v685  # noqa: E402
from meta.migrations._migration_schema import table_columns
from meta.tests.test_db_support import new_compat_conn

OLD_RULE_DDL = """
CREATE TABLE promotion_rules (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    promotion_id INTEGER NOT NULL,
    type VARCHAR(30) NOT NULL,
    concurrency_mode VARCHAR(20) NOT NULL DEFAULT 'exclusive',
    priority INTEGER NOT NULL DEFAULT 100,
    condition TEXT,
    benefit TEXT NOT NULL,
    params_schema_version VARCHAR(20) DEFAULT 'v1',
    version INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)
"""

OLD_ACCRUAL_DDL = """
CREATE TABLE rebate_accrual (
    id INTEGER PRIMARY KEY,
    contract_id INTEGER NOT NULL,
    period VARCHAR(16),
    tenant_id INTEGER NOT NULL DEFAULT 1
)
"""

OLD_ACCRUAL_CALENDAR_DDL = """
CREATE TABLE rebate_accrual_calendars (
    id INTEGER PRIMARY KEY,
    accrual_id INTEGER,
    contract_id INTEGER NOT NULL,
    contract_version INTEGER NOT NULL,
    period_code VARCHAR(16) NOT NULL,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    execution_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'open',
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)
"""

OLD_SETTLEMENT_CALENDAR_DDL = """
CREATE TABLE rebate_settlement_calendar (
    id INTEGER PRIMARY KEY,
    settlement_id INTEGER,
    contract_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    settlement_type VARCHAR(16) NOT NULL,
    period_from DATETIME NOT NULL,
    period_to DATETIME NOT NULL,
    reference_date_type VARCHAR(16) NOT NULL DEFAULT 'none',
    reference_date DATETIME,
    execution_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'open',
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)
"""


def _conn(tmp_path, name='reverse'):
    return new_compat_conn('%s.db' % name, tmp_path=tmp_path)


def _columns(conn, table):
    return set(table_columns(conn, table))


def test_v684_backfills_bindings_and_drops_promotion_id(tmp_path):
    conn = _conn(tmp_path, 'v684')
    try:
        conn.execute('CREATE TABLE promotions (id INTEGER PRIMARY KEY)')
        conn.execute(OLD_RULE_DDL)
        conn.execute(
            "INSERT INTO promotion_rules "
            "(id, promotion_id, type, priority, benefit, version, tenant_id) VALUES "
            "(1, 10, 'percent_off', 20, '{}', 1, 1),"
            "(2, 10, 'amount_off', 200, '{}', 2, 1)")
        conn.commit()
        assert v684.migrate_conn(conn) is True
        conn.commit()
        cols = _columns(conn, 'promotion_rules')
        assert 'promotion_id' not in cols
        rows = conn.execute(
            'SELECT promotion_id, promotion_rule_id, priority, status '
            'FROM promotion_rule_bindings ORDER BY promotion_rule_id').fetchall()
        assert rows == [(10, 1, 20, 'active'), (10, 2, 200, 'active')]
        # 幂等：再次迁移不新增绑定
        v684.migrate_conn(conn)
        conn.commit()
        assert conn.execute(
            'SELECT COUNT(*) FROM promotion_rule_bindings').fetchone()[0] == 2
    finally:
        conn.close()


def test_v685_backfills_calendar_and_drops_reverse_columns(tmp_path):
    conn = _conn(tmp_path, 'v685')
    try:
        conn.execute(OLD_ACCRUAL_DDL)
        conn.execute(OLD_ACCRUAL_CALENDAR_DDL)
        conn.execute(OLD_SETTLEMENT_CALENDAR_DDL)
        conn.execute(
            "INSERT INTO rebate_accrual_calendars "
            "(id, accrual_id, contract_id, contract_version, period_code, "
            " period_start, period_end, execution_date, tenant_id) VALUES "
            "(5, 99, 7, 1, '2026-01', '2026-01-01', '2026-01-31', "
            " '2026-02-01', 1)")
        conn.execute(
            "INSERT INTO rebate_accrual (id, contract_id, period, tenant_id) VALUES "
            "(99, 7, '2026-01', 1), (100, 7, '2026-02', 1)")
        conn.execute(
            "INSERT INTO rebate_settlement_calendar "
            "(id, settlement_id, contract_id, seq, settlement_type, period_from, "
            " period_to, execution_date, tenant_id) VALUES "
            "(3, 88, 7, 1, 'final', '2026-01-01', '2026-01-31', '2026-02-01', 1)")
        conn.commit()
        assert v685.migrate_conn(conn) is True
        conn.commit()
        assert 'accrual_id' not in _columns(conn, 'rebate_accrual_calendars')
        assert 'settlement_id' not in _columns(conn, 'rebate_settlement_calendar')
        assert 'calendar_id' in _columns(conn, 'rebate_accrual')
        assert conn.execute(
            'SELECT calendar_id FROM rebate_accrual WHERE id = 99'
        ).fetchone() == (5,)
        assert conn.execute(
            'SELECT calendar_id FROM rebate_accrual WHERE id = 100'
        ).fetchone() == (None,)
        assert conn.execute(
            'SELECT COUNT(*) FROM rebate_accrual_calendars').fetchone()[0] == 1
        assert conn.execute(
            'SELECT COUNT(*) FROM rebate_settlement_calendar').fetchone()[0] == 1
        # 幂等：再次迁移不报错且数据不变
        v685.migrate_conn(conn)
        conn.commit()
        assert conn.execute(
            'SELECT calendar_id FROM rebate_accrual WHERE id = 99'
        ).fetchone() == (5,)
    finally:
        conn.close()
