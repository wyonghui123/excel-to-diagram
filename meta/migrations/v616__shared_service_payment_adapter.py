# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: Phase 2A 第二个域 Adapter（付款队列）facet 列 + 目录项种子。
"""[SSC Phase 2A] 第二个域 Adapter 支撑（v616）：expense_payment 接入共享服务。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.7 Phase 2A
覆盖:
  1. expense_payments 增加 provider_org_id / catalog_item_id 两个 facet 列与索引；
  2. 种子目录项 EXPENSE_PAYMENT（business_document / source_object_type=expense_payment）；
  3. 不新增 SSC 内核表/状态机（新域接入复用 Phase 0/1 内核）。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from datetime import datetime

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

TENANT_ID = 1
TABLE_PAYMENT = 'expense_payments'
CATALOG_TABLE = 'service_catalog_items'

NEW_COLUMNS = (
    ('provider_org_id', 'INTEGER'),
    ('catalog_item_id', 'INTEGER'),
)
NEW_INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_expense_payment_provider_org '
    'ON expense_payments(provider_org_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_payment_catalog_item '
    'ON expense_payments(catalog_item_id)',
)
EXPENSE_PAYMENT_CATALOG = {
    'code': 'EXPENSE_PAYMENT',
    'name': '费用付款处理',
    'status': 'active',
    'default_priority': 'medium',
    'requires_approval': 0,
    'request_mode': 'business_document',
    'request_kind': 'service',
    'source_object_type': 'expense_payment',
    'sla_policy': '{"SLA": {"first_response_minutes": 120, '
                  '"first_response_warn_minutes": 15, '
                  '"resolution_minutes": 1440, '
                  '"resolution_warn_minutes": 120}}',
    'description': '费控付款指令处理目录项（付款队列；单据即请求）',
}


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _columns(conn, table: str) -> set:
    try:
        return set(_ms_table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _seed_catalog(conn) -> None:
    if not _ms_has_table(conn, CATALOG_TABLE):
        return
    exists = conn.execute(
        'SELECT 1 FROM service_catalog_items WHERE tenant_id=? AND code=?',
        (TENANT_ID, EXPENSE_PAYMENT_CATALOG['code'])).fetchone()
    if exists:
        return
    available = _columns(conn, CATALOG_TABLE)
    row = dict(EXPENSE_PAYMENT_CATALOG)
    row.update({'tenant_id': TENANT_ID, 'created_at': _now(), 'updated_at': _now()})
    keys = [key for key in row if key in available]
    conn.execute(
        'INSERT INTO service_catalog_items (%s) VALUES (%s)'
        % (', '.join(keys), ', '.join('?' for _ in keys)),
        [row[key] for key in keys])


def migrate_conn(conn) -> bool:
    if _ms_has_table(conn, TABLE_PAYMENT):
        existing = _columns(conn, TABLE_PAYMENT)
        for column, ddl_type in NEW_COLUMNS:
            if column not in existing:
                conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                             % (TABLE_PAYMENT, column, ddl_type))
        for statement in NEW_INDEXES:
            conn.execute(statement)
    _seed_catalog(conn)
    return True


def migrate(db_path, skip_backup=False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v616] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v616] 开始: 共享服务第二个域 Adapter（付款队列）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v616] 迁移提交完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    _seed_catalog(conn)
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems = []
        if _ms_has_table(conn, TABLE_PAYMENT):
            cols = _columns(conn, TABLE_PAYMENT)
            for column, _type in NEW_COLUMNS:
                if column not in cols:
                    problems.append('expense_payments 缺列: %s' % column)
        if _ms_has_table(conn, CATALOG_TABLE):
            row = conn.execute(
                'SELECT request_mode, source_object_type FROM service_catalog_items '
                'WHERE tenant_id=? AND code=?',
                (TENANT_ID, EXPENSE_PAYMENT_CATALOG['code'])).fetchone()
            if not row:
                problems.append('缺目录项种子: EXPENSE_PAYMENT')
            elif row[0] != 'business_document' or row[1] != 'expense_payment':
                problems.append('目录项 EXPENSE_PAYMENT 模式/源对象不正确')
        if problems:
            print('[v616 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v616 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v616 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _ms_has_table(conn, CATALOG_TABLE):
            conn.execute(
                'DELETE FROM service_catalog_items WHERE tenant_id=? AND code=?',
                (TENANT_ID, EXPENSE_PAYMENT_CATALOG['code']))
        conn.commit()
        print('[v616 rollback] 完成（facet 列向前兼容保留）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
