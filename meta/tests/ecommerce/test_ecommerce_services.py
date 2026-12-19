# ALLOW_RAW_SQL: 服务单测直查内存库副作用（审计/原始单/触发器）
# -*- coding: utf-8 -*-
"""B2C 电商 P0 · 店铺/适配/入站/原始单/映射/货品映射服务测试（P0-T2..T5）。"""
from __future__ import annotations

import hashlib
import hmac
import json

import pytest

from meta.services.channel_adapter_registry import (
    get_adapter, has_adapter, registered_codes,
)
from meta.services.channel_common import OmniError
from meta.services.channel_exception_service import ChannelExceptionService
from meta.services.channel_ingest_service import ChannelIngestService
from meta.services.channel_listing_service import ChannelListingService
from meta.services.channel_order_map_service import ChannelOrderMapService
from meta.services.channel_shop_service import ChannelShopService
from meta.tests.ecommerce.ecommerce_fixtures import (
    CONNECTION_ID, ITEM_ID, LOCATION_ID, add_listing, build_ecom_ds,
)

pytestmark = pytest.mark.unit


def test_adapter_registry_and_signature():
    assert has_adapter('taobao')
    assert 'taobao' in registered_codes()
    adapter = get_adapter('taobao')
    payload = b'{"tid":"O-1"}'
    signature = hmac.new(b'secret', payload, hashlib.sha256).hexdigest()
    assert adapter.verify_signature(
        payload, {'x-taobao-sign': signature}, 'secret') is True
    assert adapter.verify_signature(
        payload, {'x-taobao-sign': 'bad'}, 'secret') is False
    assert adapter.verify_signature(payload, {}, 'secret') is False
    parsed = adapter.parse_event({'event_type': 'trade_create',
                                  'event_id': 'E-1'})
    assert parsed['event_type'] == 'order_push'
    assert parsed['external_event_id'] == 'E-1'
    order = adapter.parse_order({'tid': 'O-9', 'status': 'WAIT_SEND',
                                 'orders': [{'sku_id': 'S1', 'num': 2,
                                             'price': 9.5}]})
    assert order['external_order_no'] == 'O-9'
    assert order['items'][0]['qty'] == 2


def test_shop_create_guards_mapping_version_and_immutability():
    _conn, ds, _shop_id = build_ecom_ds(shop_active=False)
    service = ChannelShopService(ds)
    with pytest.raises(OmniError) as exc:
        service.create_shop({'channel_code': 'pos', 'shop_name': 'x',
                             'external_shop_id': 'S1'})
    assert exc.value.code == 'CHANNEL_CODE_NOT_PLATFORM'

    shop = service.create_shop({
        'channel_code': 'taobao', 'shop_name': '淘宝店',
        'external_shop_id': 'TB-100', 'connection_id': CONNECTION_ID,
        'default_location_id': LOCATION_ID,
    }, actor='tester')
    shop_id = int(shop['id'])
    assert shop['status'] == 'draft'
    with pytest.raises(OmniError) as exc:
        service.create_shop({'channel_code': 'taobao', 'shop_name': 'dup',
                             'external_shop_id': 'TB-100'})
    assert exc.value.code == 'CHANNEL_SHOP_EXISTS'
    with pytest.raises(OmniError) as exc:
        service.update_shop(shop_id, {'status_mapping': {
            'WAIT': {'internal_event': 'guessed_event'}}})
    assert exc.value.code == 'CHANNEL_STATUS_MAPPING_INVALID'
    updated = service.update_shop(shop_id, {'status_mapping': {
        'WAIT_BUYER_PAY': {'internal_event': 'confirm', 'active': True},
        'TRADE_CLOSED': {'internal_event': 'cancel', 'active': True},
    }, 'remark': 'first'}, actor='tester')
    mapping = json.loads(updated['status_mapping'])
    assert mapping['_version'] == 2
    assert mapping['WAIT_BUYER_PAY']['internal_event'] == 'confirm'
    updated2 = service.update_shop(shop_id, {'status_mapping': {
        'WAIT_BUYER_PAY': {'internal_event': 'confirm', 'active': True}},
        'remark': 'second'}, actor='tester')
    assert json.loads(updated2['status_mapping'])['_version'] == 3
    audits = ds.query(
        "SELECT action FROM audit_logs WHERE object_type='channel_shop'")
    actions = [row['action'] for row in audits]
    assert 'create' in actions and 'update' in actions
    assert 'status_mapping_change' in actions

    with pytest.raises(OmniError) as exc:
        service.update_shop(shop_id, {'channel_code': 'jd'})
    assert exc.value.code == 'CHANNEL_CODE_IMMUTABLE'
    with pytest.raises(OmniError) as exc:
        service.update_shop(shop_id, {'external_shop_id': 'TB-999'})
    assert exc.value.code == 'CHANNEL_SHOP_ID_IMMUTABLE'


def test_shop_transitions_active_requirements_and_token_expiry():
    conn, ds, shop_id = build_ecom_ds(shop_active=False)
    service = ChannelShopService(ds)
    shop = service.create_shop({
        'channel_code': 'taobao', 'shop_name': '店', 'external_shop_id': 'TB-2',
        'connection_id': CONNECTION_ID, 'default_location_id': LOCATION_ID,
        'token_expires_at': '2000-01-01 00:00:00',
    })
    shop_id = int(shop['id'])
    with pytest.raises(OmniError) as exc:
        service.transition(shop_id, 'activate', actor='tester')
    assert exc.value.code == 'CHANNEL_TOKEN_EXPIRED'
    service.update_shop(shop_id, {'token_expires_at': None})
    conn.execute('UPDATE integration_connection SET enabled = 0')
    conn.commit()
    with pytest.raises(OmniError) as exc:
        service.transition(shop_id, 'activate', actor='tester')
    assert exc.value.code == 'CHANNEL_CONNECTION_DISABLED'
    conn.execute('UPDATE integration_connection SET enabled = 1')
    conn.commit()
    active = service.transition(shop_id, 'activate', actor='tester')
    assert active['status'] == 'active'
    expired = service.transition(shop_id, 'auth_expire', actor='tester')
    assert expired['status'] == 'expired'
    # 过期店铺禁止接单
    ingest = ChannelIngestService(ds)
    with pytest.raises(OmniError) as exc:
        ingest.receive_event(shop_id, 'order_push', {}, 'EV-1')
    assert exc.value.code == 'CHANNEL_SHOP_NOT_ACTIVE'
    restored = service.transition(
        shop_id, 'ren_authorize', actor='tester',
        token_expires_at='2099-01-01 00:00:00')
    assert restored['status'] == 'active'
    assert restored['token_refreshed_at']
    disabled = service.transition(shop_id, 'disable', actor='tester')
    assert disabled['status'] == 'disabled'
    with pytest.raises(OmniError) as exc:
        service.transition(shop_id, 'auth_expire', actor='tester')
    assert exc.value.code == 'CHANNEL_TRANSITION_INVALID'

    service.record_signature_failure(shop_id, 'bad sign', actor='tester')
    rows = ds.query(
        "SELECT COUNT(*) AS c FROM audit_logs WHERE action="
        "'SIGNATURE_VERIFY_FAILED'")
    assert rows[0]['c'] == 1


def test_inbound_event_idempotent_process_and_payload_immutable():
    _conn, ds, shop_id = build_ecom_ds()
    ingest = ChannelIngestService(ds)
    with pytest.raises(OmniError) as exc:
        ingest.receive_event(shop_id, 'unknown_type', {}, 'E-1')
    assert exc.value.code == 'CHANNEL_EVENT_TYPE_INVALID'
    first = ingest.receive_event(shop_id, 'platform_message', {'msg': 1},
                                 'EV-1', occurred_at='2026-12-15 10:00:00')
    assert first['created'] is True
    again = ingest.receive_event(shop_id, 'platform_message', {'msg': 1},
                                 'EV-1')
    assert again['created'] is False and again['idempotent'] is True
    event_id = int(first['event']['id'])
    processed = ingest.process_event(event_id, actor='tester')
    assert processed['processed'] is True
    assert processed['event']['status'] == 'processed'
    assert processed['event']['processed_at']
    replay = ingest.process_event(event_id, actor='tester')
    assert replay['idempotent'] is True
    with pytest.raises(Exception):
        ds.execute("UPDATE channel_inbound_events SET payload = '{}' WHERE id = ?",
                   [event_id])


def test_raw_version_append_supersede_and_immutability():
    _conn, ds, shop_id = build_ecom_ds()
    ingest = ChannelIngestService(ds)
    first = ingest.append_raw(shop_id, 'order', 'O-RAW-1',
                              {'tid': 'O-RAW-1', 'v': 1},
                              external_status='WAIT_PAY', actor='tester')
    assert first['created'] is True
    assert first['raw']['raw_payload_version'] == 1
    same = ingest.append_raw(shop_id, 'order', 'O-RAW-1',
                             {'tid': 'O-RAW-1', 'v': 1})
    assert same['created'] is False and same['idempotent'] is True
    second = ingest.append_raw(shop_id, 'order', 'O-RAW-1',
                               {'tid': 'O-RAW-1', 'v': 2},
                               external_status='WAIT_SEND')
    assert second['created'] is True
    assert second['raw']['raw_payload_version'] == 2
    assert second['superseded_id'] == first['raw']['id']
    old = ingest.get_raw(int(first['raw']['id']))
    assert old['parse_status'] == 'superseded'
    with pytest.raises(OmniError) as exc:
        ingest.update_parse_status(int(first['raw']['id']), 'parsed')
    assert exc.value.code == 'CHANNEL_RAW_SUPERSEDED'
    latest = ingest.latest_raw(shop_id, 'order', 'O-RAW-1')
    assert latest['raw_payload_version'] == 2
    with pytest.raises(Exception):
        ds.execute('DELETE FROM channel_order_raws WHERE id = ?',
                   [int(second['raw']['id'])])
    with pytest.raises(Exception):
        ds.execute("UPDATE channel_order_raws SET raw_payload = '{}' WHERE id = ?",
                   [int(second['raw']['id'])])


def test_order_mapping_success_idempotent_and_readonly_ext():
    _conn, ds, shop_id = build_ecom_ds()
    add_listing(ds, shop_id)
    ingest = ChannelIngestService(ds)
    mapper = ChannelOrderMapService(ds)
    raw = ingest.append_raw(shop_id, 'order', 'O-MAP-1', {
        'tid': 'O-MAP-1', 'status': 'WAIT_SEND',
        'buyer_nickname': '张*', 'receiver_phone_mask': '138****0000',
        'orders': [{'sku_id': 'TB-SKU-1', 'num': 2, 'price': 10.5}],
    }, external_status='WAIT_SEND')
    raw_id = int(raw['raw']['id'])
    result = mapper.map_raw(raw_id, actor='tester')
    assert result['mapped'] is True
    sales_order_id = result['sales_order_id']
    assert result['ext_id']
    order = ds.query('SELECT * FROM sales_orders WHERE id = ?', [sales_order_id])[0]
    assert order['channel'] == 'ecommerce'
    assert order['order_source'] == 'taobao'
    assert order['source_order_no'] == 'O-MAP-1'
    assert order['gross_amount'] == 21.0
    ext = ds.query('SELECT * FROM channel_order_exts WHERE id = ?',
                   [result['ext_id']])[0]
    assert ext['shop_id'] == shop_id
    assert ext['sales_order_id'] == sales_order_id
    assert ext['raw_order_id'] == raw_id
    assert ext['receiver_phone_mask'] == '138****0000'
    assert ext['buyer_nickname'] == '张*'
    lines = ds.query('SELECT * FROM sales_order_lines WHERE order_id = ?',
                     [sales_order_id])
    assert len(lines) == 1 and lines[0]['qty'] == 2
    # 幂等重放不重复建单
    replay = mapper.map_raw(raw_id, actor='tester')
    assert replay['mapped'] is True and replay['idempotent'] is True
    assert replay['sales_order_id'] == sales_order_id
    assert ds.query('SELECT COUNT(*) AS c FROM sales_orders')[0]['c'] == 1
    assert ds.query('SELECT COUNT(*) AS c FROM channel_order_exts')[0]['c'] == 1
    # 读模型 + 异常队列
    read_model = ChannelExceptionService(ds).orders(shop_id=shop_id)
    assert len(read_model) == 1
    assert read_model[0]['external_status'] == 'WAIT_SEND'


def test_order_mapping_rejections_tasks_and_remap():
    _conn, ds, shop_id = build_ecom_ds()
    ingest = ChannelIngestService(ds)
    mapper = ChannelOrderMapService(ds)
    exceptions = ChannelExceptionService(ds)
    # 缺映射
    raw = ingest.append_raw(shop_id, 'order', 'O-MAP-2', {
        'tid': 'O-MAP-2', 'orders': [{'sku_id': 'NO-SKU', 'num': 1,
                                      'price': 5}],
    })
    rejected = mapper.map_raw(int(raw['raw']['id']), actor='tester')
    assert rejected['mapped'] is False
    assert rejected['error_code'] == 'ITEM_MAPPING_MISSING'
    assert rejected['task_id']
    assert rejected['raw']['parse_status'] == 'rejected'
    queue = exceptions.exceptions(shop_id=shop_id)
    assert any(item['error_code'] == 'ITEM_MAPPING_MISSING' for item in queue)
    # 修复映射后 remap 成功（不丢单）
    add_listing(ds, shop_id, external_sku_id='NO-SKU')
    remapped = mapper.remap_raw(int(raw['raw']['id']), actor='tester')
    assert remapped['mapped'] is True
    assert remapped['sales_order_id']
    # 地址解密失败
    raw2 = ingest.append_raw(shop_id, 'order', 'O-MAP-3', {
        'tid': 'O-MAP-3', 'address_cipher_ref': 'CIPHER-1',
        'orders': [{'sku_id': 'NO-SKU', 'num': 1, 'price': 5}],
    })
    failed = mapper.map_raw(int(raw2['raw']['id']), actor='tester')
    assert failed['error_code'] == 'ADDRESS_DECRYPT_FAILED'
    assert ds.query('SELECT COUNT(*) AS c FROM channel_order_exts WHERE '
                    "external_order_no='O-MAP-3'")[0]['c'] == 0
    # 未知状态不猜测
    shop_service = ChannelShopService(ds)
    shop_service.update_shop(shop_id, {'status_mapping': {
        'WAIT_PAY': {'internal_event': 'confirm', 'active': True}}})
    raw3 = ingest.append_raw(shop_id, 'order', 'O-MAP-4', {
        'tid': 'O-MAP-4', 'orders': [{'sku_id': 'NO-SKU', 'num': 1,
                                      'price': 5}],
    }, external_status='UNKNOWN_X')
    unknown = mapper.map_raw(int(raw3['raw']['id']), actor='tester')
    assert unknown['error_code'] == 'STATUS_UNKNOWN'
    # 退款原始单 P0 仅拒绝进 task
    raw4 = ingest.append_raw(shop_id, 'refund', 'R-1', {'refund_id': 'R-1'})
    refund_result = mapper.map_raw(int(raw4['raw']['id']), actor='tester')
    assert refund_result['error_code'] == 'UNSUPPORTED_RAW_TYPE'


def test_listing_conflict_virtual_approval_and_sync_result():
    _conn, ds, shop_id = build_ecom_ds()
    listing_id = add_listing(ds, shop_id)
    service = ChannelListingService(ds)
    # 同店同 SKU 映射到另一物料 → 冲突 + 阻断 + task
    conn_row = ds.query('SELECT * FROM channel_listings WHERE id = ?',
                        [listing_id])[0]
    conflict_data = {
        'shop_id': shop_id, 'item_id': ITEM_ID + 1,
        'external_sku_id': conn_row['external_sku_id'],
        'publish_status': 'listed', 'mapping_status': 'mapped',
    }
    conflict = service.create_listing(conflict_data, actor='tester')
    assert conflict['mapping_status'] == 'conflict'
    assert conflict['sync_status'] == 'blocked'
    assert conflict['last_error'] == 'MAPPING_CONFLICT'
    with pytest.raises(OmniError) as exc:
        service.resolve_mapping(shop_id, conn_row['external_sku_id'])
    assert exc.value.code == 'LISTING_NOT_ACTIVE'
    # fixed_virtual 审批
    with pytest.raises(OmniError) as exc:
        service.create_listing({
            'shop_id': shop_id, 'item_id': ITEM_ID + 2,
            'external_sku_id': 'FV-SKU', 'stock_sync_mode': 'fixed_virtual',
            'virtual_stock_qty': 5, 'fixed_virtual_approval_id': 999,
        })
    assert exc.value.code == 'VIRTUAL_STOCK_NOT_ALLOWED'
    virtual = service.create_listing({
        'shop_id': shop_id, 'item_id': ITEM_ID + 2,
        'external_sku_id': 'FV-SKU', 'stock_sync_mode': 'fixed_virtual',
        'virtual_stock_qty': 5, 'fixed_virtual_approval_id': 1,
        'publish_status': 'listed',
    }, actor='tester')
    assert virtual['stock_sync_mode'] == 'fixed_virtual'
    # 回执字段服务写；update 传入被忽略
    updated = service.record_sync_result(
        int(virtual['id']), 'synced', last_synced_price=12.5,
        last_synced_qty=5, actor='tester')
    assert updated['sync_status'] == 'synced'
    assert updated['last_synced_price'] == 12.5
    assert updated['last_sync_at']
    manual = service.update_listing(int(virtual['id']),
                                    {'sync_status': 'failed', 'remark': 'x'})
    assert manual['sync_status'] == 'synced'
    assert manual['remark'] == 'x'


def test_dead_letter_task_and_exception_queue():
    _conn, ds, shop_id = build_ecom_ds(dead_letter_threshold=2)
    ingest = ChannelIngestService(ds)

    def _boom(event):
        raise RuntimeError('processor down')

    event = ingest.receive_event(shop_id, 'order_push', {'x': 1}, 'EV-DL')
    event_id = int(event['event']['id'])
    first = ingest.process_event(event_id, processor=_boom, actor='tester')
    assert first['failed'] is True and first['retry_count'] == 1
    assert first['task_id'] is None
    second = ingest.process_event(event_id, processor=_boom, actor='tester')
    assert second['failed'] is True and second['retry_count'] == 2
    assert second['task_id']
    tasks = ds.query('SELECT * FROM tasks WHERE id = ?', [second['task_id']])
    assert len(tasks) == 1
    assert '死信' in tasks[0]['title']
    queue = ChannelExceptionService(ds).exceptions(shop_id=shop_id)
    assert any(item['source'] == 'channel_inbound_event'
               for item in queue)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
