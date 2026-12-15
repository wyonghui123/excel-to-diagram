# -*- coding: utf-8 -*-
"""渠道原始单 → 内部销售单 + channel_order_ext 映射服务（B2C P0 / P0-T4）。

幂等键: (tenant, order_source=channel_code, source_order_no=external_order_no)。
失败不丢单: rejected + error_code + 异常 task；映射只读最新版本 raw。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.services.channel_adapter_registry import get_adapter
from meta.services.channel_common import (
    OmniError, as_float, as_int, create_exception_task, dumps_json, loads_json,
    now, rows, scoped_rows, table_has_column, tenant_id, today,
    transaction_scope, write_audit,
)
from meta.services.channel_ingest_service import ChannelIngestService
from meta.services.channel_listing_service import ChannelListingService
from meta.services.channel_shop_service import ChannelShopService


class ChannelOrderMapService:
    def __init__(self, data_source):
        self.ds = data_source
        self.ingest = ChannelIngestService(data_source)
        self.shops = ChannelShopService(data_source)
        self.listings = ChannelListingService(data_source)

    def _reject(self, raw_id: int, code: str, message: str,
                actor: Any = None) -> Dict[str, Any]:
        updated = self.ingest.update_parse_status(
            raw_id, 'rejected', error_code=code, error_message=message,
            actor=actor)
        task_id = create_exception_task(
            self.ds, '渠道原始单映射失败: %s (%s)' % (
                updated.get('external_order_no'), code),
            message, 'channel_order_raw', raw_id, 'P1')
        return {'mapped': False, 'error_code': code, 'message': message,
                'task_id': task_id, 'raw': updated}

    def _find_sales_order(self, channel_code: str, external_no: str
                          ) -> Optional[Dict[str, Any]]:
        found = scoped_rows(
            self.ds,
            "SELECT * FROM sales_orders WHERE channel = 'ecommerce' "
            'AND order_source = ? AND source_order_no = ? LIMIT 1',
            [channel_code, external_no], 'sales_orders')
        return found[0] if found else None

    def _find_ext(self, raw_order_id: int = None,
                  sales_order_id: int = None) -> Optional[Dict[str, Any]]:
        if sales_order_id:
            found = scoped_rows(
                self.ds,
                'SELECT * FROM channel_order_exts WHERE sales_order_id = ?',
                [as_int(sales_order_id)], 'channel_order_exts')
            if found:
                return found[0]
        if raw_order_id:
            found = scoped_rows(
                self.ds,
                'SELECT * FROM channel_order_exts WHERE raw_order_id = ? '
                'ORDER BY id DESC LIMIT 1',
                [as_int(raw_order_id)], 'channel_order_exts')
            if found:
                return found[0]
        return None

    def _shop_context(self, shop: Dict[str, Any]) -> Dict[str, Any]:
        org_id = 1
        location_id = as_int(shop.get('default_location_id'))
        if location_id:
            loc = rows(self.ds, 'SELECT org_id FROM locations WHERE id = ?',
                       [location_id])
            if loc:
                org_id = as_int(loc[0].get('org_id'), 1) or 1
        return {'org_id': org_id, 'location_id': location_id}

    def _check_known_status(self, shop: Dict[str, Any],
                            external_status: Optional[str]) -> bool:
        mapping = loads_json(shop.get('status_mapping'), {}) or {}
        keys = [key for key in mapping.keys()
                if not str(key).startswith('_')]
        if not keys or external_status is None or external_status == '':
            return True
        return external_status in mapping

    def _create_sales_order(self, shop: Dict[str, Any], raw: Dict[str, Any],
                            normalized: Dict[str, Any], lines: list) -> int:
        external_no = str(normalized.get('external_order_no')
                          or raw.get('external_order_no'))
        existing = self._find_sales_order(shop['channel_code'], external_no)
        if existing:
            return as_int(existing['id'])
        context = self._shop_context(shop)
        stamp = now()
        net_amount = round(sum(
            as_float(line.get('price')) * as_float(line.get('qty'))
            for line in lines), 4)
        amounts = normalized.get('amounts') or {}
        tax_amount = as_float(amounts.get('tax_amount'), 0.0)
        order_no = 'EC%s%s' % (
            stamp.replace('-', '').replace(':', '').replace(' ', '')[:14],
            as_int(raw.get('id')))
        record = {
            'order_no': order_no[:30],
            'document_type_id': as_int(normalized.get('document_type_id'), 1) or 1,
            'order_date': today(),
            'customer_account_id': as_int(
                normalized.get('customer_account_id'), 1) or 1,
            'org_id': context['org_id'], 'sales_org_id': context['org_id'],
            'currency_id': as_int(normalized.get('currency_id'), 1) or 1,
            'exchange_rate': 1,
            'header_discount_amount': 0, 'header_surcharge_amount': 0,
            'net_amount': net_amount, 'tax_amount': tax_amount,
            'gross_amount': round(net_amount + tax_amount, 4),
            'pricing_status': 'determined',
            'channel': 'ecommerce',
            'order_source': shop.get('channel_code'),
            'source_order_no': external_no,
            'created_by': 'system:ecommerce',
            'updated_by': 'system:ecommerce',
            'created_at': stamp, 'updated_at': stamp,
            'tenant_id': tenant_id(),
        }
        keys = list(record.keys())
        cursor = self.ds.execute(
            'INSERT INTO sales_orders (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [record[key] for key in keys])
        order_id = as_int(getattr(cursor, 'lastrowid', 0))
        if table_has_column(self.ds, 'sales_order_lines', 'order_id'):
            for index, line in enumerate(lines, start=1):
                listing = line['listing']
                uom_id = as_int(listing.get('uom_id'))
                if not uom_id:
                    item = rows(self.ds, 'SELECT base_uom FROM items WHERE id = ?',
                                [as_int(listing.get('item_id'))])
                    uom_id = as_int(item[0].get('base_uom'), 1) if item else 1
                line_record = {
                    'order_id': order_id, 'line_no': str(index).zfill(6),
                    'line_type_id': 1,
                    'item_id': as_int(listing.get('item_id')),
                    'description': line.get('title') or line.get('external_sku_id'),
                    'qty': as_float(line.get('qty')),
                    'uom_id': uom_id or 1,
                    'unit_price': as_float(line.get('price')),
                    'net_amount': as_float(line.get('price')) * as_float(line.get('qty')),
                    'gross_amount': as_float(line.get('price')) * as_float(line.get('qty')),
                    'created_by': 'system:ecommerce',
                    'updated_by': 'system:ecommerce',
                    'created_at': stamp, 'updated_at': stamp,
                }
                cols = [c for c in line_record if table_has_column(
                    self.ds, 'sales_order_lines', c)]
                self.ds.execute(
                    'INSERT INTO sales_order_lines (%s) VALUES (%s)'
                    % (', '.join(cols), ', '.join('?' for _ in cols)),
                    [line_record[c] for c in cols])
        return order_id

    def _write_ext(self, shop: Dict[str, Any], raw: Dict[str, Any],
                   normalized: Dict[str, Any], sales_order_id: int,
                   masked: Dict[str, Any]) -> int:
        existing = self._find_ext(sales_order_id=sales_order_id)
        if existing:
            return as_int(existing['id'])
        stamp = now()
        record = {
            'sales_order_id': sales_order_id,
            'shop_id': as_int(shop.get('id')),
            'external_order_no': str(normalized.get('external_order_no')
                                     or raw.get('external_order_no')),
            'raw_order_id': as_int(raw.get('id')),
            'external_status': normalized.get('external_status')
            or raw.get('external_status'),
            'external_status_updated_at': normalized.get('occurred_at'),
            'buyer_id': normalized.get('buyer_id'),
            'buyer_nickname': normalized.get('buyer_nickname'),
            'buyer_message': normalized.get('buyer_message'),
            'is_pre_sale': 1 if normalized.get('is_pre_sale') else 0,
            'pre_sale_ship_at': normalized.get('pre_sale_ship_at'),
            'promised_ship_at': normalized.get('promised_ship_at'),
            'ship_deadline_at': normalized.get('ship_deadline_at'),
            'platform_discount_amount': normalized.get('platform_discount_amount'),
            'platform_commission_amount': normalized.get('platform_commission_amount'),
            'platform_fee_summary': dumps_json(normalized.get('platform_fee_summary'))
            if normalized.get('platform_fee_summary') is not None else None,
            'invoice_info': dumps_json(normalized.get('invoice_info'))
            if normalized.get('invoice_info') is not None else None,
            'address_cipher_ref': normalized.get('address_cipher_ref'),
            'receiver_name_mask': normalized.get('receiver_name_mask')
            or masked.get('receiver_name_mask'),
            'receiver_phone_mask': normalized.get('receiver_phone_mask')
            or masked.get('receiver_phone_mask'),
            'receiver_address_mask': normalized.get('receiver_address_mask')
            or masked.get('receiver_address_mask'),
            'created_by': 'system:ecommerce',
            'updated_by': 'system:ecommerce',
            'created_at': stamp, 'updated_at': stamp,
            'tenant_id': tenant_id(),
        }
        keys = list(record.keys())
        cursor = self.ds.execute(
            'INSERT INTO channel_order_exts (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [record[key] for key in keys])
        ext_id = as_int(getattr(cursor, 'lastrowid', 0))
        write_audit(self.ds, 'channel_order_ext', ext_id, 'create',
                    None, {'sales_order_id': sales_order_id}, 'system:ecommerce')
        return ext_id

    def map_raw(self, raw_id: int, actor: Any = None) -> Dict[str, Any]:
        raw = self.ingest.get_raw(raw_id)
        if str(raw.get('parse_status')) == 'superseded':
            raise OmniError('CHANNEL_RAW_SUPERSEDED',
                            '旧版本原始单只读，映射仅支持最新版本',
                            {'id': as_int(raw_id)}, http_status=409)
        if str(raw.get('raw_type')) != 'order':
            return self._reject(as_int(raw_id), 'UNSUPPORTED_RAW_TYPE',
                                'P0 仅支持订单原始单映射（退款单 P2）', actor)
        if str(raw.get('parse_status')) == 'mapped' and as_int(raw.get('sales_order_id')):
            ext = self._find_ext(sales_order_id=as_int(raw.get('sales_order_id')))
            return {'mapped': True, 'idempotent': True,
                    'sales_order_id': as_int(raw.get('sales_order_id')),
                    'ext_id': as_int(ext['id']) if ext else None, 'raw': raw}
        shop = self.shops.get_shop(as_int(raw.get('shop_id')))
        if str(shop.get('status') or '') != 'active':
            return self._reject(as_int(raw_id), 'CHANNEL_SHOP_NOT_ACTIVE',
                                '店铺非 active，无法映射', actor)
        adapter = get_adapter(shop.get('channel_code'))
        if adapter is None:
            return self._reject(as_int(raw_id), 'CHANNEL_ADAPTER_NOT_FOUND',
                                '渠道适配器未注册', actor)
        payload = loads_json(raw.get('raw_payload'), {}) or {}
        normalized = adapter.parse_order(payload)
        external_no = normalized.get('external_order_no') or \
            raw.get('external_order_no')
        if not external_no:
            return self._reject(as_int(raw_id), 'CHANNEL_RAW_REQUIRED',
                                '缺少平台订单号', actor)
        if not self._check_known_status(shop, raw.get('external_status')):
            return self._reject(as_int(raw_id), 'STATUS_UNKNOWN',
                                '平台状态未在 status_mapping 配置（不猜测）', actor)
        # 地址解密：失败不丢单，进异常 task（ext 不存明文）
        masked: Dict[str, Any] = {}
        cipher_ref = normalized.get('address_cipher_ref')
        if cipher_ref:
            decrypted = adapter.decrypt_address(cipher_ref)
            if decrypted is None:
                return self._reject(as_int(raw_id), 'ADDRESS_DECRYPT_FAILED',
                                    '地址解密失败或解密服务不可用', actor)
            masked = decrypted.get('masked') or {}
        lines = []
        for item in normalized.get('items') or []:
            try:
                listing = self.listings.resolve_mapping(
                    as_int(shop.get('id')), str(item.get('external_sku_id') or ''))
            except OmniError as exc:
                return self._reject(as_int(raw_id), exc.code, exc.message, actor)
            lines.append({'listing': listing, **item})
        if not lines:
            return self._reject(as_int(raw_id), 'ITEM_MAPPING_MISSING',
                                '原始单无商品行', actor)
        with transaction_scope(self.ds):
            sales_order_id = self._create_sales_order(
                shop, raw, normalized, lines)
            ext_id = self._write_ext(
                shop, raw, normalized, sales_order_id, masked)
            self.ingest.update_parse_status(
                as_int(raw_id), 'mapped', sales_order_id=sales_order_id,
                actor=actor)
        return {'mapped': True, 'idempotent': False,
                'sales_order_id': sales_order_id, 'ext_id': ext_id,
                'raw': self.ingest.get_raw(as_int(raw_id)),
                'line_count': len(lines)}

    def remap_raw(self, raw_id: int, actor: Any = None) -> Dict[str, Any]:
        raw = self.ingest.get_raw(raw_id)
        if str(raw.get('parse_status')) == 'mapped':
            return self.map_raw(raw_id, actor)
        if str(raw.get('parse_status')) in ('rejected', 'parsed'):
            self.ingest.update_parse_status(raw_id, 'parsed', actor=actor)
        return self.map_raw(raw_id, actor)
