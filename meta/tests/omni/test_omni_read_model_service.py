# ALLOW_RAW_SQL: C3-T1 统一读模型回归直插最小事实行并校验只读投影/范围过滤
# -*- coding: utf-8 -*-
"""C3-T1 统一读模型与异常中心：omni_order_view 投影 / 异常队列 / 兼容壳。"""
from __future__ import annotations

from meta.services.channel_exception_service import ChannelExceptionService
from meta.services.channel_ingest_service import ChannelIngestService
from meta.services.channel_order_map_service import ChannelOrderMapService
from meta.services.channel_shop_service import ChannelShopService
from meta.services.omni_read_model_service import OmniReadModelService
from meta.tests.ecommerce.ecommerce_fixtures import (
    CONNECTION_ID, LOCATION_ID, add_listing, build_ecom_ds,
)

MOMENT = '2026-12-16 10:00:00'


def _seed_platform_order(ds, shop_id: int, order_no: str,
                         sku: str = 'TB-SKU-1') -> int:
    ingest = ChannelIngestService(ds)
    raw = ingest.append_raw(shop_id, 'order', order_no, {
        'tid': order_no, 'status': 'WAIT_SEND', 'payment': 10,
        'orders': [{'sku_id': sku, 'num': 1, 'price': 10}],
    })
    mapped = ChannelOrderMapService(ds).map_raw(
        int(raw['raw']['id']), actor='tester')
    assert mapped['mapped'] is True
    return int(mapped['sales_order_id'])


def test_order_view_projection_sources_scope_and_read_only():
    _conn, ds, shop_id = build_ecom_ds()
    add_listing(ds, shop_id, external_sku_id='TB-SKU-1')
    order1 = _seed_platform_order(ds, shop_id, 'O-RM-1')
    shop_service = ChannelShopService(ds)
    shop2 = int(shop_service.create_shop({
        'channel_code': 'taobao', 'shop_name': '淘宝二店',
        'external_shop_id': 'TB-SHOP-002', 'connection_id': CONNECTION_ID,
        'default_location_id': LOCATION_ID,
    }, actor='tester')['id'])
    shop_service.transition(shop2, 'activate', actor='tester')
    add_listing(ds, shop2, external_sku_id='TB-SKU-2')
    order2 = _seed_platform_order(ds, shop2, 'O-RM-2', sku='TB-SKU-2')
    # 非渠道（B2B）单与跨租户单
    ds.insert('sales_orders', {
        'order_no': 'SO-B2B-1', 'document_type_id': 1, 'order_date': MOMENT,
        'customer_account_id': 1, 'org_id': 1, 'sales_org_id': 1,
        'currency_id': 1, 'status': 'confirmed', 'channel': 'b2b',
        'order_source': 'b2b', 'source_order_no': 'B2B-1',
        'created_at': MOMENT, 'updated_at': MOMENT, 'tenant_id': 1,
    })
    ds.insert('sales_orders', {
        'order_no': 'SO-TNT-2', 'document_type_id': 1, 'order_date': MOMENT,
        'customer_account_id': 1, 'org_id': 1, 'sales_org_id': 1,
        'currency_id': 1, 'status': 'draft', 'channel': 'ecommerce',
        'order_source': 'taobao', 'source_order_no': 'TNT-2',
        'created_at': MOMENT, 'updated_at': MOMENT, 'tenant_id': 2,
    })

    rm = OmniReadModelService(ds)
    assert OmniReadModelService.READ_ONLY is True
    sources = rm.sources()
    assert sources['gross_amount'] == 'sales_orders.gross_amount'
    assert sources['shop_id'] == 'channel_order_exts.shop_id'
    assert sources['after_sale_count'].startswith('cases(')

    before = {
        table: ds.query('SELECT COUNT(*) AS c FROM %s' % table)[0]['c']
        for table in ('sales_orders', 'channel_order_exts', 'tasks')
    }
    items = rm.orders()
    # 只读：查询前后事实表行数不变
    after = {
        table: ds.query('SELECT COUNT(*) AS c FROM %s' % table)[0]['c']
        for table in ('sales_orders', 'channel_order_exts', 'tasks')
    }
    assert before == after
    # 跨租户隔离 + 默认跨渠道（含 B2B）
    order_nos = {item['order_no'] for item in items}
    assert 'SO-TNT-2' not in order_nos
    assert 'SO-B2B-1' in order_nos
    # 字段来源可追溯：投影字段全部有来源登记
    for item in items:
        assert set(item.keys()) <= set(sources.keys())
    ecom = rm.orders(channel='ecommerce')
    by_id = {int(item['sales_order_id']): item for item in ecom}
    assert order1 in by_id and order2 in by_id
    assert 'SO-B2B-1' not in {item['order_no'] for item in ecom}
    assert by_id[order1]['shop_id'] == shop_id
    assert by_id[order1]['external_status'] == 'WAIT_SEND'
    assert by_id[order1]['channel'] == 'ecommerce'
    assert by_id[order1]['after_sale_count'] == 0

    # 店铺范围过滤：单店 / 多店 / 空集拒绝
    scoped = rm.orders(channel='ecommerce', allowed_shop_ids=[shop2])
    assert [int(item['sales_order_id']) for item in scoped] == [order2]
    assert rm.orders(channel='ecommerce', allowed_shop_ids=[]) == []
    assert [int(item['sales_order_id']) for item in rm.orders(
        channel='ecommerce', allowed_shop_ids=[shop_id, shop2])] == [
        order2, order1]
    # 旧接口兼容壳委托同一读模型（不再保留独立读源）
    compat = ChannelExceptionService(ds).orders(shop_id=shop_id)
    assert [int(item['sales_order_id']) for item in compat] == [order1]
    assert compat == rm.orders(shop_id=shop_id, channel='ecommerce')


def test_exceptions_unified_tasks_legacy_and_scope():
    _conn, ds, shop_id = build_ecom_ds(dead_letter_threshold=1)
    ingest = ChannelIngestService(ds)
    mapper = ChannelOrderMapService(ds)
    raw = ingest.append_raw(shop_id, 'order', 'O-RM-EX', {
        'tid': 'O-RM-EX', 'orders': [{'sku_id': 'NO-SKU', 'num': 1,
                                      'price': 5}],
    })
    rejected = mapper.map_raw(int(raw['raw']['id']), actor='tester')
    assert rejected['mapped'] is False
    assert rejected['task_id']

    event = ingest.receive_event(shop_id, 'order_push', {'x': 1}, 'EV-RM')
    event_id = int(event['event']['id'])

    def _boom(_event):
        raise RuntimeError('processor down')

    ingest.process_event(event_id, processor=_boom, actor='tester')

    # 非 raw/event 的异常告警（对账差异），S4 起读 alert_events，带店铺范围
    alert_key = 'ALERT-RM-DIFF'
    from meta.services.alert_event_service import report as report_alert
    report_alert(
        ds, 'channel_settlement_diff', alert_key,
        biz_type='ecommerce', biz_id='777',
        title='对账差异待处理', summary='金额不一致',
        payload={'biz_type': 'ecommerce', 'biz_id': 777,
                 'shop_id': shop_id, 'reason_code': 'SETTLEMENT_DIFF',
                 'description': '金额不一致'},
        actor='tester')
    # 普通任务不应进入统一异常队列
    ds.insert('tasks', {
        'id': 'TASK-RM-NORMAL', 'code': 'TASK-RM-NORMAL', 'title': '普通任务',
        'type': 'story', 'status': 'pending', 'priority': 'P2',
        'executor_type': 'human', 'inputs': '{}', 'created_at': MOMENT,
    })

    rm = OmniReadModelService(ds)
    queue = rm.exceptions()
    sources = {item['source'] for item in queue}
    assert 'channel_order_raw' in sources
    assert 'channel_inbound_event' in sources
    assert 'alert_event' in sources
    # raw/event 已有投影条目时，其关联告警不重复出队
    assert sum(1 for item in queue
               if item['source'] == 'alert_event') == 1
    raw_item = [item for item in queue
                if item['source'] == 'channel_order_raw'][0]
    assert raw_item['error_code'] == 'ITEM_MAPPING_MISSING'
    assert raw_item['shop_id'] == shop_id
    task_item = [item for item in queue
                 if item['source'] == 'alert_event'][0]
    assert task_item['task_id'] == alert_key
    assert task_item['alert_event_id']
    assert task_item['label'] == '结算对账差异'
    assert task_item['error_code'] == 'SETTLEMENT_DIFF'
    assert task_item['task_kind'] == 'channel_settlement_diff'
    assert task_item['shop_id'] == shop_id
    assert all(item.get('code') != 'TASK-RM-NORMAL' for item in queue)

    # 店铺/授权范围过滤：跨店别名与空集
    assert rm.exceptions(shop_id=999) == []
    assert rm.exceptions(allowed_shop_ids=[999]) == []
    assert len(rm.exceptions(shop_id=shop_id)) >= 3
    # 旧接口兼容壳与统一读模型一致
    compat = ChannelExceptionService(ds).exceptions(shop_id=shop_id)
    assert compat == rm.exceptions(shop_id=shop_id)
    assert any(item['error_code'] == 'SETTLEMENT_DIFF' for item in compat)


import pytest


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
