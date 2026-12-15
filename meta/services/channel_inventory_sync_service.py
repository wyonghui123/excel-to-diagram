# -*- coding: utf-8 -*-
"""渠道库存同步服务（B2C P1 / §3.3 / P1-T2）。

纪律:
  · 平台库存上报一律复用 OmniAtpService.compute_atp + listing_override，
    本服务不实现/不复算 ATP 公式，不建第二本库存；
  · 同步模式 shared_atp / manual / fixed_virtual 全部按配置走，禁止平台分支；
  · 阈值下架生成 channel_off_shelf task；回读不一致生成 channel_sync_conflict task；
  · 同 SKU 同步任务按 debounce 窗口合并；重试达阈值生成死信 task。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.services.channel_adapter_registry import get_adapter
from meta.services.channel_common import (
    OmniError, as_float, as_int, create_exception_task, dumps_json, loads_json,
    now, rows, scoped_rows, table_has_column,
)
from meta.services.channel_listing_service import ChannelListingService
from meta.services.channel_shop_service import ChannelShopService
from meta.services.omni_atp_service import OmniAtpService


class ChannelInventorySyncService:
    def __init__(self, data_source, atp_service=None, listing_service=None,
                 shop_service=None):
        self.ds = data_source
        self.atp = atp_service or OmniAtpService(data_source)
        self.listings = listing_service or ChannelListingService(data_source)
        self.shops = shop_service or ChannelShopService(data_source)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _task(self, kind: str, code: str, title: str,
              inputs: Dict[str, Any], priority: str = 'P1'
              ) -> Optional[str]:
        if not table_has_column(self.ds, 'tasks', 'id'):
            return None
        if table_has_column(self.ds, 'tasks', 'code'):
            existing = rows(self.ds, 'SELECT id FROM tasks WHERE code = ?',
                            [code])
            if existing:
                return str(existing[0].get('id'))
        row = {
            'id': code, 'code': code, 'title': title[:200],
            'description': inputs.get('reason') or title,
            'type': 'exception', 'status': 'pending', 'priority': priority,
            'executor_type': 'human', 'task_kind': kind,
            'inputs': dumps_json(inputs or {}), 'created_at': now(),
        }
        cols = [key for key in row if table_has_column(self.ds, 'tasks', key)]
        try:
            self.ds.execute(
                'INSERT INTO tasks (%s) VALUES (%s)'
                % (', '.join(cols), ', '.join('?' for _ in cols)),
                [row[key] for key in cols])
        except Exception:  # noqa: BLE001 - tasks CHECK 未含新 kind 时不阻断
            return None
        return code

    @staticmethod
    def _sync_config(shop: Dict[str, Any]) -> Dict[str, Any]:
        raw = shop.get('sync_config')
        if isinstance(raw, dict):
            return raw
        parsed = loads_json(raw, {}) if raw else {}
        return parsed if isinstance(parsed, dict) else {}

    def _listing_override(self, listing: Dict[str, Any]) -> Dict[str, Any]:
        override = {
            'safety_stock_buffer': listing.get('safety_stock_buffer'),
            'off_shelf_threshold': listing.get('off_shelf_threshold'),
            'stock_sync_mode': listing.get('stock_sync_mode'),
            'virtual_stock_qty': listing.get('virtual_stock_qty'),
            'fixed_virtual_approval_id':
                listing.get('fixed_virtual_approval_id'),
            'is_pre_sale': listing.get('is_pre_sale'),
            'is_presale': listing.get('is_presale'),
        }
        if str(listing.get('stock_sync_mode') or '') == 'fixed_virtual':
            override['approval_valid'] = self.listings.validate_fixed_virtual(
                {'listing_id': as_int(listing.get('id'))})
        return override

    def _resolve_price(self, listing: Dict[str, Any],
                       internal_price: Any = None) -> Optional[float]:
        mode = str(listing.get('price_sync_mode') or 'manual')
        if mode == 'manual':
            return None
        base = internal_price if internal_price is not None \
            else listing.get('platform_price')
        if base is None:
            return None
        base_value = as_float(base)
        if mode == 'ratio':
            ratio = as_float(listing.get('price_ratio'), 1.0)
            return round(base_value * ratio, 2)
        return round(base_value, 2)

    # ------------------------------------------------------------------
    # 上报口径（纯计算，不写库）
    # ------------------------------------------------------------------
    def compute_report(self, listing_id: int, moment: Optional[str] = None
                       ) -> Dict[str, Any]:
        listing = self.listings.get_listing(listing_id)
        shop = self.shops.get_shop(as_int(listing.get('shop_id')))
        location_id = as_int(shop.get('default_location_id'))
        if not location_id:
            raise OmniError('CHANNEL_SHOP_LOCATION_REQUIRED',
                            '店铺未配置默认履约地点',
                            {'shop_id': shop.get('id')})
        atp_result = self.atp.compute_atp(
            location_id, as_int(listing.get('item_id')),
            channel=(shop.get('channel_code') or 'ecommerce'),
            uom_id=as_int(listing.get('uom_id')) or None,
            moment=moment, listing_override=self._listing_override(listing))
        return {
            'listing_id': as_int(listing.get('id')),
            'shop_id': as_int(shop.get('id')),
            'location_id': location_id,
            'item_id': as_int(listing.get('item_id')),
            'uom_id': as_int(listing.get('uom_id')),
            'stock_sync_mode': listing.get('stock_sync_mode') or 'shared_atp',
            'platform_report_qty': as_float(
                atp_result.get('platform_report_qty')),
            'off_shelf_threshold': listing.get('off_shelf_threshold'),
            'off_shelf': bool(atp_result.get('off_shelf')),
            'virtual_applied': bool(atp_result.get('virtual_applied')),
            'atp_report_channel': as_float(
                atp_result.get('atp_report_channel')),
            'atp': atp_result,
        }

    # ------------------------------------------------------------------
    # 防抖合并入队
    # ------------------------------------------------------------------
    def enqueue_sync_task(self, listing_id: int, trigger: str = 'event',
                          moment: Optional[str] = None) -> Dict[str, Any]:
        listing = self.listings.get_listing(listing_id)
        shop = self.shops.get_shop(as_int(listing.get('shop_id')))
        config = self._sync_config(shop)
        debounce = as_int(config.get('debounce_seconds'), 30) or 30
        stamp = str(moment or now())
        try:
            current = datetime.strptime(stamp[:19], '%Y-%m-%d %H:%M:%S')
        except ValueError:
            current = datetime.strptime(stamp[:10], '%Y-%m-%d')
        bucket = int(current.timestamp() // debounce)
        code = 'channel_stock_sync:%s:%s' % (as_int(listing_id), bucket)
        if table_has_column(self.ds, 'tasks', 'code'):
            existing = rows(
                self.ds,
                "SELECT id FROM tasks WHERE code = ? AND status IN "
                "('pending', 'in_progress') LIMIT 1", [code])
            if existing:
                return {'task_id': str(existing[0].get('id')),
                        'merged': True, 'code': code,
                        'debounce_bucket': bucket,
                        'debounce_seconds': debounce}
        task_id = self._task(
            'channel_stock_sync', code,
            '渠道库存同步 listing=%s trigger=%s' % (listing_id, trigger),
            {'biz_type': 'channel_listing', 'biz_id': as_int(listing_id),
             'listing_id': as_int(listing_id), 'shop_id':
                 as_int(listing.get('shop_id')),
             'item_id': as_int(listing.get('item_id')),
             'trigger': trigger, 'debounce_bucket': bucket})
        return {'task_id': task_id, 'merged': False, 'code': code,
                'debounce_bucket': bucket, 'debounce_seconds': debounce}

    def on_stock_event(self, item_id: int, shop_id: Optional[int] = None,
                       trigger: str = 'event', moment: Optional[str] = None
                       ) -> List[Dict[str, Any]]:
        sql = ('SELECT * FROM channel_listings WHERE item_id = ? '
               'AND mapping_status = ?')
        params: List[Any] = [as_int(item_id), 'mapped']
        if shop_id:
            sql += ' AND shop_id = ?'
            params.append(as_int(shop_id))
        sql += ' ORDER BY id'
        listings = scoped_rows(self.ds, sql, params, 'channel_listings')
        results = []
        for listing in listings:
            if not as_int(listing.get('is_stock_sync_enabled')):
                continue
            entry = self.enqueue_sync_task(
                as_int(listing.get('id')), trigger=trigger, moment=moment)
            entry['listing_id'] = as_int(listing.get('id'))
            results.append(entry)
        return results

    # ------------------------------------------------------------------
    # 执行同步
    # ------------------------------------------------------------------
    def sync_listing(self, listing_id: int, moment: Optional[str] = None,
                     actor: Any = None, adapter: Any = None,
                     manual_trigger: bool = False, attempt: int = 1,
                     readback_qty: Any = None, internal_price: Any = None
                     ) -> Dict[str, Any]:
        listing = self.listings.get_listing(listing_id)
        shop = self.shops.get_shop(as_int(listing.get('shop_id')))
        if str(shop.get('status') or '') != 'active':
            return {'status': 'skipped', 'reason': 'CHANNEL_SHOP_NOT_ACTIVE',
                    'listing_id': as_int(listing.get('id'))}
        if not as_int(listing.get('is_stock_sync_enabled')):
            return {'status': 'skipped', 'reason': 'STOCK_SYNC_DISABLED',
                    'listing_id': as_int(listing.get('id'))}
        if str(listing.get('mapping_status') or '') != 'mapped' or \
                str(listing.get('publish_status') or '') in (
                    'delisted', 'blocked', 'rejected'):
            return {'status': 'skipped', 'reason': 'LISTING_NOT_ACTIVE',
                    'listing_id': as_int(listing.get('id'))}
        mode = str(listing.get('stock_sync_mode') or 'shared_atp')
        if mode == 'manual' and not manual_trigger:
            return {'status': 'skipped', 'reason': 'MANUAL_SYNC_MODE',
                    'listing_id': as_int(listing.get('id'))}
        report = self.compute_report(as_int(listing.get('id')), moment=moment)
        if report['off_shelf']:
            task_id = self._task(
                'channel_off_shelf',
                'channel_off_shelf:%s' % as_int(listing.get('id')),
                '渠道库存低于阈值需下架 listing=%s' % listing_id,
                {'biz_type': 'channel_listing',
                 'biz_id': as_int(listing.get('id')),
                 'listing_id': as_int(listing.get('id')),
                 'platform_report_qty': report['platform_report_qty'],
                 'off_shelf_threshold': report['off_shelf_threshold'],
                 'reason': 'OFF_SHELF_THRESHOLD'})
            self.listings.record_sync_result(
                as_int(listing.get('id')), 'blocked',
                last_error='OFF_SHELF_THRESHOLD', actor=actor)
            return {'status': 'off_shelf', 'off_shelf': True,
                    'task_id': task_id, 'report': report}
        price = self._resolve_price(listing, internal_price=internal_price)
        items = [{
            'external_sku_id': listing.get('external_sku_id'),
            'external_spu_id': listing.get('external_spu_id'),
            'item_id': as_int(listing.get('item_id')),
            'qty': report['platform_report_qty'],
            'price': price,
            'atp_version': report['atp'].get('atp_version'),
        }]
        resolved_adapter = adapter or get_adapter(shop.get('channel_code'))
        if resolved_adapter is None:
            return self._sync_failed(
                listing, shop, attempt, 'CHANNEL_ADAPTER_NOT_FOUND', actor,
                report)
        config = {
            'shop_id': as_int(shop.get('id')),
            'channel_code': shop.get('channel_code'),
            'auth_token_ref': shop.get('auth_token_ref'),
            'waybill_account_ref': shop.get('waybill_account_ref'),
        }
        try:
            response = resolved_adapter.push_inventory(config, items) or {}
        except Exception as exc:  # noqa: BLE001
            return self._sync_failed(
                listing, shop, attempt,
                'ADAPTER_ERROR:%s' % (str(exc)[:120] or type(exc).__name__),
                actor, report)
        failed_count = as_int(response.get('failed'), 0)
        accepted = as_int(response.get('accepted'), 0)
        if failed_count > 0 or accepted < len(items):
            return self._sync_failed(
                listing, shop, attempt,
                str(response.get('error') or 'PUSH_REJECTED'), actor, report)
        platform_qty = report['platform_report_qty']
        if readback_qty is not None and \
                abs(as_float(readback_qty) - platform_qty) > 1e-9:
            task_id = self._task(
                'channel_sync_conflict',
                'channel_sync_conflict:%s:%s' % (
                    as_int(listing.get('id')), as_float(readback_qty)),
                '渠道库存回读不一致 listing=%s' % listing_id,
                {'biz_type': 'channel_listing',
                 'biz_id': as_int(listing.get('id')),
                 'listing_id': as_int(listing.get('id')),
                 'expected_qty': platform_qty,
                 'readback_qty': as_float(readback_qty),
                 'reason': 'PLATFORM_READBACK_MISMATCH'})
            self.listings.record_sync_result(
                as_int(listing.get('id')), 'failed',
                last_error='PLATFORM_READBACK_MISMATCH', actor=actor)
            return {'status': 'conflict', 'task_id': task_id,
                    'expected_qty': platform_qty,
                    'readback_qty': as_float(readback_qty),
                    'report': report, 'pushed': items[0]}
        resumed = (str(listing.get('sync_status') or '') == 'blocked' and
                   str(listing.get('last_error') or '') ==
                   'OFF_SHELF_THRESHOLD')
        self.listings.record_sync_result(
            as_int(listing.get('id')), 'synced',
            last_synced_price=price, last_synced_qty=platform_qty,
            last_error=None, actor=actor)
        return {'status': 'synced', 'resumed': resumed,
                'pushed': items[0], 'report': report}

    def _sync_failed(self, listing: Dict[str, Any], shop: Dict[str, Any],
                     attempt: int, error: str, actor: Any,
                     report: Dict[str, Any]) -> Dict[str, Any]:
        self.listings.record_sync_result(
            as_int(listing.get('id')), 'failed', last_error=error[:200],
            actor=actor)
        config = self._sync_config(shop)
        threshold = as_int(config.get('dead_letter_threshold'), 5) or 5
        retryable = as_int(attempt, 1) < threshold
        dead_task_id = None
        if not retryable:
            dead_task_id = self._task(
                'channel_sync_dead_letter',
                'channel_sync_dead_letter:%s:%s' % (
                    as_int(listing.get('id')), as_int(attempt)),
                '渠道库存同步死信 listing=%s' % listing.get('id'),
                {'biz_type': 'channel_listing',
                 'biz_id': as_int(listing.get('id')),
                 'listing_id': as_int(listing.get('id')),
                 'attempt': as_int(attempt), 'threshold': threshold,
                 'error': error, 'reason': 'SYNC_DEAD_LETTER'})
        return {'status': 'failed', 'error': error,
                'attempt': as_int(attempt), 'threshold': threshold,
                'retryable': retryable,
                'dead_letter_task_id': dead_task_id,
                'report': report}

    def sync_shop_listings(self, shop_id: int, moment: Optional[str] = None,
                           actor: Any = None, adapter: Any = None
                           ) -> List[Dict[str, Any]]:
        results = []
        for listing in self.listings.list_listings(shop_id=shop_id):
            if str(listing.get('mapping_status')) != 'mapped':
                continue
            entry = self.sync_listing(
                as_int(listing.get('id')), moment=moment, actor=actor,
                adapter=adapter)
            entry['listing_id'] = as_int(listing.get('id'))
            results.append(entry)
        return results
