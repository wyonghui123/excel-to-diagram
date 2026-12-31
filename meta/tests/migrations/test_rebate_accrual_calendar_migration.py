# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
# ALLOW_SQLITE_SYNTAX: 基线 DDL/索引查询用 AUTOINCREMENT / PRAGMA / sqlite_master，由兼容层翻译到 PG
"""v442：返利应计日历建表与总账开关；日历表列/索引必须与 generated_schema.sql 一致。"""

from meta.migrations import v442__rebate_accrual_calendar_gl as v442
from meta.migrations._migration_schema import table_columns
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn

CALENDAR_COLUMNS = {
    'id', 'contract_id', 'contract_version', 'period_code', 'period_start',
    'period_end', 'execution_date', 'status', 'accrual_id', 'remark',
    'created_at', 'updated_at', 'created_by', 'updated_by', 'tenant_id', 'uid',
}

CALENDAR_INDEXES = {
    'uidx_rebate_accrual_calendar_contract_period',
    'idx_rebate_accrual_calendar_status_exec',
    'idx_rebate_accrual_calendar_accrual',
    'idx_rebate_accrual_calendars_tenant',
    'ux_rebate_accrual_calendars_uid',
}

# 早期版本建出的日历表：缺 tenant_id/uid，唯一索引不含 tenant_id。
LEGACY_CALENDAR_DDL = (
    'CREATE TABLE rebate_accrual_calendars ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, contract_id INTEGER NOT NULL,'
    'contract_version INTEGER NOT NULL, period_code VARCHAR(16) NOT NULL,'
    'period_start DATETIME NOT NULL, period_end DATETIME NOT NULL,'
    'execution_date DATETIME NOT NULL,'
    "status VARCHAR(16) NOT NULL DEFAULT 'open', accrual_id INTEGER,"
    'remark TEXT, created_at DATETIME, updated_at DATETIME,'
    'created_by VARCHAR(64), updated_by VARCHAR(64))')

# 迁移前的 rebate_accrual（不含 reversal_of_accrual_id / reversal 约束），由 v442 重建。
LEGACY_ACCRUAL_DDL = (
    'CREATE TABLE rebate_accrual (id INTEGER PRIMARY KEY, contract_id INTEGER,'
    ' contract_version INTEGER, period VARCHAR(16), accrual_type VARCHAR(16),'
    ' amount REAL, currency VARCHAR(8), status VARCHAR(16), posted_at DATETIME,'
    ' reversed_at DATETIME, settlement_id INTEGER, fact_hash VARCHAR(64),'
    ' remark TEXT)')


def _make_db(tmp_path, extra=()):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    try:
        # 外部依赖表取快照结构；rebate_accrual 用旧结构（本迁移重建它）。
        create_tables(conn, ['rebate_contract', 'rebate_settlement', 'enum_types',
                             'enum_values', 'control_parameter_defs'])
        conn.execute(LEGACY_ACCRUAL_DDL)
        for ddl in extra:
            conn.execute(ddl)
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability) "
            "VALUES ('rebate_accrual_type', '应计类型', 'business', 'extensible')")
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn


def _columns(conn, table):
    return set(table_columns(conn, table))


def _index_sql(conn, name):
    if getattr(conn, 'is_pg_shim', False):
        row = conn.execute(
            'SELECT indexdef FROM pg_indexes WHERE indexname = ?', (name,)
        ).fetchone()
        return row[0] if row else ''
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone()
    return row[0] if row else ''


def test_migrate_creates_calendar_matching_snapshot(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v442.migrate_conn(conn) is True
        conn.commit()
        assert v442.verify_conn(conn) is True
        assert _columns(conn, 'rebate_accrual_calendars') == CALENDAR_COLUMNS

        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(rebate_accrual_calendars)')}
        # 默认值：status=open、tenant_id=1（租户过滤与列表查询依赖）
        conn.execute(
            'INSERT INTO rebate_accrual_calendars '
            '(contract_id, contract_version, period_code, period_start, '
            'period_end, execution_date) VALUES (1, 1, ?, ?, ?, ?)',
            ('2026Q1', '2026-01-01', '2026-03-31', '2026-03-31'))
        status, tenant_id = conn.execute(
            'SELECT status, tenant_id FROM rebate_accrual_calendars').fetchone()
        conn.commit()

        assert CALENDAR_INDEXES <= indexes
        assert '(tenant_id, contract_id, period_code)' in _index_sql(
            conn, 'uidx_rebate_accrual_calendar_contract_period')
        assert (status, tenant_id) == ('open', 1)
    finally:
        conn.close()


def test_legacy_calendar_without_tenant_columns_is_patched(tmp_path):
    conn = _make_db(tmp_path, extra=(
        LEGACY_CALENDAR_DDL,
        'CREATE UNIQUE INDEX uidx_rebate_accrual_calendar_contract_period '
        'ON rebate_accrual_calendars(contract_id, period_code)',
    ))
    try:
        assert v442.migrate_conn(conn) is True
        conn.commit()

        assert _columns(conn, 'rebate_accrual_calendars') == CALENDAR_COLUMNS
        assert '(tenant_id, contract_id, period_code)' in _index_sql(
            conn, 'uidx_rebate_accrual_calendar_contract_period')
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v442.migrate_conn(conn) is True
        conn.commit()
        assert v442.migrate_conn(conn) is True
        conn.commit()
        assert v442.verify_conn(conn) is True
    finally:
        conn.close()
