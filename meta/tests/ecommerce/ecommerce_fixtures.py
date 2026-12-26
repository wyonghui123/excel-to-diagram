# ALLOW_RAW_SQL: 电商 P0 测试夹具在内存库建最小依赖表并执行 v587 迁移
# -*- coding: utf-8 -*-
from __future__ import annotations

import io
from contextlib import redirect_stdout

from meta.migrations.v587__ecommerce_channel_metadata import migrate_conn
from meta.migrations.v589__ecommerce_delivery_restriction import (
    migrate_conn as migrate_delivery_restriction,
)
from meta.migrations.v592__ecommerce_after_sale_settlement import (
    migrate_conn as migrate_after_sale_settlement,
)
from meta.services.channel_shop_service import ChannelShopService
from meta.tests.shared.mocks import MemDataSource

SHOP_ID = 1
ITEM_ID = 900
LOCATION_ID = 7
ORG_ID = 1
CONNECTION_ID = 1

BASE_DDL = """
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT,
    dimension_schema TEXT, description TEXT, created_at TEXT
);
CREATE TABLE enum_values (
    enum_type_id TEXT NOT NULL, code TEXT NOT NULL, name TEXT, name_en TEXT,
    sort_order INTEGER, is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0,
    created_at TEXT, PRIMARY KEY (enum_type_id, code)
);
CREATE TABLE permissions (
    code TEXT PRIMARY KEY, name TEXT, resource_type TEXT, action TEXT
);
CREATE TABLE locations (
    id INTEGER PRIMARY KEY, org_id INTEGER, status VARCHAR(20) DEFAULT 'active',
    name VARCHAR(100)
);
CREATE TABLE addresses (
    id INTEGER PRIMARY KEY, line1 TEXT
);
CREATE TABLE integration_connection (
    id INTEGER PRIMARY KEY, name VARCHAR(100), enabled INTEGER DEFAULT 1
);
CREATE TABLE items (
    id INTEGER PRIMARY KEY, code VARCHAR(50), name VARCHAR(100),
    base_uom INTEGER DEFAULT 3
);
CREATE TABLE uoms (id INTEGER PRIMARY KEY, name VARCHAR(50));
CREATE TABLE approvals (id INTEGER PRIMARY KEY, status VARCHAR(20));
CREATE TABLE carriers (id INTEGER PRIMARY KEY, name VARCHAR(100));
CREATE TABLE audit_logs (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT, log_category VARCHAR(200),
    log_level VARCHAR(200), object_type VARCHAR(200), object_id INTEGER,
    action VARCHAR(200), field_name VARCHAR(200), old_value TEXT,
    new_value TEXT, extra_data TEXT, created_at DATETIME
);
CREATE TABLE tasks (
    id VARCHAR(200) PRIMARY KEY, code VARCHAR(200), title VARCHAR(200) NOT NULL,
    description TEXT, type VARCHAR(200) DEFAULT 'story',
    status VARCHAR(200) DEFAULT 'pending', priority VARCHAR(200) DEFAULT 'P2',
    executor_type VARCHAR(200) NOT NULL DEFAULT 'human',
    task_kind VARCHAR(40), inputs TEXT, created_at DATETIME
);
CREATE TABLE sales_orders (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_no VARCHAR(30) NOT NULL,
    document_type_id INTEGER NOT NULL, order_date DATETIME NOT NULL,
    customer_account_id INTEGER NOT NULL, org_id INTEGER NOT NULL,
    sales_org_id INTEGER NOT NULL, currency_id INTEGER NOT NULL,
    exchange_rate REAL NOT NULL DEFAULT 1, header_discount_amount REAL DEFAULT 0,
    header_surcharge_amount REAL DEFAULT 0, net_amount REAL DEFAULT 0,
    tax_amount REAL DEFAULT 0, gross_amount REAL DEFAULT 0,
    pricing_status VARCHAR(200) DEFAULT 'determined',
    status VARCHAR(200) DEFAULT 'draft', approval_status VARCHAR(20) DEFAULT 'not_required',
    fulfillment_status VARCHAR(20) DEFAULT 'not_started',
    billing_status VARCHAR(16) DEFAULT 'none', description TEXT,
    channel VARCHAR(20), order_source VARCHAR(40), source_order_no VARCHAR(64),
    created_at DATETIME, updated_at DATETIME, tenant_id INTEGER DEFAULT 1
);
CREATE TABLE sales_order_lines (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL, line_type_id INTEGER NOT NULL,
    item_id INTEGER, description VARCHAR(200), qty REAL NOT NULL,
    uom_id INTEGER NOT NULL, unit_price REAL, net_amount REAL,
    gross_amount REAL, status VARCHAR(200) DEFAULT 'open',
    created_at DATETIME, updated_at DATETIME
);
CREATE TABLE holds (
    id INTEGER PRIMARY KEY AUTOINCREMENT, object_type VARCHAR(200) NOT NULL,
    record_id INTEGER NOT NULL, rule_key VARCHAR(200) NOT NULL,
    code VARCHAR(200), reason VARCHAR(200), applied_by VARCHAR(200),
    applied_at DATETIME NOT NULL, released_by VARCHAR(200),
    released_at DATETIME, tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE fulfillment_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, fulfillment_no VARCHAR(32) NOT NULL,
    order_id INTEGER NOT NULL, document_type_id INTEGER,
    customer_account_id INTEGER, source_object_type VARCHAR(200),
    source_object_id INTEGER, execution_channel VARCHAR(200),
    direction VARCHAR(200), source_profile_key VARCHAR(80),
    fulfillment_type VARCHAR(200) NOT NULL DEFAULT 'delivery',
    status VARCHAR(200) NOT NULL DEFAULT 'draft', planned_date DATETIME,
    notes VARCHAR(500), created_by VARCHAR(200), updated_by VARCHAR(200),
    created_at DATETIME, updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER NOT NULL,
    fulfillment_line_no VARCHAR(40) NOT NULL, order_line_id INTEGER NOT NULL,
    source_line_object_type VARCHAR(200), source_line_id INTEGER,
    parent_line_id INTEGER, split_seq INTEGER NOT NULL DEFAULT 1,
    change_version INTEGER NOT NULL DEFAULT 1, item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL, location_id INTEGER,
    qty_requested REAL NOT NULL, qty_allocated REAL NOT NULL DEFAULT 0,
    qty_shipped REAL NOT NULL DEFAULT 0, qty_fulfilled REAL NOT NULL DEFAULT 0,
    qty_cancelled REAL NOT NULL DEFAULT 0,
    qty_backordered REAL NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'pending',
    split_reason VARCHAR(32), promised_ship_date DATETIME,
    promised_delivery_date DATETIME, decision_key VARCHAR(120),
    decided_at DATETIME, created_by VARCHAR(200), updated_by VARCHAR(200),
    created_at DATETIME, updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def build_ecom_ds(shop_active: bool = True, dead_letter_threshold: int = 5):
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn()
    conn.executescript(BASE_DDL)
    conn.execute("INSERT INTO locations (id, org_id, status, name) "
                 "VALUES (?, ?, 'active', '默认仓')", [LOCATION_ID, ORG_ID])
    conn.execute("INSERT INTO integration_connection (id, name, enabled) "
                 "VALUES (?, '淘宝连接', 1)", [CONNECTION_ID])
    conn.execute("INSERT INTO items (id, code, name, base_uom) "
                 "VALUES (?, 'SKU-900', '测试商品', 3)", [ITEM_ID])
    conn.execute("INSERT INTO uoms (id, name) VALUES (3, '件')")
    conn.execute("INSERT INTO approvals (id, status) VALUES (1, 'approved')")
    conn.commit()
    with redirect_stdout(io.StringIO()):
        migrate_conn(conn)
        migrate_delivery_restriction(conn)
        migrate_after_sale_settlement(conn)
    from meta.tests.factories.alert_event_fixture import create_alert_schema
    create_alert_schema(conn)
    ds = MemDataSource(conn)
    shop_id = None
    if shop_active:
        service = ChannelShopService(ds)
        shop = service.create_shop({
            'channel_code': 'taobao', 'shop_name': '淘宝旗舰店',
            'external_shop_id': 'TB-001', 'connection_id': CONNECTION_ID,
            'default_location_id': LOCATION_ID,
            'sync_config': {'dead_letter_threshold': dead_letter_threshold},
        }, actor='tester')
        shop_id = int(shop['id'])
        service.transition(shop_id, 'activate', actor='tester')
    return conn, ds, shop_id


def add_listing(ds, shop_id: int, external_sku_id: str = 'TB-SKU-1',
                item_id: int = ITEM_ID, **overrides) -> int:
    from meta.services.channel_listing_service import ChannelListingService
    data = {
        'shop_id': shop_id, 'item_id': item_id,
        'uom_id': 3, 'external_sku_id': external_sku_id,
        'publish_status': 'listed', 'mapping_status': 'mapped',
    }
    data.update(overrides)
    record = ChannelListingService(ds).create_listing(data, actor='tester')
    return int(record['id'])


__all__ = (
    'SHOP_ID', 'ITEM_ID', 'LOCATION_ID', 'ORG_ID', 'CONNECTION_ID',
    'build_ecom_ds', 'add_listing',
)
