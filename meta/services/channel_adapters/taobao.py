# -*- coding: utf-8 -*-
"""淘宝开放平台适配器（P0 首个纵向打通平台）。

职责: 授权 URL / 验签 / 事件与订单 DTO 归一化 / 地址解密接口。
说明: 外部 HTTP 调用由集成连接凭据执行；本适配器只做协议与 DTO 归一化，
不保存明文凭据（仅引用 auth_token_ref）。
"""
from __future__ import annotations

import hashlib
import hmac
from typing import Any, Dict, Optional

from meta.services.channel_adapter_registry import (
    ChannelAdapterBase, register_adapter,
)

EVENT_TYPE_MAP = {
    'trade_create': 'order_push',
    'trade_update': 'order_update',
    'trade_close': 'order_update',
    'refund_create': 'refund_push',
    'aftersale_create': 'after_sale_push',
    'waybill_create': 'waybill_push',
    'ship_send': 'shipment_push',
    'auth_expire': 'auth_event',
}


class TaobaoAdapter(ChannelAdapterBase):
    channel_code = 'taobao'

    def authorize_url(self, state: str) -> str:
        return 'https://oauth.taobao.com/authorize?response_type=code&state=%s' % state

    def verify_signature(self, payload: bytes, headers: Dict[str, str],
                         secret: str = '') -> bool:
        if not secret:
            return False
        signature = str((headers or {}).get('x-taobao-sign') or '')
        if not signature:
            return False
        expected = hmac.new(secret.encode('utf-8'), payload or b'',
                            hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    def get_shop_info(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        return {
            'external_shop_id': str(data.get('shop_id') or data.get('sid') or ''),
            'shop_name': str(data.get('shop_name') or data.get('nick') or ''),
            'channel_code': 'taobao',
        }

    def parse_event(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        raw_type = str(data.get('event_type') or data.get('topic') or '')
        return {
            'event_type': EVENT_TYPE_MAP.get(raw_type, 'platform_message'),
            'external_event_id': str(
                data.get('event_id') or data.get('id')
                or '%s:%s' % (data.get('payload_hash', ''), data.get('occurred_at', ''))),
            'occurred_at': data.get('occurred_at') or data.get('modified_time'),
            'payload': data.get('payload') if isinstance(data.get('payload'), dict)
            else data,
        }

    def parse_order(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        items = []
        for line in data.get('items') or data.get('orders') or []:
            items.append({
                'external_sku_id': str(line.get('sku_id') or line.get('outer_sku_id') or ''),
                'external_item_id': str(line.get('item_id') or line.get('num_iid') or ''),
                'qty': float(line.get('qty') or line.get('num') or 0),
                'price': float(line.get('price') or 0),
                'title': line.get('title'),
            })
        return {
            'external_order_no': str(data.get('tid') or data.get('order_id') or ''),
            'external_status': str(data.get('status') or ''),
            'buyer_id': data.get('buyer_id') or data.get('buyer_open_id'),
            'buyer_nickname': data.get('buyer_nickname') or data.get('buyer_nick_masked'),
            'buyer_message': data.get('buyer_message'),
            'promised_ship_at': data.get('promised_ship_at'),
            'platform_discount_amount': data.get('platform_discount_amount'),
            'platform_commission_amount': data.get('platform_commission_amount'),
            'address_cipher_ref': data.get('address_cipher_ref'),
            'receiver_name_mask': data.get('receiver_name_mask'),
            'receiver_phone_mask': data.get('receiver_phone_mask'),
            'receiver_address_mask': data.get('receiver_address_mask'),
            'items': items,
            'amounts': data.get('amounts') or {},
        }

    def decrypt_address(self, cipher_ref: str) -> Optional[Dict[str, Any]]:
        """地址密文解密接口；未配置真实解密服务时返回 None（触发 ADDRESS_DECRYPT_FAILED）。"""
        if not cipher_ref:
            return {'plain': {}, 'masked': {}}
        return None

    def notify_shipment(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        shipment_no = str(data.get('shipment_no') or '')
        waybill_no = str(data.get('waybill_no') or '')
        if not data.get('external_order_no') or not shipment_no or not waybill_no:
            return {'accepted': False, 'error_code': 'WAYBILL_REQUIRED',
                    'error_message': '缺少 external_order_no / shipment_no / waybill_no'}
        return {'accepted': True,
                'external_ref': 'TB-SHIP:%s' % shipment_no,
                'waybill_no': waybill_no}

    def notify_pickup_completed(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        pickup_id = data.get('pickup_id')
        if not data.get('external_order_no') or not pickup_id:
            return {'accepted': False, 'error_code': 'PICKUP_PAYLOAD_INVALID',
                    'error_message': '缺少 external_order_no / pickup_id'}
        return {'accepted': True,
                'external_ref': 'TB-PICKUP:%s' % pickup_id}


register_adapter(TaobaoAdapter())
