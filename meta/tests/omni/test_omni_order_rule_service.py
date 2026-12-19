# ALLOW_RAW_SQL: O-C0 审单/拆合规则测试直建内存库订单并直查履约/统计
# -*- coding: utf-8 -*-
"""O-C0 · OmniOrderRuleService（审单/拆合/赠品/预占释放）与 B2C 薄壳转发测试。"""
from __future__ import annotations

import io
import json
import re
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from meta.migrations import v589__ecommerce_delivery_restriction as v589
from meta.migrations import v594__omni_validate_rule_type as v594
from meta.migrations.v586__omni_policy_metadata import (
    migrate_conn as migrate_v586,
)
from meta.services.channel_rule_service import ChannelRuleService
from meta.services.omni_order_flow_service import OmniOrderFlowService
from meta.services.omni_order_rule_service import OmniOrderRuleService
from meta.tests.ecommerce.ecommerce_fixtures import (
    ITEM_ID, build_ecom_ds,
)

pytestmark = pytest.mark.unit

MOMENT = '2026-12-15 10:00:00'
MOMENT_LATER = '2026-12-15 11:00:00'
REPO_ROOT = Path(__file__).resolve().parents[3]


def _setup():
    conn, ds, shop_id = build_ecom_ds(shop_active=True)
    with redirect_stdout(io.StringIO()):
        migrate_v586(conn)
        v589.migrate_conn(conn)
        v594.migrate_conn(conn)
    return conn, ds, shop_id


def _create_order(conn, shop_id: int, order_id: int = 100,
                  qty: float = 2, net_amount: float = 200) -> None:
    conn.execute(
        "INSERT INTO sales_orders (id, order_no, document_type_id, order_date, "
        "customer_account_id, org_id, sales_org_id, currency_id, exchange_rate, "
        "net_amount, gross_amount, channel, order_source, source_order_no, "
        "status, created_at, updated_at, tenant_id) VALUES "
        "(?, ?, 1, '2026-12-15', 1, 1, 1, 1, 1, ?, ?, 'ecommerce', 'taobao', "
        "?, 'draft', ?, ?, 1)",
        [order_id, 'EC%s' % order_id, net_amount, net_amount,
         'EXT-%s' % order_id, MOMENT, MOMENT])
    conn.execute(
        "INSERT INTO sales_order_lines (order_id, line_no, line_type_id, "
        "item_id, qty, uom_id, unit_price, net_amount, gross_amount, status, "
        "created_at, updated_at) VALUES (?, '000001', 1, ?, ?, 3, 100, ?, ?, "
        "'open', ?, ?)",
        [order_id, ITEM_ID, qty, qty * 100, qty * 100, MOMENT, MOMENT])
    conn.execute(
        "INSERT INTO channel_order_exts (sales_order_id, shop_id, "
        "external_order_no, external_status, is_pre_sale, created_at, "
        "updated_at, tenant_id) VALUES (?, ?, ?, 'WAIT_SELLER_SEND_GOODS', "
        "0, ?, ?, 1)",
        [order_id, shop_id, 'EXT-%s' % order_id, MOMENT, MOMENT])
    conn.commit()


def _add_rule(conn, rule_key: str, rule_type: str, priority: int,
              condition: dict, action: dict, enabled: int = 1) -> None:
    conn.execute(
        "INSERT INTO order_processing_rules (rule_key, name, rule_type, "
        "channel, shop_id, priority, condition, action, is_stop_on_match, "
        "is_enabled, version, description, created_at, updated_at, tenant_id) "
        "VALUES (?, ?, ?, 'ecommerce', NULL, ?, ?, ?, 1, ?, 1, 'test', ?, ?, 1)",
        [rule_key, rule_key, rule_type, priority,
         json.dumps(condition, ensure_ascii=False),
         json.dumps(action, ensure_ascii=False), enabled, MOMENT, MOMENT])
    conn.commit()


def test_omni_rule_service_review_and_stats():
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'OC0_AUTO_CONFIRM', 'review', 1,
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 0}]},
        {'type': 'auto_confirm', 'params': {}})
    _create_order(conn, shop_id, 100)
    service = OmniOrderRuleService(ds)
    result = service.review_order(100, actor='tester', moment=MOMENT)
    assert result['action'] == 'auto_confirm'
    assert result['matched'] is True
    assert result['status'] == 'confirmed'
    assert result['trace_key'] == 'sales_order:100:review'
    stats = service.review_stats()
    assert stats['total_orders'] >= 1
    assert stats['auto_confirmed'] >= 1
    assert 0.0 <= stats['auto_confirm_rate'] <= 1.0


def test_b2c_shell_delegates_to_omni_rule_service():
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'OC0_AUTO_CONFIRM', 'review', 1,
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 0}]},
        {'type': 'auto_confirm', 'params': {}})
    _create_order(conn, shop_id, 101)
    shell = ChannelRuleService(ds)
    assert isinstance(shell._impl, OmniOrderRuleService)
    result = shell.review_order(101, actor='tester', moment=MOMENT)
    assert result['action'] == 'auto_confirm'
    assert result['status'] == 'confirmed'
    assert result['trace_key'] == 'sales_order:101:review'
    hold_result = shell.release_hold(101, actor='tester', moment=MOMENT_LATER)
    assert hold_result['sales_order_id'] == 101
    assert hold_result['released'] == 0
    plan = shell.plan_fulfillment(
        101, context={'warehouse_stock': {1: {ITEM_ID: 5}}},
        actor='tester', moment=MOMENT_LATER)
    assert plan['action'] in ('split_order', 'merge_orders', 'hold_for_combine')
    assert plan['sales_order_id'] == 101
    assert shell.review_stats()['auto_confirmed'] >= 1


def test_channel_rule_shell_has_no_sql_and_flow_uses_omni_service():
    shell_text = (
        REPO_ROOT / 'meta' / 'services' / 'channel_rule_service.py'
    ).read_text(encoding='utf-8')
    for pattern in (r'\bSELECT\s+', r'\bINSERT\s+INTO\s+',
                    r'\bUPDATE\s+\w+\s+SET\b', r'\bDELETE\s+FROM\s+'):
        assert re.search(pattern, shell_text, re.IGNORECASE) is None, pattern
    _conn, ds, _shop_id = _setup()
    flow = OmniOrderFlowService(ds)
    assert isinstance(flow.rules, OmniOrderRuleService)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
