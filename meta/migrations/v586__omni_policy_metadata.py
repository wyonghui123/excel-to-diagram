# -*- coding: utf-8 -*-
"""v586 — 全渠道 O1 元数据：门店履约档案 / 库存策略 / 规则配置 / 规则命中日志。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §0.3 / §2.2–2.4 / §11.2 / §11.3

内容:
  · 4 张表（DDL 与 meta/schemas/generated_schema.sql 逐字一致）:
      location_fulfillment_profiles / inventory_policies /
      order_processing_rules / rule_hit_logs
  · 索引（唯一键由生成器补 tenant_id 前导）
  · rule_hit_logs 只追加触发器（BEFORE UPDATE / DELETE 拦截）
  · 6 组 locked 枚举种子（YAML enum_values ↔ 种子 ↔ DDL CHECK 三处一致）
  · 17 个权限码种子

幂等: CREATE ... IF NOT EXISTS；枚举/权限按已有主键/编码判重跳过。
"""
from __future__ import annotations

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
    CREATE TABLE IF NOT EXISTS location_fulfillment_profiles (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        org_id INTEGER NOT NULL,
        location_id INTEGER NOT NULL,
        ownership_type VARCHAR(16) NOT NULL DEFAULT 'direct' CHECK (ownership_type IN ('direct', 'franchise', 'consignment', 'agency')),
        share_policy VARCHAR(16) NOT NULL DEFAULT 'excluded' CHECK (share_policy IN ('shared', 'excluded', 'display_only')),
        status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'disabled')),
        pause_reason VARCHAR(200),
        is_ship_from_store_enabled INTEGER NOT NULL DEFAULT 0,
        is_bopis_enabled INTEGER NOT NULL DEFAULT 0,
        is_curbside_enabled INTEGER NOT NULL DEFAULT 0,
        is_instant_delivery_enabled INTEGER NOT NULL DEFAULT 0,
        is_return_center_enabled INTEGER NOT NULL DEFAULT 0,
        is_exchange_receive_enabled INTEGER NOT NULL DEFAULT 0,
        cutoff_time VARCHAR(8),
        handling_time_minutes INTEGER NOT NULL DEFAULT 60,
        daily_capacity_qty INTEGER,
        max_open_orders INTEGER,
        default_display_lock_qty REAL NOT NULL DEFAULT 0,
        default_safety_buffer_qty REAL NOT NULL DEFAULT 0,
        return_to_location_id INTEGER,
        return_address_id INTEGER,
        default_carrier_id INTEGER,
        priority INTEGER NOT NULL DEFAULT 100,
        effective_from DATETIME NOT NULL,
        effective_to DATETIME,
        remark VARCHAR(500),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (location_id) REFERENCES locations(id),
        FOREIGN KEY (org_id) REFERENCES orgs(id),
        FOREIGN KEY (return_to_location_id) REFERENCES locations(id),
        FOREIGN KEY (return_address_id) REFERENCES addresses(id),
        FOREIGN KEY (default_carrier_id) REFERENCES carriers(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS inventory_policies (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        policy_name VARCHAR(100) NOT NULL,
        channel VARCHAR(20) NOT NULL DEFAULT 'all' CHECK (channel IN ('all', 'b2b', 'retail', 'ecommerce')),
        location_id INTEGER,
        location_group_id INTEGER,
        item_id INTEGER,
        category_id INTEGER,
        priority INTEGER NOT NULL DEFAULT 100,
        valid_from DATETIME NOT NULL,
        valid_to DATETIME,
        is_enabled INTEGER NOT NULL DEFAULT 1,
        display_lock_qty REAL,
        display_lock_ratio REAL,
        safety_buffer_qty REAL,
        safety_buffer_ratio REAL,
        safety_buffer_days REAL,
        sellable_ratio REAL,
        sync_buffer_qty REAL NOT NULL DEFAULT 0,
        off_shelf_threshold_qty REAL,
        soft_lock_ttl_minutes INTEGER NOT NULL DEFAULT 30,
        is_offline_priority INTEGER NOT NULL DEFAULT 1,
        allocation_rule_id INTEGER,
        description VARCHAR(500),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (location_id) REFERENCES locations(id),
        FOREIGN KEY (item_id) REFERENCES items(id),
        FOREIGN KEY (category_id) REFERENCES item_groups(id),
        FOREIGN KEY (allocation_rule_id) REFERENCES inventory_allocation_rules(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS order_processing_rules (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        rule_key VARCHAR(64) NOT NULL,
        name VARCHAR(100) NOT NULL,
        rule_type VARCHAR(24) NOT NULL CHECK (rule_type IN ('review', 'route', 'split_merge', 'gift', 'after_sale', 'redispatch', 'settlement', 'member_earn')),
        channel VARCHAR(20) NOT NULL DEFAULT 'all' CHECK (channel IN ('all', 'b2b', 'retail', 'ecommerce')),
        shop_id INTEGER,
        priority INTEGER NOT NULL DEFAULT 100,
        condition TEXT NOT NULL,
        action TEXT NOT NULL,
        is_stop_on_match INTEGER NOT NULL DEFAULT 0,
        valid_from DATETIME,
        valid_to DATETIME,
        is_enabled INTEGER NOT NULL DEFAULT 1,
        version INTEGER NOT NULL DEFAULT 1,
        description VARCHAR(500),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rule_hit_logs (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        rule_id INTEGER,
        rule_version INTEGER,
        rule_type VARCHAR(24) NOT NULL CHECK (rule_type IN ('review', 'route', 'split_merge', 'gift', 'after_sale', 'redispatch', 'settlement', 'member_earn')),
        biz_object_type VARCHAR(32) NOT NULL,
        biz_object_id INTEGER NOT NULL,
        biz_line_id INTEGER,
        trace_key VARCHAR(128) NOT NULL,
        is_matched INTEGER NOT NULL DEFAULT 0,
        outcome VARCHAR(16) NOT NULL CHECK (outcome IN ('applied', 'fallback', 'blocked', 'skipped')),
        action_result TEXT,
        decided_at DATETIME NOT NULL,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40)
    )
    """,
)

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_location_fulfillment_profiles_org_id ON location_fulfillment_profiles(org_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_lfp_location ON location_fulfillment_profiles(tenant_id, location_id)',
    'CREATE INDEX IF NOT EXISTS idx_lfp_org_status ON location_fulfillment_profiles(org_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_lfp_share ON location_fulfillment_profiles(share_policy, status)',
    'CREATE INDEX IF NOT EXISTS idx_location_fulfillment_profiles_tenant ON location_fulfillment_profiles(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_location_fulfillment_profiles_uid ON location_fulfillment_profiles(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_inventory_policy_name ON inventory_policies(tenant_id, policy_name)',
    'CREATE INDEX IF NOT EXISTS idx_inventory_policies_location_id ON inventory_policies(location_id)',
    'CREATE INDEX IF NOT EXISTS idx_inventory_policies_item_id ON inventory_policies(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_ip_scope ON inventory_policies(channel, item_id, category_id, location_id, location_group_id)',
    'CREATE INDEX IF NOT EXISTS idx_ip_enabled_valid ON inventory_policies(is_enabled, valid_from, valid_to)',
    'CREATE INDEX IF NOT EXISTS idx_ip_priority ON inventory_policies(priority, id)',
    'CREATE INDEX IF NOT EXISTS idx_inventory_policies_tenant ON inventory_policies(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_inventory_policies_uid ON inventory_policies(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_opr_key ON order_processing_rules(tenant_id, rule_key)',
    'CREATE INDEX IF NOT EXISTS idx_opr_match ON order_processing_rules(rule_type, channel, is_enabled, priority)',
    'CREATE INDEX IF NOT EXISTS idx_order_processing_rules_tenant ON order_processing_rules(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_order_processing_rules_uid ON order_processing_rules(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_rule_hit_trace ON rule_hit_logs(tenant_id, trace_key, rule_id, rule_version)',
    'CREATE INDEX IF NOT EXISTS idx_rule_hit_biz ON rule_hit_logs(biz_object_type, biz_object_id)',
    'CREATE INDEX IF NOT EXISTS idx_rule_hit_type_time ON rule_hit_logs(rule_type, decided_at)',
    'CREATE INDEX IF NOT EXISTS idx_rule_hit_logs_id ON rule_hit_logs(id)',
    'CREATE INDEX IF NOT EXISTS idx_rule_hit_logs_tenant ON rule_hit_logs(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_rule_hit_logs_uid ON rule_hit_logs(uid)',
)

#: rule_hit_logs append-only：拦截 UPDATE / DELETE
APPEND_ONLY_TRIGGERS = (
    (
        'trg_rule_hit_logs_no_update',
        """
        CREATE TRIGGER IF NOT EXISTS trg_rule_hit_logs_no_update
        BEFORE UPDATE ON rule_hit_logs
        BEGIN
            SELECT RAISE(ABORT, 'rule_hit_logs is append-only');
        END
        """,
    ),
    (
        'trg_rule_hit_logs_no_delete',
        """
        CREATE TRIGGER IF NOT EXISTS trg_rule_hit_logs_no_delete
        BEFORE DELETE ON rule_hit_logs
        BEGIN
            SELECT RAISE(ABORT, 'rule_hit_logs is append-only');
        END
        """,
    ),
)

TRIGGER_NAMES = tuple(name for name, _ in APPEND_ONLY_TRIGGERS)

#: 新增 locked 枚举（YAML enum_values ↔ 本种子 ↔ DDL CHECK 三处一致）
NEW_ENUMS = (
    ('location_fulfillment_profile_ownership_type', '门店履约档案经营归属', 'locked', (
        ('direct', '直营', 'DIRECT'),
        ('franchise', '加盟', 'FRANCHISE'),
        ('consignment', '寄售', 'CONSIGNMENT'),
        ('agency', '代理', 'AGENCY'),
    )),
    ('location_fulfillment_profile_share_policy', '门店共享库存策略', 'locked', (
        ('shared', '共享', 'SHARED'),
        ('excluded', '不共享', 'EXCLUDED'),
        ('display_only', '仅展示引流', 'DISPLAY_ONLY'),
    )),
    ('location_fulfillment_profile_status', '门店履约档案状态', 'locked', (
        ('active', '启用', 'ACTIVE'),
        ('paused', '暂停', 'PAUSED'),
        ('disabled', '停用', 'DISABLED'),
    )),
    ('omni_channel', '全渠道适用渠道', 'locked', (
        ('all', '全部渠道', 'ALL'),
        ('b2b', 'B2B', 'B2B'),
        ('retail', '零售门店', 'RETAIL'),
        ('ecommerce', '平台电商', 'ECOMMERCE'),
    )),
    ('order_processing_rule_type', '全渠道规则类型', 'locked', (
        ('review', '审单', 'REVIEW'),
        ('route', '路由', 'ROUTE'),
        ('split_merge', '拆合单', 'SPLIT_MERGE'),
        ('gift', '赠品', 'GIFT'),
        ('after_sale', '售后', 'AFTER_SALE'),
        ('redispatch', '超时重派', 'REDISPATCH'),
        ('settlement', '结算归属', 'SETTLEMENT'),
        ('member_earn', '会员成长', 'MEMBER_EARN'),
    )),
    ('rule_hit_log_outcome', '规则命中结果', 'locked', (
        ('applied', '已应用', 'APPLIED'),
        ('fallback', '兜底回落', 'FALLBACK'),
        ('blocked', '阻断', 'BLOCKED'),
        ('skipped', '跳过', 'SKIPPED'),
    )),
)

#: 权限播种：(code, name, resource_type)
PERMISSION_SEED = (
    ('location_fulfillment_profile:read', '查看门店履约档案', 'location_fulfillment_profile'),
    ('location_fulfillment_profile:create', '创建门店履约档案', 'location_fulfillment_profile'),
    ('location_fulfillment_profile:update', '修改门店履约档案', 'location_fulfillment_profile'),
    ('location_fulfillment_profile:delete', '删除门店履约档案', 'location_fulfillment_profile'),
    ('location_fulfillment_profile:pause', '暂停门店履约', 'location_fulfillment_profile'),
    ('location_fulfillment_profile:resume', '恢复门店履约', 'location_fulfillment_profile'),
    ('location_fulfillment_profile:disable', '停用门店履约档案', 'location_fulfillment_profile'),
    ('location_fulfillment_profile:enable', '启用门店履约档案', 'location_fulfillment_profile'),
    ('inventory_policy:read', '查看库存策略', 'inventory_policy'),
    ('inventory_policy:create', '创建库存策略', 'inventory_policy'),
    ('inventory_policy:update', '修改库存策略', 'inventory_policy'),
    ('inventory_policy:delete', '删除库存策略', 'inventory_policy'),
    ('order_processing_rule:read', '查看全渠道规则', 'order_processing_rule'),
    ('order_processing_rule:create', '创建全渠道规则', 'order_processing_rule'),
    ('order_processing_rule:update', '修改全渠道规则', 'order_processing_rule'),
    ('order_processing_rule:delete', '删除全渠道规则', 'order_processing_rule'),
    ('rule_hit_log:read', '查看规则命中日志', 'rule_hit_log'),
)

REQUIRED_COLUMNS = {
    'location_fulfillment_profiles': (
        'id', 'org_id', 'location_id', 'ownership_type', 'share_policy',
        'status', 'pause_reason', 'is_ship_from_store_enabled',
        'is_bopis_enabled', 'is_curbside_enabled',
        'is_instant_delivery_enabled', 'is_return_center_enabled',
        'is_exchange_receive_enabled', 'cutoff_time',
        'handling_time_minutes', 'daily_capacity_qty', 'max_open_orders',
        'default_display_lock_qty', 'default_safety_buffer_qty',
        'return_to_location_id', 'return_address_id', 'default_carrier_id',
        'priority', 'effective_from', 'effective_to', 'remark',
        'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    'inventory_policies': (
        'id', 'policy_name', 'channel', 'location_id', 'location_group_id',
        'item_id', 'category_id', 'priority', 'valid_from', 'valid_to',
        'is_enabled', 'display_lock_qty', 'display_lock_ratio',
        'safety_buffer_qty', 'safety_buffer_ratio', 'safety_buffer_days',
        'sellable_ratio', 'sync_buffer_qty', 'off_shelf_threshold_qty',
        'soft_lock_ttl_minutes', 'is_offline_priority', 'allocation_rule_id',
        'description', 'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    'order_processing_rules': (
        'id', 'rule_key', 'name', 'rule_type', 'channel', 'shop_id',
        'priority', 'condition', 'action', 'is_stop_on_match', 'valid_from',
        'valid_to', 'is_enabled', 'version', 'description', 'created_at',
        'updated_at', 'tenant_id', 'uid',
    ),
    'rule_hit_logs': (
        'id', 'rule_id', 'rule_version', 'rule_type', 'biz_object_type',
        'biz_object_id', 'biz_line_id', 'trace_key', 'is_matched', 'outcome',
        'action_result', 'decided_at', 'created_at', 'updated_at',
        'tenant_id', 'uid',
    ),
}

REQUIRED_INDEXES = {
    'location_fulfillment_profiles': (
        'uidx_lfp_location', 'idx_lfp_org_status', 'idx_lfp_share',
        'idx_location_fulfillment_profiles_tenant',
        'ux_location_fulfillment_profiles_uid',
    ),
    'inventory_policies': (
        'uq_inventory_policy_name',
        'idx_ip_scope', 'idx_ip_enabled_valid', 'idx_ip_priority',
        'idx_inventory_policies_tenant', 'ux_inventory_policies_uid',
    ),
    'order_processing_rules': (
        'uidx_opr_key', 'idx_opr_match', 'idx_order_processing_rules_tenant',
        'ux_order_processing_rules_uid',
    ),
    'rule_hit_logs': (
        'uidx_rule_hit_trace', 'idx_rule_hit_biz', 'idx_rule_hit_type_time',
        'idx_rule_hit_logs_id', 'idx_rule_hit_logs_tenant',
        'ux_rule_hit_logs_uid',
    ),
}

TABLES = tuple(REQUIRED_COLUMNS.keys())


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _column_names(conn, table):
    return _ms_table_columns(conn, table)


def _index_names(conn, table):
    return _ms_index_names(conn, table)


def _do_tables(conn):
    for sql in TABLE_SQLS:
        conn.execute(sql.strip())
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE 4 张（含 %d 条索引）' % len(INDEX_SQLS))


def _do_triggers(conn):
    for name, sql in APPEND_ONLY_TRIGGERS:
        conn.execute(sql.strip())
        print('  + TRIGGER %s' % name)


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE)
            and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在，跳过枚举播种')
        return
    for enum_type_id, enum_type_name, mutability, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', ?, NULL, ?, CURRENT_TIMESTAMP)"
                % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, mutability, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "CURRENT_TIMESTAMP)" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))
            print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] %s 不存在，跳过权限播种' % PERMISSION_TABLE)
        return
    columns = set(_column_names(conn, PERMISSION_TABLE))
    for code, name, resource_type in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限 %s' % code)
            continue
        values = {'code': code, 'name': name, 'resource_type': resource_type,
                  'action': code.split(':', 1)[1]}
        insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                       if c in columns]
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (PERMISSION_TABLE, ', '.join(insert_cols),
               ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        print('  + INSERT 权限 %s' % code)


def migrate_conn(conn):
    _do_tables(conn)
    _do_triggers(conn)
    _do_enums(conn)
    _do_permissions(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v586] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v586] 开始: 全渠道 O1 元数据（门店履约档案/库存策略/规则/命中日志）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v586] 迁移提交完成')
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
        existing = set(_column_names(conn, table))
        missing = [c for c in columns if c not in existing]
        if missing:
            problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
        indexes = set(_index_names(conn, table))
        missing_indexes = [name for name in REQUIRED_INDEXES.get(table, ())
                           if name not in indexes]
        if missing_indexes:
            problems.append('%s 缺索引: %s' % (table, ', '.join(missing_indexes)))
    for name in TRIGGER_NAMES:
        if not _ms_trigger_exists(conn, name):
            problems.append('缺触发器 %s' % name)
    if _has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _, _, values in NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                (enum_type_id,)).fetchall()}
            expected = {value[0] for value in values}
            if codes != expected:
                problems.append('枚举 %s 值集漂移' % enum_type_id)
    if _has_table(conn, PERMISSION_TABLE):
        for code, _, _ in PERMISSION_SEED:
            if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                % PERMISSION_TABLE, (code,)).fetchone():
                problems.append('缺权限码: %s' % code)
    if problems:
        print('[v586 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v586 verify] OK: 4 张表 / 2 只追加触发器 / 6 组枚举 / 17 权限码')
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


def rollback_conn(conn):
    if not getattr(conn, 'is_pg_shim', False):
        for name in TRIGGER_NAMES:
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
    for table in reversed(TABLES):
        conn.execute('DROP TABLE IF EXISTS %s' % table)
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
    return True


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v586 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v586 rollback] 已回滚 4 张表 / 触发器 / 6 组枚举 / 17 权限码')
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
