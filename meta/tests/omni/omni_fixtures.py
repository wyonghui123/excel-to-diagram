# ALLOW_RAW_SQL: O1 测试夹具在内存库自建最小扩展表（v586/v471 测试替身）
# -*- coding: utf-8 -*-
"""全渠道 O1 测试夹具：复用库存测试替身 + v586 DDL + 最小扩展表。"""
from __future__ import annotations

import io
from contextlib import redirect_stdout
from typing import Any, Dict

from meta.migrations import v594__omni_validate_rule_type as v594
from meta.migrations.v586__omni_policy_metadata import migrate_conn
from meta.services.omni_common import dumps_json, now
from meta.services.omni_profile_service import OmniProfileService
from meta.tests.inventory_test_doubles import (
    ITEM_ID, LOCATION_ID, ORG_ID, OTHER_LOCATION_ID, OTHER_ORG_ID,
    build_db, seed,
)
from meta.tests.shared.mocks import MemDataSource

EXTRA_DDL = """
CREATE TABLE IF NOT EXISTS addresses (
    id INTEGER PRIMARY KEY,
    code TEXT,
    line1 TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS carriers (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    status TEXT DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS item_groups (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    status TEXT DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS inventory_locks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lock_code_id INTEGER DEFAULT 1,
    org_id INTEGER NOT NULL DEFAULT 1,
    item_id INTEGER,
    batch_id INTEGER,
    location_id INTEGER,
    qty REAL,
    reason VARCHAR(200) DEFAULT 'test',
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS inventory_allocation_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel VARCHAR(20) NOT NULL,
    scope_level VARCHAR(20) NOT NULL DEFAULT 'channel',
    scope_id INTEGER,
    location_group_id INTEGER,
    cap_qty REAL,
    used_qty REAL NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 100,
    valid_from DATETIME NOT NULL DEFAULT '2020-01-01 00:00:00',
    valid_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS inventory_quota_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER NOT NULL,
    schedule_id INTEGER,
    seq INTEGER NOT NULL DEFAULT 1,
    qty REAL NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    expires_at DATETIME,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS audit_logs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    log_category VARCHAR(200) NOT NULL DEFAULT 'business',
    log_level VARCHAR(200) NOT NULL DEFAULT 'INFO',
    object_type VARCHAR(200) NOT NULL,
    object_id INTEGER NOT NULL,
    action VARCHAR(200) NOT NULL,
    field_name VARCHAR(200),
    old_value TEXT,
    new_value TEXT,
    user_name VARCHAR(200),
    extra_data TEXT,
    created_at DATETIME
);
CREATE TABLE IF NOT EXISTS retail_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    occurred_at DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'posted'
);
CREATE TABLE IF NOT EXISTS retail_transaction_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    quantity REAL NOT NULL DEFAULT 0
);
"""


def build_omni_conn(shared_profile: bool = True,
                    profile_overrides: Dict[str, Any] = None):
    conn = build_db()
    seed(conn)
    conn.executescript(EXTRA_DDL)
    with redirect_stdout(io.StringIO()):
        migrate_conn(conn)
        v594.migrate_conn(conn)
    from meta.tests.factories.alert_event_fixture import create_alert_schema
    create_alert_schema(conn)
    ds = MemDataSource(conn)
    if shared_profile:
        data = {
            'org_id': ORG_ID, 'location_id': LOCATION_ID,
            'ownership_type': 'direct', 'share_policy': 'shared',
            'is_ship_from_store_enabled': True, 'is_bopis_enabled': True,
            'is_instant_delivery_enabled': True,
            'is_return_center_enabled': True,
            'effective_from': '2026-01-01',
        }
        if profile_overrides:
            data.update(profile_overrides)
        OmniProfileService(ds).create_profile(data, actor='tester')
    return conn, ds


def add_balance(ds: MemDataSource, qty: float,
                location_id: int = LOCATION_ID, item_id: int = ITEM_ID,
                org_id: int = ORG_ID) -> None:
    ds.insert('inventory_balances', {
        'org_id': org_id, 'location_id': location_id, 'item_id': item_id,
        'batch_id': 0, 'stock_status': 'unrestricted',
        'qty_on_hand': qty, 'qty_reserved': 0,
        'stock_segment_type': 'owned',
    })


def add_policy(ds: MemDataSource, **overrides) -> int:
    data = {
        'policy_name': '默认策略',
        'channel': 'retail',
        'priority': 100,
        'valid_from': '2026-01-01',
        'valid_to': None,
        'is_enabled': 1,
        'sync_buffer_qty': 0,
        'soft_lock_ttl_minutes': 30,
        'is_offline_priority': 1,
        'tenant_id': 1,
        'created_at': now(),
        'updated_at': now(),
    }
    data.update(overrides)
    return int(ds.insert('inventory_policies', data))


def add_rule(ds: MemDataSource, rule_key: str, rule_type: str,
             condition: Any, action: Any, **overrides) -> int:
    data = {
        'rule_key': rule_key,
        'name': rule_key,
        'rule_type': rule_type,
        'channel': 'all',
        'priority': 100,
        'condition': dumps_json(condition),
        'action': dumps_json(action),
        'is_stop_on_match': 0,
        'is_enabled': 1,
        'version': 1,
        'tenant_id': 1,
        'created_at': now(),
        'updated_at': now(),
    }
    data.update(overrides)
    return int(ds.insert('order_processing_rules', data))


__all__ = (
    'ITEM_ID', 'LOCATION_ID', 'ORG_ID', 'OTHER_LOCATION_ID', 'OTHER_ORG_ID',
    'build_omni_conn', 'add_balance', 'add_policy', 'add_rule',
)
