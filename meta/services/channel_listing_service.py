# -*- coding: utf-8 -*-
"""渠道货品映射服务（B2C P0 / §2.6 / G-CL-1..3）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.channel_common import (
    OmniError, as_float, as_int, create_exception_task, dumps_json,
    loads_json, now, rows, scoped_rows, table_has_column, tenant_id,
    transaction_scope, write_audit,
)

EDITABLE = (
    'shop_id', 'item_id', 'uom_id', 'external_spu_id', 'external_sku_id',
    'platform_title', 'platform_price', 'platform_category_ref',
    'platform_images', 'publish_status', 'mapping_status', 'price_sync_mode',
    'price_ratio', 'stock_sync_mode', 'virtual_stock_qty',
    'fixed_virtual_approval_id', 'is_stock_sync_enabled',
    'safety_stock_buffer', 'off_shelf_threshold', 'remark',
)
SERVICE_FIELDS = (
    'sync_status', 'last_synced_price', 'last_synced_qty', 'last_sync_at',
    'last_error',
)


class ChannelListingService:
    TABLE = 'channel_listings'
    OBJECT_TYPE = 'channel_listing'

    def __init__(self, data_source):
        self.ds = data_source

    def get_listing(self, listing_id: int) -> Dict[str, Any]:
        found = scoped_rows(
            self.ds, 'SELECT * FROM channel_listings WHERE id = ?',
            [as_int(listing_id)], self.TABLE)
        if not found:
            raise OmniError('CHANNEL_LISTING_NOT_FOUND',
                            '渠道货品映射不存在: %s' % listing_id,
                            {'id': listing_id}, http_status=404)
        return found[0]

    def list_listings(self, shop_id: Optional[int] = None,
                      mapping_status: Optional[str] = None,
                      sync_status: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = 'SELECT * FROM channel_listings WHERE 1 = 1'
        params = []
        if shop_id:
            sql += ' AND shop_id = ?'
            params.append(as_int(shop_id))
        if mapping_status:
            sql += ' AND mapping_status = ?'
            params.append(mapping_status)
        if sync_status:
            sql += ' AND sync_status = ?'
            params.append(sync_status)
        sql += ' ORDER BY id'
        return scoped_rows(self.ds, sql, params, self.TABLE)

    def _approval_ok(self, approval_id: int) -> bool:
        if not approval_id:
            return False
        if not table_has_column(self.ds, 'approvals', 'status'):
            return False
        found = rows(self.ds, 'SELECT status FROM approvals WHERE id = ?',
                     [as_int(approval_id)])
        return bool(found and str(found[0].get('status') or '').lower()
                    == 'approved')

    def _validate(self, data: Dict[str, Any]) -> None:
        if not as_int(data.get('shop_id')) or not as_int(data.get('item_id')) \
                or not str(data.get('external_sku_id') or '').strip():
            raise OmniError('CHANNEL_LISTING_SKU_REQUIRED',
                            'channel_listing 需要 shop_id + item_id + external_sku_id')
        if str(data.get('price_sync_mode') or 'manual') not in (
                'manual', 'follow_rate_table', 'ratio'):
            raise OmniError('CHANNEL_PRICE_SYNC_MODE_INVALID',
                            'price_sync_mode 不合法')
        if str(data.get('price_sync_mode') or '') == 'ratio':
            ratio = as_float(data.get('price_ratio'), 0)
            if ratio <= 0 or ratio > 10:
                raise OmniError('CHANNEL_PRICE_RATIO_INVALID',
                                'ratio 模式 price_ratio 必须 0<ratio<=10',
                                {'price_ratio': data.get('price_ratio')})
        mode = str(data.get('stock_sync_mode') or 'shared_atp')
        if mode not in ('shared_atp', 'manual', 'fixed_virtual'):
            raise OmniError('CHANNEL_STOCK_SYNC_MODE_INVALID',
                            'stock_sync_mode 不合法')
        if mode == 'fixed_virtual':
            qty = as_float(data.get('virtual_stock_qty'), 0)
            approval_id = as_int(data.get('fixed_virtual_approval_id'))
            if qty <= 0 or not self._approval_ok(approval_id):
                raise OmniError('VIRTUAL_STOCK_NOT_ALLOWED',
                                'fixed_virtual 需预售类目 + 已批准审批 + virtual_stock_qty>0',
                                {'fixed_virtual_approval_id': approval_id,
                                 'virtual_stock_qty': qty})

    def create_listing(self, data: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
        source = dict(data or {})
        for key in ('price_sync_mode', 'stock_sync_mode', 'publish_status',
                    'mapping_status', 'sync_status'):
            source.pop(key, None) if key in ('sync_status',) else None
        source.setdefault('price_sync_mode', 'manual')
        source.setdefault('stock_sync_mode', 'shared_atp')
        source.setdefault('publish_status', 'draft')
        source.setdefault('mapping_status', 'mapped')
        source.setdefault('virtual_stock_qty', 0)
        source.setdefault('is_stock_sync_enabled', True)
        source.setdefault('safety_stock_buffer', 0)
        self._validate(source)
        # 映射冲突：同店同 SKU 或同店同 SKU（外部）已被占用 → 标记 conflict + task
        existing = scoped_rows(
            self.ds,
            'SELECT * FROM channel_listings WHERE shop_id = ? AND '
            '(item_id = ? OR external_sku_id = ?)',
            [as_int(source.get('shop_id')), as_int(source.get('item_id')),
             str(source.get('external_sku_id'))], self.TABLE)
        if existing:
            row = existing[0]
            self.ds.execute(
                "UPDATE channel_listings SET mapping_status = 'conflict', "
                "sync_status = 'blocked', last_error = ?, updated_at = ?, "
                'updated_by = ? WHERE id = ?',
                ['MAPPING_CONFLICT', now(), str(actor or 'system'),
                 as_int(row.get('id'))])
            task_id = create_exception_task(
                self.ds, '渠道货品映射冲突: %s' % source.get('external_sku_id'),
                '同店铺 SKU 映射冲突，已阻断同步', 'channel_listing',
                as_int(row.get('id')), 'P1')
            write_audit(self.ds, self.OBJECT_TYPE, as_int(row.get('id')),
                        'mapping_conflict', row,
                        {'conflict_sku': source.get('external_sku_id'),
                         'task_id': task_id}, actor)
            return self.get_listing(as_int(row.get('id')))
        stamp = now()
        record = {field: source.get(field) for field in EDITABLE}
        record.update({
            'sync_status': 'pending', 'last_synced_price': None,
            'last_synced_qty': None, 'last_sync_at': None, 'last_error': None,
            'platform_images': dumps_json(loads_json(
                source.get('platform_images'), source.get('platform_images')))
            if source.get('platform_images') is not None else None,
            'created_by': str(actor or 'system'),
            'updated_by': str(actor or 'system'),
            'created_at': stamp, 'updated_at': stamp,
            'tenant_id': tenant_id(),
        })
        keys = list(record.keys())
        with transaction_scope(self.ds):
            cursor = self.ds.execute(
                'INSERT INTO channel_listings (%s) VALUES (%s)'
                % (', '.join(keys), ', '.join('?' for _ in keys)),
                [record[key] for key in keys])
            listing_id = as_int(getattr(cursor, 'lastrowid', 0))
            write_audit(self.ds, self.OBJECT_TYPE, listing_id, 'create',
                        None, record, actor)
        return self.get_listing(listing_id)

    def update_listing(self, listing_id: int, data: Dict[str, Any],
                       actor: Any = None) -> Dict[str, Any]:
        existing = self.get_listing(listing_id)
        source = dict(data or {})
        for field in SERVICE_FIELDS:
            source.pop(field, None)  # 同步回执字段服务写，人工不可改
        updates = {field: source[field] for field in EDITABLE if field in source}
        merged = dict(existing)
        merged.update(updates)
        if 'fixed_virtual_approval_id' in updates or 'stock_sync_mode' in updates:
            # 仅当启用 fixed_virtual 时校验；其余模式放过审批检查
            if str(merged.get('stock_sync_mode')) == 'fixed_virtual':
                self._validate(merged)
        updates.update({'updated_by': str(actor or 'system'),
                        'updated_at': now()})
        set_clause = ', '.join('%s = ?' % key for key in updates)
        with transaction_scope(self.ds):
            self.ds.execute(
                'UPDATE channel_listings SET %s WHERE id = ?' % set_clause,
                list(updates.values()) + [as_int(listing_id)])
            write_audit(self.ds, self.OBJECT_TYPE, as_int(listing_id),
                        'update', existing, updates, actor)
        return self.get_listing(listing_id)

    def resolve_mapping(self, shop_id: int,
                        external_sku_id: str) -> Dict[str, Any]:
        found = scoped_rows(
            self.ds,
            'SELECT * FROM channel_listings WHERE shop_id = ? '
            'AND external_sku_id = ?',
            [as_int(shop_id), str(external_sku_id)], self.TABLE)
        if not found:
            raise OmniError('ITEM_MAPPING_MISSING',
                            '平台 SKU 未映射: %s' % external_sku_id,
                            {'shop_id': as_int(shop_id),
                             'external_sku_id': external_sku_id})
        row = found[0]
        if str(row.get('mapping_status')) != 'mapped' or \
                str(row.get('publish_status')) in (
                    'delisted', 'blocked', 'rejected'):
            raise OmniError('LISTING_NOT_ACTIVE',
                            '渠道货品映射不可用: %s (%s/%s)' % (
                                external_sku_id, row.get('mapping_status'),
                                row.get('publish_status')),
                            {'listing_id': row.get('id'),
                             'mapping_status': row.get('mapping_status'),
                             'publish_status': row.get('publish_status')})
        return row

    def record_sync_result(self, listing_id: int, sync_status: str,
                           last_synced_price: Any = None,
                           last_synced_qty: Any = None,
                           last_error: Optional[str] = None,
                           actor: Any = None) -> Dict[str, Any]:
        if sync_status not in ('pending', 'synced', 'failed', 'blocked'):
            raise OmniError('CHANNEL_SYNC_STATUS_INVALID',
                            'sync_status 不合法: %s' % sync_status)
        fields = {
            'sync_status': sync_status,
            'last_error': last_error,
            'updated_at': now(),
            'updated_by': str(actor or 'system'),
        }
        if last_synced_price is not None:
            fields['last_synced_price'] = last_synced_price
        if last_synced_qty is not None:
            fields['last_synced_qty'] = last_synced_qty
        if sync_status == 'synced':
            fields['last_sync_at'] = now()
        set_clause = ', '.join('%s = ?' % key for key in fields)
        self.ds.execute(
            'UPDATE channel_listings SET %s WHERE id = ?' % set_clause,
            list(fields.values()) + [as_int(listing_id)])
        write_audit(self.ds, self.OBJECT_TYPE, as_int(listing_id),
                    'sync_result:%s' % sync_status, None, fields, actor)
        return self.get_listing(listing_id)

    def validate_fixed_virtual(self, payload: Dict[str, Any]) -> bool:
        """供全渠道 ATP 透传 listing_override 的审批判定入口。"""
        listing_id = as_int(payload.get('listing_id'))
        if listing_id:
            return self._approval_ok(as_int(
                self.get_listing(listing_id).get('fixed_virtual_approval_id')))
        return self._approval_ok(as_int(payload.get('fixed_virtual_approval_id')))
