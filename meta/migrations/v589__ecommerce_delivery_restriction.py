# -*- coding: utf-8 -*-
"""v589 — B2C 电商 P1：delivery_restriction（停发区域/承运商不可用配置）。

依据: docs/specs/spec-b2c-ecommerce-module-scope-2026-12-15.md §2.7 / §11.2–11.4
内容:
  · 1 张表 DDL（与 meta/schemas/generated_schema.sql 逐字一致）+ 索引
  · 3 组 locked 枚举 + 4 个权限码（幂等判重）
  · B2C 审单/拆合/赠品种子规则（复用 order_processing_rules）
  · migrate/migrate_conn/verify/rollback
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    index_sqls as _ms_index_sqls,
    object_names as _ms_object_names,
    sqlite_table_sql_file as _ms_table_sql_file,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    trigger_exists as _ms_trigger_exists,
)

TENANT_ID = 1
PERMISSION_TABLE = 'permissions'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

TABLE_SQLS = (
    """
    CREATE TABLE IF NOT EXISTS delivery_restrictions (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        name VARCHAR(100) NOT NULL,
        restriction_type VARCHAR(20) NOT NULL DEFAULT 'stop_ship' CHECK (restriction_type IN ('stop_ship', 'delay_ship', 'carrier_unavailable')),
        region_code VARCHAR(32),
        region_level VARCHAR(16) CHECK (region_level IN ('province', 'city', 'district', 'zip')),
        region_name VARCHAR(100),
        carrier_id INTEGER,
        service_code VARCHAR(32),
        valid_from DATETIME NOT NULL,
        valid_to DATETIME,
        reason VARCHAR(200) NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'cancelled')),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (carrier_id) REFERENCES carriers(id)
    )
    """,
)

INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_restriction_key '
    'ON delivery_restrictions(tenant_id, name, restriction_type, valid_from)',
    'CREATE INDEX IF NOT EXISTS idx_delivery_restrictions_carrier_id '
    'ON delivery_restrictions(carrier_id)',
    'CREATE INDEX IF NOT EXISTS idx_dr_region '
    'ON delivery_restrictions(region_code, status, valid_from, valid_to)',
    'CREATE INDEX IF NOT EXISTS idx_dr_carrier '
    'ON delivery_restrictions(carrier_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_delivery_restrictions_tenant '
    'ON delivery_restrictions(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_delivery_restrictions_uid '
    'ON delivery_restrictions(uid)',
)

NEW_ENUMS = (
    ('delivery_restriction_type', '停发限制类型', 'locked', (
        ('stop_ship', '停发', 'STOP_SHIP'),
        ('delay_ship', '延迟发货', 'DELAY_SHIP'),
        ('carrier_unavailable', '承运商不可用', 'CARRIER_UNAVAILABLE'),
    )),
    ('delivery_region_level', '停发区域层级', 'locked', (
        ('province', '省', 'PROVINCE'), ('city', '市', 'CITY'),
        ('district', '区县', 'DISTRICT'), ('zip', '邮编', 'ZIP'),
    )),
    ('delivery_restriction_status', '停发配置状态', 'locked', (
        ('active', '生效', 'ACTIVE'), ('cancelled', '已取消', 'CANCELLED'),
    )),
)

PERMISSION_SEED = (
    ('delivery_restriction:read', '停发配置 查看', 'delivery_restriction'),
    ('delivery_restriction:create', '停发配置 创建', 'delivery_restriction'),
    ('delivery_restriction:update', '停发配置 更新', 'delivery_restriction'),
    ('delivery_restriction:cancel', '停发配置 取消', 'delivery_restriction'),
)

#: B2C 审单/拆合/赠品种子规则（复用全渠道 order_processing_rules，不建第二规则表）
#: (rule_key, name, rule_type, priority, condition, action, is_enabled)
B2C_RULES = (
    ('B2C_HOLD_STOP_SHIP', 'B2C 停发区域挂起', 'review', 10,
     {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'},
              {'field': 'is_stop_ship_region', 'op': 'eq', 'value': True}]},
     {'type': 'hold_order', 'params': {
         'reason_code': 'STOP_SHIP_REGION',
         'task_kind': 'channel_order_exception'}}, 1),
    ('B2C_HOLD_UNPAID', 'B2C 未支付挂起', 'review', 20,
     {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'},
              {'field': 'payment_status', 'op': 'ne', 'value': 'paid'}]},
     {'type': 'hold_order', 'params': {
         'reason_code': 'PAYMENT_NOT_PAID',
         'task_kind': 'channel_order_exception'}}, 1),
    ('B2C_HOLD_PRE_SALE', 'B2C 预售窗口前挂起', 'review', 15,
     {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'},
              {'field': 'is_pre_sale', 'op': 'eq', 'value': True},
              {'field': 'promised_ship_hours', 'op': 'gt', 'value': 0}]},
     {'type': 'hold_order', 'params': {
         'reason_code': 'PRESALE_HOLD',
         'task_kind': 'channel_order_exception'}}, 1),
    ('B2C_AUTO_CONFIRM', 'B2C 默认自动确认', 'review', 100,
     {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
     {'type': 'auto_confirm', 'params': {}}, 1),
    ('B2C_SPLIT_DEFAULT', 'B2C 默认拆仓', 'split_merge', 100,
     {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
     {'type': 'split_order', 'params': {'mode': 'first_fit'}}, 1),
    ('B2C_GIFT_DEFAULT', 'B2C 赠品匹配（默认关闭，按店铺启用）', 'gift', 100,
     {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
     {'type': 'add_gift_line', 'params': {
         'gift_item_id': 0, 'qty': 1,
         'condition_ref': 'B2C_GIFT_DEFAULT'}}, 0),
)

REQUIRED_COLUMNS = {
    'delivery_restrictions': (
        'id', 'name', 'restriction_type', 'region_code', 'region_level',
        'region_name', 'carrier_id', 'service_code', 'valid_from', 'valid_to',
        'reason', 'status', 'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
}
REQUIRED_INDEXES = {
    'delivery_restrictions': (
        'idx_delivery_restrictions_carrier_id', 'idx_dr_region',
        'idx_dr_carrier',
    ),
}
TABLES = tuple(REQUIRED_COLUMNS.keys())


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _columns(conn, table):
    return _ms_table_columns(conn, table)


def _indexes(conn, table):
    return _ms_index_names(conn, table)


def _seed_rules(conn):
    if not _has_table(conn, 'order_processing_rules'):
        return 0
    cols = set(_columns(conn, 'order_processing_rules'))
    inserted = 0
    for rule_key, name, rule_type, priority, condition, action, enabled in \
            B2C_RULES:
        if conn.execute(
                'SELECT 1 FROM order_processing_rules WHERE tenant_id = ? '
                'AND rule_key = ?', (TENANT_ID, rule_key)).fetchone():
            continue
        row = {
            'rule_key': rule_key, 'name': name, 'rule_type': rule_type,
            'channel': 'ecommerce', 'shop_id': None, 'priority': priority,
            'condition': json.dumps(condition, ensure_ascii=False),
            'action': json.dumps(action, ensure_ascii=False),
            'is_stop_on_match': 1, 'valid_from': None, 'valid_to': None,
            'is_enabled': enabled, 'version': 1,
            'description': 'v589 B2C 审单/拆合/赠品种子规则',
            'created_at': '2026-12-15 00:00:00',
            'updated_at': '2026-12-15 00:00:00', 'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO order_processing_rules (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def migrate_conn(conn):
    for sql in TABLE_SQLS:
        conn.execute(sql.strip())
    for sql in INDEX_SQLS:
        conn.execute(sql)
    if _has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, enum_name, mutability, values in NEW_ENUMS:
            if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                                (enum_type_id,)).fetchone():
                conn.execute(
                    'INSERT INTO %s (id, name, category, mutability, '
                    'dimension_schema, description, created_at) '
                    "VALUES (?, ?, 'business', ?, NULL, ?, CURRENT_TIMESTAMP)"
                    % ENUM_TYPE_TABLE,
                    (enum_type_id, enum_name, mutability, enum_name))
            row = conn.execute(
                'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
                % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
            order = int(row[0] or 0)
            for code, name, name_en in values:
                if conn.execute(
                        'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                        % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                    continue
                order += 1
                conn.execute(
                    'INSERT INTO %s (enum_type_id, code, name, name_en, '
                    'sort_order, is_active, is_system, created_at) '
                    "VALUES (?, ?, ?, ?, ?, 1, 0, CURRENT_TIMESTAMP)"
                    % ENUM_VALUE_TABLE,
                    (enum_type_id, code, name, name_en, order))
    if _has_table(conn, PERMISSION_TABLE):
        cols = set(_columns(conn, PERMISSION_TABLE))
        for code, name, resource_type in PERMISSION_SEED:
            if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                            (code,)).fetchone():
                continue
            values = {'code': code, 'name': name,
                      'resource_type': resource_type,
                      'action': code.split(':', 1)[1]}
            insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                           if c in cols]
            conn.execute(
                'INSERT INTO %s (%s) VALUES (%s)'
                % (PERMISSION_TABLE, ', '.join(insert_cols),
                   ', '.join('?' for _ in insert_cols)),
                [values[c] for c in insert_cols])
    _seed_rules(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v589] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v589] 开始: B2C 电商 P1 停发配置（1 表/3 枚举/4 权限）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v589] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    for table, columns in REQUIRED_COLUMNS.items():
        if not _has_table(conn, table):
            problems.append('缺表 %s' % table)
            continue
        existing = set(_columns(conn, table))
        missing = [c for c in columns if c not in existing]
        if missing:
            problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
        indexes = set(_indexes(conn, table))
        missing_idx = [name for name in REQUIRED_INDEXES.get(table, ())
                       if name not in indexes]
        if missing_idx:
            problems.append('%s 缺索引: %s' % (table, ', '.join(missing_idx)))
    if _has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _, _, values in NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                (enum_type_id,)).fetchall()}
            if codes != {value[0] for value in values}:
                problems.append('枚举 %s 值集漂移' % enum_type_id)
    if _has_table(conn, PERMISSION_TABLE):
        for code, _, _ in PERMISSION_SEED:
            if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                % PERMISSION_TABLE, (code,)).fetchone():
                problems.append('缺权限码: %s' % code)
    if _has_table(conn, 'order_processing_rules'):
        for rule_key, _, _, _, _, _, _ in B2C_RULES:
            if not conn.execute(
                    'SELECT 1 FROM order_processing_rules WHERE tenant_id = ? '
                    'AND rule_key = ?', (TENANT_ID, rule_key)).fetchone():
                problems.append('缺种子规则: %s' % rule_key)
    if problems:
        print('[v589 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v589 verify] OK: 1 张表 / 3 组枚举 / 4 权限码')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v589 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for table in reversed(TABLES):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        if _has_table(conn, 'order_processing_rules'):
            for rule_key, _, _, _, _, _, _ in B2C_RULES:
                conn.execute(
                    'DELETE FROM order_processing_rules WHERE tenant_id = ? '
                    'AND rule_key = ?', (TENANT_ID, rule_key))
        if _has_table(conn, PERMISSION_TABLE):
            for code, _, _ in PERMISSION_SEED:
                conn.execute('DELETE FROM %s WHERE code=?' % PERMISSION_TABLE,
                             (code,))
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?'
                             % ENUM_VALUE_TABLE, (enum_type_id,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
        conn.commit()
        print('[v589 rollback] 已回滚 1 张表 / 3 组枚举 / 4 权限码')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


TABLE_SQLS = _ms_ddl(TABLE_SQLS)


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
