# -*- coding: utf-8 -*-
"""v587 — B2C 电商 P0 元数据：channel_shop / channel_inbound_event / channel_order_raw / channel_order_ext / channel_listing。

依据: docs/specs/spec-b2c-ecommerce-module-scope-2026-12-15.md §2.2–2.6 / §11.2–11.4
内容:
  · 5 张表 DDL（与 meta/schemas/generated_schema.sql 逐字一致）+ 索引
  · raw 版本行 append-only 触发器（核心列不可改 / 不可删）；event payload 只读触发器
  · 12 组 locked 枚举 + 20 个权限码（幂等判重）
  · migrate/migrate_conn/verify/rollback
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
    CREATE TABLE IF NOT EXISTS channel_shops (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        channel_code VARCHAR(32) NOT NULL CHECK (channel_code IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
        shop_name VARCHAR(100) NOT NULL,
        external_shop_id VARCHAR(64) NOT NULL,
        auth_type VARCHAR(20) NOT NULL DEFAULT 'self_developed' CHECK (auth_type IN ('self_developed', 'isv')),
        connection_id INTEGER,
        token_expires_at DATETIME,
        token_refreshed_at DATETIME,
        auth_token_ref VARCHAR(255),
        default_location_id INTEGER,
        default_return_location_id INTEGER,
        return_address_id INTEGER,
        waybill_account_ref VARCHAR(128),
        settlement_account_ref VARCHAR(128),
        status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'expired', 'disabled')),
        status_mapping TEXT,
        sync_config TEXT,
        remark VARCHAR(500),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (default_location_id) REFERENCES locations(id),
        FOREIGN KEY (default_return_location_id) REFERENCES locations(id),
        FOREIGN KEY (return_address_id) REFERENCES addresses(id),
        FOREIGN KEY (connection_id) REFERENCES integration_connection(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS channel_inbound_events (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        shop_id INTEGER NOT NULL,
        event_type VARCHAR(32) NOT NULL CHECK (event_type IN ('order_push', 'order_update', 'order_cancel_push', 'after_sale_push', 'refund_push', 'waybill_push', 'shipment_push', 'platform_message', 'auth_event')),
        external_event_id VARCHAR(128) NOT NULL,
        payload_hash VARCHAR(64) NOT NULL,
        payload TEXT NOT NULL,
        occurred_at DATETIME,
        status VARCHAR(16) NOT NULL DEFAULT 'received' CHECK (status IN ('received', 'processing', 'processed', 'failed', 'ignored')),
        retry_count INTEGER NOT NULL DEFAULT 0,
        error_message VARCHAR(500),
        received_at DATETIME NOT NULL,
        processed_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (shop_id) REFERENCES channel_shops(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS channel_order_raws (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        shop_id INTEGER NOT NULL,
        raw_type VARCHAR(16) NOT NULL DEFAULT 'order' CHECK (raw_type IN ('order', 'refund')),
        external_order_no VARCHAR(64) NOT NULL,
        external_status VARCHAR(64),
        raw_payload TEXT NOT NULL,
        raw_payload_hash VARCHAR(64) NOT NULL,
        raw_payload_version INTEGER NOT NULL DEFAULT 1,
        parse_status VARCHAR(16) NOT NULL DEFAULT 'received' CHECK (parse_status IN ('received', 'parsed', 'mapped', 'rejected', 'ignored', 'superseded')),
        sales_order_id INTEGER,
        error_code VARCHAR(64),
        error_message VARCHAR(500),
        retry_count INTEGER NOT NULL DEFAULT 0,
        fetch_batch_no VARCHAR(64),
        fetched_at DATETIME NOT NULL,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (shop_id) REFERENCES channel_shops(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS channel_order_exts (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        sales_order_id INTEGER NOT NULL,
        shop_id INTEGER NOT NULL,
        external_order_no VARCHAR(64) NOT NULL,
        raw_order_id INTEGER,
        external_status VARCHAR(64),
        external_status_updated_at DATETIME,
        buyer_id VARCHAR(64),
        buyer_nickname VARCHAR(100),
        buyer_message VARCHAR(500),
        seller_flag VARCHAR(32),
        remark VARCHAR(500),
        promised_ship_at DATETIME,
        is_pre_sale INTEGER NOT NULL DEFAULT 0,
        pre_sale_ship_at DATETIME,
        ship_deadline_at DATETIME,
        platform_discount_amount REAL,
        platform_commission_amount REAL,
        platform_fee_summary TEXT,
        invoice_info TEXT,
        address_cipher_ref VARCHAR(255),
        receiver_name_mask VARCHAR(50),
        receiver_phone_mask VARCHAR(32),
        receiver_address_mask VARCHAR(255),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (sales_order_id) REFERENCES sales_orders(id),
        FOREIGN KEY (shop_id) REFERENCES channel_shops(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS channel_listings (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        shop_id INTEGER NOT NULL,
        item_id INTEGER NOT NULL,
        uom_id INTEGER,
        external_spu_id VARCHAR(64),
        external_sku_id VARCHAR(64) NOT NULL,
        platform_title VARCHAR(200),
        platform_price REAL,
        platform_category_ref VARCHAR(128),
        platform_images TEXT,
        publish_status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (publish_status IN ('draft', 'listed', 'delisted', 'rejected', 'blocked')),
        mapping_status VARCHAR(16) NOT NULL DEFAULT 'mapped' CHECK (mapping_status IN ('mapped', 'conflict', 'disabled')),
        price_sync_mode VARCHAR(20) NOT NULL DEFAULT 'manual' CHECK (price_sync_mode IN ('manual', 'follow_rate_table', 'ratio')),
        price_ratio REAL,
        stock_sync_mode VARCHAR(20) NOT NULL DEFAULT 'shared_atp' CHECK (stock_sync_mode IN ('shared_atp', 'manual', 'fixed_virtual')),
        virtual_stock_qty REAL NOT NULL DEFAULT 0,
        fixed_virtual_approval_id INTEGER,
        is_stock_sync_enabled INTEGER NOT NULL DEFAULT 1,
        safety_stock_buffer REAL NOT NULL DEFAULT 0,
        off_shelf_threshold REAL,
        sync_status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('pending', 'synced', 'failed', 'blocked')),
        last_synced_price REAL,
        last_synced_qty REAL,
        last_sync_at DATETIME,
        last_error VARCHAR(500),
        remark VARCHAR(500),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (shop_id) REFERENCES channel_shops(id),
        FOREIGN KEY (item_id) REFERENCES items(id),
        FOREIGN KEY (uom_id) REFERENCES uoms(id)
    )
    """,
)

INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_cs_shop ON channel_shops(tenant_id, channel_code, external_shop_id)',
    'CREATE INDEX IF NOT EXISTS idx_cs_status ON channel_shops(status)',
    'CREATE INDEX IF NOT EXISTS idx_cs_connection ON channel_shops(connection_id)',
    'CREATE INDEX IF NOT EXISTS idx_channel_shops_tenant ON channel_shops(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_shops_uid ON channel_shops(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_cie_event ON channel_inbound_events(tenant_id, shop_id, external_event_id)',
    'CREATE INDEX IF NOT EXISTS idx_cie_status ON channel_inbound_events(status, received_at)',
    'CREATE INDEX IF NOT EXISTS idx_cie_type ON channel_inbound_events(event_type)',
    'CREATE INDEX IF NOT EXISTS idx_channel_inbound_events_tenant ON channel_inbound_events(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_inbound_events_uid ON channel_inbound_events(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_cor_key ON channel_order_raws(tenant_id, shop_id, raw_type, external_order_no, raw_payload_version)',
    'CREATE INDEX IF NOT EXISTS idx_cor_latest ON channel_order_raws(raw_type, shop_id, external_order_no, raw_payload_version)',
    'CREATE INDEX IF NOT EXISTS idx_cor_parse ON channel_order_raws(parse_status, fetched_at)',
    'CREATE INDEX IF NOT EXISTS idx_cor_sales_order ON channel_order_raws(sales_order_id)',
    'CREATE INDEX IF NOT EXISTS idx_cor_batch ON channel_order_raws(fetch_batch_no)',
    'CREATE INDEX IF NOT EXISTS idx_channel_order_raws_tenant ON channel_order_raws(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_order_raws_uid ON channel_order_raws(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_coe_order ON channel_order_exts(tenant_id, sales_order_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_coe_ext ON channel_order_exts(tenant_id, shop_id, external_order_no)',
    'CREATE INDEX IF NOT EXISTS idx_coe_deadline ON channel_order_exts(ship_deadline_at)',
    'CREATE INDEX IF NOT EXISTS idx_coe_shop_status ON channel_order_exts(shop_id, external_status)',
    'CREATE INDEX IF NOT EXISTS idx_channel_order_exts_tenant ON channel_order_exts(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_order_exts_uid ON channel_order_exts(uid)',
    'CREATE INDEX IF NOT EXISTS idx_channel_listings_item_id ON channel_listings(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_channel_listings_uom_id ON channel_listings(uom_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_cl_item ON channel_listings(tenant_id, shop_id, item_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_cl_sku ON channel_listings(tenant_id, shop_id, external_sku_id)',
    'CREATE INDEX IF NOT EXISTS idx_cl_sync ON channel_listings(sync_status, last_sync_at)',
    'CREATE INDEX IF NOT EXISTS idx_cl_mapping ON channel_listings(shop_id, mapping_status)',
    'CREATE INDEX IF NOT EXISTS idx_channel_listings_tenant ON channel_listings(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_listings_uid ON channel_listings(uid)',
)

TRIGGERS = (
    ('trg_channel_order_raw_no_core_update', """
        CREATE TRIGGER IF NOT EXISTS trg_channel_order_raw_no_core_update
        BEFORE UPDATE OF shop_id, raw_type, external_order_no, raw_payload,
            raw_payload_hash, raw_payload_version ON channel_order_raws
        BEGIN
            SELECT RAISE(ABORT, 'channel_order_raws core evidence is immutable');
        END
    """),
    ('trg_channel_order_raw_no_delete', """
        CREATE TRIGGER IF NOT EXISTS trg_channel_order_raw_no_delete
        BEFORE DELETE ON channel_order_raws
        BEGIN
            SELECT RAISE(ABORT, 'channel_order_raws is append-only evidence');
        END
    """),
    ('trg_channel_event_payload_no_update', """
        CREATE TRIGGER IF NOT EXISTS trg_channel_event_payload_no_update
        BEFORE UPDATE OF shop_id, event_type, external_event_id, payload,
            payload_hash ON channel_inbound_events
        BEGIN
            SELECT RAISE(ABORT, 'channel_inbound_events envelope is immutable');
        END
    """),
)
TRIGGER_NAMES = tuple(name for name, _ in TRIGGERS)

NEW_ENUMS = (
    ('channel_code', '渠道编码（共享超集）', 'locked', (
        ('global', '全局', 'GLOBAL'), ('pos', '门店 POS', 'POS'),
        ('web', 'Web', 'WEB'), ('miniprogram', '小程序', 'MINIPROGRAM'),
        ('taobao', '淘宝', 'TAOBAO'), ('tmall', '天猫', 'TMALL'),
        ('jd', '京东', 'JD'), ('douyin', '抖音', 'DOUYIN'),
        ('pdd', '拼多多', 'PDD'), ('wechat_shop', '微信小店', 'WECHAT_SHOP'),
        ('xhs', '小红书', 'XHS'), ('kuaishou', '快手', 'KUAISHOU'),
        ('dewu', '得物', 'DEWU'),
    )),
    ('channel_shop_status', '渠道店铺状态', 'locked', (
        ('draft', '草稿', 'DRAFT'), ('active', '启用', 'ACTIVE'),
        ('expired', '授权过期', 'EXPIRED'), ('disabled', '停用', 'DISABLED'),
    )),
    ('channel_auth_type', '渠道接入资质', 'locked', (
        ('self_developed', '自研应用', 'SELF_DEVELOPED'),
        ('isv', '服务商授权', 'ISV'),
    )),
    ('channel_inbound_event_type', '渠道入站事件类型', 'locked', (
        ('order_push', '订单推送', 'ORDER_PUSH'),
        ('order_update', '订单更新', 'ORDER_UPDATE'),
        ('order_cancel_push', '订单取消推送', 'ORDER_CANCEL_PUSH'),
        ('after_sale_push', '售后推送', 'AFTER_SALE_PUSH'),
        ('refund_push', '退款推送', 'REFUND_PUSH'),
        ('waybill_push', '面单推送', 'WAYBILL_PUSH'),
        ('shipment_push', '发货推送', 'SHIPMENT_PUSH'),
        ('platform_message', '平台消息', 'PLATFORM_MESSAGE'),
        ('auth_event', '授权事件', 'AUTH_EVENT'),
    )),
    ('channel_inbound_event_status', '渠道入站事件状态', 'locked', (
        ('received', '已接收', 'RECEIVED'),
        ('processing', '处理中', 'PROCESSING'),
        ('processed', '已处理', 'PROCESSED'),
        ('failed', '失败', 'FAILED'),
        ('ignored', '已忽略', 'IGNORED'),
    )),
    ('channel_order_raw_type', '渠道原始单类型', 'locked', (
        ('order', '平台订单', 'ORDER'), ('refund', '平台退款单', 'REFUND'),
    )),
    ('channel_order_raw_parse_status', '渠道原始单处理状态', 'locked', (
        ('received', '已接收', 'RECEIVED'), ('parsed', '已解析', 'PARSED'),
        ('mapped', '已映射', 'MAPPED'), ('rejected', '已拒绝', 'REJECTED'),
        ('ignored', '已忽略', 'IGNORED'),
        ('superseded', '已被新版本取代', 'SUPERSEDED'),
    )),
    ('channel_listing_publish_status', '渠道货品发布状态', 'locked', (
        ('draft', '草稿', 'DRAFT'), ('listed', '已上架', 'LISTED'),
        ('delisted', '已下架', 'DELISTED'),
        ('rejected', '审核拒绝', 'REJECTED'), ('blocked', '已阻断', 'BLOCKED'),
    )),
    ('channel_listing_mapping_status', '渠道货品映射状态', 'locked', (
        ('mapped', '已映射', 'MAPPED'),
        ('conflict', '映射冲突', 'CONFLICT'),
        ('disabled', '停用', 'DISABLED'),
    )),
    ('channel_listing_price_sync_mode', '渠道价格同步方式', 'locked', (
        ('manual', '人工', 'MANUAL'),
        ('follow_rate_table', '跟随价表', 'FOLLOW_RATE_TABLE'),
        ('ratio', '系数', 'RATIO'),
    )),
    ('channel_listing_stock_sync_mode', '渠道库存同步方式', 'locked', (
        ('shared_atp', '共享ATP', 'SHARED_ATP'), ('manual', '人工', 'MANUAL'),
        ('fixed_virtual', '固定虚拟库存', 'FIXED_VIRTUAL'),
    )),
    ('channel_listing_sync_status', '渠道货品同步状态', 'locked', (
        ('pending', '待同步', 'PENDING'), ('synced', '已同步', 'SYNCED'),
        ('failed', '同步失败', 'FAILED'), ('blocked', '已阻断', 'BLOCKED'),
    )),
)

PERMISSION_SEED = tuple(
    ('%s:%s' % (resource, action),
     '%s %s' % (label, action_label), resource)
    for resource, label in (
        ('channel_shop', '渠道店铺'),
        ('channel_inbound_event', '渠道入站事件'),
        ('channel_order_raw', '渠道原始单'),
        ('channel_order_ext', '渠道订单扩展'),
        ('channel_listing', '渠道货品映射'),
    )
    for action, action_label in (
        ('read', '查看'), ('create', '创建'),
        ('update', '更新'), ('delete', '删除'),
    )
)

REQUIRED_COLUMNS = {
    'channel_shops': (
        'id', 'channel_code', 'shop_name', 'external_shop_id', 'auth_type',
        'connection_id', 'token_expires_at', 'token_refreshed_at',
        'auth_token_ref', 'default_location_id', 'default_return_location_id',
        'return_address_id', 'waybill_account_ref', 'settlement_account_ref',
        'status', 'status_mapping', 'sync_config', 'remark',
        'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    'channel_inbound_events': (
        'id', 'shop_id', 'event_type', 'external_event_id', 'payload_hash',
        'payload', 'occurred_at', 'status', 'retry_count', 'error_message',
        'received_at', 'processed_at', 'created_at', 'updated_at',
        'tenant_id', 'uid',
    ),
    'channel_order_raws': (
        'id', 'shop_id', 'raw_type', 'external_order_no', 'external_status',
        'raw_payload', 'raw_payload_hash', 'raw_payload_version',
        'parse_status', 'sales_order_id', 'error_code', 'error_message',
        'retry_count', 'fetch_batch_no', 'fetched_at', 'created_at',
        'updated_at', 'tenant_id', 'uid',
    ),
    'channel_order_exts': (
        'id', 'sales_order_id', 'shop_id', 'external_order_no', 'raw_order_id',
        'external_status', 'external_status_updated_at', 'buyer_id',
        'buyer_nickname', 'buyer_message', 'seller_flag', 'remark',
        'promised_ship_at', 'is_pre_sale', 'pre_sale_ship_at',
        'ship_deadline_at', 'platform_discount_amount',
        'platform_commission_amount', 'platform_fee_summary', 'invoice_info',
        'address_cipher_ref', 'receiver_name_mask', 'receiver_phone_mask',
        'receiver_address_mask', 'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    'channel_listings': (
        'id', 'shop_id', 'item_id', 'uom_id', 'external_spu_id',
        'external_sku_id', 'platform_title', 'platform_price',
        'platform_category_ref', 'platform_images', 'publish_status',
        'mapping_status', 'price_sync_mode', 'price_ratio', 'stock_sync_mode',
        'virtual_stock_qty', 'fixed_virtual_approval_id',
        'is_stock_sync_enabled', 'safety_stock_buffer', 'off_shelf_threshold',
        'sync_status', 'last_synced_price', 'last_synced_qty', 'last_sync_at',
        'last_error', 'remark', 'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
}
REQUIRED_INDEXES = {
    'channel_shops': ('uidx_cs_shop', 'idx_cs_status', 'idx_cs_connection'),
    'channel_inbound_events': ('uidx_cie_event', 'idx_cie_status', 'idx_cie_type'),
    'channel_order_raws': (
        'uidx_cor_key', 'idx_cor_latest', 'idx_cor_parse', 'idx_cor_sales_order',
        'idx_cor_batch'),
    'channel_order_exts': (
        'uidx_coe_order', 'uidx_coe_ext', 'idx_coe_deadline',
        'idx_coe_shop_status'),
    'channel_listings': (
        'uidx_cl_item', 'uidx_cl_sku', 'idx_cl_sync', 'idx_cl_mapping'),
}
TABLES = tuple(REQUIRED_COLUMNS.keys())


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _columns(conn, table):
    return _ms_table_columns(conn, table)


def _indexes(conn, table):
    return _ms_index_names(conn, table)


def migrate_conn(conn):
    for sql in TABLE_SQLS:
        conn.execute(sql.strip())
    for sql in INDEX_SQLS:
        conn.execute(sql)
    for name, sql in TRIGGERS:
        conn.execute(sql.strip())
        print('  + TRIGGER %s' % name)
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
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v587] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v587] 开始: B2C 电商 P0 渠道元数据（5 表/12 枚举/20 权限/触发器）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v587] 迁移提交完成')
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
    for name in TRIGGER_NAMES:
        if not _ms_trigger_exists(conn, name):
            problems.append('缺触发器 %s' % name)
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
    if problems:
        print('[v587 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v587 verify] OK: 5 张表 / 3 触发器 / 12 组枚举 / 20 权限码')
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
        print('[v587 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v587 rollback] 已回滚 5 张表 / 触发器 / 12 组枚举 / 20 权限码')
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
