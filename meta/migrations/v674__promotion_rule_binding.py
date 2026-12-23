# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v674：促销规则归属反转 —— 交易侧绑定表 promotion_rule_bindings。

依据：docs/specs/spec-masterdata-target-dependency-2026-12-23.md §4.3 ①（D-MTD-05）
  · 新建 promotion_rule_bindings（promotion_id / promotion_rule_id / priority / status）
  · 回填：promotion_rules.promotion_id → binding（priority 同步）
  · promotion_rules 重建去掉 promotion_id 列与 FK / 旧索引
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table,
    index_names,
    migrate_ddl,
    table_columns,
)

MIGRATION_NAME = 'v674__promotion_rule_binding'
BINDING_TABLE = 'promotion_rule_bindings'
RULE_TABLE = 'promotion_rules'

BINDING_DDL = """
CREATE TABLE IF NOT EXISTS promotion_rule_bindings (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    promotion_id INTEGER NOT NULL,
    promotion_rule_id INTEGER NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (promotion_id) REFERENCES promotions(id)
)
"""

BINDING_INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_promotion_rule_bindings_promotion_id '
    'ON promotion_rule_bindings(promotion_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_promotion_rule_bindings_binding '
    'ON promotion_rule_bindings(tenant_id, promotion_id, promotion_rule_id)',
    'CREATE INDEX IF NOT EXISTS ix_promotion_rule_bindings_rule '
    'ON promotion_rule_bindings(promotion_rule_id)',
    'CREATE INDEX IF NOT EXISTS ix_promotion_rule_bindings_promotion_priority '
    'ON promotion_rule_bindings(promotion_id, priority)',
    'CREATE INDEX IF NOT EXISTS idx_promotion_rule_bindings_tenant '
    'ON promotion_rule_bindings(tenant_id)',
)

RULE_DDL_NEW = """
CREATE TABLE promotion_rules_new (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    type VARCHAR(30) NOT NULL CHECK (type IN ('amount_off', 'percent_off', 'buy_x_get_y', 'nth_discount', 'bundle_price', 'time_window_discount', 'member_price')),
    concurrency_mode VARCHAR(20) NOT NULL DEFAULT 'exclusive' CHECK (concurrency_mode IN ('exclusive', 'best_price')),
    priority INTEGER NOT NULL DEFAULT 100,
    condition TEXT,
    benefit TEXT NOT NULL,
    params_schema_version VARCHAR(20) NOT NULL DEFAULT 'v1',
    version INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)
"""

RULE_INDEXES = (
    'CREATE INDEX IF NOT EXISTS ix_promotion_rules_type '
    'ON promotion_rules(type)',
    'CREATE INDEX IF NOT EXISTS idx_promotion_rules_priority '
    'ON promotion_rules(priority)',
    'CREATE INDEX IF NOT EXISTS idx_promotion_rules_tenant '
    'ON promotion_rules(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_promotion_rules_uid '
    'ON promotion_rules(uid)',
)


def _backfill_bindings(conn) -> int:
    cols = set(table_columns(conn, RULE_TABLE))
    if 'promotion_id' not in cols:
        return 0
    priority_expr = 'priority' if 'priority' in cols else '100'
    status_expr = "'active'"
    created_at = 'created_at' if 'created_at' in cols else 'NULL'
    created_by = 'created_by' if 'created_by' in cols else 'NULL'
    tenant_expr = 'tenant_id' if 'tenant_id' in cols else '1'
    rows = conn.execute(
        'SELECT id, promotion_id FROM %s '
        'WHERE promotion_id IS NOT NULL' % RULE_TABLE).fetchall()
    inserted = 0
    for rule_id, promotion_id in rows:
        exists = conn.execute(
            'SELECT 1 FROM %s WHERE promotion_id = ? AND promotion_rule_id = ?'
            % BINDING_TABLE, (promotion_id, rule_id)).fetchone()
        if exists:
            continue
        conn.execute(
            'INSERT INTO %s (promotion_id, promotion_rule_id, priority, status, '
            'tenant_id, created_at, created_by) '
            'SELECT ?, id, %s, %s, %s, %s, %s FROM %s WHERE id = ?'
            % (BINDING_TABLE, priority_expr, status_expr, tenant_expr,
               created_at, created_by, RULE_TABLE),
            (promotion_id, rule_id))
        inserted += 1
    return inserted


def _rebuild_rules(conn) -> None:
    cols = set(table_columns(conn, RULE_TABLE))
    if 'promotion_id' not in cols:
        print('  - [SKIP] promotion_rules 已无 promotion_id')
        return
    new_cols = [c for c in table_columns(conn, RULE_TABLE)
                if c != 'promotion_id']
    conn.execute('DROP TABLE IF EXISTS promotion_rules_new')
    conn.execute(migrate_ddl(conn, RULE_DDL_NEW))
    names = ', '.join(new_cols)
    conn.execute(
        'INSERT INTO promotion_rules_new (%s) SELECT %s FROM promotion_rules'
        % (names, names))
    conn.execute('DROP TABLE promotion_rules')
    conn.execute('ALTER TABLE promotion_rules_new RENAME TO promotion_rules')
    for statement in RULE_INDEXES:
        conn.execute(statement)
    print('  - [REBUILD] promotion_rules 去掉 promotion_id（保留 %d 列）'
          % len(new_cols))


def migrate_conn(conn: sqlite3.Connection) -> bool:
    if has_table(conn, RULE_TABLE):
        if 'promotion_id' not in set(table_columns(conn, RULE_TABLE)):
            print('  - [SKIP] promotion_rules 无 promotion_id（已反转）')
            return True
        if not has_table(conn, BINDING_TABLE):
            conn.execute(migrate_ddl(conn, BINDING_DDL))
            print('  + CREATE TABLE %s' % BINDING_TABLE)
        inserted = _backfill_bindings(conn)
        print('  + 回填绑定 %d 条' % inserted)
        _rebuild_rules(conn)
    for statement in BINDING_INDEXES:
        try:
            conn.execute(statement)
        except Exception:  # noqa: BLE001 - 精简夹具缺表时跳过
            pass
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v674] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v674] 开始: promotion_rule_bindings 反转')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v674] 迁移提交完成')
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
        if not has_table(conn, RULE_TABLE):
            return True
        cols = set(table_columns(conn, RULE_TABLE))
        if 'promotion_id' in cols:
            print('[v674 verify] FAIL: promotion_rules 仍含 promotion_id')
            return False
        if not has_table(conn, BINDING_TABLE):
            print('[v674 verify] FAIL: 缺表 %s' % BINDING_TABLE)
            return False
        if 'uq_promotion_rule_bindings_binding' not in set(
                index_names(conn, BINDING_TABLE)):
            print('[v674 verify] FAIL: 缺绑定唯一索引')
            return False
        print('[v674 verify] OK: promotion_rule_bindings 就绪')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if has_table(conn, RULE_TABLE):
            cols = set(table_columns(conn, RULE_TABLE))
            if 'promotion_id' not in cols:
                conn.execute(
                    'ALTER TABLE promotion_rules ADD COLUMN promotion_id INTEGER')
                conn.execute(
                    'UPDATE promotion_rules SET promotion_id = ('
                    'SELECT b.promotion_id FROM promotion_rule_bindings b '
                    'WHERE b.promotion_rule_id = promotion_rules.id LIMIT 1)')
        conn.execute('DROP TABLE IF EXISTS %s' % BINDING_TABLE)
        conn.commit()
        print('[v674 rollback] 完成（恢复 promotion_id 列并删绑定表）')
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
