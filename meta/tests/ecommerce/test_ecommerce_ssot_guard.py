# ALLOW_RAW_SQL: SSOT 守卫静态检查正则匹配服务/迁移 SQL 字符串
# -*- coding: utf-8 -*-
"""B2C 电商 P0 · 架构守卫 / 单一事实源静态检查（P0-T6）。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from meta.migrations import v581__ecommerce_channel_metadata as v581

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVICE_FILES = [
    REPO_ROOT / 'meta' / 'services' / name for name in (
        'channel_common.py', 'channel_adapter_registry.py',
        'channel_shop_service.py', 'channel_ingest_service.py',
        'channel_listing_service.py', 'channel_order_map_service.py',
        'channel_exception_service.py', 'channel_adapters/taobao.py',
    )
]
SCHEMA_FILES = [
    REPO_ROOT / 'meta' / 'schemas' / ('%s.yaml' % name) for name in (
        'channel_shop', 'channel_inbound_event', 'channel_order_raw',
        'channel_order_ext', 'channel_listing',
    )
]
FORBIDDEN = (
    'ecommerce_orders', 'ecommerce_order_lines', 'channel_stock',
    'channel_inventory', 'channel_member', 'channel_after_sale',
    'delivery_restriction', 'channel_settlement_bill',
)


def test_only_five_p0_tables_and_no_forbidden_facts():
    assert len(v581.TABLES) == 5
    joined = '\n'.join(v581.TABLE_SQLS)
    yaml_tables = set()
    for path in SCHEMA_FILES:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
        yaml_tables.add(data['table_name'])
    assert yaml_tables == set(v581.TABLES)
    for forbidden in FORBIDDEN:
        assert forbidden not in joined, forbidden
        assert forbidden not in yaml_tables, forbidden


def test_no_platform_if_else_and_no_second_inventory_model():
    for path in SERVICE_FILES:
        text = path.read_text(encoding='utf-8')
        assert 'platform ==' not in text, path.name
        assert re.search(r'UPDATE\s+inventory_', text, re.IGNORECASE) is None, \
            path.name
        assert re.search(r'INSERT\s+INTO\s+inventory_', text,
                         re.IGNORECASE) is None, path.name
        assert 'atp_base' not in text, path.name  # ATP 公式仅 omni_atp_service


def test_ext_mirror_never_writes_back_sales_orders_quantities():
    map_text = (REPO_ROOT / 'meta' / 'services' /
                'channel_order_map_service.py').read_text(encoding='utf-8')
    assert re.search(r'UPDATE\s+sales_orders\s+SET\s+(qty|net_amount|'
                     r'gross_amount)', map_text, re.IGNORECASE) is None
    ingest_text = (REPO_ROOT / 'meta' / 'services' /
                   'channel_ingest_service.py').read_text(encoding='utf-8')
    assert 'sales_orders' not in ingest_text or \
        'INSERT INTO sales_orders' not in ingest_text


def test_api_blueprint_registered_and_adapter_spi_single_entry():
    server_text = (REPO_ROOT / 'meta' / 'server.py').read_text(
        encoding='utf-8')
    assert 'ecommerce_bp' in server_text
    api_text = (REPO_ROOT / 'meta' / 'api' /
                'ecommerce_api.py').read_text(encoding='utf-8')
    for route in ('/channel-shops', '/inbound', '/order-raw', '/channel-listings',
                  '/orders', '/exceptions'):
        assert route in api_text
    registry_text = (REPO_ROOT / 'meta' / 'services' /
                     'channel_adapter_registry.py').read_text(encoding='utf-8')
    assert 'def register_adapter' in registry_text
    assert 'def get_adapter' in registry_text
