# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v675：返利日历反向引用收口（D-MTD-06）。

依据：docs/specs/spec-masterdata-target-dependency-2026-12-23.md §4.2 ②③
  · rebate_accrual 增 calendar_id（按 contract_id + period 匹配日历 period_code 回填）
  · rebate_accrual_calendars 重建去掉 accrual_id（及 FK / 旧索引）
  · rebate_settlement_calendar 重建去掉 settlement_id（及 FK / 旧索引）
    结算单已有 calendar_id，日历侧不再反向持有结算单
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table,
    migrate_ddl,
    table_columns,
)

MIGRATION_NAME = 'v675__rebate_calendar_reverse'
ACCRUAL_TABLE = 'rebate_accrual'
ACCRUAL_CALENDAR_TABLE = 'rebate_accrual_calendars'
SETTLEMENT_CALENDAR_TABLE = 'rebate_settlement_calendar'

ACCRUAL_CALENDAR_DDL = """
CREATE TABLE rebate_accrual_calendars_new (
    id INTEGER PRIMARY KEY,
    contract_id INTEGER NOT NULL,
    contract_version INTEGER NOT NULL,
    period_code VARCHAR(16) NOT NULL,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    execution_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'accrued', 'skipped', 'error')),
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id)
)
"""

ACCRUAL_CALENDAR_INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_accrual_calendar_contract_period '
    'ON rebate_accrual_calendars(tenant_id, contract_id, period_code)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_calendar_status_exec '
    'ON rebate_accrual_calendars(status, execution_date)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_calendars_tenant '
    'ON rebate_accrual_calendars(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_accrual_calendars_uid '
    'ON rebate_accrual_calendars(uid)',
)

SETTLEMENT_CALENDAR_DDL = """
CREATE TABLE rebate_settlement_calendar_new (
    id INTEGER PRIMARY KEY,
    contract_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    settlement_type VARCHAR(16) NOT NULL
        CHECK (settlement_type IN ('delta_accrual', 'partial', 'final', 'delta')),
    period_from DATETIME NOT NULL,
    period_to DATETIME NOT NULL,
    reference_date_type VARCHAR(16) NOT NULL DEFAULT 'none'
        CHECK (reference_date_type IN ('none', 'final', 'delta')),
    reference_date DATETIME,
    execution_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'settled', 'skipped', 'error')),
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id)
)
"""

SETTLEMENT_CALENDAR_INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_calendar_contract_seq '
    'ON rebate_settlement_calendar(tenant_id, contract_id, seq)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_calendar_status_exec '
    'ON rebate_settlement_calendar(status, execution_date)',
    'CREATE INDEX IF NOT EXISTS idx_rebate_settlement_calendar_tenant '
    'ON rebate_settlement_calendar(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_settlement_calendar_uid '
    'ON rebate_settlement_calendar(uid)',
)


def _rebuild(conn, table: str, ddl: str, drop_column: str,
             indexes: tuple, old_indexes: tuple) -> None:
    cols = set(table_columns(conn, table))
    if drop_column not in cols:
        print('  - [SKIP] %s 已无 %s' % (table, drop_column))
        return
    keep = [c for c in table_columns(conn, table) if c != drop_column]
    new_table = table + '_new'
    conn.execute('DROP TABLE IF EXISTS %s' % new_table)
    conn.execute(migrate_ddl(conn, ddl))
    names = ', '.join(keep)
    conn.execute('INSERT INTO %s (%s) SELECT %s FROM %s'
                 % (new_table, names, names, table))
    conn.execute('DROP TABLE %s' % table)
    conn.execute('ALTER TABLE %s RENAME TO %s' % (new_table, table))
    for name in old_indexes:
        try:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
        except Exception:  # noqa: BLE001 - 旧索引可能不存在
            pass
    for statement in indexes:
        conn.execute(statement)
    print('  - [REBUILD] %s 去掉 %s' % (table, drop_column))


def _add_accrual_calendar_column(conn) -> None:
    if not has_table(conn, ACCRUAL_TABLE):
        return
    cols = set(table_columns(conn, ACCRUAL_TABLE))
    if 'calendar_id' not in cols:
        conn.execute(
            'ALTER TABLE %s ADD COLUMN calendar_id INTEGER' % ACCRUAL_TABLE)
        print('  + ALTER TABLE %s ADD COLUMN calendar_id' % ACCRUAL_TABLE)
    if has_table(conn, ACCRUAL_CALENDAR_TABLE):
        cal_cols = set(table_columns(conn, ACCRUAL_CALENDAR_TABLE))
        if {'contract_id', 'period_code'}.issubset(cal_cols):
            tenant_expr = ('a.tenant_id = c.tenant_id'
                           if 'tenant_id' in cols and 'tenant_id' in cal_cols
                           else '1 = 1')
            conn.execute(
                'UPDATE %s AS a SET calendar_id = ('
                '  SELECT c.id FROM %s c '
                '   WHERE c.contract_id = a.contract_id '
                '     AND c.period_code = a.period '
                '     AND %s '
                '   ORDER BY c.id ASC LIMIT 1'
                ') WHERE a.calendar_id IS NULL AND a.period IS NOT NULL'
                % (ACCRUAL_TABLE, ACCRUAL_CALENDAR_TABLE, tenant_expr))
            print('  + 回填 calendar_id（contract_id + period → period_code）')
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_rebate_accrual_calendar '
        'ON %s(calendar_id)' % ACCRUAL_TABLE)


def migrate_conn(conn: sqlite3.Connection) -> bool:
    _add_accrual_calendar_column(conn)
    if has_table(conn, ACCRUAL_CALENDAR_TABLE):
        _rebuild(conn, ACCRUAL_CALENDAR_TABLE, ACCRUAL_CALENDAR_DDL,
                 'accrual_id', ACCRUAL_CALENDAR_INDEXES,
                 ('idx_rebate_accrual_calendar_accrual',
                  'uidx_rebate_accrual_calendar_contract_period'))
    if has_table(conn, SETTLEMENT_CALENDAR_TABLE):
        _rebuild(conn, SETTLEMENT_CALENDAR_TABLE, SETTLEMENT_CALENDAR_DDL,
                 'settlement_id', SETTLEMENT_CALENDAR_INDEXES,
                 ('idx_rebate_calendar_settlement',
                  'uidx_rebate_calendar_contract_seq'))
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v675] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v675] 开始: 返利日历反向引用收口')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v675] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if has_table(conn, ACCRUAL_TABLE):
            if 'calendar_id' not in set(table_columns(conn, ACCRUAL_TABLE)):
                print('[v675 verify] FAIL: rebate_accrual 缺 calendar_id')
                return False
        if has_table(conn, ACCRUAL_CALENDAR_TABLE):
            if 'accrual_id' in set(table_columns(conn, ACCRUAL_CALENDAR_TABLE)):
                print('[v675 verify] FAIL: rebate_accrual_calendars 仍含 accrual_id')
                return False
        if has_table(conn, SETTLEMENT_CALENDAR_TABLE):
            if 'settlement_id' in set(
                    table_columns(conn, SETTLEMENT_CALENDAR_TABLE)):
                print('[v675 verify] FAIL: rebate_settlement_calendar 仍含 settlement_id')
                return False
        print('[v675 verify] OK: 返利日历引用方向已反转')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if has_table(conn, ACCRUAL_TABLE):
            cols = set(table_columns(conn, ACCRUAL_TABLE))
            if 'calendar_id' in cols:
                try:
                    conn.execute('DROP INDEX IF EXISTS idx_rebate_accrual_calendar')
                except Exception:  # noqa: BLE001
                    pass
                try:
                    conn.execute('ALTER TABLE rebate_accrual DROP COLUMN calendar_id')
                except Exception:  # noqa: BLE001 - SQLite 不支持时保留空列
                    pass
        if has_table(conn, ACCRUAL_CALENDAR_TABLE):
            cols = set(table_columns(conn, ACCRUAL_CALENDAR_TABLE))
            if 'accrual_id' not in cols:
                conn.execute(
                    'ALTER TABLE rebate_accrual_calendars ADD COLUMN accrual_id INTEGER')
        if has_table(conn, SETTLEMENT_CALENDAR_TABLE):
            cols = set(table_columns(conn, SETTLEMENT_CALENDAR_TABLE))
            if 'settlement_id' not in cols:
                conn.execute(
                    'ALTER TABLE rebate_settlement_calendar ADD COLUMN settlement_id INTEGER')
        conn.commit()
        print('[v675 rollback] 完成（恢复日历侧反向列）')
        return True
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


if __name__ == '__main__':  # coverage: no cover
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
